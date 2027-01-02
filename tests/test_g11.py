"""G11 分镜格视图只读端点 GET /api/projects/{id}/storyboard/grid。

口径：按集 → 场景分组；同 scene 连续镜同组，组标题=场景号+location；
单镜只回真实字段（head/tail_frame_ref、video_ref、已选 take），不编造媒体。
"""

from app import db
from tests.test_v02 import _script_and_board


def _grid(client, project_id):
    resp = client.get(f"/api/projects/{project_id}/storyboard/grid")
    assert resp.status_code == 200
    return resp.json()


def test_grid_404_for_missing_project(client):
    assert client.get("/api/projects/999999/storyboard/grid").status_code == 404


def test_grid_empty_project_returns_empty(client, project):
    body = _grid(client, project["id"])
    assert body["project_id"] == project["id"]
    assert body["episodes"] == []
    assert body["total_shots"] == 0


def test_grid_groups_shots_by_episode_and_scene(client, project):
    _, board = _script_and_board(client, project["id"])
    shots = board["shots"]
    body = _grid(client, project["id"])
    assert body["total_shots"] == len(shots)
    # 分组后单镜总数与原始分镜一致，且每组内 scene/episode 一致、镜号有序
    grouped = []
    for ep in body["episodes"]:
        assert ep["total_shots"] == sum(g["shot_count"] for g in ep["scenes"])
        for group in ep["scenes"]:
            assert group["title"].startswith(f"场景{group['scene']}")
            assert group["location"] == group["shots"][0]["location"]
            assert all(s["scene"] == group["scene"] for s in group["shots"])
            assert all(s["episode"] == ep["episode"] for s in group["shots"])
            nums = [s["shot"] for s in group["shots"]]
            assert nums == sorted(nums)
            grouped.extend(group["shots"])
    assert {s["id"] for s in grouped} == {s["id"] for s in shots}
    # 单镜带格视图需要的全部字段
    one = grouped[0]
    for key in ("shot", "scale", "camera", "dialogue", "duration_sec",
                "head_frame_ref", "tail_frame_ref", "video_ref",
                "selected_take", "video_url", "has_media"):
        assert key in one


def test_grid_marks_selected_take_and_video_url(client, project):
    _, board = _script_and_board(client, project["id"])
    first = [s for s in board["shots"] if s["episode"] == 1][0]
    body = _grid(client, project["id"])
    flat = [s for ep in body["episodes"] for g in ep["scenes"] for s in g["shots"]]
    before = next(s for s in flat if s["id"] == first["id"])
    assert before["selected_take"] is None
    assert before["video_url"] is None

    take = client.post(f"/api/shots/{first['id']}/takes",
                       json={"video_ref": "refs/grid.mp4",
                             "source": "test"}).json()
    client.post(f"/api/shots/{first['id']}/takes/{take['id']}/select")
    body = _grid(client, project["id"])
    flat = [s for ep in body["episodes"] for g in ep["scenes"] for s in g["shots"]]
    after = next(s for s in flat if s["id"] == first["id"])
    assert after["selected_take"]["id"] == take["id"]
    assert after["selected_take"]["video_ref"] == "refs/grid.mp4"
    assert after["video_ref"] == "refs/grid.mp4"  # select_take 同步 shots.video_ref
    assert after["video_url"] == f"/api/shots/{first['id']}/video"
    assert after["has_media"] is True
    assert db.get_shot(first["id"])["video_ref"] == "refs/grid.mp4"
