"""黄金集（v0.2）：校验剧本结构完整度 + 分镜四项规则。

与 v0.1 的区别：v0.1 分镜是写死 3 镜，黄金集只验了时长>0；
v0.2 要求拆镜数 >3、每镜通过 storyboard.validate_shot 四项校验、
提示词带统一口径 720x1280。
"""

from app.scripts import rule_generate
from app.storyboard import build_shots, validate_shot

CASES = [
    {"title": f"样本{i}", "genre": g, "episodes": 2}
    for i, g in enumerate(["都市逆袭", "甜宠", "悬疑", "玄幻", "职场"] * 4)
]


def check_case(case: dict) -> tuple[bool, list[str]]:
    failures: list[str] = []
    script = rule_generate(case["title"], case["genre"], case["episodes"], [])
    eps = script["episodes"]
    if len(eps) != case["episodes"]:
        failures.append("集数不符")
    for ep in eps:
        for field in ("hook", "conflict", "twist", "ending_hook"):
            if not ep.get(field):
                failures.append(f"第{ep['episode']}集缺字段 {field}")
        if not ep.get("scenes"):
            failures.append(f"第{ep['episode']}集无场景")
    shots = build_shots(eps, [])
    if len(shots) <= 3:
        failures.append(f"拆镜数 {len(shots)} ≤3，未脱离写死分镜")
    for shot in shots:
        violations = validate_shot(shot)
        if violations:
            failures.append(f"镜{shot['shot']}违规：{violations}")
        if "720x1280" not in shot["prompt"]:
            failures.append(f"镜{shot['shot']}提示词缺统一口径 720x1280")
    if sum(s["duration_sec"] for s in shots) <= 0:
        failures.append("总时长为0")
    return (not failures, failures)


def run_eval() -> dict:
    results = []
    passed = 0
    for case in CASES:
        ok, failures = check_case(case)
        passed += ok
        results.append({"title": case["title"], "genre": case["genre"],
                        "passed": ok, "failures": failures})
    return {
        "total": len(CASES),
        "passed": passed,
        "accuracy": passed / len(CASES) if CASES else 0,
        "results": results,
    }
