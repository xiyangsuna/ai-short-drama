"""G16：分发数据回填与 ROI 卡（人工录入 / CSV 导入，非自动抓取）。"""
import pytest


def _stat(pid, **kw):
    body = {"project_id": pid, "platform": "douyin", "stat_date": "2026-12-30",
            "plays": 1000, "revenue": 300.0, "ad_cost": 100.0}
    body.update(kw)
    return body


def test_manual_entry_summary_and_roi(client, project):
    pid = project["id"]
    r1 = client.post("/api/distribution-stats", json=_stat(pid, episode=1))
    assert r1.status_code == 200, r1.text
    assert r1.json()["source"] == "manual"
    assert r1.json()["data_origin"] == "manual_backfill"
    r2 = client.post("/api/distribution-stats",
                     json=_stat(pid, episode=2, plays=500, revenue=150.0, ad_cost=50.0))
    assert r2.status_code == 200

    lst = client.get("/api/distribution-stats", params={"project_id": pid}).json()
    assert lst["total"] == 2 and lst["data_origin"] == "manual_backfill"
    s = lst["summary"]
    assert s["total_plays"] == 1500
    assert s["total_revenue"] == 450.0
    assert s["total_ad_cost"] == 150.0
    # ROI = (450 - 150) / 150 = 2.0
    assert s["roi"] == 2.0
    assert "credits" in s["cost_note"] and "不可直接相减" in s["cost_note"]
    assert s["cost_credits"] == 0  # 未拆分镜时账本为空，预估总额 0

    summ = client.get("/api/distribution-stats/summary",
                      params={"project_id": pid}).json()
    assert summ["roi"] == 2.0 and summ["data_origin"] == "manual_backfill"


def test_roi_null_when_no_ad_cost(client, project):
    pid = project["id"]
    client.post("/api/distribution-stats",
                json=_stat(pid, revenue=200.0, ad_cost=0.0))
    s = client.get("/api/distribution-stats/summary",
                   params={"project_id": pid}).json()
    assert s["roi"] is None
    assert "无法计算" in s["roi_note"]


def test_by_episode_grouping_and_whole_series(client, project):
    pid = project["id"]
    client.post("/api/distribution-stats", json=_stat(pid, episode=1, plays=100))
    client.post("/api/distribution-stats",
                json=_stat(pid, episode=1, plays=200, revenue=100.0, ad_cost=0.0))
    client.post("/api/distribution-stats", json=_stat(pid, episode=None, plays=50))
    s = client.get("/api/distribution-stats/summary",
                   params={"project_id": pid}).json()
    groups = {g["episode"]: g for g in s["by_episode"]}
    assert groups[1]["total_plays"] == 300 and groups[1]["count"] == 2
    assert groups[1]["total_revenue"] == 400.0
    assert groups[None]["total_plays"] == 50  # 全剧行单独一组


def test_cost_credits_matches_costs_ledger(client, project):
    pid = project["id"]
    client.post("/api/scripts/generate", json={
        "title": "测试短剧", "genre": "都市逆袭", "episodes": 1, "project_id": pid})
    client.post("/api/storyboards", json={"project_id": pid})
    costs = client.get("/api/costs", params={"project_id": pid}).json()
    client.post("/api/distribution-stats", json=_stat(pid))
    s = client.get("/api/distribution-stats/summary",
                   params={"project_id": pid}).json()
    assert s["cost_credits"] == costs["totals"]["grand_total"]
    assert s["cost_credits"] > 0


CSV_OK_BAD = (
    "platform,episode,stat_date,plays,revenue,ad_cost\n"
    "douyin,1,2026-12-30,1000,300,100\n"
    "kuaishou,,2026-12-30,500,150,50\n"
    "badplat,1,not-a-date,100,10,5\n"
    "douyin,2,2026-12-30,-5,10,5\n"
    ",1,2026-12-30,100,10,5\n"
)


def test_csv_import_good_and_bad_rows(client, project):
    pid = project["id"]
    resp = client.post("/api/distribution-stats/import",
                       params={"project_id": pid},
                       content=CSV_OK_BAD.encode("utf-8"),
                       headers={"Content-Type": "text/csv"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["imported"] == 2
    assert data["skipped"] == 3
    lines = {d["line"] for d in data["skipped_details"]}
    assert lines == {4, 5, 6}  # 坏日期 / 负数 / 空平台，逐行有明细不静默吞
    assert all(d["reason"] for d in data["skipped_details"])
    assert all(i["source"] == "csv_import" for i in data["imported_items"])
    assert data["summary"]["total_plays"] == 1500
    assert data["summary"]["roi"] == 2.0


def test_csv_import_bad_header_rejected(client, project):
    pid = project["id"]
    resp = client.post("/api/distribution-stats/import",
                       params={"project_id": pid},
                       content=b"a,b,c\n1,2,3\n",
                       headers={"Content-Type": "text/csv"})
    assert resp.status_code == 400


def test_negative_values_rejected(client, project):
    pid = project["id"]
    for field in ("plays", "revenue", "ad_cost"):
        resp = client.post("/api/distribution-stats", json=_stat(pid, **{field: -1}))
        assert resp.status_code in (400, 422), (field, resp.status_code)
    assert client.get("/api/distribution-stats",
                      params={"project_id": pid}).json()["total"] == 0


def test_project_must_exist_and_bad_date(client, project):
    resp = client.post("/api/distribution-stats", json=_stat(999999))
    assert resp.status_code == 404
    resp = client.post("/api/distribution-stats",
                       json=_stat(project["id"], stat_date="2026/12/30"))
    assert resp.status_code == 400


def test_delete_updates_summary(client, project):
    pid = project["id"]
    r = client.post("/api/distribution-stats", json=_stat(pid))
    stat_id = r.json()["id"]
    client.post("/api/distribution-stats",
                json=_stat(pid, plays=500, revenue=150.0, ad_cost=50.0))
    d = client.delete(f"/api/distribution-stats/{stat_id}")
    assert d.status_code == 200 and d.json()["deleted"] == stat_id
    s = client.get("/api/distribution-stats/summary",
                   params={"project_id": pid}).json()
    assert s["total_plays"] == 500 and s["total_revenue"] == 150.0
    assert client.delete(f"/api/distribution-stats/{stat_id}").status_code == 404
