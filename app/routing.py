"""G10：provider 可编程路由。

按 provider_routes 表的规则为任务类型选 provider：
- 规则禁用（enabled=False）→ 降级 none；
- 预估成本 est_credits 超过规则 cost_cap_credits → 逐个跳过 chain 内的
  provider（上限是整条规则的成本闸门），最终降级 none；
- 否则取 chain 顺序中第一个 provider；
- 无规则的 task_type → 降级 none。
每次决策都落 route_decisions 留痕（含 chain 快照与理由）。
只在现有 provider 集合内路由，绝不新增真实外呼、不接付费供应商。
"""

from __future__ import annotations

from typing import Optional

from app import db

# 现有 provider 全集（与 jobs.provider / scripts engine / mastering TTS engine 对齐）
ALL_PROVIDERS = {"rule", "muse", "none", "local", "llm"}

# 各任务类型相符的 provider 子集（PUT 校验用）
TASK_PROVIDERS = {
    "script": {"llm", "rule"},
    "video": {"muse", "none"},
    "tts": {"local", "muse", "none"},
}


def valid_providers(task_type: str) -> set:
    return TASK_PROVIDERS.get(task_type, ALL_PROVIDERS)


def decide(task_type: str, est_credits: Optional[float] = None,
           job_id: Optional[int] = None) -> dict:
    """按路由规则决策并留痕，返回 decision dict（含 id/provider/reason）。"""
    route = db.get_provider_route(task_type)
    if route is None:
        provider = "none"
        reason = (f"未配置任务类型 {task_type} 的路由规则，降级为 none"
                  "（仅产出任务单，不调用任何 provider）")
        chain: list = []
    elif not route["enabled"]:
        provider = "none"
        reason = f"任务类型 {task_type} 的路由规则已禁用，降级为 none"
        chain = route["chain"]
    else:
        chain = route["chain"]
        cap = route.get("cost_cap_credits")
        provider = None
        skipped = []
        for cand in chain:
            if (cap is not None and est_credits is not None
                    and float(est_credits) > float(cap)):
                skipped.append(cand)
                continue
            provider = cand
            break
        if provider is None:
            provider = "none"
            if skipped:
                reason = (f"预估成本 {est_credits} credits 超过路由成本上限 "
                          f"{cap} credits，跳过 {skipped} 后降级为 none")
            else:
                reason = f"任务类型 {task_type} 的路由 chain 为空，降级为 none"
        else:
            reason = (f"按路由 chain {chain} 顺序命中 {provider}"
                      + (f"（预估 {est_credits} credits，未超过上限 {cap}）"
                         if cap is not None and est_credits is not None else ""))
    decision = db.add_route_decision(task_type, provider, reason, chain, job_id)
    decision["provider"] = provider
    return decision
