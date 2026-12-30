"""剧本生成双轨（v0.2）：LLM 真接入 + rule 模板降级。

- 有 LLM_API_KEY 时走 OpenAI 兼容接口（LLM_BASE_URL / LLM_MODEL 可配），
  要求模型返回结构化 JSON；解析失败或调用失败时诚实降级为 rule，
  并在 note 里写明原因，engine 字段如实标注实际使用的引擎。
- 无 Key 时直接 rule 模板，engine="rule"。
- 两种引擎产出的剧本都标注 ai_generated=True。
"""

from __future__ import annotations

import json
import os

import httpx


def current_engine() -> str:
    return "llm" if os.getenv("LLM_API_KEY") else "rule"


def rule_generate(title: str, genre: str, episodes: int, characters: list[dict]) -> dict:
    hero = characters[0]["name"] if characters else "主角"
    rival = characters[1]["name"] if len(characters) > 1 else "反派"
    eps = []
    for i in range(1, episodes + 1):
        eps.append(
            {
                "episode": i,
                "hook": f"第{i}集开场3秒：{hero}被当众羞辱，镜头特写攥紧的拳头",
                "conflict": f"{genre}核心冲突升级，{rival}步步紧逼",
                "twist": f"{hero}亮出隐藏身份/关键证据，局势反转",
                "ending_hook": "结尾钩子：更大的对手出现，黑屏字幕「未完待续」",
                "scenes": [
                    {
                        "scene": 1,
                        "location": "公司大厅",
                        "action": f"{hero}入场被拦下",
                        "lines": [f"{rival}：你也配进来？", f"{hero}：我是来开会的。"],
                    },
                    {
                        "scene": 2,
                        "location": "会议室",
                        "action": f"{hero}走到主位前",
                        "lines": [f"{hero}：从今天起，这里我说了算。", f"{rival}：这不可能！"],
                    },
                    {
                        "scene": 3,
                        "location": "会议室",
                        "action": f"{hero}转身看向门口",
                        "lines": [f"{hero}：真正的大股东，还在路上。"],
                    },
                ],
            }
        )
    return {"title": title, "engine": "rule", "ai_generated": True, "episodes": eps}


_SYSTEM_PROMPT = (
    "你是短剧编剧。按用户给的标题/题材/集数输出严格 JSON，不要输出 JSON 以外的文字。"
    "结构：{\"episodes\":[{\"episode\":1,\"hook\":\"\",\"conflict\":\"\",\"twist\":\"\","
    "\"ending_hook\":\"\",\"scenes\":[{\"scene\":1,\"location\":\"\",\"action\":\"只写一个动作\","
    "\"lines\":[\"角色名：一句台词\"]}]}]}。"
    "每场 lines 中每条台词最多2句；竖屏短剧，节奏快、钩子密。"
)


def llm_generate(title: str, genre: str, episodes: int, characters: list[dict]) -> dict:
    """调用 OpenAI 兼容接口生成剧本；失败抛异常，由调用方降级。"""
    base = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    char_text = "；".join(
        f"{c.get('name', '')}：{c.get('appearance', '')}，{c.get('costume', '')}"
        for c in characters
    ) or "主角、反派各一名"
    resp = httpx.post(
        f"{base}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": f"标题：{title}；题材：{genre}；集数：{episodes}；角色：{char_text}"},
            ],
            "response_format": {"type": "json_object"},
        },
        timeout=60,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    data = json.loads(content)
    eps = data["episodes"]
    if not isinstance(eps, list) or not eps:
        raise ValueError("LLM 返回的 episodes 为空或格式不对")
    return {"title": title, "engine": "llm", "ai_generated": True, "episodes": eps}


def generate(title: str, genre: str, episodes: int, characters: list[dict]) -> dict:
    """双轨入口：有 Key 先走 LLM，任何失败都诚实降级 rule 并标注。"""
    if os.getenv("LLM_API_KEY"):
        try:
            return llm_generate(title, genre, episodes, characters)
        except Exception as exc:  # noqa: BLE001 - 降级原因要如实回传
            result = rule_generate(title, genre, episodes, characters)
            result["note"] = f"LLM 调用失败，已降级 rule 模板：{type(exc).__name__}"
            return result
    result = rule_generate(title, genre, episodes, characters)
    result["note"] = "未配置 LLM_API_KEY，使用 rule 模板降级（非真实 LLM 生成）"
    return result
