"""G8 场景/道具资产线：规则提取 / 人工确认 / CRUD / 分镜注入。"""

from app import db

EPISODES = [{
    "episode": 1, "hook": "钩子", "conflict": "冲突", "twist": "反转",
    "ending_hook": "结尾钩子",
    "scenes": [
        {"scene": 1, "location": "医院走廊",
         "action": "林晚拿着手机和合同快步走过",
         "lines": ["林晚：把合同给我。", "护士：手机先放下。"]},
        {"scene": 2, "location": "总裁办公室",
         "action": "苏青把钥匙放在桌上",
         "lines": ["苏青：钥匙在桌上。"]},
        {"scene": 3, "location": "医院走廊",
         "action": "林晚回头看向走廊尽头",
         "lines": ["林晚：我马上回来。"]},
    ],
}]


def _seed_and_board(client, project_id):
    db.save_episodes(project_id, EPISODES, engine="rule")
    board = client.post("/api/storyboards", json={"project_id": project_id}).json()
    assert board["shots"]
    return board


def _extract(client, project_id):
    resp = client.post(f"/api/projects/{project_id}/assets/extract")
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------- 规则提取 ----------

def test_extract_produces_candidates_labeled_rule(client, project):
    db.save_episodes(project["id"], EPISODES, engine="rule")
    result = _extract(client, project["id"])
    assert result["engine"] == "rule"
    assert "rule" in result["note"] and "非 LLM" in result["note"]
    # 场景按 location 去重（医院走廊出现 2 场只产出 1 个）
    scene_names = [s["name"] for s in result["scenes"]["items"]]
    assert scene_names == ["医院走廊", "总裁办公室"]
    assert all(s["status"] == "candidate" for s in result["scenes"]["items"])
    # 道具按关键词命中：手机/合同/钥匙
    prop_names = {p["name"] for p in result["props"]["items"]}
    assert prop_names == {"手机", "合同", "钥匙"}
    assert all(p["status"] == "candidate" for p in result["props"]["items"])
    # 再次提取不重复产出
    again = _extract(client, project["id"])
    assert again["scenes"]["created"] == 0 and again["props"]["created"] == 0
    assert again["scenes"]["found"] == 2 and again["props"]["found"] == 3
    # 落库可查
    scenes = client.get("/api/scenes", params={"project_id": project["id"]}).json()
    assert scenes["total"] == 2


def test_extract_requires_existing_project(client):
    resp = client.post("/api/projects/999999/assets/extract")
    assert resp.status_code == 404


# ---------- CRUD ----------

def test_scene_prop_crud(client, project):
    scene = client.post("/api/scenes", json={
        "project_id": project["id"], "name": "天台",
        "description": "夜景天台，霓虹灯牌", "ref_image": "refs/roof.png"})
    assert scene.status_code == 200, scene.text
    scene = scene.json()
    assert scene["status"] == "candidate"
    updated = client.put(f"/api/scenes/{scene['id']}", json={
        "description": "雨夜天台，霓虹灯牌"}).json()
    assert updated["description"] == "雨夜天台，霓虹灯牌"
    confirmed = client.post(f"/api/scenes/{scene['id']}/confirm").json()
    assert confirmed["status"] == "confirmed"

    prop = client.post("/api/props", json={
        "project_id": project["id"], "name": "录音笔",
        "description": "黑色录音笔，关键证据"}).json()
    assert prop["status"] == "candidate"
    items = client.get("/api/props", params={"project_id": project["id"]}).json()
    assert items["total"] == 1
    bad = client.post("/api/props", json={
        "project_id": project["id"], "name": "x", "status": "weird"})
    assert bad.status_code == 400
    assert client.delete(f"/api/props/{prop['id']}").json() == {"deleted": prop["id"]}
    assert client.get("/api/props", params={
        "project_id": project["id"]}).json()["total"] == 0
    assert client.post("/api/scenes/999999/confirm").status_code == 404


# ---------- 分镜引用：未确认不注入 / 确认后注入 / 落库 ----------

def test_shot_asset_refs_inject_only_confirmed(client, project):
    board = _seed_and_board(client, project["id"])
    shot = board["shots"][0]
    result = _extract(client, project["id"])
    scene = next(s for s in result["scenes"]["items"] if s["name"] == "医院走廊")
    prop = next(p for p in result["props"]["items"] if p["name"] == "手机")
    # 改描述为可断言的独特文本（仍是 candidate）
    scene = client.put(f"/api/scenes/{scene['id']}", json={
        "description": "落地窗洒满晨光的医院走廊"}).json()

    # 未确认：引用落库，但 description 不注入 prompt
    resp = client.put(f"/api/shots/{shot['id']}", json={
        "scene_asset_id": scene["id"], "prop_ids": [prop["id"]]})
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["scene_asset_id"] == scene["id"]
    assert updated["prop_ids"] == [prop["id"]]
    assert "[场景资产]" not in updated["prompt"]
    assert "[道具资产]" not in updated["prompt"]
    assert "落地窗洒满晨光" not in updated["prompt"]

    # 确认后再次引用：按固定格式注入
    client.post(f"/api/scenes/{scene['id']}/confirm")
    client.post(f"/api/props/{prop['id']}/confirm")
    updated = client.put(f"/api/shots/{shot['id']}", json={
        "scene_asset_id": scene["id"], "prop_ids": [prop["id"]]}).json()
    assert "[场景资产] 医院走廊：落地窗洒满晨光的医院走廊" in updated["prompt"]
    assert f"[道具资产] 手机：{prop['description']}" in updated["prompt"]

    # 落库校验（直接读数据层）
    saved = db.get_shot(shot["id"])
    assert saved["scene_asset_id"] == scene["id"]
    assert saved["prop_ids"] == [prop["id"]]
    assert "[场景资产]" in saved["prompt"]
