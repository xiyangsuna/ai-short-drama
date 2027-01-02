"""件一回归：选项目后剧集/分镜自动回载（只读端点）。

根因：前端 loadProjectData 此前只回载角色/任务/账本等，唯独漏了剧本与分镜
state，且后端没有剧集/分镜的只读端点。本文件锁定新端点契约：
- GET /api/projects/{id}/episodes 回已保存剧集（结构与生成保存一致）
- GET /api/projects/{id}/storyboard 回已保存分镜（与 POST 返回 shots 同 id 集）
- 空项目返回空集不报错；不存在项目 404
- 重新生成（POST）仍是替换语义：回载到的镜数不翻倍
"""


def _seed_board(client, project):
    pid = project["id"]
    resp = client.post("/api/scripts/generate", json={
        "title": project["title"], "genre": project["genre"],
        "episodes": project["episodes"], "project_id": pid})
    assert resp.status_code == 200
    board = client.post("/api/storyboards", json={"project_id": pid})
    assert board.status_code == 200
    return board.json()


def test_episodes_reload_matches_saved(client, project):
    pid = project["id"]
    _seed_board(client, project)
    resp = client.get(f"/api/projects/{pid}/episodes")
    assert resp.status_code == 200
    data = resp.json()
    assert data["project_id"] == pid
    assert data["total"] == project["episodes"]
    assert data["engine"]  # 每集保存时落的 engine 应回读出来
    for ep in data["items"]:
        assert ep["project_id"] == pid
        assert ep["hook"] and ep["conflict"]
        assert isinstance(ep["scenes"], list)


def test_storyboard_reload_matches_generated(client, project):
    pid = project["id"]
    board = _seed_board(client, project)
    resp = client.get(f"/api/projects/{pid}/storyboard")
    assert resp.status_code == 200
    data = resp.json()
    assert data["project_id"] == pid
    assert [s["id"] for s in data["shots"]] == [s["id"] for s in board["shots"]]
    assert data["total_shots"] == len(board["shots"]) > 0
    assert data["total_duration_sec"] == board["total_duration_sec"]
    assert data["cost_estimate"] == board["cost_estimate"]


def test_reload_empty_project_is_empty_not_error(client, project):
    pid = project["id"]
    eps = client.get(f"/api/projects/{pid}/episodes")
    assert eps.status_code == 200
    assert eps.json()["total"] == 0 and eps.json()["items"] == []
    board = client.get(f"/api/projects/{pid}/storyboard")
    assert board.status_code == 200
    assert board.json()["shots"] == [] and board.json()["total_shots"] == 0


def test_reload_missing_project_404(client):
    assert client.get("/api/projects/999999/episodes").status_code == 404
    assert client.get("/api/projects/999999/storyboard").status_code == 404


def test_regenerate_still_replaces_not_appends(client, project):
    pid = project["id"]
    first = _seed_board(client, project)
    second = _seed_board(client, project)
    data = client.get(f"/api/projects/{pid}/storyboard").json()
    assert data["total_shots"] == len(second["shots"]) == len(first["shots"])
    eps = client.get(f"/api/projects/{pid}/episodes").json()
    assert eps["total"] == project["episodes"]
