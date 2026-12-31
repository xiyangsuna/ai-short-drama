"""G1 硬验收 E2E：分镜 → SRT → (配音探测/标注) → FFmpeg 拼接 → 整集 MP4。

基础素材：桥接实测项目的第 1 镜真实视频（Muse 桥接生成并回填的 mp4）。
其余 4 镜复用同一真实 mp4 作为测试素材填充——导出记录与本日志均明确标注
「测试素材复用，非真实分镜成片」。运行方式：
  DRAMA_DB_PATH=<tmp>/e2e.db DRAMA_EXPORT_DIR=<dir> python scripts/g1_e2e.py <real_mp4> <log.json>
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import db, mastering  # noqa: E402
from app.main import app  # noqa: E402

REAL_MP4 = sys.argv[1]
LOG_PATH = sys.argv[2]

log: dict = {"real_video_source": REAL_MP4, "test_material_reuse": True,
             "test_material_note": "第2-5镜复用第1镜真实 mp4 作为测试素材，非真实分镜成片",
             "steps": []}


def step(name, **kw):
    log["steps"].append({"step": name, **kw})


with TestClient(app) as c:
    p = c.post("/api/projects", json={
        "title": "桥接实测·酒店大堂", "kind": "短剧", "genre": "都市逆袭",
        "episodes": 1}).json()
    step("create_project", project_id=p["id"])
    ch = c.post("/api/characters", json={
        "project_id": p["id"], "name": "林晚", "appearance": "25岁，黑长直",
        "costume": "白色连衣裙", "voice": "清冷女声",
        "reference_image": "refs/linwan.png", "seed": 42}).json()
    c.post(f"/api/characters/{ch['id']}/lock", json={"locked": True})
    script = c.post("/api/scripts/generate", json={
        "title": "桥接实测·酒店大堂", "genre": "都市逆袭", "episodes": 1,
        "project_id": p["id"]}).json()
    step("generate_script", engine=script["engine"])
    board = c.post("/api/storyboards", json={"project_id": p["id"]}).json()
    shots = [s for s in board["shots"] if s["episode"] == 1]
    step("storyboard", shot_count=len(shots),
         durations=[s["duration_sec"] for s in shots])
    assert len(shots) == 5, f"预期 5 镜，实际 {len(shots)}"

    # 第 1 镜走真实桥接流程（建 muse 任务→审批→回填真实视频，成为 take 并选定）
    job = c.post("/api/jobs", json={
        "project_id": p["id"], "shot_id": shots[0]["id"],
        "provider": "muse", "type": "video"}).json()
    c.post(f"/api/jobs/{job['id']}/approve", json={"approved": True})
    r = c.post(f"/api/jobs/{job['id']}/result", json={
        "result_file": REAL_MP4, "duration_sec": 5.0, "note": "桥接真实视频回填"})
    step("bridge_result_shot1", status=r.json()["status"],
         video_ref=db.get_shot(shots[0]["id"])["video_ref"])
    # 其余镜复用同一真实 mp4（测试素材，明确标注）
    for s in shots[1:]:
        db.set_shot_video_ref(s["id"], REAL_MP4)
    step("fill_shots_2_to_5_with_reused_real_mp4", reuse=True)

    # SRT
    srt_resp = c.get(f"/api/projects/{p['id']}/episodes/1/subtitles")
    step("srt", status=srt_resp.status_code, entries=srt_resp.text.count("-->"))

    # TTS 探测（如实记录检查项与结论）
    local = mastering.detect_local_tts()
    step("tts_local_detection", **local)
    tts_jobs = c.post(f"/api/projects/{p['id']}/episodes/1/tts-jobs").json()
    step("tts_bridge_jobs_created", total=tts_jobs["total"],
         note="本地引擎不可用时走 muse 桥接清单；本轮未回填音频，导出标注 audio=none")

    # 导出整集（外挂字幕 + 分发包）
    resp = c.post(f"/api/projects/{p['id']}/episodes/1/export",
                  json={"subtitle_mode": "external", "use_tts": True,
                        "distribution": True})
    step("export_status", status=resp.status_code)
    assert resp.status_code == 200, resp.text[:500]
    body = resp.json()
    rec, probe = body["export"], body["probe"]
    total_dur = sum(float(s["duration_sec"]) for s in shots)
    step("export_record", export_id=rec["id"], file=rec["file_path"],
         audio_engine=rec["audio_engine"],
         test_material_reuse=rec["test_material_reuse"])
    step("ffprobe", **probe, expected_duration_sec=total_dur,
         duration_delta_sec=round(abs(probe["duration_sec"] - total_dur), 3))
    step("distribution", dir=body["distribution"]["dir"],
         cover_status=body["distribution"]["metadata"]["cover_status"])
    log["final_mp4"] = rec["file_path"]
    log["srt_file"] = rec["srt_path"]
    log["audio"] = rec["audio_engine"]
    log["ok"] = (probe["width"] == 720 and probe["height"] == 1280
                 and abs(probe["duration_sec"] - total_dur) <= 1.5)

Path(LOG_PATH).write_text(json.dumps(log, ensure_ascii=False, indent=2),
                           encoding="utf-8")
print(json.dumps({"ok": log["ok"], "final_mp4": log["final_mp4"],
                  "audio": log["audio"]}, ensure_ascii=False))
