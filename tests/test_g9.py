"""G9：项目目录镜像双轨。

SQLite 为准、目录为交换面：导出文件齐全、script.md 含台词、回读与原
数据一致、篡改镜像一镜台词后 verify 报 diff 且 consistent=false、
import 只校验+摘要不覆盖 DB。
"""

import json
from pathlib import Path

import pytest

from app import mirror
from tests.test_v02 import _make_character, _script_and_board


@pytest.fixture()
def mirror_env(client, project, tmp_path, monkeypatch):
    monkeypatch.setenv("DRAMA_MIRROR_DIR", str(tmp_path / "mirrors"))
    _make_character(client, project["id"])
    _, board = _script_and_board(client, project["id"])
    return project, board, tmp_path / "mirrors"


def test_mirror_export_files_complete_and_script_has_dialogue(client, mirror_env):
    project, board, base = mirror_env
    resp = client.post(f"/api/projects/{project['id']}/mirror/export")
    assert resp.status_code == 200
    body = resp.json()
    root = Path(body["dir"])
    for rel in ("project.json", "script.md", "shots.json",
                "assets/assets.json", "exports/exports.json"):
        assert (root / rel).exists(), rel
    script_md = (root / "script.md").read_text(encoding="utf-8")
    first_dialogue = board["shots"][0]["dialogue"]
    assert first_dialogue and first_dialogue in script_md  # 人可读剧本含台词
    assert "钩子" in script_md and "冲突" in script_md and "反转" in script_md
    shots = json.loads((root / "shots.json").read_text(encoding="utf-8"))
    assert len(shots) == len(board["shots"])
    assets = json.loads((root / "assets" / "assets.json").read_text(encoding="utf-8"))
    assert len(assets["characters"]) == 1
    assert assets["characters"][0]["name"] == "林晚"
    assert body["counts"] == {"episodes": 2, "shots": len(board["shots"]),
                              "characters": 1, "exports": 0}


def test_mirror_readback_matches_db(client, mirror_env):
    project, board, base = mirror_env
    client.post(f"/api/projects/{project['id']}/mirror/export")
    data = mirror.read_project_mirror(base / str(project["id"]))
    assert data["project"]["title"] == project["title"]
    assert len(data["episodes"]) == 2
    assert len(data["shots"]) == len(board["shots"])
    by_shot = {s["shot"]: s for s in data["shots"]}
    for s in board["shots"]:
        ms = by_shot[s["shot"]]
        assert ms["dialogue"] == s["dialogue"]
        assert float(ms["duration_sec"]) == float(s["duration_sec"])
        assert ms["prompt"] == s["prompt"]
    # API 回读摘要与校验
    resp = client.post(f"/api/projects/{project['id']}/mirror/import")
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["title"] == project["title"]
    assert body["summary"]["shots"] == len(board["shots"])
    assert body["consistent"] is True
    assert body["overwritten"] is False  # 只校验+摘要，不覆盖 DB


def test_mirror_verify_detects_tampered_dialogue(client, mirror_env):
    project, board, base = mirror_env
    client.post(f"/api/projects/{project['id']}/mirror/export")
    ok = client.get(f"/api/projects/{project['id']}/mirror/verify").json()
    assert ok["consistent"] is True and ok["diffs"] == []

    shots_path = base / str(project["id"]) / "shots.json"
    shots = json.loads(shots_path.read_text(encoding="utf-8"))
    target = shots[0]
    target["dialogue"] = "被篡改的台词。"
    shots_path.write_text(json.dumps(shots, ensure_ascii=False), encoding="utf-8")

    bad = client.get(f"/api/projects/{project['id']}/mirror/verify").json()
    assert bad["consistent"] is False
    assert any("dialogue" in d and f"镜{target['shot']}" in d for d in bad["diffs"]), bad["diffs"]
    # import 同样明确报告不一致，不静默
    imp = client.post(f"/api/projects/{project['id']}/mirror/import").json()
    assert imp["consistent"] is False and imp["overwritten"] is False


def test_mirror_missing_project_and_missing_mirror(client, project, tmp_path, monkeypatch):
    monkeypatch.setenv("DRAMA_MIRROR_DIR", str(tmp_path / "mirrors"))
    assert client.post("/api/projects/999999/mirror/export").status_code == 404
    assert client.get("/api/projects/999999/mirror/verify").status_code == 404
    # 未导出过：verify 报不一致、import 报 404，不编造
    v = client.get(f"/api/projects/{project['id']}/mirror/verify").json()
    assert v["consistent"] is False
    assert client.post(f"/api/projects/{project['id']}/mirror/import").status_code == 404
