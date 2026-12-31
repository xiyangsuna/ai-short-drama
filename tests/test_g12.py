"""G12：阶段进度常驻 + 降级横幅。

口径全部来自真实数据：
- stages 由 episodes / locked characters / shots / video_ref / exports 推导
- degraded.llm 取 episodes 实际 engine（无剧本时取 env：无 LLM_API_KEY 为 rule）
- degraded.video 取 VIDEO_PROVIDER（conftest 已清掉，默认 none）
- degraded.tts 取本地 TTS 真实探测（测试环境无本地引擎，应为降级）
"""

from tests.test_v02 import _make_character, _script_and_board


def _status(client, project_id):
    resp = client.get(f"/api/projects/{project_id}/status")
    assert resp.status_code == 200
    return resp.json()


def _stage(body, key):
    return next(s for s in body["stages"] if s["key"] == key)


def test_status_404_for_missing_project(client):
    assert client.get("/api/projects/999999/status").status_code == 404


def test_empty_project_status_and_degraded_banner(client, project):
    body = _status(client, project["id"])
    assert body["project_id"] == project["id"]
    # 阶段列表到 mastering，外加 distribution 标注未开放
    keys = [s["key"] for s in body["stages"]]
    assert keys == ["script", "assets", "storyboard", "generation",
                    "mastering", "distribution"]
    assert _stage(body, "distribution")["available"] is False
    # 空项目：所有可用阶段未完成，当前阶段为第一个未完成的 script
    for key in ("script", "assets", "storyboard", "generation", "mastering"):
        assert _stage(body, key)["done"] is False
    assert body["current_stage"] == "script"
    # 完成度为 0
    assert body["completion"]["total_shots"] == 0
    assert body["completion"]["generated_shots"] == 0
    assert body["completion"]["percent"] == 0
    # 降级：无 LLM_API_KEY（conftest 已清）→ rule；无 provider → none
    assert body["degraded"]["llm"]["engine"] == "rule"
    assert body["degraded"]["llm"]["degraded"] is True
    assert body["degraded"]["video"]["provider"] == "none"
    assert body["degraded"]["video"]["degraded"] is True
    assert body["degraded"]["tts"]["degraded"] is True
    assert body["degraded"]["fully_degraded"] is True
    assert body["degraded"]["is_degraded"] is True
    # 横幅存在且如实含 rule
    assert body["degraded_banner"]
    assert "rule" in body["degraded_banner"]
    assert "降级" in body["degraded_banner"]


def test_assets_stage_completes_only_after_lock(client, project):
    char = _make_character(client, project["id"], locked=False)
    body = _status(client, project["id"])
    assets = _stage(body, "assets")
    assert assets["done"] is False
    assert assets["detail"]["characters"] == 1
    assert assets["detail"]["locked_characters"] == 0

    resp = client.post(f"/api/characters/{char['id']}/lock",
                       json={"locked": True})
    assert resp.status_code == 200
    body = _status(client, project["id"])
    assets = _stage(body, "assets")
    assert assets["done"] is True
    assert assets["detail"]["locked_characters"] == 1


def test_generation_completion_counts_video_ref_shots(client, project):
    _make_character(client, project["id"], locked=True)
    _, board = _script_and_board(client, project["id"])
    total = len(board["shots"])
    assert total > 0

    body = _status(client, project["id"])
    assert _stage(body, "script")["done"] is True
    assert _stage(body, "assets")["done"] is True
    assert _stage(body, "storyboard")["done"] is True
    assert body["current_stage"] == "generation"
    assert body["completion"]["total_shots"] == total
    assert body["completion"]["generated_shots"] == 0
    assert body["completion"]["percent"] == 0
    gen = _stage(body, "generation")
    assert gen["done"] is False
    assert gen["detail"] == {"generated_shots": 0, "total_shots": total}
    # 剧本落库 engine 为 rule，降级口径来源为 episodes
    assert body["degraded"]["llm"]["engine"] == "rule"
    assert body["degraded"]["llm"]["source"] == "episodes"

    # 给第一镜挂一个 take 并选为正式版 → shots.video_ref 落地
    shot_id = board["shots"][0]["id"]
    take = client.post(f"/api/shots/{shot_id}/takes",
                       json={"video_ref": "refs/shot1.mp4",
                             "source": "test"}).json()
    resp = client.post(f"/api/shots/{shot_id}/takes/{take['id']}/select")
    assert resp.status_code == 200

    body = _status(client, project["id"])
    assert body["completion"]["generated_shots"] == 1
    assert body["completion"]["total_shots"] == total
    assert body["completion"]["percent"] == round(1 / total * 100, 1)
    gen = _stage(body, "generation")
    assert gen["detail"]["generated_shots"] == 1
    # 只生成 1/total 镜，generation 阶段仍未完成
    assert gen["done"] is (total == 1)
    assert _stage(body, "mastering")["done"] is False
