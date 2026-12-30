from app.main import ScriptIn, generate_script, storyboard

CASES = [
    {"title": f"样本{i}", "genre": g, "episodes": 2}
    for i, g in enumerate(["都市逆袭", "甜宠", "悬疑", "玄幻", "职场"] * 4)
]


def run_eval():
    passed = 0
    for c in CASES:
        s = generate_script(ScriptIn(**c))
        b = storyboard(ScriptIn(**c))
        ok = (
            len(s["episodes"]) == 2
            and all(e["hook"] and e["ending_hook"] for e in s["episodes"])
            and b["total_duration_sec"] > 0
            and all(x["prompt"] for x in b["shots"])
        )
        passed += ok
    return {"total": len(CASES), "passed": passed, "accuracy": passed / len(CASES)}
