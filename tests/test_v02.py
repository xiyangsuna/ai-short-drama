"""v0.2 测试：数据层 / 角色卡 / 分镜 / 账本 / 降级标注 / 任务审批。"""

from fastapi.testclient import TestClient

from app.main import app
from app.storyboard import validate_shot


def _make_character(client, project_id, name="林晚", locked=True):
    resp = client.post("/api/characters", json={
        "project_id": project_id, "name": name,
        "appearance": "25岁，黑长直", "costume": "白色西装",
        "voice": "清冷女声", "reference_image": "refs/linwan.png", "seed": 42})
    assert resp.status_code == 200
    char = resp.json()
    if locked:
        resp = client.post(f"/api/characters/{char['id']}/lock", json={"locked": True})
        assert resp.status_code == 200
        char = resp.json()
    return char


def _script_and_board(client, project_id):
    script = client.post("/api/scripts/generate", json={
        "title": "测试短剧", "genre": "都市逆袭", "episodes": 2,
        "project_id": project_id}).json()
    board = client.post("/api/storyboards", json={"project_id": project_id}).json()
    return script, board


# ---------- 基础与数据层 ----------

def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"] == "0.2.0"
    assert body["engine"] == "rule"  # 无 LLM_API_KEY
    assert body["resolution"] == "720x1280"


def test_project_persists_across_restart(client, project):
    # 同一数据库文件、新的 app 客户端实例（模拟后端重启）后数据仍在
    with TestClient(app) as client2:
        items = client2.get("/api/projects").json()["items"]
    assert any(p["id"] == project["id"] and p["title"] == "测试短剧" for p in items)


def test_project_detail_includes_episodes_and_characters(client, project):
    _make_character(client, project["id"])
    _script_and_board(client, project["id"])
    detail = client.get(f"/api/projects/{project['id']}").json()
    assert len(detail["episodes_data"]) == 2
    assert len(detail["characters"]) == 1


# ---------- 角色卡 ----------

def test_character_lock_blocks_update_and_versions_tracked(client, project):
    char = _make_character(client, project["id"], locked=True)
    resp = client.put(f"/api/characters/{char['id']}", json={"costume": "红裙"})
    assert resp.status_code == 409  # 锁定后不可改
    client.post(f"/api/characters/{char['id']}/lock", json={"locked": False})
    resp = client.put(f"/api/characters/{char['id']}", json={"costume": "红裙"})
    assert resp.status_code == 200
    assert resp.json()["version"] == 2
    assert resp.json()["costume"] == "红裙"
    versions = client.get(f"/api/characters/{char['id']}/versions").json()
    assert versions["total"] == 2  # 创建 v1 + 修改 v2，变更留痕


def test_character_requires_existing_project(client):
    resp = client.post("/api/characters", json={"project_id": 999999, "name": "无名"})
    assert resp.status_code == 404


# ---------- 剧本双轨 ----------

def test_script_rule_fallback_is_labeled(client, project):
    script = client.post("/api/scripts/generate", json={
        "title": "x", "episodes": 1, "project_id": project["id"]}).json()
    assert script["engine"] == "rule"
    assert script["ai_generated"] is True
    assert "rule" in script["note"]  # 降级原因如实标注
    ep = script["episodes"][0]
    assert ep["hook"] and ep["conflict"] and ep["twist"] and ep["ending_hook"]
    assert len(ep["scenes"]) >= 2


# ---------- 分镜 ----------

def test_storyboard_splits_by_dialogue_and_injects_locked_character(client, project):
    _make_character(client, project["id"], locked=True)
    _, board = _script_and_board(client, project["id"])
    shots = board["shots"]
    assert len(shots) > 3  # 不再是写死的 3 镜
    assert board["violations_total"] == 0
    assert board["resolution"] == "720x1280"
    # 锁定角色卡描述（含 seed 与参考图）注入每一镜提示词，标签用角色名不用代称
    for s in shots:
        assert "林晚" in s["prompt"]
        assert "seed=42" in s["prompt"]
        assert "720x1280" in s["prompt"]
        assert 4 <= s["duration_sec"] <= 15
    # 相邻同场镜头首尾帧衔接
    linked = [s for s in shots if s["tail_frame_ref"]]
    assert linked and linked[0]["tail_frame_ref"].endswith("first_frame")


def test_storyboard_skips_unlocked_character(client, project):
    # 未锁定角色卡的“描述”不得注入提示词（名字可能经剧本台词本身出现，不在此列）
    _make_character(client, project["id"], name="未定稿角色", locked=False)
    _, board = _script_and_board(client, project["id"])
    for s in board["shots"]:
        assert "黑长直" not in s["prompt"]  # 角色卡 appearance 未注入
        assert "seed=42" not in s["prompt"]  # 角色卡 seed 未注入


def test_validate_shot_flags_all_four_rules():
    bad = {"duration_sec": 30, "dialogue": "一。二。三。",
           "action": "走路；同时回头", "camera": "推镜加摇镜"}
    violations = validate_shot(bad)
    kinds = {v.split(":")[0] for v in violations}
    assert kinds == {"duration_out_of_range", "too_many_dialogue_sentences",
                     "multiple_actions", "multiple_camera_moves"}
    good = {"duration_sec": 6, "dialogue": "你来了。", "action": "推门", "camera": "推镜"}
    assert validate_shot(good) == []


def test_shot_update_revalidates(client, project):
    _script_and_board(client, project["id"])
    shot_id = client.get(f"/api/projects/{project['id']}").json()  # noqa: F841
    board = client.post("/api/storyboards", json={"project_id": project["id"]}).json()
    sid = board["shots"][0]["id"]
    resp = client.put(f"/api/shots/{sid}", json={"duration_sec": 99})
    assert resp.status_code == 200
    assert any(v.startswith("duration_out_of_range") for v in resp.json()["violations"])


# ---------- 成本账本 ----------

def test_cost_ledger_two_tiers_and_totals(client, project):
    _, board = _script_and_board(client, project["id"])
    total_duration = board["total_duration_sec"]
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    tiers = {item["tier"] for item in costs["items"]}
    assert tiers == {"draft_480p", "final_720p"}  # 每镜两档
    assert costs["totals"]["draft_480p"] == round(total_duration * 2.0, 2)
    assert costs["totals"]["final_720p"] == round(total_duration * 6.0, 2)
    assert costs["totals"]["grand_total"] == round(
        costs["totals"]["draft_480p"] + costs["totals"]["final_720p"], 2)


# ---------- 任务审批 ----------

def test_job_prompt_only_without_provider(client, project):
    # G10 起：未显式传 provider 时走 provider_routes 路由决策，
    # video 默认链 [muse, none] 命中 muse（显式 provider="none" 仍为 prompt_only，
    # 见 test_muse_bridge.test_none_provider_unchanged_with_explicit_provider）
    job = client.post("/api/jobs", json={
        "project_id": project["id"], "type": "video", "prompt": "任意提示词"}).json()
    assert job["provider"] == "muse"
    assert job["status"] == "awaiting_agent"
    assert job["route_decision"]["job_id"] == job["id"]  # 路由决策已留痕并关联 job


def test_job_approval_flow_with_provider(client, project, monkeypatch):
    monkeypatch.setenv("VIDEO_PROVIDER", "kling")
    job = client.post("/api/jobs", json={"project_id": project["id"]}).json()
    assert job["status"] == "pending_approval"
    assert job["approval"] == "pending"
    resp = client.post(f"/api/jobs/{job['id']}/approve", json={"approved": True})
    assert resp.json()["status"] == "approved"


# ---------- 黄金集 ----------

def test_eval_golden_set(client):
    body = client.get("/api/eval").json()
    assert body["total"] == 20
    assert body["passed"] == 20
