"""差距清单 G1–G5 + 成本口径测试：拼接导出 / 分发包 / 阶段门 / 模板 / 批量多take / 废片率。

视频素材用 ffmpeg 现场生成的小 mp4（720x1280），不依赖外部文件。
TTS 本地引擎在本环境实测不可用（见 app/mastering.detect_local_tts），
相关断言只验「降级标注诚实」，不断言有配音。
"""

import subprocess
from pathlib import Path

import pytest

from app import mastering
from tests.test_v02 import _make_character, _script_and_board


def _tiny_mp4(path: Path, seconds: int = 5, color: str = "navy"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", f"color=c={color}:s=720x1280:r=30:d={seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True)
    return str(path)


def _board_shots(client, project_id):
    _, board = _script_and_board(client, project_id)
    return [s for s in board["shots"] if s["episode"] == 1]


def _fill_videos(client, project_id, tmp_path, reuse=True):
    shots = _board_shots(client, project_id)
    src = _tiny_mp4(tmp_path / "shot-src.mp4")
    from app import db
    for s in shots:
        ref = src if reuse else _tiny_mp4(tmp_path / f"shot-{s['shot']}.mp4")
        db.set_shot_video_ref(s["id"], ref)
    return shots


# ---------- G1：SRT ----------

def test_srt_timeline_aligns_with_shots(client, project):
    shots = _board_shots(client, project["id"])
    resp = client.get(f"/api/projects/{project['id']}/episodes/1/subtitles")
    assert resp.status_code == 200
    text = resp.text
    assert "-->" in text
    assert shots[0]["dialogue"] in text
    # 第二条字幕起始时间 = 第一镜时长
    import re
    starts = re.findall(r"(\d\d):(\d\d):(\d\d),(\d\d\d) -->", text)
    assert len(starts) >= 2
    second_start = int(starts[1][1]) * 60 + int(starts[1][2]) + int(starts[1][3]) / 1000
    assert second_start == pytest.approx(float(shots[0]["duration_sec"]), abs=0.01)


# ---------- G1：拼接导出 ----------

def test_export_rejects_missing_shots(client, project):
    shots = _board_shots(client, project["id"])
    resp = client.post(f"/api/projects/{project['id']}/episodes/1/export", json={})
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert detail["missing"] and len(detail["missing"]) == len(shots)  # 缺镜清单齐全，不拼残集


def test_export_assembles_episode(client, project, tmp_path, monkeypatch):
    monkeypatch.setenv("DRAMA_EXPORT_DIR", str(tmp_path / "exports"))
    shots = _fill_videos(client, project["id"], tmp_path)
    resp = client.post(f"/api/projects/{project['id']}/episodes/1/export",
                       json={"subtitle_mode": "external"})
    assert resp.status_code == 200
    body = resp.json()
    probe = body["probe"]
    total = sum(float(s["duration_sec"]) for s in shots)
    assert probe["width"] == 720 and probe["height"] == 1280
    assert probe["duration_sec"] == pytest.approx(total, abs=1.5)
    assert probe["has_subtitle_stream"] is True  # external 软字幕轨
    rec = body["export"]
    assert rec["audio_engine"] == "none"  # 本地 TTS 不可用 + 无回填 → 诚实标注无配音
    assert rec["meta"]["audio"] == "none"
    assert rec["test_material_reuse"] is True  # 复用同一素材已标注
    assert Path(rec["file_path"]).exists() and Path(rec["srt_path"]).exists()
    # 下载接口
    dl = client.get(f"/api/exports/{rec['id']}/download")
    assert dl.status_code == 200 and dl.headers["content-type"].startswith("video/mp4")


def test_export_burn_subtitles_mode(client, project, tmp_path, monkeypatch):
    monkeypatch.setenv("DRAMA_EXPORT_DIR", str(tmp_path / "exports"))
    _fill_videos(client, project["id"], tmp_path)
    resp = client.post(f"/api/projects/{project['id']}/episodes/1/export",
                       json={"subtitle_mode": "burn", "distribution": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["export"]["subtitle_mode"] == "burn"
    assert body["probe"]["has_subtitle_stream"] is False  # 烧录进画面，无独立字幕轨
    assert "distribution" not in body


def test_tts_status_reports_local_unavailable_honestly(client):
    body = client.get("/api/tts/status").json()
    engines = {p["engine"]: p for p in body["providers"]}
    assert engines["muse"]["available"] is True
    local = mastering.detect_local_tts()
    assert local["available"] is False  # 本环境实测：edge-tts/espeak 未装，flite 念不了中文
    assert "flite" in " ".join(local["notes"] + local["checked"])


def test_tts_bridge_jobs_export_dialogue(client, project):
    _board_shots(client, project["id"])
    resp = client.post(f"/api/projects/{project['id']}/episodes/1/tts-jobs")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] > 0 and body["engine"] == "muse"
    assert all(i["type"] == "tts" for i in body["items"])
    assert body["items"][0]["text"]  # 台词清单带纯台词


# ---------- 成本口径 ----------

def test_costs_waste_rate_and_unit_estimate(client, project):
    shots = _board_shots(client, project["id"])
    j1 = client.post("/api/jobs", json={
        "project_id": project["id"], "shot_id": shots[0]["id"],
        "provider": "muse", "type": "video"}).json()
    assert j1["unit_estimate"] == round(float(shots[0]["duration_sec"]) * 2.0, 2)
    client.post(f"/api/jobs/{j1['id']}/approve", json={"approved": True})
    client.post(f"/api/jobs/{j1['id']}/fail", json={"reason": "超时"})
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    assert costs["attempts"] == {"total": 1, "failed": 1}
    assert costs["waste_rate"] == 1.0
    assert costs["cost_per_finished_minute_incl_waste"] is None  # 尚无成片


# ---------- G2：分发包 ----------

def test_distribution_package(client, project, tmp_path, monkeypatch):
    monkeypatch.setenv("DRAMA_EXPORT_DIR", str(tmp_path / "exports"))
    _fill_videos(client, project["id"], tmp_path)
    body = client.post(f"/api/projects/{project['id']}/episodes/1/export",
                       json={"subtitle_mode": "external"}).json()
    dist = body["distribution"]
    md = dist["metadata"]
    assert md["platform"] == "douyin"
    assert md["ai_generated"] is True and md["ai_label_text"]
    assert md["resolution"] == "720x1280" and md["orientation"] == "vertical"
    assert md["genre"] and md["episode"] == 1 and "title" in md
    assert Path(dist["metadata_file"]).exists()
    assert md["cover_status"] == "extracted_from_first_shot"
    assert (Path(dist["dir"]) / "cover.jpg").exists()


# ---------- G3：阶段门 ----------

def test_stage_gate_blocks_episode4_in_sample_stage(client, project):
    from app import db
    # 直接落库一个第 4 集分镜
    db.save_episodes(project["id"], [{
        "episode": 4, "hook": "h", "conflict": "c", "twist": "t", "ending_hook": "e",
        "scenes": [{"scene": 1, "location": "x", "action": "走路",
                    "lines": ["主角：台词。"]}]}], engine="rule")
    board = client.post("/api/storyboards", json={"project_id": project["id"]}).json()
    shot4 = next(s for s in board["shots"] if s["episode"] == 4)
    resp = client.post("/api/jobs", json={
        "project_id": project["id"], "shot_id": shot4["id"], "provider": "muse"})
    assert resp.status_code == 409
    assert "sample" in resp.json()["detail"]
    # 切 full 后放行，且留痕
    resp = client.post(f"/api/projects/{project['id']}/stage",
                       json={"stage": "full", "note": "样片过关"})
    assert resp.status_code == 200
    assert resp.json()["production_stage"] == "full"
    assert resp.json()["stage_history"][-1]["to_stage"] == "full"
    resp = client.post("/api/jobs", json={
        "project_id": project["id"], "shot_id": shot4["id"], "provider": "muse"})
    assert resp.status_code == 200


# ---------- G4：模板 ----------

def test_templates_and_from_template(client):
    items = client.get("/api/templates").json()["items"]
    names = {i["name"] for i in items}
    assert {"豪门逆袭", "重生复仇", "甜宠"} <= names
    body = client.post("/api/projects/from-template",
                       json={"template_id": "tianchong"}).json()
    assert body["engine"] == "template"
    assert len(body["characters"]) == 2
    assert all(c["locked"] is False for c in body["characters"])  # 草稿未锁定
    ep = body["episodes_data"][0]
    # 第一场是开头铺垫：hook 明示铺垫且首场台词含旁白交代、无冲突动作
    assert "铺垫" in ep["hook"]
    first_scene = ep["scenes"][0]
    assert any("旁白" in line for line in first_scene["lines"])


# ---------- G5：批量 + 多 take ----------

def test_batch_jobs_and_multi_take(client, project):
    shots = _board_shots(client, project["id"])
    body = client.post("/api/jobs/batch", json={
        "project_id": project["id"], "episode": 1, "provider": "muse"})
    assert body.status_code == 200
    data = body.json()
    assert data["total"] == len(shots) and data["batch_id"]
    assert all(i["batch_id"] == data["batch_id"] for i in data["items"])
    assert all(i["unit_estimate"] is not None for i in data["items"])

    shot = shots[0]
    t1 = client.post(f"/api/shots/{shot['id']}/takes",
                     json={"video_ref": "a.mp4", "source": "manual"}).json()
    t2 = client.post(f"/api/shots/{shot['id']}/takes",
                     json={"video_ref": "b.mp4", "source": "manual"}).json()
    assert (t1["take_no"], t2["take_no"]) == (1, 2)
    sel = client.post(f"/api/shots/{shot['id']}/takes/{t1['id']}/select")
    assert sel.json()["selected"] is True
    from app import db
    assert db.get_shot(shot["id"])["video_ref"] == "a.mp4"
    sel2 = client.post(f"/api/shots/{shot['id']}/takes/{t2['id']}/select")
    assert sel2.json()["selected"] is True
    assert db.get_shot(shot["id"])["video_ref"] == "b.mp4"
    takes = client.get(f"/api/shots/{shot['id']}/takes").json()
    assert takes["total"] == 2
