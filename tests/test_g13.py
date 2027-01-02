"""G13 放映室聚合端点 GET /api/projects/{id}/screening。

口径（全部真实数据，不编造）：
- 有 kind='episode' 成片导出 → mode='final'，video_url 沿用 /api/exports/{id}/download
- 无成片 → 回退逐镜清单（已选 take 优先，其次 shots.video_ref），
  video_url 指向 /api/shots/{shot_id}/video
- 无任何可播内容 → 空清单 + 友好说明，不 500
"""

from pathlib import Path

from app import db
from tests.test_v02 import _script_and_board


def _screening(client, project_id):
    resp = client.get(f"/api/projects/{project_id}/screening")
    assert resp.status_code == 200
    return resp.json()


def _ep(body, episode):
    return next(e for e in body["episodes"] if e["episode"] == episode)


def test_screening_404_for_missing_project(client):
    assert client.get("/api/projects/999999/screening").status_code == 404


def test_screening_empty_project_returns_empty_list_with_message(client, project):
    body = _screening(client, project["id"])
    assert body["project_id"] == project["id"]
    assert body["episodes"] == []
    assert body["total_episodes"] == 0
    assert body["playable_episodes"] == 0
    # 友好说明字段存在，不报错
    assert body["message"] and "暂无可播放" in body["message"]


def test_screening_shots_without_video_are_empty_not_error(client, project):
    _, board = _script_and_board(client, project["id"])
    assert board["shots"]
    body = _screening(client, project["id"])
    ep1 = _ep(body, 1)
    # 有分镜但一镜都没回填视频、无成片导出 → 空清单 + 说明 + 字幕地址
    assert ep1["mode"] == "empty"
    assert ep1["items"] == []
    assert ep1["item_count"] == 0
    assert ep1["message"] and "暂无可播放" in ep1["message"]
    assert ep1["subtitles_url"] == (
        f"/api/projects/{project['id']}/episodes/1/subtitles")
    assert body["playable_episodes"] == 0
    assert body["message"]


def test_screening_falls_back_to_per_shot_list(client, project):
    _, board = _script_and_board(client, project["id"])
    ep1_shots = [s for s in board["shots"] if s["episode"] == 1]
    first, second = ep1_shots[0], ep1_shots[1]

    # 第一镜：已选 take 优先（source=selected_take）
    take = client.post(f"/api/shots/{first['id']}/takes",
                       json={"video_ref": "refs/take-selected.mp4",
                             "source": "test"}).json()
    resp = client.post(f"/api/shots/{first['id']}/takes/{take['id']}/select")
    assert resp.status_code == 200
    # 第二镜：无 take，直接用 shots.video_ref
    db.set_shot_video_ref(second["id"], "refs/direct.mp4")

    body = _screening(client, project["id"])
    ep1 = _ep(body, 1)
    assert ep1["mode"] == "shots"
    assert ep1["item_count"] == 2
    by_shot = {i["shot_id"]: i for i in ep1["items"]}
    item1 = by_shot[first["id"]]
    assert item1["type"] == "shot"
    assert item1["source"] == "selected_take"
    assert item1["take_id"] == take["id"]
    assert item1["video_ref"] == "refs/take-selected.mp4"
    assert item1["video_url"] == f"/api/shots/{first['id']}/video"
    item2 = by_shot[second["id"]]
    assert item2["source"] == "video_ref"
    assert item2["take_id"] is None
    assert item2["video_ref"] == "refs/direct.mp4"
    # 清单按镜号顺序，且总时长为两镜之和
    assert [i["shot"] for i in ep1["items"]] == sorted(i["shot"] for i in ep1["items"])
    assert ep1["total_duration_sec"] == round(
        float(first["duration_sec"]) + float(second["duration_sec"]), 2)
    assert body["playable_episodes"] >= 1
    assert body["message"] is None


def test_screening_prefers_episode_export_final(client, project, tmp_path):
    _, board = _script_and_board(client, project["id"])
    first = [s for s in board["shots"] if s["episode"] == 1][0]
    # 即使已有逐镜视频，有成片导出时仍优先成片
    db.set_shot_video_ref(first["id"], "refs/direct.mp4")
    final_file = tmp_path / "final.mp4"
    final_file.write_bytes(b"fake-mp4-bytes")
    rec = db.create_export({
        "project_id": project["id"], "episode": 1, "kind": "episode",
        "file_path": str(final_file), "srt_path": None,
        "duration_sec": 25.0, "size_bytes": final_file.stat().st_size,
        "audio_engine": "muse", "subtitle_mode": "external",
        "test_material_reuse": False, "meta": {}})
    # 分发包记录（kind='distribution'）不算成片，不应抢占
    db.create_export({
        "project_id": project["id"], "episode": 1, "kind": "distribution",
        "file_path": str(final_file), "duration_sec": 25.0, "meta": {}})

    body = _screening(client, project["id"])
    ep1 = _ep(body, 1)
    assert ep1["mode"] == "final"
    assert ep1["item_count"] == 1
    item = ep1["items"][0]
    assert item["type"] == "final"
    assert item["export_id"] == rec["id"]
    assert item["video_url"] == f"/api/exports/{rec['id']}/download"
    assert item["duration_sec"] == 25.0
    assert ep1["subtitles_url"].endswith("/episodes/1/subtitles")
    assert body["playable_episodes"] >= 1


def test_shot_video_endpoint_serves_selected_take_file(client, project, tmp_path):
    _, board = _script_and_board(client, project["id"])
    first = [s for s in board["shots"] if s["episode"] == 1][0]
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake-clip")
    take = client.post(f"/api/shots/{first['id']}/takes",
                       json={"video_ref": str(clip), "source": "test"}).json()
    client.post(f"/api/shots/{first['id']}/takes/{take['id']}/select")
    resp = client.get(f"/api/shots/{first['id']}/video")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("video/mp4")
    # 无视频的镜与不存在的镜都 404，不 500
    second = [s for s in board["shots"] if s["episode"] == 1][1]
    assert client.get(f"/api/shots/{second['id']}/video").status_code == 404
    assert client.get("/api/shots/999999/video").status_code == 404
    assert Path(clip).exists()
