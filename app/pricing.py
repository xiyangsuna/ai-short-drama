"""G15 分发定价模拟器（纯测算，无状态，不落库，不接支付/金币系统本体）。

公式口径：
- 付费墙位置 paywall_position = free_episodes + 1（免费集看完后下一集开始付费）；
  free_episodes == episodes 时无付费墙，paywall_position = None。
- 付费集数 paid_episodes = episodes - free_episodes。
- 单集实际货币价 per_episode_currency_price =
    coin_price_per_episode / coins_per_currency_unit
  （coins_per_currency_unit = 多少金币兑换 1 单位货币，如 100 金币 = 1 美元则填 100）。
- 整剧全单集购买总价 episode_purchase_total = paid_episodes * 单集货币价。
- 整剧打包价 whole_price 由输入可选给出，与 episode_purchase_total 对比，
  cheaper_option / saving 给出更便宜口径与差额。
- 收入模拟（全部基于输入假设，不是平台真实数据）：
    有效转化率 = free_to_paid_conversion * 分档倍数（倍数来自输入假设）
    模拟付费人数 paying_users = viewers * 有效转化率（四舍五入，转化率封顶 1.0）
    单付费用户收入 = paying_user_arpu（输入了则用它）
                     否则 = episode_purchase_total（按单集逐集购买口径）
    付费收入 paid_revenue = paying_users * 单付费用户收入
    广告收入 ad_revenue = viewers * ad_revenue_per_view（每观看人次广告收入假设）
    总收入 total_revenue = paid_revenue + ad_revenue
  单集价为 0（如红果免费+广告模板）且未给 paying_user_arpu 时，
  单付费用户收入为 0，付费收入为 0，只算广告口径。
- 分档：保守/中性/乐观三档，倍数取自 assumptions 的
  conservative_multiplier / neutral_multiplier / optimistic_multiplier。
"""

from __future__ import annotations

ASSUMPTION_NOTE = "以下为假设值，非平台真实数据"
TEMPLATE_NOTE = "模板值为公开口径参考，可修改，非平台真实数据"

# 模板数值只来自差距清单 G15 原文（platform-research/gap-list.md）：
# ReelShort 免费 5–15 集、约 60 coins/集、整剧 $10–$19 锚；
# DramaBox 约 50 coins/集；红果免费+广告（单集价 0）。
# 免费集数/整剧价取区间中点作为可改默认值，并在 note 里明示区间。
TEMPLATES = [
    {
        "id": "reelshort",
        "name": "ReelShort（付费墙+金币）",
        "source_note": "公开口径参考：免费约 5–15 集、约 60 coins/集、整剧 $10–$19 锚；"
                       "下方免费集数取中点 10、整剧价取中点 14.5，可修改",
        "values": {
            "free_episodes": 10,
            "coin_price_per_episode": 60,
            "whole_price": 14.5,
            "currency": "USD",
        },
    },
    {
        "id": "dramabox",
        "name": "DramaBox（金币）",
        "source_note": "公开口径参考：约 50 coins/集；免费集数/整剧价无公开口径，保留当前输入，可修改",
        "values": {
            "coin_price_per_episode": 50,
            "currency": "USD",
        },
    },
    {
        "id": "hongguo_free_ad",
        "name": "红果（免费+广告）",
        "source_note": "公开口径参考：免费+广告模式，单集价 0，收入走广告假设参数 "
                       "ad_revenue_per_view（假设值，可修改）；免费集数请设为总集数（全免费）",
        "values": {
            "coin_price_per_episode": 0,
            "whole_price": None,
            "currency": "CNY",
        },
    },
]


def get_templates() -> list[dict]:
    return TEMPLATES


def simulate(data: dict) -> dict:
    """纯函数测算：data 为已校验的输入 dict，返回测算结果 dict（不落库）。"""
    episodes = int(data["episodes"])
    free_episodes = int(data["free_episodes"])
    coin_price = float(data["coin_price_per_episode"])
    coins_per_unit = float(data["coins_per_currency_unit"])
    whole_price = data.get("whole_price")
    whole_price = float(whole_price) if whole_price is not None else None
    viewers = int(data.get("viewers") or 0)
    assumptions = dict(data.get("assumptions") or {})

    conversion = float(assumptions.get("free_to_paid_conversion", 0.0))
    arpu = assumptions.get("paying_user_arpu")
    arpu = float(arpu) if arpu is not None else None
    ad_per_view = float(assumptions.get("ad_revenue_per_view", 0.0))
    multipliers = {
        "conservative": float(assumptions.get("conservative_multiplier", 0.5)),
        "neutral": float(assumptions.get("neutral_multiplier", 1.0)),
        "optimistic": float(assumptions.get("optimistic_multiplier", 1.5)),
    }

    paid_episodes = episodes - free_episodes
    paywall_position = free_episodes + 1 if free_episodes < episodes else None
    per_episode_price = round(coin_price / coins_per_unit, 6) if coins_per_unit else 0.0
    episode_total = round(paid_episodes * per_episode_price, 4)

    if whole_price is None:
        comparison = {
            "episode_purchase_total": episode_total,
            "whole_price": None,
            "cheaper_option": None,
            "saving": None,
            "note": "未提供整剧打包价 whole_price，无法对比",
        }
    else:
        if episode_total < whole_price:
            cheaper, saving = "per_episode", round(whole_price - episode_total, 4)
        elif whole_price < episode_total:
            cheaper, saving = "whole_series", round(episode_total - whole_price, 4)
        else:
            cheaper, saving = "equal", 0.0
        comparison = {
            "episode_purchase_total": episode_total,
            "whole_price": whole_price,
            "cheaper_option": cheaper,
            "saving": saving,
            "note": "cheaper_option: per_episode=逐集购买更便宜 / whole_series=整剧打包更便宜 / equal=相等",
        }

    # 单付费用户收入口径：优先输入的 paying_user_arpu，否则逐集购买总价
    per_paying_user = arpu if arpu is not None else episode_total

    scenarios = []
    for tier, mult in multipliers.items():
        effective = min(1.0, conversion * mult)
        paying_users = int(round(viewers * effective))
        paid_revenue = round(paying_users * per_paying_user, 4)
        ad_revenue = round(viewers * ad_per_view, 4)
        scenarios.append({
            "tier": tier,
            "multiplier": mult,
            "effective_conversion": round(effective, 6),
            "paying_users": paying_users,
            "paid_revenue": paid_revenue,
            "ad_revenue": ad_revenue,
            "total_revenue": round(paid_revenue + ad_revenue, 4),
        })

    echoed_assumptions = {
        "free_to_paid_conversion": conversion,
        "paying_user_arpu": arpu,
        "ad_revenue_per_view": ad_per_view,
        "conservative_multiplier": multipliers["conservative"],
        "neutral_multiplier": multipliers["neutral"],
        "optimistic_multiplier": multipliers["optimistic"],
    }
    return {
        "episodes": episodes,
        "free_episodes": free_episodes,
        "paywall_position": paywall_position,
        "paid_episodes": paid_episodes,
        "coin_price_per_episode": coin_price,
        "coins_per_currency_unit": coins_per_unit,
        "currency": data.get("currency", "USD"),
        "per_episode_currency_price": per_episode_price,
        "episode_purchase_total": episode_total,
        "whole_price": whole_price,
        "comparison": comparison,
        "viewers": viewers,
        "per_paying_user_revenue": per_paying_user,
        "per_paying_user_revenue_basis": (
            "paying_user_arpu（输入假设）" if arpu is not None
            else "episode_purchase_total（逐集购买总价）"),
        "revenue_scenarios": scenarios,
        "assumptions": echoed_assumptions,
        "note": ASSUMPTION_NOTE,
        "disclaimer": "纯测算，不接支付、不做金币系统本体；收入模拟全部基于输入假设",
    }
