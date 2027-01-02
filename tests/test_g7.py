"""G7 角色资产升级：多槽位参考图 / 按景别选槽 / 跨项目角色库锁定版本引用。"""

from app.storyboard import select_ref_slot

SLOTS = {"portrait": "refs/p.png", "three_view": "refs/t.png",
         "expression": "refs/e.png", "outfit": "refs/o.png"}


def _make_char(client, project_id, name="林晚", locked=True, **kw):
    body = {"project_id": project_id, "name": name,
            "appearance": "25岁，黑长直", "costume": "白色西装",
            "voice": "清冷女声", "seed": 42}
    body.update(kw)
    resp = client.post("/api/characters", json=body)
    assert resp.status_code == 200, resp.text
    char = resp.json()
    if locked:
        char = client.post(f"/api/characters/{char['id']}/lock",
                           json={"locked": True}).json()
    return char


def _new_project(client, title="引用方项目"):
    resp = client.post("/api/projects", json={
        "title": title, "kind": "短剧", "genre": "都市逆袭", "episodes": 1})
    assert resp.status_code == 200
    return resp.json()


# ---------- 多槽位存取 ----------

def test_ref_slots_roundtrip_and_update(client, project):
    char = _make_char(client, project["id"], locked=False, ref_slots=SLOTS)
    assert char["ref_slots"] == SLOTS
    got = client.get(f"/api/characters/{char['id']}").json()
    assert got["ref_slots"] == SLOTS  # GET 返回解析后的 dict
    updated = client.put(f"/api/characters/{char['id']}", json={
        "ref_slots": {**SLOTS, "outfit": "refs/o2.png"}}).json()
    assert updated["version"] == 2
    assert updated["ref_slots"]["outfit"] == "refs/o2.png"
    versions = client.get(f"/api/characters/{char['id']}/versions").json()
    assert versions["items"][0]["snapshot"]["ref_slots"] == SLOTS
    assert versions["items"][1]["snapshot"]["ref_slots"]["outfit"] == "refs/o2.png"


def test_ref_slots_default_empty_dict(client, project):
    char = _make_char(client, project["id"], locked=False)
    assert char["ref_slots"] == {}
    assert char["is_library"] is False


# ---------- 按景别选槽规则 ----------

def test_select_ref_slot_rules():
    char = {"ref_slots": SLOTS, "reference_image": ""}
    assert select_ref_slot("特写", char) == "expression"
    assert select_ref_slot("近景", char) == "expression"
    assert select_ref_slot("中景", char) == "portrait"
    assert select_ref_slot("全景", char) == "three_view"
    # 槽位缺失时按顺序回退
    partial = {"ref_slots": {"portrait": "refs/p.png"}, "reference_image": ""}
    assert select_ref_slot("特写", partial) == "portrait"
    assert select_ref_slot("全景", partial) == "portrait"
    # 只有旧 reference_image 时记为 portrait
    legacy = {"ref_slots": {}, "reference_image": "refs/old.png"}
    assert select_ref_slot("近景", legacy) == "portrait"
    assert select_ref_slot("全景", {"ref_slots": {}, "reference_image": ""}) is None


def test_storyboard_injects_slot_by_scale(client, project):
    _make_char(client, project["id"], ref_slots=SLOTS)
    client.post("/api/scripts/generate", json={
        "title": "测试短剧", "genre": "都市逆袭", "episodes": 2,
        "project_id": project["id"]})
    board = client.post("/api/storyboards", json={"project_id": project["id"]}).json()
    expected = {"特写": "expression", "近景": "expression",
                "中景": "portrait", "全景": "three_view"}
    seen_scales = set()
    for s in board["shots"]:
        seen_scales.add(s["scale"])
        slot = expected[s["scale"]]
        assert s["ref_slots"] == {"林晚": slot}
        assert s["ref_slot"] == slot
        assert f"参考图[{slot}]={SLOTS[slot]}" in s["prompt"]
    assert seen_scales == {"特写", "近景", "中景", "全景"}


# ---------- 跨项目角色库：锁定版本引用 ----------

def test_library_ref_locks_version_and_storyboard_uses_snapshot(client, project):
    lib = _make_char(client, project["id"], name="库角色苏青", locked=False,
                     appearance="黑长直，白色西装", ref_slots=SLOTS,
                     is_library=True)
    assert lib["is_library"] is True
    library = client.get("/api/characters/library").json()
    assert any(c["id"] == lib["id"] for c in library["items"])

    other = _new_project(client)
    ref = client.post(f"/api/projects/{other['id']}/character-refs",
                      json={"character_id": lib["id"]})
    assert ref.status_code == 200, ref.text
    ref = ref.json()
    assert ref["locked_version"] == 1
    assert ref["character"]["appearance"] == "黑长直，白色西装"
    assert ref["already_exists"] is False

    # 重复引用返回已有记录，锁定版本不变
    dup = client.post(f"/api/projects/{other['id']}/character-refs",
                      json={"character_id": lib["id"]}).json()
    assert dup["id"] == ref["id"] and dup["already_exists"] is True
    assert dup["locked_version"] == 1

    # 库角色改版到 v2（外观大改）
    updated = client.put(f"/api/characters/{lib['id']}", json={
        "appearance": "银发红瞳，黑色皮衣"}).json()
    assert updated["version"] == 2

    # 引用方生成分镜：仍注入锁定版本 v1 的数据，不用 v2
    client.post("/api/scripts/generate", json={
        "title": "引用方", "genre": "都市逆袭", "episodes": 1,
        "project_id": other["id"]})
    board = client.post("/api/storyboards", json={"project_id": other["id"]}).json()
    assert board["shots"]
    for s in board["shots"]:
        assert "黑长直，白色西装" in s["prompt"]
        assert "银发红瞳" not in s["prompt"]
        assert s["ref_slots"].get("库角色苏青") in (
            "expression", "portrait", "three_view")

    # 解除引用后，新分镜不再注入该角色
    refs = client.get(f"/api/projects/{other['id']}/character-refs").json()
    assert refs["total"] == 1
    deleted = client.delete(
        f"/api/projects/{other['id']}/character-refs/{ref['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/api/projects/{other['id']}/character-refs").json()["total"] == 0
    board2 = client.post("/api/storyboards", json={"project_id": other["id"]}).json()
    for s in board2["shots"]:
        assert "黑长直，白色西装" not in s["prompt"]


def test_ref_rejects_non_library_character(client, project):
    plain = _make_char(client, project["id"], name="普通角色", locked=False)
    other = _new_project(client, "另一个项目")
    resp = client.post(f"/api/projects/{other['id']}/character-refs",
                       json={"character_id": plain["id"]})
    assert resp.status_code == 400
    resp = client.post(f"/api/projects/{other['id']}/character-refs",
                       json={"character_id": 999999})
    assert resp.status_code == 404
    resp = client.post("/api/projects/999999/character-refs",
                       json={"character_id": plain["id"]})
    assert resp.status_code == 404
