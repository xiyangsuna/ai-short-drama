"""Muse 桥接 provider 测试：状态流转 / 导出 / 回填 / 失败重试 / 账本标注。

桥接边界：Muse 视频生成是 Muse 智能体在对话里调用的工具，没有对外 API；
后端只负责任务、审批、导出、回填（docs/muse-bridge.md）。
"""

from app import db
from tests.test_v02 import _make_character, _script_and_board


def _board_with_shot(client, project_id):
    _script_and_board(client, project_id)
    board = client.post("/api/storyboards", json={"project_id": project_id}).json()
    return board["shots"][0]


def _muse_job(client, project_id, shot_id, **kw):
    resp = client.post("/api/jobs", json={
        "project_id": project_id, "shot_id": shot_id,
        "provider": "muse", "type": "video", **kw})
    assert resp.status_code == 200
    return resp.json()


def test_muse_job_lifecycle_export_result_and_shot_video_ref(client, project):
    _make_character(client, project["id"], locked=True)
    shot = _board_with_shot(client, project["id"])
    job = _muse_job(client, project["id"], shot["id"])
    assert job["provider"] == "muse"
    assert job["status"] == "awaiting_agent"  # 创建后待审批，不可直接领取
    assert job["approval"] == "pending"

    # 未审批前导出清单里没有它
    export = client.get("/api/jobs/export",
                        params={"provider": "muse", "status": "approved"}).json()
    assert all(i["job_id"] != job["id"] for i in export["items"])

    resp = client.post(f"/api/jobs/{job['id']}/approve", json={"approved": True})
    assert resp.json()["status"] == "approved"

    # 审批后可导出，清单字段齐全
    export = client.get("/api/jobs/export",
                        params={"provider": "muse", "status": "approved"}).json()
    item = next(i for i in export["items"] if i["job_id"] == job["id"])
    assert item["shot_id"] == shot["id"]
    assert item["prompt"] == shot["prompt"]
    assert item["dialogue"] == shot["dialogue"]
    assert item["duration_sec"] == shot["duration_sec"]
    assert item["resolution"] == "720x1280"
    assert [c["name"] for c in item["character_refs"]] == ["林晚"]
    assert item["character_refs"][0]["seed"] == 42

    # 回填结果：任务 completed，分镜挂 video_ref
    resp = client.post(f"/api/jobs/{job['id']}/result", json={
        "result_file": "outputs/shot-1.mp4", "duration_sec": 5.0, "note": "桥接回填"})
    assert resp.status_code == 200
    done = resp.json()
    assert done["status"] == "completed"
    assert done["result_file"] == "outputs/shot-1.mp4"
    assert done["result_duration_sec"] == 5.0
    assert db.get_shot(shot["id"])["video_ref"] == "outputs/shot-1.mp4"


def test_muse_job_result_requires_approved(client, project):
    shot = _board_with_shot(client, project["id"])
    job = _muse_job(client, project["id"], shot["id"])
    resp = client.post(f"/api/jobs/{job['id']}/result",
                       json={"result_file": "x.mp4"})
    assert resp.status_code == 409  # awaiting_agent 未审批不可回填


def test_muse_job_fail_and_retry(client, project):
    shot = _board_with_shot(client, project["id"])
    job = _muse_job(client, project["id"], shot["id"])
    client.post(f"/api/jobs/{job['id']}/approve", json={"approved": True})
    resp = client.post(f"/api/jobs/{job['id']}/fail",
                       json={"reason": "生成超时"})
    assert resp.status_code == 200
    failed = resp.json()
    assert failed["status"] == "failed"
    assert failed["fail_reason"] == "生成超时"  # 失败原因写明，不静默

    resp = client.post(f"/api/jobs/{job['id']}/retry")
    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"  # 回到 approved 可再导出
    export = client.get("/api/jobs/export",
                        params={"provider": "muse", "status": "approved"}).json()
    assert any(i["job_id"] == job["id"] for i in export["items"])


def test_muse_cost_ledger_unpriced_actual_null(client, project):
    shot = _board_with_shot(client, project["id"])
    _muse_job(client, project["id"], shot["id"], tier="draft_480p")
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    muse_items = [i for i in costs["items"] if i["model"] == "muse-video"]
    assert len(muse_items) == 1
    item = muse_items[0]
    assert item["actual_credits"] is None  # 无对外单价，不编造实际价格
    assert item["billing"] == "muse_internal_unpriced"
    assert item["estimated_credits"] == round(shot["duration_sec"] * 2.0, 2)


def test_none_provider_unchanged_with_explicit_provider(client, project):
    job = client.post("/api/jobs", json={
        "project_id": project["id"], "provider": "none", "prompt": "任意"}).json()
    assert job["provider"] == "none"
    assert job["status"] == "prompt_only"
    resp = client.post(f"/api/jobs/{job['id']}/result",
                       json={"result_file": "x.mp4"})
    assert resp.status_code == 409  # 回填只适用于 muse 任务
