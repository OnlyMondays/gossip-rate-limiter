import asyncio

from fastapi.testclient import TestClient

import main


def poll(monkeypatch, statuses: dict) -> dict:
    async def fake_fetch(client, node):
        return statuses[node]
    monkeypatch.setattr(main, "NODES", list(statuses))
    monkeypatch.setattr(main, "fetch_status", fake_fetch)
    return asyncio.run(main.poll_all())


def status(window, counts, allowed=0, rejected=0):
    return {"window": window, "counts": counts, "allowed": allowed, "rejected": rejected, "api_hits": allowed, "limit": 100}


def test_ignores_counts_from_the_previous_window(monkeypatch):
    d = poll(monkeypatch, {
        "a": status(1, {"a": 60, "b": 40}, allowed=60, rejected=50),
        "b": status(2, {"b": 3}, allowed=3),
    })
    assert (d["global_total"], d["total_allowed"], d["total_rejected"]) == (3, 3, 0)
    assert d["online_count"] == 2


def test_allowed_matches_global_total_when_a_node_is_down(monkeypatch):
    d = poll(monkeypatch, {"a": status(1, {"a": 10, "b": 25}, allowed=10), "b": None})
    assert d["total_allowed"] == d["global_total"] == 35
    assert d["online_count"] == 1


def test_all_nodes_down(monkeypatch):
    d = poll(monkeypatch, {"a": None, "b": None})
    assert (d["global_total"], d["online_count"], d["node_count"]) == (0, 0, 2)


def test_malformed_node_url_is_offline(monkeypatch):
    monkeypatch.setattr(main, "NODES", ["http://node:80x"])
    assert asyncio.run(main.poll_all())["nodes"] == [{"node_url": "http://node:80x", "offline": True}]


def test_demo_is_off_by_default():
    assert TestClient(main.app).post("/demo").status_code == 404
    assert "demo" not in main.snapshot()


def test_second_click_joins_the_current_run(monkeypatch):
    runs = []
    async def fake_run():
        runs.append(1)
    monkeypatch.setattr(main, "DEMO", True)
    monkeypatch.setattr(main, "run_demo", fake_run)
    monkeypatch.setitem(main.demo, "state", "idle")

    async def click_twice():
        await main.start_demo()
        await main.start_demo()
        await asyncio.sleep(0)
    asyncio.run(click_twice())
    assert len(runs) == 1


def test_demo_reports_when_no_node_wakes(monkeypatch):
    monkeypatch.setattr(main, "NODES", ["a"])
    monkeypatch.setattr(main, "WAKE_TIMEOUT", 0)
    monkeypatch.setattr(main, "demo", {"state": "waking", "ends_at": 0, "error": None})
    asyncio.run(main.run_demo())
    assert main.demo["state"] == "idle" and main.demo["error"]
