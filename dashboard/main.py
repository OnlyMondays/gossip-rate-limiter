import asyncio
import json
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

NODES = [n for n in os.getenv("NODES", "").split(",") if n]
ALLOWED_ORIGINS = [o for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3001").split(",") if o]

latest: dict = {}  # most recent poll result, shared by every viewer


async def poll_loop() -> None:
    '''Single background poll, so node traffic doesn't grow with the number of viewers.'''
    global latest
    while True:
        await asyncio.sleep(1)
        try:
            latest = await poll_all()
        except Exception as e:
            print(f"poll failed: {e!r}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global latest
    latest = await poll_all()
    task = asyncio.create_task(poll_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET"],
)


async def fetch_status(client: httpx.AsyncClient, node: str) -> dict | None:
    '''Returns the node's status, or None if it's unreachable or gives a bad response.'''
    try:
        resp = await client.get(f"{node}/status")
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) and "window" in data else None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None


async def poll_all() -> dict:
    async with httpx.AsyncClient(timeout=1.0) as client:
        statuses = await asyncio.gather(*(fetch_status(client, node) for node in NODES))

    nodes_data: list     = []
    merged_counts: dict  = {}
    total_rejected       = 0
    total_api_hits = 0
    limit                = 100
    # a poll can straddle the minute rollover, so only total up nodes in the newest window
    window               = max((s["window"] for s in statuses if s), default=None)

    for node_url, data in zip(NODES, statuses):
        if data is None:
            nodes_data.append({"node_url": node_url, "offline": True})
            continue

        data["node_url"] = node_url
        nodes_data.append(data)
        if data["window"] != window:
            continue

        for node_id, count in data.get("counts", {}).items():
            merged_counts[node_id] = max(merged_counts.get(node_id, 0), count)

        total_rejected       += data.get("rejected", 0)
        total_api_hits += data.get("api_hits", 0)
        limit                 = data.get("limit", 100)

    return {
        "nodes":          nodes_data,
        "global_total":   sum(merged_counts.values()),
        "merged_counts":  merged_counts,
        "limit":          limit,
        # from the counter, not node stats: those are lost when a node goes down or restarts
        "total_allowed":  sum(merged_counts.values()),
        "total_rejected": total_rejected,
        "total_hits":     total_api_hits,
        "online_count":   sum(1 for n in nodes_data if not n.get("offline")),
        "node_count":     len(NODES),
    }


@app.get("/")
async def index():
    with open("static/index.html") as f:
        return HTMLResponse(f.read())


@app.get("/cards")
async def cards(search: str = ""):
    '''Stub upstream API that the nodes call for allowed requests (see TEST_API_URL).'''
    return {"cards": [{"id": 1, "name": search}]}


@app.get("/aggregate")
async def aggregate():
    return latest


@app.get("/stream")
async def stream():
    async def generate():
        while True:
            yield f"data: {json.dumps(latest)}\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(generate(), media_type="text/event-stream")