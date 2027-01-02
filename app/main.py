"""AI短剧工坊后端 v0.2（FastAPI 单体）。

模块：项目/剧集 · 角色卡 · 剧本生成 · 分镜拆解 · 生成任务 · 成本账本。
数据落 SQLite（app/db.py）；剧本双轨见 app/scripts.py；
分镜与定价见 app/storyboard.py。成片口径统一竖屏 720x1280。
"""

from __future__ import annotations

import csv
import io
import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator

from app import assets_extract, db, mastering, mirror, pricing, routing
from app.scripts import current_engine, generate as generate_script_data
from app.storyboard import (RATES, asset_prompt_segment, build_shots,
                            cost_entries_for_shot, validate_shot)
from app.templates import TEMPLATES, get_template

SAMPLE_STAGE_MAX_EPISODE = 3  # G3：样片阶段只允许前 3 集建生成任务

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
    production_stage: str = "sample"  # sample=样片先行 | full=全量生产（G3）


class CharacterIn(BaseModel):
    project_id: int
    name: str
    appearance: str = ""
    costume: str = ""
    voice: str = ""
    reference_image: str = ""
    # G7 多槽位参考图：{portrait|three_view|expression|outfit: 引用字符串}
    ref_slots: dict = {}
    # G7 跨项目角色库标记：True = 库角色，可被其他项目锁定版本引用
    is_library: bool = False
    seed: Optional[int] = None


class CharacterUpdate(BaseModel):
    name: Optional[str] = None
    appearance: Optional[str] = None
    costume: Optional[str] = None
    voice: Optional[str] = None
    reference_image: Optional[str] = None
    ref_slots: Optional[dict] = None
    is_library: Optional[bool] = None
    seed: Optional[int] = None


class CharacterRefIn(BaseModel):
    character_id: int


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
    # G8 分镜引用场景/道具资产：已确认资产的 description 会注入 prompt
    scene_asset_id: Optional[int] = None
    prop_ids: Optional[list[int]] = None


class JobIn(BaseModel):
    project_id: Optional[int] = None
    shot_id: Optional[int] = None
    type: str = "video"
    tier: str = "draft_480p"
    prompt: str = ""
    # 显式指定 provider（如 muse 走 Muse 桥接）；不填则用环境变量 VIDEO_PROVIDER
    provider: Optional[str] = None


class ApproveIn(BaseModel):
    approved: bool


class JobResultIn(BaseModel):
    result_file: str
    duration_sec: Optional[float] = None
    note: str = ""
    # G6：显式传入的实际 credits（provider 账单值）；不传则按实测时长折算（见回填逻辑）
    actual_credits: Optional[float] = None


class JobFailIn(BaseModel):
    reason: str


# ---------- 基础 ----------

@app.get("/health")
def health():
    return {
        "status": "ok",
        "version": VERSION,
        "engine": current_engine(),
        "video_provider": os.getenv("VIDEO_PROVIDER", "none"),
        "muse_bridge": "protocol (docs/muse-bridge.md)",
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


@app.get("/api/characters/library")
def list_library_characters():
    """G7 角色库：全部 is_library 角色（跨项目可引用）。须注册在 {character_id} 之前。"""
    items = db.list_library_characters()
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


# ---------- G7 跨项目角色引用（锁定版本） ----------

@app.post("/api/projects/{project_id}/character-refs")
def create_character_ref(project_id: int, body: CharacterRefIn):
    """把库角色以其当前 version 锁定引用进项目；重复引用返回已有记录（200）。"""
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    char = db.get_character(body.character_id)
    if char is None:
        raise HTTPException(404, "角色卡不存在")
    if not char["is_library"]:
        raise HTTPException(400, "该角色未标记为库角色（is_library），不能跨项目引用")
    ref, created = db.create_character_ref(project_id, body.character_id)
    ref["character"] = db.get_character_snapshot(
        body.character_id, ref["locked_version"])
    ref["already_exists"] = not created
    return ref


@app.get("/api/projects/{project_id}/character-refs")
def list_character_refs(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    items = db.list_character_refs(project_id)
    return {"items": items, "total": len(items)}


@app.delete("/api/projects/{project_id}/character-refs/{ref_id}")
def delete_character_ref(project_id: int, ref_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    if not db.delete_character_ref(project_id, ref_id):
        raise HTTPException(404, "角色引用不存在")
    return {"deleted": ref_id}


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


# ---------- 剧集 / 分镜回载（只读） ----------

@app.get("/api/projects/{project_id}/episodes")
def list_project_episodes(project_id: int):
    """回载已保存剧集：选项目后前端据此恢复剧本区，不必重新生成。

    项目不存在 404；项目尚无剧集时返回空 items（engine=None），不报错。
    """
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    items = db.list_episodes(project_id)
    return {"project_id": project_id, "items": items, "total": len(items),
            "engine": items[0].get("engine") if items else None}


@app.get("/api/projects/{project_id}/storyboard")
def get_project_storyboard(project_id: int):
    """回载已保存分镜：与 POST /api/storyboards 的 shots 同结构（落库行）。

    只读，不重新拆镜、不写账本；「重新生成即替换」的行为仍只在 POST 端。
    项目不存在 404；无分镜时返回空 shots，不报错。
    """
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    shots = db.list_shots(project_id)
    totals = {
        tier: round(sum(s["duration_sec"] * RATES[tier]["credits_per_sec"] for s in shots), 2)
        for tier in RATES
    }
    return {
        "project_id": project_id,
        "shots": shots,
        "total_shots": len(shots),
        "total_duration_sec": sum(s["duration_sec"] for s in shots),
        "violations_total": sum(len(s.get("violations", [])) for s in shots),
        "cost_estimate": totals,
    }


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
            # G7：自有角色 + character_refs 引用的库角色（锁定版本快照）
            characters = db.resolve_storyboard_characters(body.project_id)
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


def _inject_confirmed_assets(prompt: str, scene_asset_id, prop_ids) -> str:
    """G8：把已确认（confirmed）场景/道具的 description 按固定格式注入 prompt。

    格式：[场景资产] {name}：{description} / [道具资产] {name}：{description}，
    以「；」追加；未确认（candidate）或不存在的资产不注入，同名段不重复注入。
    """
    segments = []
    if scene_asset_id is not None:
        scene = db.get_scene(scene_asset_id)
        if scene and scene["status"] == "confirmed":
            segments.append(asset_prompt_segment("scene", scene))
    for pid in prop_ids or []:
        prop = db.get_prop(pid)
        if prop and prop["status"] == "confirmed":
            segments.append(asset_prompt_segment("prop", prop))
    for seg in segments:
        if seg not in prompt:
            prompt = f"{prompt}；{seg}" if prompt else seg
    return prompt


@app.put("/api/shots/{shot_id}")
def update_shot(shot_id: int, data: ShotUpdate):
    shot = db.get_shot(shot_id)
    if shot is None:
        raise HTTPException(404, "分镜不存在")
    payload = data.model_dump(exclude_none=True)
    if "scene_asset_id" in payload or "prop_ids" in payload:
        # 本次更新带资产引用时，按（新值优先、否则沿用已存值）注入已确认资产
        base_prompt = payload.get("prompt", shot["prompt"])
        payload["prompt"] = _inject_confirmed_assets(
            base_prompt,
            payload.get("scene_asset_id", shot.get("scene_asset_id")),
            payload.get("prop_ids", shot.get("prop_ids")))
    merged = {**shot, **payload}
    violations = validate_shot(merged)
    return db.update_shot(shot_id, payload, violations)


# ---------- G8 场景/道具资产：提取 / 确认 / CRUD ----------

class AssetIn(BaseModel):
    project_id: int
    name: str
    description: str = ""
    ref_image: str = ""
    status: str = "candidate"


class AssetUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    ref_image: Optional[str] = None
    status: Optional[str] = None


def _asset_or_404(kind: str, asset_id: int) -> dict:
    asset = db.get_scene(asset_id) if kind == "scenes" else db.get_prop(asset_id)
    if asset is None:
        raise HTTPException(404, "场景资产不存在" if kind == "scenes" else "道具资产不存在")
    return asset


def _create_asset_endpoint(kind: str, body: AssetIn):
    if db.get_project(body.project_id) is None:
        raise HTTPException(404, "项目不存在")
    if body.status not in ("candidate", "confirmed"):
        raise HTTPException(400, "status 只能是 candidate 或 confirmed")
    fn = db.create_scene if kind == "scenes" else db.create_prop
    return fn(body.model_dump())


def _list_assets_endpoint(kind: str, project_id: Optional[int]):
    fn = db.list_scenes if kind == "scenes" else db.list_props
    items = fn(project_id)
    return {"items": items, "total": len(items)}


def _update_asset_endpoint(kind: str, asset_id: int, body: AssetUpdate):
    _asset_or_404(kind, asset_id)
    if body.status is not None and body.status not in ("candidate", "confirmed"):
        raise HTTPException(400, "status 只能是 candidate 或 confirmed")
    fn = db.update_scene if kind == "scenes" else db.update_prop
    return fn(asset_id, body.model_dump(exclude_none=True))


def _delete_asset_endpoint(kind: str, asset_id: int):
    _asset_or_404(kind, asset_id)
    fn = db.delete_scene if kind == "scenes" else db.delete_prop
    fn(asset_id)
    return {"deleted": asset_id}


@app.post("/api/projects/{project_id}/assets/extract")
def extract_assets(project_id: int):
    """规则提取（engine=rule，非 LLM）：从 episodes 的 scenes 文本提取
    candidate 场景/道具，按名与已有资产去重，须人工确认后才注入分镜。"""
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    episodes = db.list_episodes(project_id)
    found_scenes, found_props = assets_extract.extract_assets(episodes)
    existing_scenes = {s["name"] for s in db.list_scenes(project_id)}
    existing_props = {p["name"] for p in db.list_props(project_id)}
    new_scenes = [db.create_scene({**s, "project_id": project_id})
                  for s in found_scenes if s["name"] not in existing_scenes]
    new_props = [db.create_prop({**p, "project_id": project_id})
                 for p in found_props if p["name"] not in existing_props]
    return {
        "project_id": project_id,
        "engine": "rule",
        "note": "规则提取（engine=rule），非 LLM 提取；结果为 candidate，人工确认后才注入分镜",
        "scenes": {"items": new_scenes, "created": len(new_scenes),
                   "found": len(found_scenes)},
        "props": {"items": new_props, "created": len(new_props),
                  "found": len(found_props)},
    }


@app.post("/api/scenes")
def create_scene(body: AssetIn):
    return _create_asset_endpoint("scenes", body)


@app.get("/api/scenes")
def list_scenes(project_id: Optional[int] = None):
    return _list_assets_endpoint("scenes", project_id)


@app.put("/api/scenes/{scene_id}")
def update_scene(scene_id: int, body: AssetUpdate):
    return _update_asset_endpoint("scenes", scene_id, body)


@app.delete("/api/scenes/{scene_id}")
def delete_scene(scene_id: int):
    return _delete_asset_endpoint("scenes", scene_id)


@app.post("/api/scenes/{scene_id}/confirm")
def confirm_scene(scene_id: int):
    _asset_or_404("scenes", scene_id)
    return db.confirm_scene(scene_id)


@app.post("/api/props")
def create_prop(body: AssetIn):
    return _create_asset_endpoint("props", body)


@app.get("/api/props")
def list_props(project_id: Optional[int] = None):
    return _list_assets_endpoint("props", project_id)


@app.put("/api/props/{prop_id}")
def update_prop(prop_id: int, body: AssetUpdate):
    return _update_asset_endpoint("props", prop_id, body)


@app.delete("/api/props/{prop_id}")
def delete_prop(prop_id: int):
    return _delete_asset_endpoint("props", prop_id)


@app.post("/api/props/{prop_id}/confirm")
def confirm_prop(prop_id: int):
    _asset_or_404("props", prop_id)
    return db.confirm_prop(prop_id)


# ---------- 生成任务（逐条审批） ----------

def _unit_estimate(job_type: str, tier: str, duration_sec: float) -> float:
    """单次生成动作的预估成本（本地费率，G6：任务/导出清单都带 unit_estimate）。"""
    if job_type == "tts":
        return round(duration_sec * 0.5, 2)  # 配音本地预估费率 0.5 credits/秒
    rate = RATES.get(tier, RATES["draft_480p"])
    return round(duration_sec * rate["credits_per_sec"], 2)


def _check_stage_gate(project_id: Optional[int], shot_id: Optional[int]) -> None:
    """G3 阶段门：样片阶段只允许前 SAMPLE_STAGE_MAX_EPISODE 集建生成任务。"""
    if project_id is None or shot_id is None:
        return
    project = db.get_project(project_id)
    if project is None:
        return
    if (project.get("production_stage") or "sample") != "sample":
        return
    shot = db.get_shot(shot_id)
    if shot is not None and int(shot.get("episode", 1)) > SAMPLE_STAGE_MAX_EPISODE:
        raise HTTPException(
            409,
            f"样片阶段（sample）只允许前 {SAMPLE_STAGE_MAX_EPISODE} 集建生成任务，"
            f"该分镜属于第 {shot['episode']} 集；请先切换项目阶段为 full 再继续")


@app.post("/api/jobs")
def create_job(job: JobIn):
    _check_stage_gate(job.project_id, job.shot_id)
    # G10 路由接线：显式 provider > 环境变量 VIDEO_PROVIDER（部署级配置）>
    # provider_routes 路由决策（decide 结果填 provider 并留痕，建 job 后回填 job_id）
    decision = None
    if job.provider:
        provider = job.provider
    elif os.getenv("VIDEO_PROVIDER"):
        provider = os.getenv("VIDEO_PROVIDER")
    else:
        _dur = 0.0
        if job.shot_id is not None:
            _shot = db.get_shot(job.shot_id)
            if _shot is not None:
                _dur = float(_shot["duration_sec"])
        decision = routing.decide(
            job.type, est_credits=_unit_estimate(job.type, job.tier, _dur))
        provider = decision["provider"]
    if provider == "none":
        status, approval, note = "prompt_only", "not_required", "未配置生成provider，仅产出提示词任务单"
    elif provider == "muse":
        # Muse 桥接：Muse 视频生成是智能体在对话里调用的工具，没有对外 API；
        # 后端只出任务/审批/账本，实际生成由 Muse 智能体领取后执行回填（docs/muse-bridge.md）
        status, approval, note = (
            "awaiting_agent", "pending",
            "Muse桥接任务：待审批，审批通过后由Claude智能体领取生成并回填结果")
    else:
        status, approval, note = "pending_approval", "pending", "付费生成待审批，批准前不会调用provider"
    data = job.model_dump()
    data.pop("provider", None)
    duration = 0.0
    if job.shot_id is not None:
        shot = db.get_shot(job.shot_id)
        if shot is not None:
            duration = float(shot["duration_sec"])
    item = db.create_job({
        **data, "provider": provider,
        "status": status, "approval": approval, "note": note,
        "unit_estimate": _unit_estimate(job.type, job.tier, duration),
    })
    if decision is not None:
        item["route_decision"] = db.link_decision_job(decision["id"], item["id"])
    if provider == "muse" and job.project_id is not None and job.type == "video":
        # Muse 生成没有对外单价：estimated 用本地费率预估，actual 留 null 并标注计费口径
        duration = 0.0
        if job.shot_id is not None:
            shot = db.get_shot(job.shot_id)
            if shot is not None:
                duration = float(shot["duration_sec"])
        tier = job.tier if job.tier in RATES else "draft_480p"
        db.add_cost_entries(job.project_id, [{
            "shot_id": job.shot_id,
            "job_id": item["id"],
            "model": "muse-video",
            "tier": tier,
            "resolution": RATES[tier]["resolution"],
            "duration_sec": duration,
            "estimated_credits": round(duration * RATES[tier]["credits_per_sec"], 2),
            "actual_credits": None,
            "billing": "muse_internal_unpriced",
        }])
    return item


@app.get("/api/jobs")
def list_jobs(project_id: Optional[int] = None):
    items = db.list_jobs(project_id)
    return {"items": items, "total": len(items)}


@app.get("/api/jobs/export")
def export_jobs(provider: str = "muse", status: str = "approved"):
    """导出待生成任务清单，供执行方（如 Muse 智能体）领取。默认只导 muse+已审批。"""
    jobs = db.list_jobs_by(provider=provider, status=status)
    items = []
    for job in jobs:
        shot = db.get_shot(job["shot_id"]) if job["shot_id"] is not None else None
        characters = []
        if job["project_id"] is not None:
            # G7：自有已锁定角色 + 引用库角色（锁定版本快照，resolve 已置 locked）
            characters = [
                {"name": c["name"], "reference_image": c["reference_image"],
                 "seed": c["seed"], "ref_slots": c.get("ref_slots", {})}
                for c in db.resolve_storyboard_characters(job["project_id"])
                if c["locked"]
            ]
        items.append({
            "job_id": job["id"],
            "shot_id": job["shot_id"],
            "project_id": job["project_id"],
            "provider": job["provider"],
            "status": job["status"],
            "tier": job["tier"],
            "prompt": job["prompt"] or (shot["prompt"] if shot else ""),
            "type": job["type"],
            "batch_id": job.get("batch_id"),
            "take_no": job.get("take_no", 1),
            "unit_estimate": job.get("unit_estimate"),
            "dialogue": shot["dialogue"] if shot else "",
            "duration_sec": shot["duration_sec"] if shot else None,
            "resolution": "720x1280",
            "character_refs": characters,
        })
    return {"items": items, "total": len(items)}


@app.post("/api/jobs/{job_id}/approve")
def approve_job(job_id: int, body: ApproveIn):
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    if job["status"] not in ("pending_approval", "awaiting_agent"):
        raise HTTPException(409, f"任务当前状态 {job['status']} 不可审批")
    if body.approved:
        # 审批只放行：muse 任务转 approved 等待智能体领取；其他 provider 的真实调用在 v0.3
        return db.update_job(job_id, "approved", "approved")
    return db.update_job(job_id, "rejected", "rejected")


@app.post("/api/jobs/{job_id}/result")
def submit_job_result(job_id: int, body: JobResultIn):
    """Muse 桥接结果回填：置 completed，分镜挂 video_ref。"""
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    if job["provider"] != "muse":
        raise HTTPException(409, "结果回填只适用于 muse 桥接任务")
    if job["status"] != "approved":
        raise HTTPException(409, f"任务当前状态 {job['status']} 不可回填（须先审批通过）")
    updated = db.complete_job(job_id, body.result_file, body.duration_sec, body.note)
    # G6 实际 vs 预估：回填该 job 对应账本条目的 actual。
    # 口径：显式 actual_credits 优先（billing=explicit_actual_credits）；
    # 否则用实测时长 duration_sec（存为 jobs.result_duration_sec）× 该 tier 本地费率
    # 折算，billing=measured_duration_estimate —— 这是时长实测折算值，不是 provider 真实账单。
    # 两者都没有（未传时长）则不回填，actual 保持 null（未回填），绝不编数。
    if body.actual_credits is not None:
        db.backfill_cost_actual(job, body.actual_credits, "explicit_actual_credits")
    elif body.duration_sec is not None:
        tier = job["tier"] if job["tier"] in RATES else "draft_480p"
        measured = round(float(body.duration_sec) * RATES[tier]["credits_per_sec"], 2)
        db.backfill_cost_actual(job, measured, "measured_duration_estimate")
    if job["shot_id"] is not None and job["type"] == "video":
        # G5：回填的视频成为该镜的一个 take 并自动选为正式版（旧 take 保留可改选）
        db.add_take(job["shot_id"], body.result_file, source=f"job:{job_id}")
        takes = db.list_takes(job["shot_id"])
        db.select_take(job["shot_id"], takes[-1]["id"])
    return updated


@app.post("/api/jobs/{job_id}/fail")
def submit_job_fail(job_id: int, body: JobFailIn):
    """Muse 桥接失败回填：置 failed 并写明原因，可经 /retry 回到 approved 再导出。"""
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    if job["provider"] != "muse":
        raise HTTPException(409, "失败回填只适用于 muse 桥接任务")
    if job["status"] not in ("approved", "awaiting_agent"):
        raise HTTPException(409, f"任务当前状态 {job['status']} 不可回填失败")
    return db.fail_job(job_id, body.reason)


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: int):
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    if job["status"] != "failed":
        raise HTTPException(409, f"任务当前状态 {job['status']} 不可重试（仅 failed 可重试）")
    return db.retry_job(job_id)


# ---------- 成本账本 ----------

@app.get("/api/costs/rates")
def cost_rates():
    return {"rates": RATES, "note": "本地预估费率（credits/秒），非provider真实报价"}


@app.get("/api/costs")
def get_costs(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    raw_items = db.list_costs(project_id)
    totals = {tier: 0.0 for tier in RATES}
    for item in raw_items:
        totals[item["tier"]] = round(totals.get(item["tier"], 0.0) + item["estimated_credits"], 2)
    totals["grand_total"] = round(sum(totals[t] for t in RATES), 2)
    # G6 实际 vs 预估：每条补 estimated / actual_or_null / variance_pct。
    # actual 为空 = 未回填：variance 为 null，不拿预估冒充实际。
    items = []
    filled = [i for i in raw_items if i.get("actual_credits") is not None]
    unfilled_count = len(raw_items) - len(filled)
    for item in raw_items:
        est = float(item["estimated_credits"])
        actual = item.get("actual_credits")
        variance = None
        if actual is not None:
            variance = (round((float(actual) - est) / est * 100, 2) if est
                        else (0.0 if float(actual) == 0 else None))
        items.append({**item, "estimated": est, "actual_or_null": actual,
                      "variance_pct": variance,
                      "actual_billing_note": (
                          "measured_duration_estimate=实测时长×本地费率折算，非provider真实账单"
                          if item.get("billing") == "measured_duration_estimate"
                          else ("explicit_actual_credits=回填请求显式传入的实际值"
                                if item.get("billing") == "explicit_actual_credits"
                                else item.get("billing", "")))})
    actual_total = round(sum(float(i["actual_credits"]) for i in filled), 2)
    filled_est_total = round(sum(float(i["estimated_credits"]) for i in filled), 2)
    actual_variance = (round((actual_total - filled_est_total) / filled_est_total * 100, 2)
                       if filled and filled_est_total else None)
    totals["actual_total"] = actual_total
    totals["actual_grand_total"] = actual_total
    totals["actual_estimated_total"] = filled_est_total
    totals["actual_variance_pct"] = actual_variance
    totals["actual_filled_count"] = len(filled)
    totals["actual_unfilled_count"] = unfilled_count
    actual_summary = {
        "filled_count": len(filled), "unfilled_count": unfilled_count,
        "total_count": len(raw_items),
        "actual_coverage": (f"{len(filled)}/{len(raw_items)} 条已回填 actual，"
                            f"{unfilled_count} 条未回填"),
        "actual_total": actual_total,
        "estimated_of_filled": filled_est_total,
        "variance_pct": actual_variance,
        "note": ("actual 合计仅统计已回填条目；未回填条目 actual_or_null 与 variance_pct 为 null。"
                 "billing=measured_duration_estimate 为实测时长折算值，非 provider 真实账单；"
                 "billing=explicit_actual_credits 为回填时显式传入值"),
    }
    # G6 take 统计：discarded = total_takes - selected（未选定的 take 含待选与废弃，
    # 口径即「非正式版 take 数」）；废弃率 = discarded / total_takes（无 take 时为 0.0）。
    shots_for_takes = db.list_shots(project_id)
    all_takes = db.list_takes_for_project(project_id)
    per_shot = []
    for s in shots_for_takes:
        st = [t for t in all_takes if t["shot_id"] == s["id"]]
        sel = sum(1 for t in st if t["selected"])
        per_shot.append({
            "shot_id": s["id"], "shot": s["shot"],
            "total_takes": len(st), "selected": sel,
            "discarded": len(st) - sel,
            "discard_rate": round((len(st) - sel) / len(st), 4) if st else 0.0})
    t_total = sum(p["total_takes"] for p in per_shot)
    t_selected = sum(p["selected"] for p in per_shot)
    t_discarded = t_total - t_selected
    takes_stats = {
        "per_shot": per_shot,
        "totals": {"total_takes": t_total, "selected": t_selected,
                   "discarded": t_discarded,
                   "discard_rate": round(t_discarded / t_total, 4) if t_total else 0.0},
        "note": "discarded=total_takes-selected（未被选为正式版的 take 数，含待选）；废弃率=discarded/total_takes",
    }
    # 废片率：统计纳入 failed/retry 的真实生成尝试（provider=none 的任务单不算尝试）
    jobs = [j for j in db.list_jobs(project_id) if j["provider"] != "none"]
    total_attempts = len(jobs)
    failed_attempts = sum(1 for j in jobs if j["status"] == "failed")
    waste_rate = round(failed_attempts / total_attempts, 4) if total_attempts else 0.0
    shots = db.list_shots(project_id)
    finished_sec = sum(float(s["duration_sec"]) for s in shots if s.get("video_ref"))
    finished_min = finished_sec / 60 if finished_sec else 0.0
    per_min = (round(totals["grand_total"] / finished_min, 2)
               if finished_min > 0 else None)
    return {
        "project_id": project_id, "items": items, "totals": totals,
        "actual_summary": actual_summary,
        "takes": takes_stats,
        "attempts": {"total": total_attempts, "failed": failed_attempts},
        "waste_rate": waste_rate,
        "finished_duration_sec": round(finished_sec, 2),
        "cost_per_finished_minute_incl_waste": per_min,
        "note": "废片率=失败生成尝试/总生成尝试；成品分钟成本（含废片）按账本预估总额/已回填成片时长计算，费率为本地预估非真实报价",
    }


# ---------- G12：阶段进度常驻 + 降级状态 ----------

@app.get("/api/projects/{project_id}/status")
def get_project_status(project_id: int):
    """G12：流水线阶段进度与降级状态，全部由真实数据推导，不编造。

    阶段口径：
    - script：项目已有 episodes 记录
    - assets：项目已有至少 1 个已锁定（locked）角色
    - storyboard：项目已有 shots 记录
    - generation：shots 中 video_ref 非空的镜数 == 总镜数且总镜数 > 0
    - mastering：项目已有 exports 记录
    - distribution：本批未开放，仅标注 available=False，不计入 current_stage

    降级口径：
    - llm：优先取项目 episodes 实际落库的 engine（最近一集），无剧本时取
      当前环境 current_engine()（有 LLM_API_KEY 为 llm，否则 rule）；
      engine != "llm" 即降级。
    - video：取环境变量 VIDEO_PROVIDER（默认 none）；none（仅提示词）或
      muse（桥接、非直连 provider）均视为降级。
    - tts：取 mastering.detect_local_tts() 的真实探测结果；无本地真实
      TTS 引擎即降级（muse 桥接回填不算本地真实 TTS）。
    """
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")

    episodes = db.list_episodes(project_id)
    characters = db.list_characters(project_id)
    shots = db.list_shots(project_id)
    exports = db.list_exports(project_id)

    total_shots = len(shots)
    generated_shots = sum(1 for s in shots if s.get("video_ref"))
    locked_characters = sum(1 for c in characters if c.get("locked"))
    percent = round(generated_shots / total_shots * 100, 1) if total_shots else 0.0

    stages = [
        {"key": "script", "label": "剧本", "done": len(episodes) > 0,
         "available": True,
         "detail": {"episodes": len(episodes)}},
        {"key": "assets", "label": "资产", "done": locked_characters > 0,
         "available": True,
         "detail": {"characters": len(characters),
                    "locked_characters": locked_characters}},
        {"key": "storyboard", "label": "分镜", "done": total_shots > 0,
         "available": True,
         "detail": {"shots": total_shots}},
        {"key": "generation", "label": "生成",
         "done": total_shots > 0 and generated_shots == total_shots,
         "available": True,
         "detail": {"generated_shots": generated_shots,
                    "total_shots": total_shots}},
        {"key": "mastering", "label": "成片", "done": len(exports) > 0,
         "available": True,
         "detail": {"exports": len(exports)}},
        {"key": "distribution", "label": "分发包", "done": False,
         "available": False,
         "detail": {"note": "未开放（本批不含分发）"}},
    ]
    current_stage = next(
        (s["key"] for s in stages if s["available"] and not s["done"]),
        "complete")

    # --- 降级：LLM ---
    if episodes:
        llm_engine = episodes[-1].get("engine") or current_engine()
        llm_source = "episodes"
    else:
        llm_engine = current_engine()
        llm_source = "env"
    llm_degraded = llm_engine != "llm"

    # --- 降级：视频 provider ---
    video_provider = os.getenv("VIDEO_PROVIDER", "none")
    video_degraded = video_provider in ("none", "muse", "")

    # --- 降级：TTS（真实探测） ---
    local_tts = mastering.detect_local_tts()
    tts_available = bool(local_tts.get("available"))
    tts_degraded = not tts_available

    degraded = {
        "llm": {
            "engine": llm_engine,
            "source": llm_source,
            "configured": bool(os.getenv("LLM_API_KEY")),
            "degraded": llm_degraded,
        },
        "video": {
            "provider": video_provider,
            "degraded": video_degraded,
            "note": ("未配置生成 provider，仅产出提示词任务单"
                     if video_provider == "none"
                     else "Muse 桥接生成（非直连 provider，靠智能体回填）"
                     if video_provider == "muse" else f"直连 provider：{video_provider}"),
        },
        "tts": {
            "available": tts_available,
            "engine": local_tts.get("engine"),
            "checked": local_tts.get("checked", []),
            "notes": local_tts.get("notes", []),
            "degraded": tts_degraded,
        },
    }
    is_degraded = llm_degraded or video_degraded or tts_degraded
    fully_degraded = llm_degraded and video_degraded and tts_degraded
    degraded["is_degraded"] = is_degraded
    degraded["fully_degraded"] = fully_degraded

    if is_degraded:
        llm_part = (f"{llm_engine} 剧本" if llm_degraded else "LLM 剧本")
        if video_provider == "none":
            video_part = "无视频生成（仅提示词）"
        elif video_provider == "muse":
            video_part = "Muse 桥接生成"
        else:
            video_part = f"{video_provider} 生成"
        tts_part = ("无配音" if tts_degraded
                    else f"本地配音 {local_tts.get('engine')}")
        prefix = "当前为降级模式" if fully_degraded else "当前为部分降级模式"
        degraded_banner = f"{prefix}：{llm_part} / {video_part} / {tts_part}"
    else:
        degraded_banner = None

    return {
        "project_id": project_id,
        "production_stage": project.get("production_stage", "sample"),
        "stages": stages,
        "current_stage": current_stage,
        "completion": {
            "total_shots": total_shots,
            "generated_shots": generated_shots,
            "percent": percent,
            "episodes": len(episodes),
            "exports": len(exports),
        },
        "degraded": degraded,
        "degraded_banner": degraded_banner,
    }


# ---------- G5：批量生成 + 多 take ----------

class BatchJobsIn(BaseModel):
    project_id: int
    episode: int = 1
    provider: str = "muse"
    tier: str = "draft_480p"
    type: str = "video"


@app.post("/api/jobs/batch")
def create_jobs_batch(body: BatchJobsIn):
    """整集批量建桥接任务：同批共用 batch_id，逐镜带 unit_estimate。"""
    if db.get_project(body.project_id) is None:
        raise HTTPException(404, "项目不存在")
    shots = db.list_shots_by_episode(body.project_id, body.episode)
    if not shots:
        raise HTTPException(400, "该集没有分镜，无法批量建任务")
    for s in shots:
        _check_stage_gate(body.project_id, s["id"])
    batch_id = uuid.uuid4().hex[:12]
    items = []
    for s in shots:
        job = create_job(JobIn(project_id=body.project_id, shot_id=s["id"],
                               type=body.type, tier=body.tier, provider=body.provider))
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET batch_id = ? WHERE id = ?", (batch_id, job["id"]))
        job["batch_id"] = batch_id
        items.append(job)
    return {"batch_id": batch_id, "items": items, "total": len(items)}


class TakeIn(BaseModel):
    video_ref: str
    source: str = "manual"


@app.get("/api/shots/{shot_id}/takes")
def list_takes(shot_id: int):
    if db.get_shot(shot_id) is None:
        raise HTTPException(404, "分镜不存在")
    items = db.list_takes(shot_id)
    return {"items": items, "total": len(items)}


@app.post("/api/shots/{shot_id}/takes")
def add_take(shot_id: int, body: TakeIn):
    if db.get_shot(shot_id) is None:
        raise HTTPException(404, "分镜不存在")
    return db.add_take(shot_id, body.video_ref, body.source)


@app.post("/api/shots/{shot_id}/takes/{take_id}/select")
def select_take(shot_id: int, take_id: int):
    take = db.select_take(shot_id, take_id)
    if take is None:
        raise HTTPException(404, "take 不存在")
    return take


# ---------- G3：生产阶段 ----------

class StageIn(BaseModel):
    stage: str  # sample | full
    note: str = ""


@app.post("/api/projects/{project_id}/stage")
def set_stage(project_id: int, body: StageIn):
    if body.stage not in ("sample", "full"):
        raise HTTPException(400, "stage 只能是 sample 或 full")
    project = db.set_project_stage(project_id, body.stage, body.note)
    if project is None:
        raise HTTPException(404, "项目不存在")
    project["stage_history"] = db.list_stage_history(project_id)
    return project


# ---------- G4：模板起项 ----------

@app.get("/api/templates")
def list_templates():
    items = [{k: t[k] for k in ("id", "name", "genre", "summary")} for t in TEMPLATES]
    return {"items": items, "total": len(items)}


class FromTemplateIn(BaseModel):
    template_id: str
    title: Optional[str] = None


@app.post("/api/projects/from-template")
def create_from_template(body: FromTemplateIn):
    tpl = get_template(body.template_id)
    if tpl is None:
        raise HTTPException(404, "模板不存在")
    project = db.create_project({
        "title": body.title or tpl["name"], "kind": "短剧",
        "genre": tpl["genre"], "episodes": 1, "production_stage": "sample"})
    characters = [db.create_character({**c, "project_id": project["id"]})
                  for c in tpl["characters"]]
    saved = db.save_episodes(project["id"], [tpl["episode1"]], engine="template")
    return {
        "project": project, "characters": characters, "episodes_data": saved,
        "engine": "template", "ai_generated": True,
        "note": "骨架由题材模板生成（template），角色卡为草稿未锁定；首集含开头铺垫场",
    }


# ---------- G1/G2：整集拼接导出 + 分发包 ----------

class ExportIn(BaseModel):
    subtitle_mode: str = "external"  # burn | external | none
    use_tts: bool = True
    distribution: bool = True


def _episode_shots_or_404(project_id: int, episode: int) -> list[dict]:
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    shots = db.list_shots_by_episode(project_id, episode)
    if not shots:
        raise HTTPException(400, "该集没有分镜，无法导出")
    return shots


@app.get("/api/projects/{project_id}/episodes/{episode}/subtitles")
def download_subtitles(project_id: int, episode: int):
    """按分镜台词+时长生成 SRT 并提供下载（同时存到导出目录）。"""
    shots = _episode_shots_or_404(project_id, episode)
    srt = mastering.build_srt(shots)
    out_dir = mastering.export_dir() / f"project-{project_id}" / f"episode-{episode}"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "subtitles.srt"
    path.write_text(srt, encoding="utf-8")
    return FileResponse(str(path), media_type="application/x-subrip",
                        filename=f"p{project_id}-e{episode}.srt")


@app.get("/api/tts/status")
def tts_status():
    """TTS 三路状态：muse 桥接恒可用（靠回填）；本地引擎为实测探测结果。"""
    local = mastering.detect_local_tts()
    return {
        "providers": [
            {"engine": "muse", "available": True,
             "note": "桥接：导出 type=tts 任务，智能体生成音频后回填 result_file"},
            {"engine": local["engine"] or "local", "available": local["available"],
             "checked": local["checked"], "notes": local["notes"]},
            {"engine": "none", "available": True,
             "note": "降级：仅字幕，成片元数据标注 audio=none"},
        ]
    }


@app.post("/api/projects/{project_id}/episodes/{episode}/tts-jobs")
def create_tts_jobs(project_id: int, episode: int):
    """导出该集台词清单为 muse 桥接 TTS 任务（整集批量，type=tts）。"""
    shots = _episode_shots_or_404(project_id, episode)
    batch_id = uuid.uuid4().hex[:12]
    items = []
    characters = {c["name"]: c for c in db.list_characters(project_id)}
    for s in shots:
        speaker, text = mastering.parse_dialogue(s["dialogue"])
        if not text:
            continue
        voice = characters.get(speaker, {}).get("voice", "")
        job = create_job(JobIn(project_id=project_id, shot_id=s["id"], type="tts",
                               provider="muse", prompt=text))
        with db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET batch_id = ?, note = ? WHERE id = ?",
                (batch_id, f"TTS台词清单：{speaker or '旁白'}（音色：{voice or '未指定'}）：{text}",
                 job["id"]))
        job["batch_id"] = batch_id
        job["speaker"] = speaker
        job["text"] = text
        items.append(job)
    return {"batch_id": batch_id, "items": items, "total": len(items),
            "engine": "muse", "note": "TTS 桥接任务：审批后由智能体生成音频并回填"}


def _completed_tts_audio(project_id: int) -> dict[int, str]:
    out = {}
    for j in db.list_jobs(project_id):
        if (j["type"] == "tts" and j["status"] == "completed"
                and j.get("result_file") and Path(j["result_file"]).exists()):
            out[j["shot_id"]] = j["result_file"]
    return out


@app.post("/api/projects/{project_id}/episodes/{episode}/export")
def export_episode(project_id: int, episode: int, body: ExportIn):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    shots = _episode_shots_or_404(project_id, episode)
    # 校验每镜都有可用的 video_ref，缺镜明确报清单，不拼残集
    missing = []
    for s in shots:
        ref = s.get("video_ref")
        if not ref or not Path(ref).exists():
            missing.append({"shot_id": s["id"], "shot": s["shot"],
                            "reason": "无 video_ref" if not ref else "video_ref 文件不存在"})
    if missing:
        raise HTTPException(400, {"message": "缺镜，拒绝拼残集", "missing": missing})
    out_dir = mastering.export_dir() / f"project-{project_id}" / f"episode-{episode}"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 字幕 SRT（存文件；burn/external 时随导出使用）
    srt_text = mastering.build_srt(shots)
    srt_path = out_dir / "subtitles.srt"
    srt_path.write_text(srt_text, encoding="utf-8")

    # 配音：优先已回填的 muse TTS 音频，其次本地引擎，都没有则 audio=none
    audio_files: dict[int, str] = {}
    audio_engine = "none"
    if body.use_tts:
        audio_files = _completed_tts_audio(project_id)
        audio_files = {sid: f for sid, f in audio_files.items()
                       if any(s["id"] == sid for s in shots)}
        if audio_files:
            audio_engine = "muse"
        else:
            local = mastering.detect_local_tts()
            if local["available"]:
                made = {}
                try:
                    for s in shots:
                        _, text = mastering.parse_dialogue(s["dialogue"])
                        if not text:
                            continue
                        f = out_dir / "tts" / f"shot-{s['shot']}.wav"
                        mastering.synthesize_local(text, f)
                        made[s["id"]] = str(f)
                    if made:
                        audio_files, audio_engine = made, local["engine"]
                except RuntimeError:
                    audio_files, audio_engine = {}, "none"
    distinct_refs = {s["video_ref"] for s in shots}
    test_reuse = len(distinct_refs) < len(shots)
    meta = {
        "audio": audio_engine, "audio_engine": audio_engine,
        "subtitle_mode": body.subtitle_mode,
        "test_material_reuse": test_reuse,
        "test_material_note": ("部分镜头复用了同一视频文件作为测试素材，非真实分镜成片"
                               if test_reuse else ""),
        "ai_generated": True,
    }
    result = mastering.assemble_episode(
        shots, out_dir / "final.mp4", audio_files=audio_files,
        srt_path=srt_path if body.subtitle_mode in ("burn", "external") else None,
        subtitle_mode=body.subtitle_mode)
    meta["probe"] = {k: result[k] for k in
                     ("duration_sec", "width", "height", "has_audio", "has_subtitle_stream")}
    record = db.create_export({
        "project_id": project_id, "episode": episode, "kind": "episode",
        "file_path": result["file"],
        "srt_path": str(srt_path) if body.subtitle_mode != "none" else None,
        "duration_sec": result["duration_sec"], "size_bytes": result["size_bytes"],
        "audio_engine": audio_engine, "subtitle_mode": body.subtitle_mode,
        "test_material_reuse": test_reuse, "meta": meta})
    response = {"export": record, "probe": meta["probe"]}
    if body.distribution:
        response["distribution"] = _build_distribution(
            project, episode, shots, record, result, audio_engine, body.subtitle_mode,
            test_reuse, out_dir)
    return response


def _build_distribution(project, episode, shots, export_record, probe_result,
                        audio_engine, subtitle_mode, test_reuse, out_dir) -> dict:
    """G2 分发包：封面帧 + AI 标识 + 平台元数据 JSON（抖音创作者中心预检口径）。"""
    dist_dir = out_dir / "distribution"
    dist_dir.mkdir(parents=True, exist_ok=True)
    final_copy = dist_dir / "final.mp4"
    import shutil as _shutil
    _shutil.copyfile(export_record["file_path"], final_copy)
    cover_path = dist_dir / "cover.jpg"
    cover_status = "extracted_from_first_shot"
    try:
        r = mastering._run(["ffmpeg", "-y", "-v", "error", "-ss", "1",
                            "-i", str(shots[0]["video_ref"]),
                            "-frames:v", "1", str(cover_path)])
        if r.returncode != 0 or not cover_path.exists():
            raise RuntimeError(r.stderr[:200])
    except Exception:  # noqa: BLE001
        cover_status = "placeholder_missing"
        cover_path = dist_dir / "cover.placeholder.txt"
        cover_path.write_text("封面图占位：首镜帧提取失败，发布前须补真实封面图",
                              encoding="utf-8")
    ai_label = "本作品由 AI 生成（AI-generated content）"
    metadata = {
        "platform": "douyin",
        "title": project["title"],
        "genre": project["genre"],
        "kind": project["kind"],
        "episode": episode,
        "episode_count": project["episodes"],
        "duration_sec": probe_result["duration_sec"],
        "resolution": "720x1280",
        "orientation": "vertical",
        "language": "zh-CN",
        "ai_generated": True,
        "ai_label_required": True,
        "ai_label_text": ai_label,
        "audio": audio_engine,
        "subtitle": subtitle_mode,
        "test_material_reuse": test_reuse,
        "cover": cover_path.name,
        "cover_status": cover_status,
        "compliance_checklist": [
            "AI 生成标识：已在元数据声明，发布时须在平台勾选 AI 标识并保留片头标识",
            "素材来源：分镜视频经 Muse 桥接生成并回填，来源记录在 jobs 表",
            "题材分级：发布前按平台分级口径人工确认",
        ],
    }
    meta_path = dist_dir / "metadata.json"
    meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    record = db.create_export({
        "project_id": project["id"], "episode": episode, "kind": "distribution",
        "file_path": str(final_copy), "srt_path": export_record.get("srt_path"),
        "duration_sec": probe_result["duration_sec"],
        "size_bytes": probe_result["size_bytes"], "audio_engine": audio_engine,
        "subtitle_mode": subtitle_mode, "test_material_reuse": test_reuse,
        "meta": metadata})
    return {"export_id": record["id"], "dir": str(dist_dir),
            "metadata": metadata, "metadata_file": str(meta_path)}


# ---------- G16：分发数据回填与 ROI（人工录入 / CSV 导入，非自动抓取） ----------

DATA_ORIGIN = "manual_backfill"
COST_COMPARISON_NOTE = (
    "生产成本为 credits 预估口径，与货币收入不可直接相减，仅并列展示；"
    "ROI 只用货币收入与投放成本计算：ROI = (revenue - ad_cost) / ad_cost")


class DistributionStatIn(BaseModel):
    project_id: int
    episode: Optional[int] = Field(default=None, ge=1)  # 空 = 全剧汇总行
    platform: str
    stat_date: str  # YYYY-MM-DD
    plays: int = Field(default=0, ge=0)
    revenue: float = Field(default=0, ge=0)
    ad_cost: float = Field(default=0, ge=0)


def _validate_stat_date(value: str) -> str:
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").strftime("%Y-%m-%d")
    except (ValueError, AttributeError):
        raise HTTPException(400, f"stat_date 须为 YYYY-MM-DD 日期，收到：{value!r}")


def _distribution_summary(project_id: int) -> dict:
    items = db.list_distribution_stats(project_id)
    total_plays = sum(int(i["plays"]) for i in items)
    total_revenue = round(sum(float(i["revenue"]) for i in items), 2)
    total_ad_cost = round(sum(float(i["ad_cost"]) for i in items), 2)
    roi = (round((total_revenue - total_ad_cost) / total_ad_cost, 4)
           if total_ad_cost > 0 else None)
    # 按剧集分组小计（episode=None 表示全剧行，单独一组）
    groups: dict = {}
    for i in items:
        g = groups.setdefault(i["episode"], {
            "episode": i["episode"], "count": 0, "total_plays": 0,
            "total_revenue": 0.0, "total_ad_cost": 0.0})
        g["count"] += 1
        g["total_plays"] += int(i["plays"])
        g["total_revenue"] = round(g["total_revenue"] + float(i["revenue"]), 2)
        g["total_ad_cost"] = round(g["total_ad_cost"] + float(i["ad_cost"]), 2)
    by_episode = []
    for ep in sorted(groups, key=lambda e: (e is None, e or 0)):
        g = groups[ep]
        g["roi"] = (round((g["total_revenue"] - g["total_ad_cost"]) / g["total_ad_cost"], 4)
                    if g["total_ad_cost"] > 0 else None)
        by_episode.append(g)
    # 生产成本对照：与 GET /api/costs 同口径（账本 estimated_credits 预估总额）
    cost_credits = round(sum(float(c["estimated_credits"])
                             for c in db.list_costs(project_id)), 2)
    return {
        "project_id": project_id,
        "data_origin": DATA_ORIGIN,
        "total_plays": total_plays,
        "total_revenue": total_revenue,
        "total_ad_cost": total_ad_cost,
        "roi": roi,
        "roi_note": ("ROI = (收入 - 投放成本) / 投放成本" if roi is not None else
                     "暂无投放成本（ad_cost 为 0），ROI 无法计算，不编造数值"),
        "by_episode": by_episode,
        "cost_credits": cost_credits,
        "cost_note": COST_COMPARISON_NOTE,
        "note": "数据为人工回填（manual_backfill），非平台自动抓取；" + COST_COMPARISON_NOTE,
    }


@app.post("/api/distribution-stats")
def create_distribution_stat(body: DistributionStatIn):
    if db.get_project(body.project_id) is None:
        raise HTTPException(404, "项目不存在")
    if not body.platform.strip():
        raise HTTPException(400, "platform 不能为空")
    data = body.model_dump()
    data["platform"] = body.platform.strip()
    data["stat_date"] = _validate_stat_date(body.stat_date)
    row = db.create_distribution_stat(data, source="manual")
    return {**row, "data_origin": DATA_ORIGIN}


@app.get("/api/distribution-stats")
def list_distribution_stats(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    items = [{**i, "data_origin": DATA_ORIGIN}
             for i in db.list_distribution_stats(project_id)]
    return {"project_id": project_id, "items": items, "total": len(items),
            "data_origin": DATA_ORIGIN,
            "summary": _distribution_summary(project_id)}


@app.get("/api/distribution-stats/summary")
def distribution_summary(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    return _distribution_summary(project_id)


@app.post("/api/distribution-stats/import")
async def import_distribution_stats(project_id: int, request: Request):
    """CSV 导入：原始 body 为 text/csv（不用 multipart）。

    格式：首行表头 platform,episode,stat_date,plays,revenue,ad_cost
    episode 可空（=全剧）；逐行校验，坏行计入 skipped 明细，不静默吞。
    """
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    body_bytes = await request.body()
    try:
        raw = body_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "CSV body 须为 UTF-8 文本")
    if not raw.strip():
        raise HTTPException(400, "CSV body 为空：请以 text/csv 原始 body 提交，"
                                   "表头 platform,episode,stat_date,plays,revenue,ad_cost")
    reader = csv.DictReader(io.StringIO(raw))
    required = ["platform", "episode", "stat_date", "plays", "revenue", "ad_cost"]
    if reader.fieldnames is None or [f.strip() for f in reader.fieldnames] != required:
        raise HTTPException(400, f"CSV 表头须为 {','.join(required)}，收到：{reader.fieldnames}")
    imported, skipped = [], []
    for lineno, row in enumerate(reader, start=2):
        raw_row = {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
        if all(not v for v in raw_row.values()):
            continue  # 纯空行不计入明细
        try:
            platform = raw_row["platform"]
            if not platform:
                raise ValueError("platform 不能为空")
            episode_raw = raw_row["episode"]
            episode = int(episode_raw) if episode_raw else None
            if episode is not None and episode < 1:
                raise ValueError("episode 须 >= 1 或留空")
            stat_date = datetime.strptime(raw_row["stat_date"], "%Y-%m-%d").strftime("%Y-%m-%d")
            plays = int(raw_row["plays"]) if raw_row["plays"] else 0
            revenue = float(raw_row["revenue"]) if raw_row["revenue"] else 0.0
            ad_cost = float(raw_row["ad_cost"]) if raw_row["ad_cost"] else 0.0
            if plays < 0 or revenue < 0 or ad_cost < 0:
                raise ValueError("plays/revenue/ad_cost 不可为负数")
        except (ValueError, TypeError) as exc:
            skipped.append({"line": lineno, "reason": str(exc), "raw": raw_row})
            continue
        imported.append(db.create_distribution_stat({
            "project_id": project_id, "episode": episode, "platform": platform,
            "stat_date": stat_date, "plays": plays, "revenue": revenue,
            "ad_cost": ad_cost}, source="csv_import"))
    return {"project_id": project_id, "data_origin": DATA_ORIGIN, "source": "csv_import",
            "imported": len(imported), "skipped": len(skipped),
            "imported_items": [{**i, "data_origin": DATA_ORIGIN} for i in imported],
            "skipped_details": skipped,
            "summary": _distribution_summary(project_id)}


@app.delete("/api/distribution-stats/{stat_id}")
def delete_distribution_stat(stat_id: int):
    if db.get_distribution_stat(stat_id) is None:
        raise HTTPException(404, "分发数据记录不存在")
    db.delete_distribution_stat(stat_id)
    return {"deleted": stat_id, "data_origin": DATA_ORIGIN}


@app.get("/api/exports")
def list_exports(project_id: Optional[int] = None):
    items = db.list_exports(project_id)
    return {"items": items, "total": len(items)}


@app.get("/api/exports/{export_id}")
def get_export(export_id: int):
    record = db.get_export(export_id)
    if record is None:
        raise HTTPException(404, "导出记录不存在")
    return record


# ---------- G15：分发定价模拟（纯测算、无状态、不落库、不接支付） ----------

class PricingAssumptions(BaseModel):
    free_to_paid_conversion: float = Field(default=0.05, ge=0, le=1)
    paying_user_arpu: Optional[float] = Field(default=None, ge=0)
    ad_revenue_per_view: float = Field(default=0.0, ge=0)
    conservative_multiplier: float = Field(default=0.5, ge=0)
    neutral_multiplier: float = Field(default=1.0, ge=0)
    optimistic_multiplier: float = Field(default=1.5, ge=0)


class PricingSimulateIn(BaseModel):
    episodes: int = Field(ge=1)
    free_episodes: int = Field(ge=0)
    coin_price_per_episode: float = Field(ge=0)
    # 兑换比：多少金币 = 1 单位货币（如 100 金币 = 1 美元填 100）
    coins_per_currency_unit: float = Field(gt=0)
    currency: str = "USD"
    whole_price: Optional[float] = Field(default=None, ge=0)
    viewers: int = Field(default=0, ge=0)
    template_id: Optional[str] = None
    assumptions: PricingAssumptions = PricingAssumptions()

    @model_validator(mode="after")
    def _check_free_le_episodes(self):
        if self.free_episodes > self.episodes:
            raise ValueError("free_episodes 不能大于 episodes")
        return self


@app.get("/api/pricing/templates")
def pricing_templates():
    return {"items": pricing.get_templates(), "total": len(pricing.get_templates()),
            "note": pricing.TEMPLATE_NOTE}


@app.post("/api/pricing/simulate")
def pricing_simulate(body: PricingSimulateIn):
    """无状态测算：不落库、不接支付；假设值原样回显并附假设说明。"""
    result = pricing.simulate(body.model_dump())
    if body.template_id:
        result["template_id"] = body.template_id
    return result


# ---------- G17：多语言派生线 ----------
# 红线：无 LLM Key 时绝不编造自动翻译。翻译只有两条真路径：
# 1) 桥接任务：建 type=localize / provider=muse / status=prompt_only 的 job，
#    prompt 里带待译清单，外部（Muse 智能体）翻译后经 /import 回填；
# 2) 人工回填：前端/调用方把译文经 /import 逐条填入。
# 回填前每条 line 都是 translated_text=NULL、status=pending，字幕端点在
# 未齐时返回 409，绝不用原文冒充译文。

class LocalizeIn(BaseModel):
    target_lang: str


class LocalizeLineIn(BaseModel):
    line_id: int
    translated_text: str


class LocalizeImportIn(BaseModel):
    lines: list[LocalizeLineIn]


def _norm_lang(target_lang: str) -> str:
    lang = (target_lang or "").strip().lower()
    if not lang:
        raise HTTPException(400, "target_lang 不能为空，请选择目标语言（如 en / ja / ko / es）")
    return lang


def _localized_or_404(project_id: int, episode: int, target_lang: str) -> dict:
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    loc = db.get_localized_episode(project_id, episode, _norm_lang(target_lang))
    if loc is None:
        raise HTTPException(
            404, f"第 {episode} 集尚无 {target_lang} 派生版本，请先发起多语言派生")
    return loc


def _localized_lines_view(loc: dict) -> list[dict]:
    view = []
    for ln in db.list_localized_lines(loc["id"]):
        shot = db.get_shot(ln["shot_id"]) if ln.get("shot_id") is not None else None
        view.append({
            "line_id": ln["id"], "localized_id": ln["localized_id"],
            "shot_id": ln["shot_id"],
            "shot": shot["shot"] if shot else None,
            "episode": shot["episode"] if shot else loc["origin_episode"],
            "line_no": ln["line_no"],
            "source_text": ln["source_text"],
            "translated_text": ln["translated_text"],
            "status": ln["status"],
        })
    return view


def _localized_payload(loc: dict, with_lines: bool = False) -> dict:
    payload = {**loc,
               "translated_count": loc["translated_lines"],
               "pending_count": loc["pending_lines"],
               "note": ("译文只能经桥接任务回填或人工回填；pending 条目尚未翻译，"
                        "不会用原文冒充译文")}
    if with_lines:
        payload["lines"] = _localized_lines_view(loc)
    return payload


@app.post("/api/projects/{project_id}/episodes/{episode}/localize")
def create_localized(project_id: int, episode: int, body: LocalizeIn):
    """建派生集：按该集台词生成 pending lines + 一个 prompt_only 桥接 job。幂等。"""
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    lang = _norm_lang(body.target_lang)
    existing = db.get_localized_episode(project_id, episode, lang)
    if existing is not None:
        return {**_localized_payload(existing, with_lines=True), "created": False}
    shots = db.list_shots_by_episode(project_id, episode)
    dialogue_shots = [s for s in shots if (s.get("dialogue") or "").strip()]
    if not dialogue_shots:
        raise HTTPException(400, "该集没有带台词的分镜，无法派生多语言版本；请先生成分镜")
    loc = db.create_localized_episode(project_id, episode, lang)
    lines = db.add_localized_lines(loc["id"], [
        {"shot_id": s["id"], "line_no": i, "source_text": s["dialogue"].strip()}
        for i, s in enumerate(dialogue_shots, 1)])
    # 桥接 job：prompt_only 清单，prompt 含待译清单摘要（line_id/镜号/原文）
    checklist = "\n".join(
        f"{ln['line_no']}. [line_id={ln['id']} shot_id={ln['shot_id']}] {ln['source_text']}"
        for ln in lines)
    job = db.create_job({
        "project_id": project_id, "shot_id": None, "type": "localize",
        "tier": "draft_480p", "provider": "muse", "status": "prompt_only",
        "approval": "not_required",
        "prompt": (f"多语言派生翻译任务：项目 {project_id} 第 {episode} 集 → {lang}，"
                   f"共 {len(lines)} 条待译台词。译文完成后经 "
                   f"POST /api/projects/{project_id}/episodes/{episode}/localize/{lang}/import "
                   f"按 line_id 回填；回填前不得用原文冒充译文。\n待译清单：\n{checklist}"),
        "note": (f"G17 本地化桥接任务（prompt_only）：第 {episode} 集 → {lang}，"
                 f"待译 {len(lines)} 条；无自动翻译，等待外部翻译后回填"),
    })
    loc = db.set_localized_bridge_job(loc["id"], job["id"])
    return {**_localized_payload(loc, with_lines=True), "created": True,
            "bridge_job": job}


@app.get("/api/projects/{project_id}/episodes/{episode}/localize/{target_lang}/lines")
def get_localized_lines(project_id: int, episode: int, target_lang: str):
    """导出台词清单（line_id/shot/原文/译文/状态），供外部翻译或人工填写。"""
    loc = _localized_or_404(project_id, episode, target_lang)
    items = _localized_lines_view(loc)
    return {"localized_id": loc["id"], "project_id": project_id,
            "origin_episode": loc["origin_episode"], "target_lang": loc["target_lang"],
            "status": loc["status"], "bridge_job_id": loc["bridge_job_id"],
            "items": items, "lines": items, "total": len(items),
            "translated_count": loc["translated_lines"],
            "pending_count": loc["pending_lines"]}


@app.post("/api/projects/{project_id}/episodes/{episode}/localize/{target_lang}/import")
def import_localized_lines(project_id: int, episode: int, target_lang: str,
                           body: LocalizeImportIn):
    """回填译文：逐条置 translated；全齐 → done，部分 → awaiting_import。"""
    loc = _localized_or_404(project_id, episode, target_lang)
    if not body.lines:
        raise HTTPException(400, "没有要回填的译文：lines 不能为空")
    # 先全量校验再落库，避免半批脏数据
    for item in body.lines:
        if not (item.translated_text or "").strip():
            raise HTTPException(
                400, f"line_id={item.line_id} 的译文不能为空：请填写真实译文，"
                     "不要用空值或原文凑数")
        line = db.get_localized_line(item.line_id)
        if line is None or line["localized_id"] != loc["id"]:
            raise HTTPException(
                400, f"line_id={item.line_id} 不属于这个派生版本，请从台词清单重新导出后再回填")
    for item in body.lines:
        db.set_localized_line_translation(item.line_id, item.translated_text.strip())
    refreshed = db.get_localized_by_id(loc["id"])
    new_status = "done" if refreshed["pending_lines"] == 0 else "awaiting_import"
    refreshed = db.update_localized_status(loc["id"], new_status)
    return _localized_payload(refreshed, with_lines=True)


@app.get("/api/projects/{project_id}/episodes/{episode}/localize/{target_lang}/subtitles")
def download_localized_subtitles(project_id: int, episode: int, target_lang: str):
    """派生集齐后用 build_srt 同口径生成目标语言 SRT（译文 + 原时长）；未齐 409。"""
    loc = _localized_or_404(project_id, episode, target_lang)
    if loc["pending_lines"] > 0 or loc["status"] != "done":
        raise HTTPException(
            409, f"译文尚未齐全：还差 {loc['pending_lines']} 条未回填"
                 f"（已译 {loc['translated_lines']}/{loc['total_lines']}），"
                 "齐全后才能生成目标语言字幕；不会用原文凑数")
    shots = db.list_shots_by_episode(project_id, episode)
    by_shot = {ln["shot_id"]: ln for ln in db.list_localized_lines(loc["id"])}
    translated_shots = []
    for s in shots:
        ln = by_shot.get(s["id"])
        translated_shots.append({
            **s, "dialogue": ln["translated_text"] if ln else ""})
    srt = mastering.build_srt(translated_shots)
    out_dir = (mastering.export_dir() / f"project-{project_id}"
               / f"episode-{episode}" / f"localized-{loc['target_lang']}")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "subtitles.srt"
    path.write_text(srt, encoding="utf-8")
    return FileResponse(str(path), media_type="application/x-subrip",
                        filename=f"p{project_id}-e{episode}-{loc['target_lang']}.srt")


@app.get("/api/projects/{project_id}/localized")
def list_localized(project_id: int):
    """派生关联留痕：列全部派生（origin_episode / bridge_job_id / 状态 / 进度）。"""
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    items = [_localized_payload(loc) for loc in db.list_localized_episodes(project_id)]
    return {"project_id": project_id, "items": items, "total": len(items)}


@app.get("/api/exports/{export_id}/download")
def download_export(export_id: int):
    record = db.get_export(export_id)
    if record is None or not record.get("file_path"):
        raise HTTPException(404, "导出记录不存在")
    if not Path(record["file_path"]).exists():
        raise HTTPException(404, "导出文件已不存在")
    return FileResponse(record["file_path"], media_type="video/mp4",
                        filename=Path(record["file_path"]).name)


# ---------- G9：项目目录镜像双轨（SQLite 为准，目录为交换面） ----------

@app.post("/api/projects/{project_id}/mirror/export")
def export_mirror(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    result = mirror.export_project_mirror(project_id)
    result["note"] = "SQLite 为准，本目录为交换面镜像（project.json/script.md/shots.json/assets/exports）"
    return result


@app.get("/api/projects/{project_id}/mirror/verify")
def verify_mirror_api(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    return mirror.verify_mirror(project_id)


@app.post("/api/projects/{project_id}/mirror/import")
def import_mirror(project_id: int):
    """从镜像回读并校验后返回回读摘要。

    只校验 + 摘要，不覆盖 DB：如镜像与 DB 不一致，verify.diffs 会明确
    报告差异，overwritten 恒为 False（覆盖入库不在本功能范围）。
    """
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    root = mirror.project_mirror_dir(project_id)
    try:
        data = mirror.read_project_mirror(root)
    except FileNotFoundError as exc:
        raise HTTPException(404, f"镜像不存在或不完整：{exc}（先调用 mirror/export 导出）")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"镜像解析失败：{exc}")
    verify = mirror.verify_mirror(project_id)
    return {
        "project_id": project_id,
        "dir": str(root),
        "summary": {
            "title": (data["project"] or {}).get("title"),
            "episodes": len(data["episodes"]),
            "shots": len(data["shots"]),
            "characters": len(data["characters"]),
            "exports": len(data["exports"]),
            "exported_at": data["exported_at"],
        },
        "consistent": verify["consistent"],
        "verify": verify,
        "overwritten": False,
        "note": ("回读仅做校验与摘要，未覆盖 DB（SQLite 为准）；"
                 "如镜像与 DB 不一致，差异见 verify.diffs，不静默处理"),
    }


# ---------- G10：provider 可编程路由 ----------

class ProviderRouteIn(BaseModel):
    chain: Optional[list[str]] = None
    cost_cap_credits: Optional[float] = Field(default=None, ge=0)
    clear_cost_cap: bool = False
    enabled: Optional[bool] = None


class DecideIn(BaseModel):
    task_type: str
    est_credits: Optional[float] = Field(default=None, ge=0)


@app.get("/api/provider-routes")
def list_provider_routes():
    items = db.list_provider_routes()
    return {"items": items, "total": len(items),
            "note": "只在现有 provider 集合（rule/muse/none/local/llm）内路由，不接付费供应商"}


@app.get("/api/provider-routes/decisions")
def list_route_decisions(task_type: Optional[str] = None, limit: int = 50):
    items = db.list_route_decisions(task_type=task_type, limit=max(1, min(limit, 200)))
    return {"items": items, "total": len(items)}


@app.put("/api/provider-routes/{task_type}")
def update_provider_route(task_type: str, body: ProviderRouteIn):
    if body.chain is not None:
        valid = routing.valid_providers(task_type)
        unknown = [p for p in body.chain if p not in routing.ALL_PROVIDERS]
        mismatched = [p for p in body.chain
                      if p in routing.ALL_PROVIDERS and p not in valid]
        if unknown:
            raise HTTPException(
                400, f"未知 provider：{unknown}；现有 provider 集合为 "
                     f"{sorted(routing.ALL_PROVIDERS)}，请从中选择")
        if mismatched:
            raise HTTPException(
                400, f"provider {mismatched} 与任务类型 {task_type} 不相符；"
                     f"该任务可用 provider：{sorted(valid)}")
        if not body.chain:
            raise HTTPException(400, "chain 不能为空数组（禁用规则请用 enabled=false）")
    return db.upsert_provider_route(
        task_type, chain=body.chain, cost_cap_credits=body.cost_cap_credits,
        enabled=body.enabled, clear_cost_cap=body.clear_cost_cap)


@app.post("/api/provider-routes/decide")
def decide_provider(body: DecideIn):
    decision = routing.decide(body.task_type, est_credits=body.est_credits)
    return {
        "task_type": body.task_type,
        "provider": decision["chosen_provider"],
        "reason": decision["reason"],
        "decision_id": decision["id"],
        "chain_snapshot": decision["chain_snapshot"],
        "job_id": decision["job_id"],
    }

# ---------- G11：分镜格视图（只读聚合，按集 → 场景分组） ----------

def _grid_shot_out(shot: dict, takes: list[dict]) -> dict:
    """格视图单镜结构：只回真实落库字段，不编造图片/视频。

    video_url 仅在本镜有 video_ref 或已选 take 时给出，指向逐镜播放端点
    /api/shots/{id}/video（文件不存在时该端点 404，前端可降级为占位块）。
    """
    selected = next((t for t in takes if t.get("selected")), None)
    playable_ref = (selected or {}).get("video_ref") or shot.get("video_ref")
    return {
        "id": shot["id"], "shot": shot["shot"], "episode": shot["episode"],
        "scene": shot["scene"], "location": shot.get("location", ""),
        "scale": shot.get("scale", ""), "camera": shot.get("camera", ""),
        "action": shot.get("action", ""), "dialogue": shot.get("dialogue", ""),
        "duration_sec": shot.get("duration_sec"),
        "head_frame_ref": shot.get("head_frame_ref"),
        "tail_frame_ref": shot.get("tail_frame_ref"),
        "video_ref": shot.get("video_ref"),
        "selected_take": ({"id": selected["id"], "take_no": selected["take_no"],
                           "video_ref": selected["video_ref"]} if selected else None),
        "video_url": f"/api/shots/{shot['id']}/video" if playable_ref else None,
        "has_media": bool(playable_ref or shot.get("head_frame_ref")),
    }


@app.get("/api/projects/{project_id}/storyboard/grid")
def storyboard_grid(project_id: int):
    """G11 格视图数据：按集 → 场景分组的 shots 结构。

    同 scene 的连续镜归入同一组（组标题口径：场景号 + location，取组内首镜
    的 location）；组内 shots 按镜号顺序排列，shots[i].tail_frame_ref 与
    shots[i+1].head_frame_ref 即尾帧→首帧衔接点，前端据此打视觉标记。
    项目不存在 404；项目无分镜时返回空 episodes，不报错。
    """
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    shots = db.list_shots(project_id)
    takes_by_shot: dict[int, list[dict]] = {}
    for t in db.list_takes_for_project(project_id):
        takes_by_shot.setdefault(t["shot_id"], []).append(t)

    episodes_out: list[dict] = []
    for ep_no in sorted({s["episode"] for s in shots}):
        ep_shots = sorted((s for s in shots if s["episode"] == ep_no),
                          key=lambda s: s["shot"])
        scenes_out: list[dict] = []
        for s in ep_shots:
            out = _grid_shot_out(s, takes_by_shot.get(s["id"], []))
            if scenes_out and scenes_out[-1]["scene"] == s["scene"]:
                scenes_out[-1]["shots"].append(out)
            else:
                scenes_out.append({
                    "scene": s["scene"],
                    "location": s.get("location", ""),
                    "title": f"场景{s['scene']} · {s.get('location', '') or '未标注地点'}",
                    "shots": [out],
                })
        for g in scenes_out:
            g["shot_count"] = len(g["shots"])
            g["total_duration_sec"] = round(
                sum(float(x["duration_sec"] or 0) for x in g["shots"]), 2)
        episodes_out.append({
            "episode": ep_no, "scenes": scenes_out,
            "total_shots": len(ep_shots),
            "total_duration_sec": round(
                sum(float(s["duration_sec"] or 0) for s in ep_shots), 2),
        })
    return {"project_id": project_id, "episodes": episodes_out,
            "total_episodes": len(episodes_out),
            "total_shots": len(shots)}


@app.get("/api/shots/{shot_id}/video")
def download_shot_video(shot_id: int):
    """逐镜播放：优先已选 take 的 video_ref，回退 shots.video_ref。

    供 G13 放映室逐镜模式与 G11 格视图使用；ref 不是本地已存在文件时 404，
    不编造内容。
    """
    shot = db.get_shot(shot_id)
    if shot is None:
        raise HTTPException(404, "分镜不存在")
    selected = next((t for t in db.list_takes(shot_id) if t.get("selected")), None)
    ref = (selected or {}).get("video_ref") or shot.get("video_ref")
    if not ref or not Path(ref).exists():
        raise HTTPException(404, "该镜暂无可播放的视频文件")
    return FileResponse(ref, media_type="video/mp4",
                        filename=Path(ref).name)


# ---------- G13：放映室（只读聚合） ----------

@app.get("/api/projects/{project_id}/screening")
def screening(project_id: int):
    """G13 放映室聚合：按集返回可播清单，全部来自真实落库数据。

    每集口径：
    - 有 kind='episode' 的成片导出记录（取最新一条）→ mode='final'，
      items 只含成片一项，video_url 沿用 /api/exports/{id}/download。
    - 否则回退逐镜：mode='shots'，items 为该集各镜中「已选 take 的
      video_ref 优先，其次 shots.video_ref」的清单，video_url 指向
      /api/shots/{shot_id}/video。
    - 两者都没有 → mode='empty'，items=[] 并带友好说明 message，不 500。
    subtitles_url 指向已有字幕端点（该集有分镜时才给，否则为 null）。
    项目不存在 404；项目无任何集/分镜/导出时 episodes=[] + 顶层 message。
    """
    if db.get_project(project_id) is None:
        raise HTTPException(404, "项目不存在")
    all_shots = db.list_shots(project_id)
    all_exports = db.list_exports(project_id)
    episode_rows = db.list_episodes(project_id)
    takes_by_shot: dict[int, list[dict]] = {}
    for t in db.list_takes_for_project(project_id):
        takes_by_shot.setdefault(t["shot_id"], []).append(t)

    episode_numbers = sorted(
        {r["episode"] for r in episode_rows}
        | {s["episode"] for s in all_shots}
        | {e["episode"] for e in all_exports})
    episodes_out: list[dict] = []
    playable_episodes = 0
    for ep_no in episode_numbers:
        ep_shots = sorted((s for s in all_shots if s["episode"] == ep_no),
                          key=lambda s: s["shot"])
        subtitles_url = (
            f"/api/projects/{project_id}/episodes/{ep_no}/subtitles"
            if ep_shots else None)
        ep_exports = [e for e in all_exports
                      if e["episode"] == ep_no and e.get("kind") == "episode"
                      and e.get("file_path")]
        if ep_exports:
            rec = ep_exports[-1]  # list_exports 按 id 升序，最新一条在最后
            items = [{
                "type": "final", "export_id": rec["id"],
                "video_url": f"/api/exports/{rec['id']}/download",
                "file_path": rec.get("file_path"),
                "duration_sec": rec.get("duration_sec"),
                "audio_engine": rec.get("audio_engine"),
                "subtitle_mode": rec.get("subtitle_mode"),
            }]
            mode, message = "final", None
        else:
            items = []
            for s in ep_shots:
                selected = next(
                    (t for t in takes_by_shot.get(s["id"], [])
                     if t.get("selected")), None)
                if selected:
                    ref, source, take_id = selected["video_ref"], "selected_take", selected["id"]
                elif s.get("video_ref"):
                    ref, source, take_id = s["video_ref"], "video_ref", None
                else:
                    continue
                items.append({
                    "type": "shot", "shot_id": s["id"], "shot": s["shot"],
                    "scene": s["scene"], "location": s.get("location", ""),
                    "dialogue": s.get("dialogue", ""),
                    "duration_sec": s.get("duration_sec"),
                    "video_ref": ref, "source": source, "take_id": take_id,
                    "video_url": f"/api/shots/{s['id']}/video",
                })
            if items:
                mode, message = "shots", None
            else:
                mode = "empty"
                message = ("本集暂无可播放内容：还没有导出成片，"
                           "也没有已生成并回填的分镜视频。")
        if items:
            playable_episodes += 1
        episodes_out.append({
            "episode": ep_no, "mode": mode, "items": items,
            "item_count": len(items),
            "total_duration_sec": round(
                sum(float(i["duration_sec"] or 0) for i in items), 2),
            "subtitles_url": subtitles_url,
            "message": message,
        })
    top_message = None
    if playable_episodes == 0:
        top_message = ("放映室暂无可播放内容：先在分镜区生成并回填视频，"
                       "或导出整集成片后再来放映。")
    return {"project_id": project_id, "episodes": episodes_out,
            "total_episodes": len(episodes_out),
            "playable_episodes": playable_episodes,
            "message": top_message}
