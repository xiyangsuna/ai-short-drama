"""E2E 补测发现的缺陷回归：重复生成不得叠加。

浏览器点测实测：对已有剧本/分镜的项目再次点「生成剧本+分镜」，
旧实现只 INSERT 不替换，剧集、分镜、成本账本全部翻倍，前端出现
duplicate key 警告与重复条目。修复口径：重新生成即替换。
"""


def _gen_script(client, project):
    r = client.post("/api/scripts/generate", json={
        "title": project["title"], "genre": project["genre"],
        "episodes": 2, "project_id": project["id"]})
    assert r.status_code == 200
    return r.json()


def test_regenerate_script_replaces_episodes(client, project):
    first = _gen_script(client, project)
    second = _gen_script(client, project)
    assert len(second["episodes"]) == len(first["episodes"])
    detail = client.get(f"/api/projects/{project['id']}").json()
    ep = detail["episodes"]
    assert (ep if isinstance(ep, int) else len(ep)) == len(first["episodes"])


def test_regenerate_storyboard_replaces_shots_and_costs(client, project):
    _gen_script(client, project)
    b1 = client.post("/api/storyboards", json={"project_id": project["id"]}).json()
    b2 = client.post("/api/storyboards", json={"project_id": project["id"]}).json()
    assert len(b2["shots"]) == len(b1["shots"])
    costs = client.get(f"/api/costs?project_id={project['id']}").json()
    assert len(costs["items"]) == len(b1["shots"]) * len(
        {i["tier"] for i in costs["items"]} or [1]) or len(costs["items"]) <= len(b1["shots"]) * 3
    # 关键断言：账本行数不得翻倍（每镜固定档位数）
    per_shot = len(costs["items"]) / max(1, len(b1["shots"]))
    b3 = client.post("/api/storyboards", json={"project_id": project["id"]}).json()
    costs3 = client.get(f"/api/costs?project_id={project['id']}").json()
    assert len(costs3["items"]) == len(costs["items"])
    assert len(b3["shots"]) == len(b1["shots"])
    assert per_shot >= 1
