"""G17：多语言派生线（桥接任务 / 人工回填两条真路径，绝不用原文冒充译文）。"""
import pytest


def _episode1_dialogue_shots(client, pid):
    """生成剧本+分镜，返回第 1 集带台词的分镜（按镜序）。"""
    client.post("/api/scripts/generate", json={
        "title": "测试短剧", "genre": "都市逆袭", "episodes": 1, "project_id": pid})
    board = client.post("/api/storyboards", json={"project_id": pid}).json()
    shots = [s for s in board["shots"]
             if s["episode"] == 1 and (s.get("dialogue") or "").strip()]
    assert shots, "前置条件：第 1 集应有带台词的分镜"
    return sorted(shots, key=lambda s: s["shot"])


def _localize(client, pid, lang="en", episode=1):
    return client.post(f"/api/projects/{pid}/episodes/{episode}/localize",
                       json={"target_lang": lang})


def _lines(client, pid, lang="en", episode=1):
    resp = client.get(f"/api/projects/{pid}/episodes/{episode}/localize/{lang}/lines")
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_localize_creates_record_lines_and_bridge_job(client, project):
    pid = project["id"]
    shots = _episode1_dialogue_shots(client, pid)
    resp = _localize(client, pid)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["created"] is True
    assert data["origin_episode"] == 1
    assert data["target_lang"] == "en"
    assert data["status"] == "pending_bridge"
    assert data["bridge_job_id"]

    lines = _lines(client, pid)
    assert lines["total"] == len(shots)
    assert lines["translated_count"] == 0
    assert lines["pending_count"] == len(shots)
    sources = [s["dialogue"].strip() for s in shots]
    assert [ln["source_text"] for ln in lines["items"]] == sources
    for ln in lines["items"]:
        assert ln["status"] == "pending"
        assert ln["translated_text"] is None  # 回填前绝不拿原文冒充译文
        assert ln["shot"] is not None

    jobs = client.get("/api/jobs", params={"project_id": pid}).json()["items"]
    bridge = [j for j in jobs if j["id"] == data["bridge_job_id"]]
    assert len(bridge) == 1
    job = bridge[0]
    assert job["type"] == "localize"
    assert job["provider"] == "muse"
    assert job["status"] == "prompt_only"
    assert sources[0] in job["prompt"]  # prompt_only 清单含待译原文摘要


def test_localize_idempotent(client, project):
    pid = project["id"]
    _episode1_dialogue_shots(client, pid)
    first = _localize(client, pid, lang="ja").json()
    second = _localize(client, pid, lang="ja").json()
    assert second["id"] == first["id"]
    assert second["created"] is False
    assert second["bridge_job_id"] == first["bridge_job_id"]
    jobs = client.get("/api/jobs", params={"project_id": pid}).json()["items"]
    assert len([j for j in jobs if j["type"] == "localize"]) == 1
    assert _lines(client, pid, lang="ja")["total"] == first["total_lines"]


def test_partial_import_awaiting_and_subtitles_409(client, project):
    pid = project["id"]
    _episode1_dialogue_shots(client, pid)
    _localize(client, pid)
    lines = _lines(client, pid)["items"]
    assert len(lines) >= 2
    resp = client.post(
        f"/api/projects/{pid}/episodes/1/localize/en/import",
        json={"lines": [{"line_id": lines[0]["line_id"],
                         "translated_text": "TRANSLATED-LINE-1"}]})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "awaiting_import"
    assert data["translated_count"] == 1
    assert data["pending_count"] == len(lines) - 1

    sub = client.get(f"/api/projects/{pid}/episodes/1/localize/en/subtitles")
    assert sub.status_code == 409
    assert f"还差 {len(lines) - 1} 条" in sub.json()["detail"]


def test_full_import_done_and_srt_uses_translations_only(client, project):
    pid = project["id"]
    _episode1_dialogue_shots(client, pid)
    _localize(client, pid)
    lines = _lines(client, pid)["items"]
    payload = {"lines": [
        {"line_id": ln["line_id"], "translated_text": f"TRANSLATED-LINE-{ln['line_no']}"}
        for ln in lines]}
    resp = client.post(f"/api/projects/{pid}/episodes/1/localize/en/import",
                       json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "done"
    assert data["pending_count"] == 0
    assert all(ln["status"] == "translated" for ln in data["lines"])

    sub = client.get(f"/api/projects/{pid}/episodes/1/localize/en/subtitles")
    assert sub.status_code == 200, sub.text
    srt = sub.text
    assert "-->" in srt  # build_srt 同口径时间轴
    for ln in lines:
        assert f"TRANSLATED-LINE-{ln['line_no']}" in srt
        assert ln["source_text"] not in srt  # 不许原文冒充译文


def test_empty_translation_rejected(client, project):
    pid = project["id"]
    _episode1_dialogue_shots(client, pid)
    _localize(client, pid)
    line = _lines(client, pid)["items"][0]
    for bad in ("", "   "):
        resp = client.post(
            f"/api/projects/{pid}/episodes/1/localize/en/import",
            json={"lines": [{"line_id": line["line_id"], "translated_text": bad}]})
        assert resp.status_code == 400, resp.text
        assert "不能为空" in resp.json()["detail"]
    after = _lines(client, pid)["items"][0]
    assert after["status"] == "pending" and after["translated_text"] is None


def test_localized_list_keeps_trace(client, project):
    pid = project["id"]
    _episode1_dialogue_shots(client, pid)
    created = _localize(client, pid, lang="ko").json()
    _localize(client, pid, lang="es")
    resp = client.get(f"/api/projects/{pid}/localized")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total"] == 2
    by_lang = {i["target_lang"]: i for i in data["items"]}
    ko = by_lang["ko"]
    assert ko["origin_episode"] == 1
    assert ko["bridge_job_id"] == created["bridge_job_id"]
    assert ko["status"] == "pending_bridge"
    assert ko["total_lines"] == created["total_lines"]
    assert ko["translated_lines"] == 0


def test_localize_guards(client, project):
    pid = project["id"]
    # 项目不存在
    assert _localize(client, 999999).status_code == 404
    # 该集没有分镜台词
    resp = _localize(client, pid, episode=2)
    assert resp.status_code == 400
    # 未派生就取清单 / 字幕 → 404 友好文案
    assert client.get(
        f"/api/projects/{pid}/episodes/1/localize/en/lines").status_code == 404
    assert client.get(
        f"/api/projects/{pid}/episodes/1/localize/en/subtitles").status_code == 404
    assert client.get("/api/projects/999999/localized").status_code == 404
