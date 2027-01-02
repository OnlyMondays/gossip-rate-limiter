import asyncio
import logging
import os
import random
import time
from contextlib import asynccontextmanager


import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from gcounter import GCounter

# Config (required vars have no defaults: a misconfigured node would silently break the global limit)
NODE_ID = os.environ["NODE_ID"]
PEERS = [p for p in os.environ["PEERS"].split(",") if p]
if not PEERS:
    raise RuntimeError("PEERS is empty, this node would enforce the limit on its own")
RATE_LIMIT = int(os.getenv("RATE_LIMIT", "100"))
TEST_API = os.environ["TEST_API_URL"]

log = logging.getLogger("uvicorn.error")

# State
counter = GCounter(NODE_ID)
window_start = int(time.time() // 60)
stats = {"allowed": 0, "rejected": 0, "api_hits": 0}
mutex_lock = asyncio.Lock()
down_peers: set[str] = set()

# Helpers
def current_window() -> int:
    return int(time.time() // 60)

async def maybe_reset() -> None:
    '''Reset counter if a new minute has started, ONLY call with mutex_lock held.'''
    global counter, window_start, stats
    if current_window() != window_start:
        counter.reset()
        window_start = current_window()
        stats = {"allowed": 0, "rejected": 0, "api_hits": 0}

# Gossip loop
async def gossip_loop() -> None:
    '''
    Every 200ms, we pick a random peer node, send our counts, and then merge what comes back.

    Important stuff:
    - we have a set 200ms interval which is slow enough not to flood the network but also reasonably fast. each node gets around 5 gossips per second
    - random peer node selection means that over time, every node will eventually be up-to-date
    - if a node fails, no problem, we ball nonetheless
    '''

    while True:
        await asyncio.sleep(0.2)
        async with mutex_lock:
            await maybe_reset()
            snapshot = counter.snapshot()
            window = window_start
        if not any(snapshot.values()):
            continue # nothing to share this window, stay quiet so idle nodes can be put to sleep

        peer = random.choice(PEERS)
        try:
            async with httpx.AsyncClient(timeout=0.5) as client:
                resp = await client.post(
                    f"{peer}/gossip",
                    json={
                        "counts": snapshot,
                        "window": window,
                    },
                )
                resp.raise_for_status()
                payload = resp.json()
                async with mutex_lock:
                    if payload.get("window") == window_start:
                        counter.merge(payload["counts"])
            if peer in down_peers:
                down_peers.remove(peer)
                log.info("gossip with %s recovered", peer)
        except Exception as e:
            # peer is offline/down, go to the next one. only log the first failure, not all 5 per second
            if peer not in down_peers:
                down_peers.add(peer)
                log.warning("gossip with %s failed: %r", peer, e)

@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(gossip_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

# App
app = FastAPI(lifespan = lifespan)

@app.post("/request")
async def handle_request(body: dict):
    async with mutex_lock:
        await maybe_reset()

        if counter.total() >= RATE_LIMIT:
            stats["rejected"] += 1
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(60 - int(time.time() % 60))},
                content={
                    "allowed": False,
                    "reason": "rate_limit_exceeded",
                    "global_total": counter.total(),
                    "limit": RATE_LIMIT,
                },
            )
        
        counter.increment()
        stats["allowed"] += 1
        window = window_start
    
    query = body.get("query", "")
    try:
        async with httpx.AsyncClient(timeout = 5.0) as client:
            response = await client.get(
                f"{TEST_API}/cards",
                params = {"search": query},
            )
        response.raise_for_status()
        data = response.json()
        
        async with mutex_lock:
            if window == window_start: # don't count last minute's request in the new window
                stats["api_hits"] += 1
        
        return {
            "allowed": True,
            "data": data,
            "global_total": counter.total(),
        }
    
    except Exception as e:
        return {
            "allowed": True,
            "error": repr(e), # str() is empty for timeouts
            "global_total": counter.total(),
        }
    
@app.post("/gossip")
async def gossip(payload: dict):
    async with mutex_lock:
        await maybe_reset()
        if payload.get("window") == window_start:
            counter.merge(payload["counts"])
        return {
            "counts": counter.snapshot(),
            "window": window_start,
        }
        

@app.get("/status")
async def status():
    async with mutex_lock:
        await maybe_reset()
        return {
            "node_id": NODE_ID,
            "global_total": counter.total(),
            "limit": RATE_LIMIT,
            "window": window_start,
            "counts": counter.snapshot(),
            **stats,
        }
