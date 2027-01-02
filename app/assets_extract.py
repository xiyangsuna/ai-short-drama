"""G8 场景/道具规则提取（engine=rule，确定性规则，非 LLM 提取）。

规则：
- 场景：取每场 scene 的 location（地点标题）为场景名，按名去重；
  description 由该地点的场次动作拼成「{location}：{action}」。
- 道具：在每场的 action + lines/dialogue 文本里匹配 PROP_KEYWORDS
  道具关键词表，命中即产出一个道具（按名去重），description 记录
  首次出现的场次上下文「道具「{kw}」出现于{location}：{action}」。
- 提取结果一律 candidate 状态，须人工确认（confirm）后才注入分镜。
"""

from __future__ import annotations

PROP_KEYWORDS = [
    "录音笔", "U盘", "手机", "电话", "文件", "合同", "钥匙", "汽车", "车",
    "戒指", "项链", "照片", "信封", "电脑", "手提包", "公文包", "包",
    "雨伞", "酒杯", "名片", "证据", "支票", "手表", "眼镜", "股权书",
    "印章", "银行卡", "现金", "礼盒", "鲜花",
]


def _scene_texts(scene: dict) -> list[str]:
    texts = [str(scene.get("action", "") or "")]
    lines = scene.get("lines")
    if lines:
        texts.extend(str(x) for x in lines)
    if scene.get("dialogue"):
        texts.append(str(scene["dialogue"]))
    return [t for t in texts if t.strip()]


def extract_assets(episodes: list[dict]) -> tuple[list[dict], list[dict]]:
    """从 episodes 的 scenes 文本规则提取 (scenes, props)，均按名去重。"""
    scenes_by_name: dict[str, dict] = {}
    props_by_name: dict[str, dict] = {}
    for ep in episodes:
        for scene in ep.get("scenes", []) or []:
            location = str(scene.get("location", "") or "").strip()
            action = str(scene.get("action", "") or "").strip()
            if location and location not in scenes_by_name:
                desc = f"{location}：{action}" if action else location
                scenes_by_name[location] = {
                    "name": location, "description": desc,
                    "ref_image": "", "status": "candidate"}
            for text in _scene_texts(scene):
                for kw in PROP_KEYWORDS:
                    if kw == "车" and "汽车" in text:
                        continue  # 「汽车」已作为更具体的道具名，避免重复产出「车」
                    if kw in text and kw not in props_by_name:
                        where = location or "未标注地点"
                        props_by_name[kw] = {
                            "name": kw,
                            "description": f"道具「{kw}」出现于{where}：{text}",
                            "ref_image": "", "status": "candidate"}
    return list(scenes_by_name.values()), list(props_by_name.values())
