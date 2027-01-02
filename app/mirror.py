"""G9：项目目录镜像双轨。

SQLite 是唯一事实源（为准）；目录镜像是交换面：把一个项目完整写成
人可读 + 机器可读的目录，便于外部工具/人工审阅/跨环境交换：

    <base>/<project_id>/
        project.json      项目 + 集数元信息
        script.md         按集渲染的剧本（钩子/冲突/反转/场景台词）
        shots.json        分镜全字段
        assets/assets.json 角色卡数据 + 场景占位清单
        exports/exports.json 该项目 exports 表记录索引

base 走环境变量 DRAMA_MIRROR_DIR，默认 ./data/mirrors。
回读（read_project_mirror / import）只解析与校验，不覆盖 DB。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app import db

MIRROR_FILES = ("project.json", "script.md", "shots.json",
                "assets/assets.json", "exports/exports.json")


def mirror_base(base_dir: Optional[str | Path] = None) -> Path:
    if base_dir is not None:
        return Path(base_dir)
    return Path(os.getenv("DRAMA_MIRROR_DIR", "./data/mirrors"))


def project_mirror_dir(project_id: int, base_dir: Optional[str | Path] = None) -> Path:
    return mirror_base(base_dir) / str(project_id)


def _render_script_md(project: dict, episodes: list[dict]) -> str:
    lines = [f"# {project['title']}", "",
             f"- 类型：{project.get('kind', '')}｜题材：{project.get('genre', '')}"
             f"｜计划集数：{project.get('episodes', '')}", ""]
    for ep in episodes:
        lines += [f"## 第 {ep['episode']} 集", "",
                  f"- 钩子：{ep.get('hook', '')}",
                  f"- 冲突：{ep.get('conflict', '')}",
                  f"- 反转：{ep.get('twist', '')}",
                  f"- 结尾钩子：{ep.get('ending_hook', '')}", ""]
        for scene in ep.get("scenes", []):
            lines.append(f"### 场景 {scene.get('scene', '')}｜{scene.get('location', '')}")
            if scene.get("action"):
                lines.append(f"动作：{scene['action']}")
            turns = scene.get("lines") or (
                [scene["dialogue"]] if scene.get("dialogue") else [])
            for turn in turns:
                lines.append(f"- {turn}")
            lines.append("")
    return "\n".join(lines)


def export_project_mirror(project_id: int,
                          base_dir: Optional[str | Path] = None) -> dict:
    """把项目从 DB 写成目录镜像，返回 {dir, files, counts}。项目不存在抛 ValueError。"""
    project = db.get_project(project_id)
    if project is None:
        raise ValueError("项目不存在")
    episodes = db.list_episodes(project_id)
    characters = db.list_characters(project_id)
    shots = db.list_shots(project_id)
    exports = db.list_exports(project_id)

    root = project_mirror_dir(project_id, base_dir)
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "exports").mkdir(parents=True, exist_ok=True)

    (root / "project.json").write_text(json.dumps({
        "project": project,
        "episodes": episodes,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "source": "sqlite",
        "note": "SQLite 为准，本目录为交换面镜像",
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    (root / "script.md").write_text(
        _render_script_md(project, episodes), encoding="utf-8")

    (root / "shots.json").write_text(
        json.dumps(shots, ensure_ascii=False, indent=2), encoding="utf-8")

    locations = sorted({s.get("location", "") for s in shots if s.get("location")})
    (root / "assets" / "assets.json").write_text(json.dumps({
        "characters": characters,
        "scenes": [{"location": loc, "status": "placeholder",
                    "note": "场景资产占位清单，真实场景图待生成/回填"}
                   for loc in locations],
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    (root / "exports" / "exports.json").write_text(json.dumps({
        "items": exports, "total": len(exports),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "project_id": project_id,
        "dir": str(root),
        "files": list(MIRROR_FILES),
        "counts": {"episodes": len(episodes), "shots": len(shots),
                   "characters": len(characters), "exports": len(exports)},
    }


def read_project_mirror(mirror_dir: str | Path) -> dict:
    """回读解析镜像目录，返回结构化 dict。缺文件抛 FileNotFoundError。"""
    root = Path(mirror_dir)
    for rel in MIRROR_FILES:
        if not (root / rel).exists():
            raise FileNotFoundError(f"镜像缺文件：{rel}（目录 {root}）")
    meta = json.loads((root / "project.json").read_text(encoding="utf-8"))
    assets = json.loads((root / "assets" / "assets.json").read_text(encoding="utf-8"))
    exports = json.loads((root / "exports" / "exports.json").read_text(encoding="utf-8"))
    return {
        "dir": str(root),
        "project": meta.get("project"),
        "episodes": meta.get("episodes", []),
        "script_md": (root / "script.md").read_text(encoding="utf-8"),
        "shots": json.loads((root / "shots.json").read_text(encoding="utf-8")),
        "characters": assets.get("characters", []),
        "scenes": assets.get("scenes", []),
        "exports": exports.get("items", []),
        "exported_at": meta.get("exported_at"),
    }


def verify_mirror(project_id: int,
                  base_dir: Optional[str | Path] = None) -> dict:
    """对比 DB 与镜像：标题/集数/分镜数/每镜关键字段/角色数。

    返回 {consistent, checks: [{name, ok, detail}], diffs: [具体到镜号与字段]}。
    """
    project = db.get_project(project_id)
    if project is None:
        raise ValueError("项目不存在")
    root = project_mirror_dir(project_id, base_dir)
    checks: list[dict] = []
    diffs: list[str] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": ok, "detail": detail})
        if not ok and detail:
            diffs.append(detail)

    try:
        mirror = read_project_mirror(root)
    except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        return {"project_id": project_id, "dir": str(root), "consistent": False,
                "checks": [{"name": "mirror_readable", "ok": False,
                            "detail": f"镜像不可读：{exc}"}],
                "diffs": [f"镜像不可读：{exc}"]}

    m_project = mirror["project"] or {}
    check("project_title", m_project.get("title") == project["title"],
          f"项目标题不一致：DB={project['title']!r} 镜像={m_project.get('title')!r}")

    db_eps = db.list_episodes(project_id)
    check("episodes_count", len(mirror["episodes"]) == len(db_eps),
          f"集数不一致：DB={len(db_eps)} 镜像={len(mirror['episodes'])}")

    db_shots = db.list_shots(project_id)
    m_shots = mirror["shots"]
    check("shots_count", len(m_shots) == len(db_shots),
          f"分镜数不一致：DB={len(db_shots)} 镜像={len(m_shots)}")

    m_by_key = {(s.get("episode"), s.get("shot")): s for s in m_shots}
    shot_diffs = []
    for s in db_shots:
        key = (s.get("episode"), s.get("shot"))
        ms = m_by_key.get(key)
        label = f"第{s.get('episode')}集 镜{s.get('shot')}（shot_id={s['id']}）"
        if ms is None:
            shot_diffs.append(f"{label}：镜像缺失该镜")
            continue
        for field in ("dialogue", "duration_sec", "prompt"):
            if field == "duration_sec":
                same = float(ms.get(field) or 0) == float(s.get(field) or 0)
            else:
                same = (ms.get(field) or "") == (s.get(field) or "")
            if not same:
                shot_diffs.append(
                    f"{label} 字段 {field} 不一致：DB={s.get(field)!r} 镜像={ms.get(field)!r}")
    checks.append({"name": "shot_fields", "ok": not shot_diffs,
                   "detail": f"{len(db_shots)} 镜关键字段（dialogue/duration_sec/prompt）已比对"})
    diffs.extend(shot_diffs)

    db_chars = db.list_characters(project_id)
    check("characters_count", len(mirror["characters"]) == len(db_chars),
          f"角色数不一致：DB={len(db_chars)} 镜像={len(mirror['characters'])}")

    return {"project_id": project_id, "dir": str(root),
            "consistent": all(c["ok"] for c in checks) and not diffs,
            "checks": checks, "diffs": diffs}
