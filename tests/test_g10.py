"""G10：provider 可编程路由。

种子规则存在；改规则后 decide 按新 chain 走；cost_cap 超限降级 none 并
留痕；未知/不相符 provider 被拒（400）；job 未传 provider 时自动路由、
决策留痕且 job_id 回填关联。所有改规则的测试在 finally 里恢复默认，
避免污染同会话其他测试文件。
"""

import pytest

from app import db

DEFAULTS = {
    "script": {"chain": ["llm", "rule"], "cost_cap_credits": None, "enabled": True},
    "video": {"chain": ["muse", "none"], "cost_cap_credits": None, "enabled": True},
    "tts": {"chain": ["local", "muse", "none"], "cost_cap_credits": None, "enabled": True},
}


@pytest.fixture()
def restore_routes(client):
    yield
    for task_type, rule in DEFAULTS.items():
        client.put(f"/api/provider-routes/{task_type}", json={
            **rule, "clear_cost_cap": rule["cost_cap_credits"] is None})


def test_seed_routes_exist(client):
    body = client.get("/api/provider-routes").json()
    routes = {r["task_type"]: r for r in body["items"]}
    for task_type, rule in DEFAULTS.items():
        assert task_type in routes
        assert routes[task_type]["chain"] == rule["chain"]
        assert routes[task_type]["enabled"] is True
        assert routes[task_type]["cost_cap_credits"] is None


def test_decide_follows_updated_chain(client, restore_routes):
    resp = client.put("/api/provider-routes/video",
                      json={"chain": ["none", "muse"]})
    assert resp.status_code == 200
    assert resp.json()["chain"] == ["none", "muse"]
    body = client.post("/api/provider-routes/decide", json={"task_type": "video"}).json()
    assert body["provider"] == "none"
    assert body["chain_snapshot"] == ["none", "muse"]
    assert body["decision_id"]


def test_decide_cost_cap_degrades_to_none_and_logs(client, restore_routes):
    client.put("/api/provider-routes/tts", json={"cost_cap_credits": 1.0})
    body = client.post("/api/provider-routes/decide",
                       json={"task_type": "tts", "est_credits": 100}).json()
    assert body["provider"] == "none"
    assert "上限" in body["reason"]
    # 留痕：最近决策里能查到这条且带 job_id=None / chain 快照
    items = client.get("/api/provider-routes/decisions",
                       params={"task_type": "tts"}).json()["items"]
    mine = next(i for i in items if i["id"] == body["decision_id"])
    assert mine["chosen_provider"] == "none"
    assert mine["chain_snapshot"] == ["local", "muse", "none"]
    # 未超上限时仍按 chain 首位走
    ok = client.post("/api/provider-routes/decide",
                     json={"task_type": "tts", "est_credits": 0.5}).json()
    assert ok["provider"] == "local"


def test_unknown_or_mismatched_provider_rejected(client):
    resp = client.put("/api/provider-routes/video", json={"chain": ["kling"]})
    assert resp.status_code == 400
    assert "未知 provider" in resp.json()["detail"]
    # 已知但与任务不相符（llm 不属于 video）
    resp = client.put("/api/provider-routes/video", json={"chain": ["llm"]})
    assert resp.status_code == 400
    assert "不相符" in resp.json()["detail"]


def test_disabled_route_and_unknown_task_type_degrade_to_none(client, restore_routes):
    client.put("/api/provider-routes/script", json={"enabled": False})
    body = client.post("/api/provider-routes/decide", json={"task_type": "script"}).json()
    assert body["provider"] == "none" and "禁用" in body["reason"]
    body = client.post("/api/provider-routes/decide", json={"task_type": "image"}).json()
    assert body["provider"] == "none"  # 无规则任务类型降级，不编造 provider


def test_job_without_provider_auto_routed_and_logged(client, project):
    job = client.post("/api/jobs", json={
        "project_id": project["id"], "type": "video", "prompt": "任意提示词"}).json()
    assert job["provider"] == "muse"  # video 默认链首位
    assert job["route_decision"]["chosen_provider"] == "muse"
    assert job["route_decision"]["job_id"] == job["id"]  # job_id 已回填关联
    items = client.get("/api/provider-routes/decisions",
                       params={"task_type": "video"}).json()["items"]
    assert any(i["job_id"] == job["id"] for i in items)
    # 显式传 provider 时不产生路由决策
    job2 = client.post("/api/jobs", json={
        "project_id": project["id"], "type": "video", "provider": "none"}).json()
    assert job2["provider"] == "none" and "route_decision" not in job2


def test_db_seed_idempotent():
    db.init_db()
    db.init_db()
    routes = {r["task_type"]: r for r in db.list_provider_routes()}
    assert routes["video"]["chain"] == ["muse", "none"]
