"""G15 分发定价模拟器：公式、红果广告口径、非法输入、模板数值（来自差距清单）。"""
from app.pricing import TEMPLATES, simulate


def _payload(**over):
    base = {
        "episodes": 80,
        "free_episodes": 10,
        "coin_price_per_episode": 60,
        "coins_per_currency_unit": 100,
        "currency": "USD",
        "whole_price": 14.5,
        "viewers": 10000,
        "assumptions": {
            "free_to_paid_conversion": 0.05,
            "paying_user_arpu": None,
            "ad_revenue_per_view": 0,
            "conservative_multiplier": 0.5,
            "neutral_multiplier": 1.0,
            "optimistic_multiplier": 2.0,
        },
    }
    base.update(over)
    return base


def test_paywall_and_paid_episodes(client):
    r = client.post("/api/pricing/simulate", json=_payload())
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["paywall_position"] == 11  # 免费 10 集，付费墙从第 11 集开始
    assert d["paid_episodes"] == 70


def test_per_episode_currency_and_episode_total(client):
    d = client.post("/api/pricing/simulate", json=_payload()).json()
    assert d["per_episode_currency_price"] == 0.6  # 60 coins / 100 coins per USD
    assert d["episode_purchase_total"] == 42.0  # 70 * 0.6


def test_whole_vs_episode_comparison(client):
    d = client.post("/api/pricing/simulate", json=_payload()).json()
    c = d["comparison"]
    assert c["episode_purchase_total"] == 42.0
    assert c["whole_price"] == 14.5
    assert c["cheaper_option"] == "whole_series"
    assert c["saving"] == 27.5


def test_revenue_scenarios_arithmetic(client):
    d = client.post("/api/pricing/simulate", json=_payload()).json()
    by = {s["tier"]: s for s in d["revenue_scenarios"]}
    # 中性：10000 * 0.05 = 500 人，每人逐集总价 42.0 → 21000
    assert by["neutral"]["paying_users"] == 500
    assert by["neutral"]["paid_revenue"] == 21000.0
    assert by["neutral"]["total_revenue"] == 21000.0
    # 保守倍数 0.5 → 250 人 → 10500；乐观倍数 2.0 → 1000 人 → 42000
    assert by["conservative"]["paying_users"] == 250
    assert by["conservative"]["paid_revenue"] == 10500.0
    assert by["optimistic"]["paying_users"] == 1000
    assert by["optimistic"]["paid_revenue"] == 42000.0
    # 假设原样回显 + 明示
    assert d["assumptions"]["free_to_paid_conversion"] == 0.05
    assert d["assumptions"]["optimistic_multiplier"] == 2.0
    assert "假设值" in d["note"] and "非平台真实数据" in d["note"]


def test_arpu_overrides_per_paying_user(client):
    p = _payload()
    p["assumptions"] = {**p["assumptions"], "paying_user_arpu": 20.0}
    d = client.post("/api/pricing/simulate", json=p).json()
    neutral = [s for s in d["revenue_scenarios"] if s["tier"] == "neutral"][0]
    assert d["per_paying_user_revenue"] == 20.0
    assert neutral["paid_revenue"] == 500 * 20.0


def test_hongguo_zero_coin_price_only_ad_revenue(client):
    p = _payload(
        free_episodes=80, coin_price_per_episode=0, whole_price=None, currency="CNY")
    p["assumptions"] = {**p["assumptions"], "ad_revenue_per_view": 0.2}
    d = client.post("/api/pricing/simulate", json=p).json()
    assert d["paywall_position"] is None  # 全免费，无付费墙
    assert d["paid_episodes"] == 0
    assert d["per_episode_currency_price"] == 0
    for s in d["revenue_scenarios"]:
        assert s["paid_revenue"] == 0
        assert s["ad_revenue"] == 2000.0  # 10000 * 0.2
        assert s["total_revenue"] == 2000.0


def test_pure_function_matches_api(client):
    d = simulate(_payload())
    assert d["paywall_position"] == 11
    assert d["episode_purchase_total"] == 42.0


def test_invalid_free_gt_episodes_422(client):
    r = client.post("/api/pricing/simulate", json=_payload(free_episodes=81))
    assert r.status_code in (400, 422)


def test_invalid_negative_and_zero_exchange(client):
    assert client.post("/api/pricing/simulate",
                       json=_payload(coin_price_per_episode=-1)).status_code == 422
    assert client.post("/api/pricing/simulate",
                       json=_payload(coins_per_currency_unit=0)).status_code == 422
    p = _payload()
    p["assumptions"] = {**p["assumptions"], "free_to_paid_conversion": 1.5}
    assert client.post("/api/pricing/simulate", json=p).status_code == 422


def test_templates_match_gap_list(client):
    r = client.get("/api/pricing/templates")
    assert r.status_code == 200
    by = {t["id"]: t for t in r.json()["items"]}
    assert by["reelshort"]["values"]["coin_price_per_episode"] == 60
    assert 5 <= by["reelshort"]["values"]["free_episodes"] <= 15
    assert 10 <= by["reelshort"]["values"]["whole_price"] <= 19
    assert by["dramabox"]["values"]["coin_price_per_episode"] == 50
    assert by["hongguo_free_ad"]["values"]["coin_price_per_episode"] == 0
    # pricing.TEMPLATES 与接口一致
    assert {t["id"] for t in TEMPLATES} == set(by)
