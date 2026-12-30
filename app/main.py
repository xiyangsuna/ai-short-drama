"""AI短剧工坊后端 v0.2（FastAPI 单体）。

模块：项目/剧集 · 角色卡 · 剧本生成 · 分镜拆解 · 生成任务 · 成本账本。
数据落 SQLite（app/db.py）；剧本双轨见 app/scripts.py；
分镜与定价见 app/storyboard.py。成片口径统一竖屏 720x1280。
"""

from __future__ import annotations

import os
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app import db
from app.scripts import current_engine, generate as generate_script_data
from app.storyboard import RATES, build_shots, cost_entries_for_shot, validate_shot

VERSION = "0.2.0"


async def _lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="AI短剧工坊", version=VERSION, lifespan=_lifespan)


# ---------- 入参模型 ----------

class ProjectIn(BaseModel):
    title: str
    kind: str = "短剧"  # 短剧|短视频|漫剧
    genre: str = "都市逆袭"
    episodes: int = 1


class CharacterIn(BaseModel):
    project_id: int
    name: str
    appearance: str = ""
    costume: str = ""
    voice: str = ""
    reference_image: str = ""
    seed: Optional[int] = None


class CharacterUpdate(BaseModel):
    name: Optional[str] = None
    appearance: Optional[str] = None
    costume: Optional[str] = None
    voice: Optional[str] = None
    reference_image: Optional[str] = None
    seed: Optional[int] = None


class LockIn(BaseModel):
    locked: bool = True


class ScriptIn(BaseModel):
    title: str
    genre: str = "都市逆袭"
    episodes: int = 1
    characters: list[dict] = []
    project_id: Optional[int] = None


class StoryboardIn(BaseModel):
    title: str = ""
    project_id: Optional[int] = None
    episodes: list[dict] = []
    characters: list[dict] = []


class ShotUpdate(BaseModel):
    duration_sec: Optional[float] = None
    camera: Optional[str] = None
    dialogue: Optional[str] = None
    prompt: Optional[str] = None
    action: Optional[str] = None
    scale: Optional[str] = None


class JobIn(BaseModel):
    project_id: Optional[int] = None
    shot_id: Optional[int] = None
    type: str = "video"
    tier: str = "draft_480p"
    prompt: str = ""


class ApproveIn(BaseModel):
    approved: bool


# ---------- 基础 ----------

@app.get("/health")
def health():
    return {
        "status": "ok",
        "version": VERSION,
        "engine": current_engine(),
        "video_provider": os.getenv("VIDEO_PROVIDER", "none"),
        "db": "sqlite",
        "resolution": "720x1280",
    }


@app.get("/api/eval")
def eval_api():
    from app.eval import run_eval

    return run_eval()


# ---------- 项目 ----------

@app.post("/api/projects")
def create_project(p: ProjectIn):
    return db.create_project(p.model_dump())


@app.get("/api/projects")
def list_projects():
    items = db.list_projects()
    return {"items": items, "total": len(items)}


@app.get("/api/projects/{project_id}")
def get_project(project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    project["episodes_data"] = db.list_episodes(project_id)
    project["characters"] = db.list_characters(project_id)
    return project


# ---------- 角色卡 ----------

@app.post("/api/characters")
def create_character(c: CharacterIn):
    if db.get_project(c.project_id) is None:
        raise HTTPException(404, "项目不存在")
    return db.create_character(c.model_dump())


@app.get("/api/characters")
def list_characters(project_id: Optional[int] = None):
    items = db.list_characters(project_id)
    return {"items": items, "total": len(items)}


@app.get("/api/characters/{character_id}")
def get_character(character_id: int):
    char = db.get_character(character_id)
    if char is None:
        raise HTTPException(404, "角色卡不存在")
    return char


@app.put("/api/characters/{character_id}")
def update_character(character_id: int, data: CharacterUpdate):
    char = db.get_character(character_id)
    if char is None:
        raise HTTPException(404, "角色卡不存在")
    if char["locked"]:
        raise HTTPException(409, "角色卡已锁定，先解锁再修改（锁定设定是分镜一致性的锚点）")
    return db.update_character(character_id, data.model_dump(exclude_none=True))


@app.post("/api/characters/{character_id}/lock")
def lock_character(character_id: int, body: LockIn):
    char = db.set_character_locked(character_id, body.locked)
    if char is None:
        raise HTTPException(404, "角色卡不存在")
    return char


@app.delete("/api/characters/{character_id}")
def delete_character(character_id: int):
    char = db.get_character(character_id)
    if char is None:
        raise HTTPException(404, "角色卡不存在")
    if char["locked"]:
        raise HTTPException(409, "角色卡已锁定，先解锁再删除")
    db.delete_character(character_id)
    return {"deleted": character_id}


@app.get("/api/characters/{character_id}/versions")
def character_versions(character_id: int):
    if db.get_character(character_id) is None:
        raise HTTPException(404, "角色卡不存在")
    items = db.list_character_versions(character_id)
    return {"items": items, "total": len(items)}


# ---------- 剧本 ----------

@app.post("/api/scripts/generate")
def generate_script(s: ScriptIn):
    characters = s.characters
    if s.project_id is not None:
        if db.get_project(s.project_id) is None:
            raise HTTPException(404, "项目不存在")
        if not characters:
            characters = db.list_characters(s.project_id)
    result = generate_script_data(s.title, s.genre, s.episodes, characters)
    if s.project_id is not None:
        result["saved_episodes"] = db.save_episodes(
            s.project_id, result["episodes"], result["engine"])
    return result


# ---------- 分镜 ----------

@app.post("/api/storyboards")
def create_storyboard(body: StoryboardIn):
    episodes = body.episodes
    characters = body.characters
    if body.project_id is not None:
        if db.get_project(body.project_id) is None:
            raise HTTPException(404, "项目不存在")
        if not episodes:
            episodes = db.list_episodes(body.project_id)
        if not characters:
            characters = db.list_characters(body.project_id)
    if not episodes:
        raise HTTPException(400, "没有可拆解的剧本：先生成剧本或传入 episodes")
    shots = build_shots(episodes, characters)
    saved = None
    if body.project_id is not None:
        saved = db.save_shots(body.project_id, shots)
        entries = []
        for raw, row in zip(shots, saved):
            entries.extend(cost_entries_for_shot(row["id"], raw["duration_sec"]))
        db.add_cost_entries(body.project_id, entries)
        shots = saved
    totals = {
        tier: round(sum(s["duration_sec"] * RATES[tier]["credits_per_sec"] for s in shots), 2)
        for tier in RATES
    }
    return {
        "title": body.title,
        "engine": current_engine(),
        "ai_generated": True,
        "resolution": "720x1280",
        "shots": shots,
        "total_duration_sec": sum(s["duration_sec"] for s in shots),
        "violations_total": sum(len(s.get("violations", [])) for s in shots),
        "cost_estimate": totals,
    }


@app.put("/api/shots/{shot_id}")
def update_shot(shot_id: int, data: ShotUpdate):
    shot = db.get_shot(shot_id)
    if shot is None:
        raise HTTPException(404, "分镜不存在")
    merged = {**shot, **data.model_dump(exclude_none=True)}
    violations = validate_shot(merged)
    return db.update_shot(shot_id, data.model_dump(exclude_none=True), violations)


# ---------- 生成任务（逐条审批） ----------

@app.post("/api/jobs")
def create_job(job: JobIn):
    provider = os.getenv("VIDEO_PROVIDER", "none")
    if provider == "none":
        status, approval, note = "prompt_only", "not_required", "未配置生成provider，仅产出提示词任务单"
    else:
        status, approval, note = "pending_approval", "pending", "付费生成待审批，批准前不会调用provider"
    item = db.create_job({
        **job.model_dump(), "provider": provider,
        "status": status, "approval": approval, "note": note,
    })
    return item


@app.get("/api/jobs")
def list_jobs(project_id: Optional[int] = None):
    items = db.list_jobs(project_id)
    return {"items": items, "total": len(items)}


@app.post("/api/jobs/{job_id}/approve")
def approve_job(job_id: int, body: ApproveIn):
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    if job["status"] != "pending_approval":
        raise HTTPException(409, f"任务当前状态 {job['status']} 不可审批")
    if body.approved:
        # v0.2 只做到审批状态流转；真实 provider 调用在 v0.3 接入后执行
        return db.update_job(job_id, "approved", "approved")
    return db.update_job(job_id, "rejected", "rejected")


# ---------- 成本账本 ----------

@app.get("/api/costs/rates")
def cost_rates():
    return {"rates": RATES, "note": "本地预估费率（credits/秒），非provider真实报价"}


@app.get("/api/costs")
def get_costs(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    items = db.list_costs(project_id)
    totals = {tier: 0.0 for tier in RATES}
    for item in items:
        totals[item["tier"]] = round(totals.get(item["tier"], 0.0) + item["estimated_credits"], 2)
    totals["grand_total"] = round(sum(totals[t] for t in RATES), 2)
    return {"project_id": project_id, "items": items, "totals": totals}
