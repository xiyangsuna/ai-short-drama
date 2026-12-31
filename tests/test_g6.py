"""G6 未完部分：成本账本「实际 vs 预估」回填 + take 统计进 /api/costs。

actual 口径：显式 actual_credits 优先；否则实测时长 duration_sec × tier 本地费率
折算，billing=measured_duration_estimate（非 provider 真实账单）。
未回填条目 actual_or_null / variance_pct 必须为 null，绝不编数。
take 口径：discarded = total_takes - selected；废弃率 = discarded / total_takes。
"""

import pytest

from tests.test_v02 import _script_and_board


def _shot(client, project_id):
    _, board = _script_and_board(client, project_id)
    return board["shots"][0]


def _approved_muse_job(client, project_id, shot_id, tier="draft_480p"):
    job = client.post("/api/jobs", json={
        "project_id": project_id, "shot_id": shot_id,
        "provider": "muse", "type": "video", "tier": tier}).json()
    client.post(f"/api/jobs/{job['id']}/approve", json={"approved": True})
    return job


def _muse_item(costs, job_id=None, shot_id=None):
    items = [i for i in costs["items"] if i["model"] == "muse-video"]
    if job_id is not None:
        items = [i for i in items if i.get("job_id") == job_id]
    return items


def test_unfilled_actual_and_variance_are_null(client, project):
    shot = _shot(client, project["id"])
    job = _approved_muse_job(client, project["id"], shot["id"])
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    item = _muse_item(costs, job_id=job["id"])[0]
    assert item["estimated"] == item["estimated_credits"]
    assert item["actual_or_null"] is None
    assert item["variance_pct"] is None
    # 汇总：muse 条目未回填，计数如实
    assert costs["actual_summary"]["unfilled_count"] >= 1
    assert "未回填" in costs["actual_summary"]["actual_coverage"]


def test_backfill_measured_duration_estimate_and_variance(client, project):
    shot = _shot(client, project["id"])
    job = _approved_muse_job(client, project["id"], shot["id"], tier="draft_480p")
    est = round(float(shot["duration_sec"]) * 2.0, 2)
    # 实测时长 10s（费率 2.0）→ 折算 actual = 20.0
    resp = client.post(f"/api/jobs/{job['id']}/result", json={
        "result_file": "outputs/g6.mp4", "duration_sec": 10.0, "note": "回填"})
    assert resp.status_code == 200
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    item = _muse_item(costs, job_id=job["id"])[0]
    assert item["billing"] == "measured_duration_estimate"
    assert item["actual_or_null"] == 20.0
    assert item["actual_credits"] == 20.0
    assert item["estimated"] == est
    assert item["variance_pct"] == round((20.0 - est) / est * 100, 2)
    # 汇总 actual 只统计已回填条目（本项目仅此一条 muse 条目回填；
    # 分镜两档条目未回填不计入 actual_total）
    assert costs["totals"]["actual_total"] == 20.0
    assert costs["totals"]["actual_filled_count"] == 1
    assert costs["actual_summary"]["actual_total"] == 20.0
    assert costs["actual_summary"]["variance_pct"] == item["variance_pct"]
    # 分镜预估条目仍未回填
    others = [i for i in costs["items"] if i["model"] != "muse-video"]
    assert others and all(i["actual_or_null"] is None and i["variance_pct"] is None
                          for i in others)


def test_backfill_explicit_actual_credits_wins(client, project):
    shot = _shot(client, project["id"])
    job = _approved_muse_job(client, project["id"], shot["id"], tier="final_720p")
    est = round(float(shot["duration_sec"]) * 6.0, 2)
    resp = client.post(f"/api/jobs/{job['id']}/result", json={
        "result_file": "outputs/g6b.mp4", "duration_sec": 5.0,
        "actual_credits": 33.5})
    assert resp.status_code == 200
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    item = _muse_item(costs, job_id=job["id"])[0]
    assert item["billing"] == "explicit_actual_credits"
    assert item["actual_or_null"] == 33.5  # 显式值优先于时长折算（5s×6=30）
    assert item["variance_pct"] == round((33.5 - est) / est * 100, 2)


def test_backfill_without_duration_leaves_actual_null(client, project):
    shot = _shot(client, project["id"])
    job = _approved_muse_job(client, project["id"], shot["id"])
    resp = client.post(f"/api/jobs/{job['id']}/result",
                       json={"result_file": "outputs/g6c.mp4"})
    assert resp.status_code == 200
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    item = _muse_item(costs, job_id=job["id"])[0]
    assert item["actual_or_null"] is None
    assert item["variance_pct"] is None


def test_takes_stats_empty_is_zero(client, project):
    _shot(client, project["id"])
    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    assert costs["takes"]["totals"] == {
        "total_takes": 0, "selected": 0, "discarded": 0, "discard_rate": 0.0}
    assert all(p["total_takes"] == 0 for p in costs["takes"]["per_shot"])


def test_takes_stats_per_shot_and_project_totals(client, project):
    _, board = _script_and_board(client, project["id"])
    s1, s2 = board["shots"][0], board["shots"][1]
    for ref in ("a.mp4", "b.mp4", "c.mp4"):
        client.post(f"/api/shots/{s1['id']}/takes",
                    json={"video_ref": ref, "source": "manual"})
    client.post(f"/api/shots/{s2['id']}/takes",
                json={"video_ref": "d.mp4", "source": "manual"})
    takes1 = client.get(f"/api/shots/{s1['id']}/takes").json()["items"]
    client.post(f"/api/shots/{s1['id']}/takes/{takes1[1]['id']}/select")

    costs = client.get("/api/costs", params={"project_id": project["id"]}).json()
    per = {p["shot_id"]: p for p in costs["takes"]["per_shot"]}
    assert per[s1["id"]]["total_takes"] == 3
    assert per[s1["id"]]["selected"] == 1
    assert per[s1["id"]]["discarded"] == 2  # total - selected
    assert per[s1["id"]]["discard_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert per[s2["id"]]["total_takes"] == 1
    assert per[s2["id"]]["selected"] == 0
    assert per[s2["id"]]["discarded"] == 1
    totals = costs["takes"]["totals"]
    assert totals["total_takes"] == 4
    assert totals["selected"] == 1
    assert totals["discarded"] == 3
    assert totals["discard_rate"] == pytest.approx(0.75, abs=1e-4)
