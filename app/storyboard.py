"""分镜拆解与成本定价（v0.2 核心逻辑）。

拆镜规则（设计方案第 3 节）：
- 剧本场景 → 按台词轮次切镜；每镜台词 ≤2 句。
- 每镜只允许 1 个动作、1 个运镜；时长 4–15 秒（按台词字数估算并钳制）。
- 角色描述从已锁定角色卡拼入提示词，角色标签（姓名）全程固定、不用代称。
- 相邻同场镜头自动生成首/尾帧衔接字段（head_frame_ref / tail_frame_ref）。
- 成片口径全链路统一竖屏 720x1280（9:16）。

成本定价：两段式——480p 草稿先确认，同 seed 再升成片 720p。
费率是本地预估常量（credits/秒），不是任何 provider 的真实报价；
真实报价以接入 provider 后的实测为准。
"""

from __future__ import annotations

import re

RESOLUTION = "720x1280"

# tier -> (分辨率, credits/秒) —— 本地预估费率，非真实报价
RATES = {
    "draft_480p": {"resolution": "480x854", "credits_per_sec": 2.0, "model": "video-default"},
    "final_720p": {"resolution": "720x1280", "credits_per_sec": 6.0, "model": "video-default"},
    "final_1080p": {"resolution": "1080x1920", "credits_per_sec": 10.0, "model": "video-default"},
}

CAMERAS = ["推镜", "固定", "跟拍", "摇镜", "拉镜", "移镜"]
SCALES = ["特写", "近景", "中景", "全景"]
_CAMERA_KEYWORDS = ["推", "拉", "摇", "移", "跟", "环绕", "升降", "固定"]
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])")


def split_sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]


def count_sentences(text: str) -> int:
    return len(split_sentences(text))


def estimate_duration(dialogue: str) -> float:
    """按台词字数估算时长并钳制到 4–15 秒：无台词动作镜 4 秒起。"""
    chars = len(dialogue.strip())
    return float(min(15, max(4, round(3 + chars / 6))))


def validate_shot(shot: dict) -> list[str]:
    """四项校验，返回 violations 列表（空 = 合格）。"""
    violations: list[str] = []
    duration = float(shot.get("duration_sec", 0))
    if duration < 4 or duration > 15:
        violations.append("duration_out_of_range:时长须在4-15秒")
    if count_sentences(shot.get("dialogue", "")) > 2:
        violations.append("too_many_dialogue_sentences:每镜台词≤2句")
    action = shot.get("action", "")
    if any(mark in action for mark in ("；", ";", "同时", "然后再")):
        violations.append("multiple_actions:每镜只允许1个动作")
    camera = shot.get("camera", "")
    hits = [k for k in _CAMERA_KEYWORDS if k in camera]
    if len(hits) != 1:
        violations.append("multiple_camera_moves:每镜只允许1个运镜")
    return violations


def estimate_cost(duration_sec: float, tier: str) -> float:
    return round(float(duration_sec) * RATES[tier]["credits_per_sec"], 2)


def cost_entries_for_shot(shot_db_id, duration_sec: float) -> list[dict]:
    """每镜生成草稿/成片两档账本条目。"""
    return [
        {
            "shot_id": shot_db_id,
            "model": RATES[tier]["model"],
            "tier": tier,
            "resolution": RATES[tier]["resolution"],
            "duration_sec": duration_sec,
            "estimated_credits": estimate_cost(duration_sec, tier),
        }
        for tier in ("draft_480p", "final_720p")
    ]


def select_ref_slot(scale: str, character: dict) -> str | None:
    """G7 按景别选参考图槽位（明确规则）：

    - 特写/近景（面部信息为主）：expression（表情）→ portrait（定妆照）
    - 全景（全身/站位为主）：three_view（三视图）→ portrait
    - 中景及其他：portrait（定妆照）→ three_view
    槽位缺失时回退到旧字段 reference_image（记为 portrait 槽位）；
    全部缺失返回 None（不注入参考图）。
    """
    slots = dict(character.get("ref_slots") or {})
    if character.get("reference_image") and not slots.get("portrait"):
        slots["portrait"] = character["reference_image"]
    if scale in ("特写", "近景"):
        order = ("expression", "portrait", "three_view", "outfit")
    elif scale == "全景":
        order = ("three_view", "portrait", "expression", "outfit")
    else:  # 中景及其他
        order = ("portrait", "three_view", "expression", "outfit")
    for slot in order:
        if slots.get(slot):
            return slot
    return None


def _character_desc(characters: list[dict], scale: str = "中景") -> str:
    parts = []
    for c in characters:
        desc = f"{c['name']}：{c.get('appearance', '')}，{c.get('costume', '')}"
        if c.get("seed") is not None:
            desc += f"，seed={c['seed']}"
        slot = select_ref_slot(scale, c)
        if slot:
            slots = dict(c.get("ref_slots") or {})
            ref = slots.get(slot) or c.get("reference_image", "")
            desc += f"，参考图[{slot}]={ref}"
        parts.append(desc)
    return "；".join(parts)


def asset_prompt_segment(kind: str, asset: dict) -> str:
    """G8 已确认场景/道具注入 prompt 的固定格式（测试可断言）。

    kind="scene" → 「[场景资产] {name}：{description}」
    kind="prop"  → 「[道具资产] {name}：{description}」
    """
    label = "场景资产" if kind == "scene" else "道具资产"
    return f"[{label}] {asset.get('name', '')}：{asset.get('description', '')}"


def _dialogue_turns(scene: dict) -> list[str]:
    """把一场戏的台词拆成轮次：优先按显式 lines，其次按换行，最后整段。"""
    lines = scene.get("lines")
    if lines:
        return [str(x).strip() for x in lines if str(x).strip()]
    dialogue = str(scene.get("dialogue", "")).strip()
    if not dialogue:
        return []
    turns = [t.strip() for t in dialogue.split("\n") if t.strip()]
    return turns if len(turns) > 1 else [dialogue]


def _chunk_turn(turn: str) -> list[str]:
    """单个轮次若超过 2 句，按句切成 ≤2 句的镜内台词块。"""
    sentences = split_sentences(turn)
    if len(sentences) <= 2:
        return [turn]
    return ["".join(sentences[i:i + 2]) for i in range(0, len(sentences), 2)]


def build_shots(episodes: list[dict], characters: list[dict]) -> list[dict]:
    """把剧本（集→场→台词轮次）拆成镜头列表。

    characters 应为已锁定角色卡；只有锁定角色的描述会注入提示词，
    未锁定角色不注入（避免未定稿设定污染分镜）。
    """
    locked = [c for c in characters if c.get("locked")]
    shots: list[dict] = []
    n = 0
    for ep in episodes:
        for scene in ep.get("scenes", []):
            turns: list[str] = []
            for turn in _dialogue_turns(scene):
                turns.extend(_chunk_turn(turn))
            if not turns:
                turns = [""]
            for turn in turns:
                n += 1
                camera = CAMERAS[(n - 1) % len(CAMERAS)]
                scale = SCALES[(n - 1) % len(SCALES)]
                duration = estimate_duration(turn)
                # G7：按本镜景别为每个锁定角色选槽位，prompt 与 ref_slot(s) 同步记录
                char_desc = _character_desc(locked, scale)
                ref_slots_map = {}
                for c in locked:
                    slot = select_ref_slot(scale, c)
                    if slot:
                        ref_slots_map[c["name"]] = slot
                prompt_parts = [scene.get("location", ""), scale, camera]
                if char_desc:
                    prompt_parts.append(char_desc)
                if scene.get("action"):
                    prompt_parts.append(scene["action"])
                prompt_parts.append("竖屏9:16，720x1280")
                shot = {
                    "episode": ep.get("episode", 1),
                    "shot": n,
                    "scene": scene.get("scene", 1),
                    "location": scene.get("location", ""),
                    "scale": scale,
                    "camera": camera,
                    "action": scene.get("action", ""),
                    "dialogue": turn,
                    "duration_sec": duration,
                    "prompt": "，".join(p for p in prompt_parts if p),
                    "ref_slot": (next(iter(ref_slots_map.values()))
                                 if ref_slots_map else None),
                    "ref_slots": ref_slots_map,
                    "scene_asset_id": None,
                    "prop_ids": [],
                    "resolution": RESOLUTION,
                    "head_frame_ref": None,
                    "tail_frame_ref": None,
                }
                shot["violations"] = validate_shot(shot)
                shots.append(shot)
    # 相邻同场（同集同场）镜头生成首尾帧衔接
    for i, shot in enumerate(shots):
        if i + 1 < len(shots):
            nxt = shots[i + 1]
            if (nxt["episode"], nxt["scene"]) == (shot["episode"], shot["scene"]):
                shot["tail_frame_ref"] = f"shot-{nxt['shot']}:first_frame"
                nxt["head_frame_ref"] = f"shot-{shot['shot']}:tail_frame"
    return shots
