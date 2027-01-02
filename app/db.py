"""SQLite 数据层（v0.2）。

设计要点（见 openspec/changes/ai-short-drama-v02/design.md）：
- 只用标准库 sqlite3，单文件零配置；路径走环境变量 DRAMA_DB_PATH，
  默认 ./data/drama.db。
- 六张业务表：projects / episodes / characters / shots / jobs / cost_ledger，
  另加 character_versions 记录角色卡每次变更的快照（变更留痕）。
- 所有写操作走短事务；读操作返回 dict，方便 FastAPI 直接序列化。
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT '短剧',
    genre TEXT NOT NULL DEFAULT '都市逆袭',
    episodes INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    episode INTEGER NOT NULL,
    hook TEXT NOT NULL DEFAULT '',
    conflict TEXT NOT NULL DEFAULT '',
    twist TEXT NOT NULL DEFAULT '',
    ending_hook TEXT NOT NULL DEFAULT '',
    scenes TEXT NOT NULL DEFAULT '[]',
    engine TEXT NOT NULL DEFAULT 'rule',
    ai_generated INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    appearance TEXT NOT NULL DEFAULT '',
    costume TEXT NOT NULL DEFAULT '',
    voice TEXT NOT NULL DEFAULT '',
    reference_image TEXT NOT NULL DEFAULT '',
    ref_slots TEXT NOT NULL DEFAULT '{}',
    is_library INTEGER NOT NULL DEFAULT 0,
    seed INTEGER,
    locked INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS character_refs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    character_id INTEGER NOT NULL REFERENCES characters(id),
    locked_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project_id, character_id)
);
CREATE TABLE IF NOT EXISTS scenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    ref_image TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'candidate',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS props (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    ref_image TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'candidate',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS character_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL REFERENCES characters(id),
    version INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    episode INTEGER NOT NULL DEFAULT 1,
    shot INTEGER NOT NULL,
    scene INTEGER NOT NULL DEFAULT 1,
    location TEXT NOT NULL DEFAULT '',
    scale TEXT NOT NULL DEFAULT '中景',
    camera TEXT NOT NULL DEFAULT '固定',
    action TEXT NOT NULL DEFAULT '',
    dialogue TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 5,
    prompt TEXT NOT NULL DEFAULT '',
    ref_slot TEXT,
    ref_slots TEXT NOT NULL DEFAULT '{}',
    scene_asset_id INTEGER,
    prop_ids TEXT NOT NULL DEFAULT '[]',
    head_frame_ref TEXT,
    tail_frame_ref TEXT,
    video_ref TEXT,
    resolution TEXT NOT NULL DEFAULT '720x1280',
    violations TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id),
    shot_id INTEGER REFERENCES shots(id),
    type TEXT NOT NULL DEFAULT 'video',
    tier TEXT NOT NULL DEFAULT 'draft_480p',
    provider TEXT NOT NULL DEFAULT 'none',
    status TEXT NOT NULL DEFAULT 'prompt_only',
    approval TEXT NOT NULL DEFAULT 'not_required',
    prompt TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    result_file TEXT,
    result_duration_sec REAL,
    fail_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    episode INTEGER NOT NULL DEFAULT 1,
    kind TEXT NOT NULL DEFAULT 'episode',
    file_path TEXT,
    srt_path TEXT,
    duration_sec REAL,
    size_bytes INTEGER,
    audio_engine TEXT NOT NULL DEFAULT 'none',
    subtitle_mode TEXT NOT NULL DEFAULT 'none',
    test_material_reuse INTEGER NOT NULL DEFAULT 0,
    meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shot_takes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shot_id INTEGER NOT NULL REFERENCES shots(id),
    take_no INTEGER NOT NULL DEFAULT 1,
    video_ref TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    selected INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stage_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    from_stage TEXT NOT NULL DEFAULT '',
    to_stage TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS distribution_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    episode INTEGER,
    platform TEXT NOT NULL DEFAULT '',
    stat_date TEXT NOT NULL DEFAULT '',
    plays INTEGER NOT NULL DEFAULT 0,
    revenue REAL NOT NULL DEFAULT 0,
    ad_cost REAL NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS localized_episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    origin_episode INTEGER NOT NULL,
    target_lang TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_bridge',
    bridge_job_id INTEGER REFERENCES jobs(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, origin_episode, target_lang)
);
CREATE TABLE IF NOT EXISTS localized_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    localized_id INTEGER NOT NULL REFERENCES localized_episodes(id),
    shot_id INTEGER REFERENCES shots(id),
    line_no INTEGER NOT NULL,
    source_text TEXT NOT NULL DEFAULT '',
    translated_text TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS provider_routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_type TEXT NOT NULL UNIQUE,
    chain TEXT NOT NULL DEFAULT '[]',
    cost_cap_credits REAL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS route_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_type TEXT NOT NULL,
    chosen_provider TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    chain_snapshot TEXT NOT NULL DEFAULT '[]',
    job_id INTEGER REFERENCES jobs(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cost_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    shot_id INTEGER REFERENCES shots(id),
    job_id INTEGER REFERENCES jobs(id),
    model TEXT NOT NULL DEFAULT 'video-default',
    tier TEXT NOT NULL,
    resolution TEXT NOT NULL,
    duration_sec REAL NOT NULL DEFAULT 0,
    estimated_credits REAL NOT NULL DEFAULT 0,
    actual_credits REAL,
    billing TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'credits',
    created_at TEXT NOT NULL
);
"""


def db_path() -> str:
    return os.getenv("DRAMA_DB_PATH", "./data/drama.db")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = db_path()
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# 旧库（v0.2 首版）缺的新列，init 时按需补齐（CREATE TABLE IF NOT EXISTS 不会改旧表）
_MIGRATIONS = {
    "shots": {"video_ref": "TEXT", "ref_slot": "TEXT",
              "ref_slots": "TEXT NOT NULL DEFAULT '{}'",
              "scene_asset_id": "INTEGER", "prop_ids": "TEXT NOT NULL DEFAULT '[]'"},
    "jobs": {"result_file": "TEXT", "result_duration_sec": "REAL", "fail_reason": "TEXT",
             "batch_id": "TEXT", "take_no": "INTEGER NOT NULL DEFAULT 1",
             "unit_estimate": "REAL"},
    "cost_ledger": {"billing": "TEXT NOT NULL DEFAULT ''", "job_id": "INTEGER"},
    "projects": {"production_stage": "TEXT NOT NULL DEFAULT 'sample'"},
    "characters": {"ref_slots": "TEXT NOT NULL DEFAULT '{}'",
                   "is_library": "INTEGER NOT NULL DEFAULT 0"},
}


# G10 默认路由种子：task_type -> provider 优先链（只含现有 provider，不接付费供应商）
DEFAULT_PROVIDER_ROUTES = {
    "script": ["llm", "rule"],
    "video": ["muse", "none"],
    "tts": ["local", "muse", "none"],
}


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        for task_type, chain in DEFAULT_PROVIDER_ROUTES.items():
            conn.execute(
                "INSERT OR IGNORE INTO provider_routes (task_type, chain, cost_cap_credits,"
                " enabled, updated_at) VALUES (?, ?, NULL, 1, ?)",
                (task_type, json.dumps(chain), _now()))
        for table, columns in _MIGRATIONS.items():
            existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for col, ddl in columns.items():
                if col not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _row(row: Optional[sqlite3.Row]) -> Optional[dict]:
    return dict(row) if row is not None else None


# ---------- projects ----------

def create_project(data: dict) -> dict:
    now = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO projects (title, kind, genre, episodes, status, production_stage,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)",
            (data["title"], data.get("kind", "短剧"), data.get("genre", "都市逆袭"),
             int(data.get("episodes", 1)), data.get("production_stage", "sample"), now, now),
        )
        return _row(conn.execute("SELECT * FROM projects WHERE id = ?", (cur.lastrowid,)).fetchone())


def list_projects() -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id").fetchall()]


def get_project(project_id: int) -> Optional[dict]:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone())


# ---------- episodes ----------

def save_episodes(project_id: int, episodes: list[dict], engine: str) -> list[dict]:
    now = _now()
    saved = []
    with connect() as conn:
        # 重新生成即替换：先清掉该项目旧剧集，避免重复生成叠加出两套剧集
        # （E2E 实测发现：重复点「生成剧本+分镜」会让剧集/分镜/账本全部翻倍）
        conn.execute("DELETE FROM episodes WHERE project_id = ?", (project_id,))
        for ep in episodes:
            cur = conn.execute(
                "INSERT INTO episodes (project_id, episode, hook, conflict, twist, ending_hook,"
                " scenes, engine, ai_generated, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (project_id, ep["episode"], ep.get("hook", ""), ep.get("conflict", ""),
                 ep.get("twist", ""), ep.get("ending_hook", ""),
                 json.dumps(ep.get("scenes", []), ensure_ascii=False), engine, now),
            )
            row = _row(conn.execute("SELECT * FROM episodes WHERE id = ?", (cur.lastrowid,)).fetchone())
            row["scenes"] = json.loads(row["scenes"])
            row["ai_generated"] = bool(row["ai_generated"])
            saved.append(row)
    return saved


def list_episodes(project_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM episodes WHERE project_id = ? ORDER BY episode", (project_id,)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["scenes"] = json.loads(d["scenes"])
        d["ai_generated"] = bool(d["ai_generated"])
        out.append(d)
    return out


# ---------- characters ----------

_CHAR_FIELDS = ("name", "appearance", "costume", "voice", "reference_image", "seed")

# G7 多槽位参考图：槽位名固定集合（定妆照/三视图/表情/服装变体等可扩展）
REF_SLOTS = ("portrait", "three_view", "expression", "outfit")


def _clean_ref_slots(value) -> dict:
    """ref_slots 入库前清洗：只留非空字符串槽位。"""
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if v not in (None, "")}


def _char_out(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["locked"] = bool(d["locked"])
    raw_slots = d.get("ref_slots") or "{}"
    try:
        d["ref_slots"] = json.loads(raw_slots) if isinstance(raw_slots, str) else dict(raw_slots)
    except (ValueError, TypeError):
        d["ref_slots"] = {}
    d["is_library"] = bool(d.get("is_library") or 0)
    return d


def create_character(data: dict) -> dict:
    now = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO characters (project_id, name, appearance, costume, voice,"
            " reference_image, ref_slots, is_library, seed, locked, version, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)",
            (data["project_id"], data["name"], data.get("appearance", ""),
             data.get("costume", ""), data.get("voice", ""),
             data.get("reference_image", ""),
             json.dumps(_clean_ref_slots(data.get("ref_slots")), ensure_ascii=False),
             1 if data.get("is_library") else 0,
             data.get("seed"), now, now),
        )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (cur.lastrowid,)).fetchone()
        conn.execute(
            "INSERT INTO character_versions (character_id, version, snapshot, created_at)"
            " VALUES (?, 1, ?, ?)",
            (cur.lastrowid, json.dumps(_char_out(row), ensure_ascii=False), now),
        )
        return _char_out(row)


def list_characters(project_id: Optional[int] = None) -> list[dict]:
    with connect() as conn:
        if project_id is None:
            rows = conn.execute("SELECT * FROM characters ORDER BY id").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM characters WHERE project_id = ? ORDER BY id", (project_id,)
            ).fetchall()
    return [_char_out(r) for r in rows]


def get_character(character_id: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
    return _char_out(row) if row else None


def update_character(character_id: int, data: dict) -> Optional[dict]:
    """更新角色卡并写入版本快照；调用方负责锁定检查。"""
    now = _now()
    with connect() as conn:
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        if row is None:
            return None
        current = dict(row)
        for f in _CHAR_FIELDS:
            if f in data and data[f] is not None:
                current[f] = data[f]
        ref_slots_json = current.get("ref_slots") or "{}"
        if "ref_slots" in data and data["ref_slots"] is not None:
            ref_slots_json = json.dumps(
                _clean_ref_slots(data["ref_slots"]), ensure_ascii=False)
        is_library = current.get("is_library") or 0
        if "is_library" in data and data["is_library"] is not None:
            is_library = 1 if data["is_library"] else 0
        new_version = current["version"] + 1
        conn.execute(
            "UPDATE characters SET name=?, appearance=?, costume=?, voice=?,"
            " reference_image=?, ref_slots=?, is_library=?, seed=?, version=?, updated_at=?"
            " WHERE id=?",
            (current["name"], current["appearance"], current["costume"], current["voice"],
             current["reference_image"], ref_slots_json, is_library, current["seed"],
             new_version, now, character_id),
        )
        updated = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        conn.execute(
            "INSERT INTO character_versions (character_id, version, snapshot, created_at)"
            " VALUES (?, ?, ?, ?)",
            (character_id, new_version, json.dumps(_char_out(updated), ensure_ascii=False), now),
        )
        return _char_out(updated)


def set_character_locked(character_id: int, locked: bool) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE characters SET locked = ?, updated_at = ? WHERE id = ?",
            (1 if locked else 0, _now(), character_id),
        )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
    return _char_out(row) if row else None


def delete_character(character_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM characters WHERE id = ?", (character_id,))
        return cur.rowcount > 0


def list_character_versions(character_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM character_versions WHERE character_id = ? ORDER BY version",
            (character_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["snapshot"] = json.loads(d["snapshot"])
        out.append(d)
    return out


def get_character_snapshot(character_id: int, version: int) -> Optional[dict]:
    """取角色某个历史版本的快照（character_versions 落库的 _char_out 字典）。"""
    for v in list_character_versions(character_id):
        if v["version"] == version:
            return v["snapshot"]
    return None


# ---------- G7 跨项目角色库（is_library 标记 + character_refs 锁定版本引用） ----------
# 方案说明：采用 is_library 标记而非 project_id 可空——characters.project_id 是
# NOT NULL 外键，改可空需重建表；is_library=1 的角色仍有所属（来源）项目，
# 同时可被其他项目经 character_refs 以「引用当时的 version」锁定引用。

def list_library_characters() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM characters WHERE is_library = 1 ORDER BY id").fetchall()
    return [_char_out(r) for r in rows]


def _ref_out(row) -> dict:
    return dict(row)


def create_character_ref(project_id: int, character_id: int) -> tuple[dict, bool]:
    """把库角色以其当前 version 锁定引用进项目。重复引用返回已有记录（不报错）。

    返回 (ref, created)：created=False 表示此前已引用，locked_version 不变。
    """
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM character_refs WHERE project_id = ? AND character_id = ?",
            (project_id, character_id)).fetchone()
        if existing is not None:
            return _ref_out(existing), False
        char = conn.execute(
            "SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
        if char is None:
            raise ValueError("角色不存在")
        cur = conn.execute(
            "INSERT INTO character_refs (project_id, character_id, locked_version, created_at)"
            " VALUES (?, ?, ?, ?)",
            (project_id, character_id, char["version"], _now()))
        return _ref_out(conn.execute(
            "SELECT * FROM character_refs WHERE id = ?", (cur.lastrowid,)).fetchone()), True


def list_character_refs(project_id: int) -> list[dict]:
    """列出项目引用的库角色，每条附锁定版本的角色快照（character 字段）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM character_refs WHERE project_id = ? ORDER BY id",
            (project_id,)).fetchall()
    out = []
    for r in rows:
        d = _ref_out(r)
        d["character"] = get_character_snapshot(d["character_id"], d["locked_version"])
        out.append(d)
    return out


def delete_character_ref(project_id: int, ref_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM character_refs WHERE id = ? AND project_id = ?",
            (ref_id, project_id))
        return cur.rowcount > 0


def resolve_storyboard_characters(project_id: int) -> list[dict]:
    """分镜注入用角色集：项目自有角色 + 被引用的库角色（用锁定版本快照）。

    引用角色以快照数据为准（库角色之后改版不影响已引用项目），并强制
    locked=True 参与注入——引用动作本身即「锁定该版本」的确认。
    自有角色若同时被引用，按 character_id 去重，自有为准。
    """
    own = list_characters(project_id)
    seen = {c["id"] for c in own}
    resolved = list(own)
    for ref in list_character_refs(project_id):
        snap = ref.get("character")
        if snap is None or ref["character_id"] in seen:
            continue
        snap = dict(snap)
        snap["locked"] = True
        snap["ref_locked_version"] = ref["locked_version"]
        resolved.append(snap)
        seen.add(ref["character_id"])
    return resolved


# ---------- shots ----------

def _shot_out(row) -> dict:
    d = dict(row)
    d["violations"] = json.loads(d.get("violations") or "[]")
    raw_slots = d.get("ref_slots") or "{}"
    try:
        d["ref_slots"] = json.loads(raw_slots) if isinstance(raw_slots, str) else dict(raw_slots)
    except (ValueError, TypeError):
        d["ref_slots"] = {}
    raw_props = d.get("prop_ids") or "[]"
    try:
        d["prop_ids"] = json.loads(raw_props) if isinstance(raw_props, str) else list(raw_props)
    except (ValueError, TypeError):
        d["prop_ids"] = []
    return d


def save_shots(project_id: int, shots: list[dict]) -> list[dict]:
    now = _now()
    saved = []
    with connect() as conn:
        # 重新拆镜即替换：清掉旧分镜及其 take/账本行，避免重复生成叠加
        old_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM shots WHERE project_id = ?", (project_id,)).fetchall()]
        if old_ids:
            marks = ",".join("?" * len(old_ids))
            # 历史任务/派生台词只把 shot_id 置空保留记录（FK 可空），
            # take 与账本预估行随旧分镜一并清除（E2E 实测 FK 约束修复）
            conn.execute(f"UPDATE jobs SET shot_id = NULL WHERE shot_id IN ({marks})", old_ids)
            conn.execute(f"UPDATE localized_lines SET shot_id = NULL WHERE shot_id IN ({marks})", old_ids)
            conn.execute(f"DELETE FROM shot_takes WHERE shot_id IN ({marks})", old_ids)
            conn.execute(f"DELETE FROM cost_ledger WHERE shot_id IN ({marks})", old_ids)
            conn.execute("DELETE FROM shots WHERE project_id = ?", (project_id,))
        for s in shots:
            cur = conn.execute(
                "INSERT INTO shots (project_id, episode, shot, scene, location, scale, camera,"
                " action, dialogue, duration_sec, prompt, ref_slot, ref_slots, scene_asset_id,"
                " prop_ids, head_frame_ref, tail_frame_ref,"
                " resolution, violations, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, s.get("episode", 1), s["shot"], s.get("scene", 1),
                 s.get("location", ""), s.get("scale", "中景"), s.get("camera", "固定"),
                 s.get("action", ""), s.get("dialogue", ""), s.get("duration_sec", 5),
                 s.get("prompt", ""), s.get("ref_slot"),
                 json.dumps(s.get("ref_slots", {}), ensure_ascii=False),
                 s.get("scene_asset_id"),
                 json.dumps(s.get("prop_ids", []), ensure_ascii=False),
                 s.get("head_frame_ref"), s.get("tail_frame_ref"),
                 s.get("resolution", "720x1280"),
                 json.dumps(s.get("violations", []), ensure_ascii=False), now),
            )
            saved.append(_shot_out(conn.execute(
                "SELECT * FROM shots WHERE id = ?", (cur.lastrowid,)).fetchone()))
    return saved


def list_shots(project_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM shots WHERE project_id = ? ORDER BY shot", (project_id,)
        ).fetchall()
    return [_shot_out(r) for r in rows]


def get_shot(shot_id: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM shots WHERE id = ?", (shot_id,)).fetchone()
    return _shot_out(row) if row is not None else None


def update_shot(shot_id: int, data: dict, violations: list[str]) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM shots WHERE id = ?", (shot_id,)).fetchone()
        if row is None:
            return None
        current = _shot_out(row)
        for f in ("duration_sec", "camera", "dialogue", "prompt", "action", "scale",
                  "ref_slot", "scene_asset_id"):
            if f in data and data[f] is not None:
                current[f] = data[f]
        if "ref_slots" in data and data["ref_slots"] is not None:
            current["ref_slots"] = data["ref_slots"]
        if "prop_ids" in data and data["prop_ids"] is not None:
            current["prop_ids"] = data["prop_ids"]
        conn.execute(
            "UPDATE shots SET duration_sec=?, camera=?, dialogue=?, prompt=?, action=?,"
            " scale=?, ref_slot=?, ref_slots=?, scene_asset_id=?, prop_ids=?, violations=?"
            " WHERE id=?",
            (current["duration_sec"], current["camera"], current["dialogue"],
             current["prompt"], current["action"], current["scale"],
             current.get("ref_slot"),
             json.dumps(current.get("ref_slots", {}), ensure_ascii=False),
             current.get("scene_asset_id"),
             json.dumps(current.get("prop_ids", []), ensure_ascii=False),
             json.dumps(violations, ensure_ascii=False), shot_id),
        )
        updated = conn.execute("SELECT * FROM shots WHERE id = ?", (shot_id,)).fetchone()
    return _shot_out(updated)


# ---------- jobs ----------

def create_job(data: dict) -> dict:
    now = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO jobs (project_id, shot_id, type, tier, provider, status, approval,"
            " prompt, note, batch_id, take_no, unit_estimate, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (data.get("project_id"), data.get("shot_id"), data.get("type", "video"),
             data.get("tier", "draft_480p"), data["provider"], data["status"],
             data["approval"], data.get("prompt", ""), data.get("note", ""),
             data.get("batch_id"), int(data.get("take_no", 1)),
             data.get("unit_estimate"), now, now),
        )
        return _row(conn.execute("SELECT * FROM jobs WHERE id = ?", (cur.lastrowid,)).fetchone())


def list_jobs(project_id: Optional[int] = None) -> list[dict]:
    with connect() as conn:
        if project_id is None:
            rows = conn.execute("SELECT * FROM jobs ORDER BY id").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE project_id = ? ORDER BY id", (project_id,)
            ).fetchall()
    return [dict(r) for r in rows]


def get_job(job_id: int) -> Optional[dict]:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def update_job(job_id: int, status: str, approval: str) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = ?, approval = ?, updated_at = ? WHERE id = ?",
            (status, approval, _now(), job_id),
        )
        return _row(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def list_jobs_by(provider: Optional[str] = None, status: Optional[str] = None) -> list[dict]:
    """按 provider / status 过滤任务（Muse 桥接导出清单用）。"""
    sql = "SELECT * FROM jobs"
    clauses, params = [], []
    if provider is not None:
        clauses.append("provider = ?")
        params.append(provider)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def complete_job(job_id: int, result_file: str, duration_sec: Optional[float],
                 note: str) -> Optional[dict]:
    """Muse 桥接结果回填：任务置 completed 并存结果文件/时长。"""
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'completed', result_file = ?,"
            " result_duration_sec = ?, note = ?, fail_reason = NULL, updated_at = ?"
            " WHERE id = ?",
            (result_file, duration_sec, note, _now(), job_id),
        )
        return _row(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def fail_job(job_id: int, reason: str) -> Optional[dict]:
    """Muse 桥接失败回填：任务置 failed 并写明原因（不静默失败，可重试）。"""
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'failed', fail_reason = ?, note = ?, updated_at = ?"
            " WHERE id = ?",
            (reason, f"生成失败：{reason}", _now(), job_id),
        )
        return _row(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def retry_job(job_id: int) -> Optional[dict]:
    """失败任务回到 approved，可再次被导出领取；fail_reason 保留作历史。"""
    with connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'approved', note = '失败后重试，等待重新生成',"
            " updated_at = ? WHERE id = ?",
            (_now(), job_id),
        )
        return _row(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def set_shot_video_ref(shot_id: int, video_ref: str) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE shots SET video_ref = ? WHERE id = ?", (video_ref, shot_id))
        row = conn.execute("SELECT * FROM shots WHERE id = ?", (shot_id,)).fetchone()
    if row is None:
        return None
    return _shot_out(row)


# ---------- cost ledger ----------

def add_cost_entries(project_id: int, entries: list[dict]) -> list[dict]:
    now = _now()
    saved = []
    with connect() as conn:
        for e in entries:
            cur = conn.execute(
                "INSERT INTO cost_ledger (project_id, shot_id, job_id, model, tier, resolution,"
                " duration_sec, estimated_credits, actual_credits, billing, currency, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'credits', ?)",
                (project_id, e.get("shot_id"), e.get("job_id"),
                 e.get("model", "video-default"), e["tier"],
                 e["resolution"], e.get("duration_sec", 0), e["estimated_credits"],
                 e.get("actual_credits"), e.get("billing", ""), now),
            )
            saved.append(_row(conn.execute(
                "SELECT * FROM cost_ledger WHERE id = ?", (cur.lastrowid,)).fetchone()))
    return saved


def set_project_stage(project_id: int, stage: str, note: str = "") -> Optional[dict]:
    """切换生产阶段并留痕（G3 样片先行阶段门）。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            return None
        old = row["production_stage"] if "production_stage" in row.keys() else "sample"
        conn.execute(
            "UPDATE projects SET production_stage = ?, updated_at = ? WHERE id = ?",
            (stage, _now(), project_id))
        conn.execute(
            "INSERT INTO stage_history (project_id, from_stage, to_stage, note, created_at)"
            " VALUES (?, ?, ?, ?, ?)", (project_id, old or "sample", stage, note, _now()))
        return _row(conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone())


def list_stage_history(project_id: int) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM stage_history WHERE project_id = ? ORDER BY id",
            (project_id,)).fetchall()]


def list_shots_by_episode(project_id: int, episode: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM shots WHERE project_id = ? AND episode = ? ORDER BY shot",
            (project_id, episode)).fetchall()
    return [_shot_out(r) for r in rows]


# ---------- takes（G5 多 take） ----------

def add_take(shot_id: int, video_ref: str, source: str = "") -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(take_no), 0) AS m FROM shot_takes WHERE shot_id = ?",
            (shot_id,)).fetchone()
        take_no = int(row["m"]) + 1
        cur = conn.execute(
            "INSERT INTO shot_takes (shot_id, take_no, video_ref, source, selected, created_at)"
            " VALUES (?, ?, ?, ?, 0, ?)", (shot_id, take_no, video_ref, source, _now()))
        return _take_out(conn.execute(
            "SELECT * FROM shot_takes WHERE id = ?", (cur.lastrowid,)).fetchone())


def _take_out(row) -> dict:
    d = dict(row)
    d["selected"] = bool(d["selected"])
    return d


def list_takes(shot_id: int) -> list[dict]:
    with connect() as conn:
        return [_take_out(r) for r in conn.execute(
            "SELECT * FROM shot_takes WHERE shot_id = ? ORDER BY take_no",
            (shot_id,)).fetchall()]


def select_take(shot_id: int, take_id: int) -> Optional[dict]:
    """选定某个 take 为正式版：同步 shots.video_ref。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM shot_takes WHERE id = ? AND shot_id = ?",
            (take_id, shot_id)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE shot_takes SET selected = 0 WHERE shot_id = ?", (shot_id,))
        conn.execute("UPDATE shot_takes SET selected = 1 WHERE id = ?", (take_id,))
        conn.execute("UPDATE shots SET video_ref = ? WHERE id = ?", (row["video_ref"], shot_id))
        return _take_out(conn.execute(
            "SELECT * FROM shot_takes WHERE id = ?", (take_id,)).fetchone())


# ---------- exports（G1/G2 导出产物） ----------

def create_export(data: dict) -> dict:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO exports (project_id, episode, kind, file_path, srt_path,"
            " duration_sec, size_bytes, audio_engine, subtitle_mode,"
            " test_material_reuse, meta, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (data["project_id"], data.get("episode", 1), data.get("kind", "episode"),
             data.get("file_path"), data.get("srt_path"), data.get("duration_sec"),
             data.get("size_bytes"), data.get("audio_engine", "none"),
             data.get("subtitle_mode", "none"),
             1 if data.get("test_material_reuse") else 0,
             json.dumps(data.get("meta", {}), ensure_ascii=False), _now()))
        return _export_out(conn.execute(
            "SELECT * FROM exports WHERE id = ?", (cur.lastrowid,)).fetchone())


def _export_out(row) -> dict:
    d = dict(row)
    d["meta"] = json.loads(d["meta"])
    d["test_material_reuse"] = bool(d["test_material_reuse"])
    return d


def list_exports(project_id: Optional[int] = None) -> list[dict]:
    with connect() as conn:
        if project_id is None:
            rows = conn.execute("SELECT * FROM exports ORDER BY id").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM exports WHERE project_id = ? ORDER BY id",
                (project_id,)).fetchall()
    return [_export_out(r) for r in rows]


def get_export(export_id: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    return _export_out(row) if row else None


# ---------- distribution stats（G16 分发数据人工回填，非自动抓取） ----------

def create_distribution_stat(data: dict, source: str = "manual") -> dict:
    """录入一条分发数据。source 固定为 manual / csv_import，标注录入方式。"""
    if source not in ("manual", "csv_import"):
        raise ValueError("source 只能是 manual 或 csv_import")
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO distribution_stats (project_id, episode, platform, stat_date,"
            " plays, revenue, ad_cost, source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (data["project_id"], data.get("episode"), data.get("platform", ""),
             data.get("stat_date", ""), int(data.get("plays", 0)),
             float(data.get("revenue", 0)), float(data.get("ad_cost", 0)),
             source, _now()))
        return _row(conn.execute(
            "SELECT * FROM distribution_stats WHERE id = ?", (cur.lastrowid,)).fetchone())


def list_distribution_stats(project_id: int) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM distribution_stats WHERE project_id = ? ORDER BY id",
            (project_id,)).fetchall()]


def get_distribution_stat(stat_id: int) -> Optional[dict]:
    with connect() as conn:
        return _row(conn.execute(
            "SELECT * FROM distribution_stats WHERE id = ?", (stat_id,)).fetchone())


def delete_distribution_stat(stat_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM distribution_stats WHERE id = ?", (stat_id,))
        return cur.rowcount > 0


def list_costs(project_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM cost_ledger WHERE project_id = ? ORDER BY id", (project_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def backfill_cost_actual(job: dict, actual_credits: float, billing: str) -> Optional[dict]:
    """G6：桥接回填时把 actual 写回该 job 对应的账本条目。

    关联优先 job_id（新建 muse 任务时写入）；旧数据无 job_id 时回退到
    同 shot+tier 且 model='muse-video'、actual 仍为空的最早一条。
    只更新一条，找不到对应条目返回 None（不新建、不编数）。
    """
    with connect() as conn:
        row = None
        if "job_id" in [r[1] for r in conn.execute("PRAGMA table_info(cost_ledger)")]:
            row = conn.execute(
                "SELECT * FROM cost_ledger WHERE job_id = ? ORDER BY id LIMIT 1",
                (job["id"],)).fetchone()
        if row is None and job.get("shot_id") is not None:
            row = conn.execute(
                "SELECT * FROM cost_ledger WHERE project_id = ? AND shot_id = ?"
                " AND tier = ? AND model = 'muse-video' AND actual_credits IS NULL"
                " ORDER BY id LIMIT 1",
                (job.get("project_id"), job["shot_id"], job.get("tier", ""))).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE cost_ledger SET actual_credits = ?, billing = ? WHERE id = ?",
            (round(float(actual_credits), 2), billing, row["id"]))
        return _row(conn.execute(
            "SELECT * FROM cost_ledger WHERE id = ?", (row["id"],)).fetchone())


# ---------- G17：多语言派生（localized episodes / lines） ----------
# 红线：无 LLM Key 时不编造译文。译文只能经桥接 job（prompt_only 清单）由外部
# 翻译后回填，或人工回填；回填前 translated_text 必须为 NULL、status=pending。

def _localized_out(row) -> dict:
    d = dict(row)
    with connect() as conn:
        counts = conn.execute(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN status = 'translated' THEN 1 ELSE 0 END) AS done"
            " FROM localized_lines WHERE localized_id = ?", (d["id"],)).fetchone()
    d["total_lines"] = int(counts["total"] or 0)
    d["translated_lines"] = int(counts["done"] or 0)
    d["pending_lines"] = d["total_lines"] - d["translated_lines"]
    return d


def get_localized_episode(project_id: int, origin_episode: int,
                          target_lang: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM localized_episodes WHERE project_id = ?"
            " AND origin_episode = ? AND target_lang = ?",
            (project_id, origin_episode, target_lang)).fetchone()
    return _localized_out(row) if row else None


def get_localized_by_id(localized_id: int) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM localized_episodes WHERE id = ?", (localized_id,)).fetchone()
    return _localized_out(row) if row else None


def create_localized_episode(project_id: int, origin_episode: int,
                             target_lang: str) -> dict:
    now = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO localized_episodes (project_id, origin_episode, target_lang,"
            " status, bridge_job_id, created_at, updated_at)"
            " VALUES (?, ?, ?, 'pending_bridge', NULL, ?, ?)",
            (project_id, origin_episode, target_lang, now, now))
        row = conn.execute(
            "SELECT * FROM localized_episodes WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _localized_out(row)


def set_localized_bridge_job(localized_id: int, bridge_job_id: int) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE localized_episodes SET bridge_job_id = ?, updated_at = ? WHERE id = ?",
            (bridge_job_id, _now(), localized_id))
        row = conn.execute(
            "SELECT * FROM localized_episodes WHERE id = ?", (localized_id,)).fetchone()
    return _localized_out(row) if row else None


def update_localized_status(localized_id: int, status: str) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE localized_episodes SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), localized_id))
        row = conn.execute(
            "SELECT * FROM localized_episodes WHERE id = ?", (localized_id,)).fetchone()
    return _localized_out(row) if row else None


def add_localized_lines(localized_id: int, lines: list[dict]) -> list[dict]:
    """lines: [{shot_id, line_no, source_text}]；译文一律 NULL / pending，不预填。"""
    with connect() as conn:
        for ln in lines:
            conn.execute(
                "INSERT INTO localized_lines (localized_id, shot_id, line_no,"
                " source_text, translated_text, status) VALUES (?, ?, ?, ?, NULL, 'pending')",
                (localized_id, ln.get("shot_id"), int(ln["line_no"]), ln["source_text"]))
        rows = conn.execute(
            "SELECT * FROM localized_lines WHERE localized_id = ? ORDER BY line_no",
            (localized_id,)).fetchall()
    return [dict(r) for r in rows]


def list_localized_lines(localized_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM localized_lines WHERE localized_id = ? ORDER BY line_no",
            (localized_id,)).fetchall()
    return [dict(r) for r in rows]


def get_localized_line(line_id: int) -> Optional[dict]:
    with connect() as conn:
        return _row(conn.execute(
            "SELECT * FROM localized_lines WHERE id = ?", (line_id,)).fetchone())


def set_localized_line_translation(line_id: int, translated_text: str) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE localized_lines SET translated_text = ?, status = 'translated'"
            " WHERE id = ?", (translated_text, line_id))
        return _row(conn.execute(
            "SELECT * FROM localized_lines WHERE id = ?", (line_id,)).fetchone())


def list_localized_episodes(project_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM localized_episodes WHERE project_id = ? ORDER BY id",
            (project_id,)).fetchall()
    return [_localized_out(r) for r in rows]
# ---------- G8 场景/道具资产（scenes / props，与角色卡同级） ----------

_ASSET_TABLES = ("scenes", "props")
_ASSET_FIELDS = ("name", "description", "ref_image", "status")


def _create_asset(table: str, data: dict) -> dict:
    if table not in _ASSET_TABLES:
        raise ValueError(f"未知资产表 {table}")
    now = _now()
    status = data.get("status") or "candidate"
    if status not in ("candidate", "confirmed"):
        raise ValueError("status 只能是 candidate 或 confirmed")
    with connect() as conn:
        cur = conn.execute(
            f"INSERT INTO {table} (project_id, name, description, ref_image, status,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (data["project_id"], data["name"], data.get("description", ""),
             data.get("ref_image", ""), status, now, now))
        return _row(conn.execute(
            f"SELECT * FROM {table} WHERE id = ?", (cur.lastrowid,)).fetchone())


def _list_assets(table: str, project_id: Optional[int] = None) -> list[dict]:
    with connect() as conn:
        if project_id is None:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE project_id = ? ORDER BY id",
                (project_id,)).fetchall()
    return [dict(r) for r in rows]


def _get_asset(table: str, asset_id: int) -> Optional[dict]:
    with connect() as conn:
        return _row(conn.execute(
            f"SELECT * FROM {table} WHERE id = ?", (asset_id,)).fetchone())


def _update_asset(table: str, asset_id: int, data: dict) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            return None
        current = dict(row)
        for f in _ASSET_FIELDS:
            if f in data and data[f] is not None:
                current[f] = data[f]
        if current["status"] not in ("candidate", "confirmed"):
            raise ValueError("status 只能是 candidate 或 confirmed")
        conn.execute(
            f"UPDATE {table} SET name=?, description=?, ref_image=?, status=?,"
            " updated_at=? WHERE id=?",
            (current["name"], current["description"], current["ref_image"],
             current["status"], _now(), asset_id))
        return _row(conn.execute(
            f"SELECT * FROM {table} WHERE id = ?", (asset_id,)).fetchone())


def _delete_asset(table: str, asset_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute(f"DELETE FROM {table} WHERE id = ?", (asset_id,))
        return cur.rowcount > 0


def _confirm_asset(table: str, asset_id: int) -> Optional[dict]:
    return _update_asset(table, asset_id, {"status": "confirmed"})


def create_scene(data: dict) -> dict:
    return _create_asset("scenes", data)


def list_scenes(project_id: Optional[int] = None) -> list[dict]:
    return _list_assets("scenes", project_id)


def get_scene(scene_id: int) -> Optional[dict]:
    return _get_asset("scenes", scene_id)


def update_scene(scene_id: int, data: dict) -> Optional[dict]:
    return _update_asset("scenes", scene_id, data)


def delete_scene(scene_id: int) -> bool:
    return _delete_asset("scenes", scene_id)


def confirm_scene(scene_id: int) -> Optional[dict]:
    return _confirm_asset("scenes", scene_id)


def create_prop(data: dict) -> dict:
    return _create_asset("props", data)


def list_props(project_id: Optional[int] = None) -> list[dict]:
    return _list_assets("props", project_id)


def get_prop(prop_id: int) -> Optional[dict]:
    return _get_asset("props", prop_id)


def update_prop(prop_id: int, data: dict) -> Optional[dict]:
    return _update_asset("props", prop_id, data)


def delete_prop(prop_id: int) -> bool:
    return _delete_asset("props", prop_id)


def confirm_prop(prop_id: int) -> Optional[dict]:
    return _confirm_asset("props", prop_id)


def list_takes_for_project(project_id: int) -> list[dict]:
    """项目下全部 take（带 shot_id），供 /api/costs 的 take 统计。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT t.* FROM shot_takes t JOIN shots s ON s.id = t.shot_id"
            " WHERE s.project_id = ? ORDER BY t.shot_id, t.take_no",
            (project_id,)).fetchall()
    return [_take_out(r) for r in rows]


# ---------- provider routes（G10 可编程路由） ----------

def _route_out(row) -> dict:
    d = dict(row)
    d["chain"] = json.loads(d["chain"])
    d["enabled"] = bool(d["enabled"])
    return d


def list_provider_routes() -> list[dict]:
    with connect() as conn:
        return [_route_out(r) for r in conn.execute(
            "SELECT * FROM provider_routes ORDER BY task_type").fetchall()]


def get_provider_route(task_type: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM provider_routes WHERE task_type = ?", (task_type,)).fetchone()
    return _route_out(row) if row else None


def upsert_provider_route(task_type: str, chain: Optional[list] = None,
                          cost_cap_credits: Optional[float] = None,
                          enabled: Optional[bool] = None,
                          clear_cost_cap: bool = False) -> dict:
    """新建或更新一条路由规则；未传字段保持原值（新规则用传入值/默认）。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM provider_routes WHERE task_type = ?", (task_type,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO provider_routes (task_type, chain, cost_cap_credits, enabled,"
                " updated_at) VALUES (?, ?, ?, ?, ?)",
                (task_type, json.dumps(chain or []), cost_cap_credits,
                 1 if enabled is not False else 0, _now()))
        else:
            cur = _route_out(row)
            new_chain = chain if chain is not None else cur["chain"]
            new_cap = (None if clear_cost_cap else
                       cost_cap_credits if cost_cap_credits is not None
                       else cur["cost_cap_credits"])
            new_enabled = cur["enabled"] if enabled is None else enabled
            conn.execute(
                "UPDATE provider_routes SET chain = ?, cost_cap_credits = ?, enabled = ?,"
                " updated_at = ? WHERE task_type = ?",
                (json.dumps(new_chain), new_cap, 1 if new_enabled else 0,
                 _now(), task_type))
        row = conn.execute(
            "SELECT * FROM provider_routes WHERE task_type = ?", (task_type,)).fetchone()
    return _route_out(row)


def _decision_out(row) -> dict:
    d = dict(row)
    d["chain_snapshot"] = json.loads(d["chain_snapshot"])
    return d


def add_route_decision(task_type: str, chosen_provider: str, reason: str,
                       chain_snapshot: list, job_id: Optional[int] = None) -> dict:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO route_decisions (task_type, chosen_provider, reason,"
            " chain_snapshot, job_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (task_type, chosen_provider, reason,
             json.dumps(chain_snapshot, ensure_ascii=False), job_id, _now()))
        return _decision_out(conn.execute(
            "SELECT * FROM route_decisions WHERE id = ?", (cur.lastrowid,)).fetchone())


def link_decision_job(decision_id: int, job_id: int) -> Optional[dict]:
    with connect() as conn:
        conn.execute(
            "UPDATE route_decisions SET job_id = ? WHERE id = ?", (job_id, decision_id))
        row = conn.execute(
            "SELECT * FROM route_decisions WHERE id = ?", (decision_id,)).fetchone()
    return _decision_out(row) if row else None


def list_route_decisions(task_type: Optional[str] = None, limit: int = 50) -> list[dict]:
    with connect() as conn:
        if task_type:
            rows = conn.execute(
                "SELECT * FROM route_decisions WHERE task_type = ?"
                " ORDER BY id DESC LIMIT ?", (task_type, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM route_decisions ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
    return [_decision_out(r) for r in rows]
