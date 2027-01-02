# gossip-rate-limiter

[![CI](https://github.com/OnlyMondays/gossip-rate-limiter/actions/workflows/ci.yml/badge.svg)](https://github.com/OnlyMondays/gossip-rate-limiter/actions/workflows/ci.yml)

A decentralized API rate limiter. Four nodes enforce one shared limit (100 requests per minute by default) with no Redis, database or leader. Each node counts its own requests and shares its counts with the others by gossip.

**[Live demo](https://dashboard-production-988f7c33.up.railway.app)**: press **Run demo** to send twice the allowed traffic for 1 to 2 minutes. It runs on Railway with a limit of 30 requests per minute and sleeps when idle, so the first load can be slow.

```mermaid
flowchart LR
    gen[Load generator] -->|POST /request| nodes
    subgraph nodes[Nodes, gossiping with each other]
        a[node_a] <--> b[node_b]
        a <--> c[node_c]
        a <--> d[node_d]
        b <--> c
        b <--> d
        c <--> d
    end
    nodes -->|allowed requests only| api[Stub API]
    dash[Dashboard] -->|polls /status| nodes
```

## How it works

- **Counting:** each node keeps a [G-Counter](https://en.wikipedia.org/wiki/Conflict-free_replicated_data_type#G-Counter_(Grow-only_Counter)), a CRDT with one slot per node. A node only increments its own slot, and the global count is the sum of all slots.
- **Gossip:** every 200ms while there are requests to share, each node swaps counts with one random peer. Both sides keep the higher value for each slot, so repeated or out-of-order messages do no harm.
- **Deciding:** a node checks its local view of the global count, then allows or rejects the request without waiting on any other node.
- **Windows:** counts reset at the start of each minute. Gossip carries its window number, so old counts can't leak into a new minute.

## Run it

Requires Docker.

```
docker compose up --build
```

Open http://localhost:3000 for the live dashboard. The generator sends 300 requests per minute, so about 100 are allowed and 200 rejected. Set `REQUESTS_PER_MINUTE` to change the load.

To send a request yourself (nodes are on ports 8001 to 8004):

```
curl -X POST localhost:8001/request -H "Content-Type: application/json" -d '{"query": "dragon"}'
```

Rejected requests return HTTP 429 with `"allowed": false` and a `Retry-After` header giving the seconds until the limit resets.

## Tests

GitHub Actions runs all of these on every push.

The cluster tests need PowerShell 7 and Docker. Each one starts a fresh cluster, checks the results, tears the cluster down and exits non-zero on failure.

| Script | What it checks |
|---|---|
| `scripts/test_enforcement.ps1` | 150 requests across four nodes are limited to about 100 in total |
| `scripts/test_kill_node.ps1` | The limit holds with a node down, and the node recovers its count from peers |
| `scripts/test_partition.ps1` | A split cluster counts separately, then agrees again once healed |
| `scripts/test_spike.ps1` | At 1000 requests per minute, rejections rise but upstream calls stay near 100 |

The kill-node and spike tests pause so you can watch the dashboard. Pass `-NoPause` to skip that.

For the unit tests, install `pytest` and each service's `requirements.txt`, then run `pytest` inside `node/` and `dashboard/`.

## Design limits

The design favors availability over an exact limit:

- **Bursts can go slightly over.** Nodes keep allowing requests until gossip catches up.
- **A split cluster allows more.** Each isolated group enforces the full limit on its own.
- **A restarted node can lose a few counts.** Requests it handled but hadn't yet gossiped are forgotten.
- **There is one global limit.** There are no per-user or per-key limits.
- **Gossip is not authenticated.** Keep the nodes on a private network.

## Configuration

| Variable | Service | Description |
|---|---|---|
| `NODE_ID` | node | Required. Must be unique, so run one instance per ID |
| `PEERS` | node | Required. Comma-separated URLs of the other nodes |
| `TEST_API_URL` | node | Required. Upstream API; the dashboard serves a stub at `/cards` |
| `RATE_LIMIT` | node | Requests per minute across the cluster (default 100). Use the same value on every node |
| `NODES` | dashboard, generator | Comma-separated URLs of all nodes |
| `ALLOWED_ORIGINS` | dashboard | Origins allowed to read the stream from another site (default `http://localhost:3001`) |
| `DEMO` | dashboard | Set to `1` for a **Run demo** button that sends the traffic, instead of the generator. Nodes are only polled during a run, so they can sleep in between |
| `REQUESTS_PER_MINUTE` | generator | Load to send (300 in Docker Compose) |
