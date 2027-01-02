"""v0.1 遗留 API 测试，已对齐 v0.2 真实接口（2027-01-02）。

对齐说明：
- 客户端必须用 ``with TestClient(app)`` 进入上下文：app 的 lifespan 会调用
  db.init_db() 建全表（含 G10 的 provider_routes）。v0.1 写法在模块级
  ``c = TestClient(app)`` 从不进入上下文，init_db 永不执行，建 job 走路由时
  必然报 ``no such table: provider_routes``——那是旧测试绕过初始化路径，
  不是生产入口漏建表（正常入口实测建表与种子路由均正常）。
- 分镜：v0.2 已无写死 3 镜/13 秒，改为按剧本 episodes 真拆镜。
- 建 job：字段是 type 不是 kind；不传 provider 时走 G10 路由（默认到 muse
  桥接），显式 provider="none" 才是 v0.1 语义下的 prompt_only。
"""

import pytest
from fastapi.testclient import TestClient

from app.eval import run_eval
from app.main import app


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def test_health(c):
    r = c.get("/health").json()
    assert r["status"] == "ok" and r["engine"] in ("rule", "llm")


def test_script_and_storyboard(c):
    s = c.post("/api/scripts/generate", json={"title": "逆袭", "episodes": 3}).json()
    assert len(s["episodes"]) == 3 and s["ai_generated"] is True
    assert s["engine"] in ("rule", "llm")
    b = c.post(
        "/api/storyboards", json={"title": "逆袭", "episodes": s["episodes"]}
    ).json()
    shots = b["shots"]
    assert len(shots) > 0
    # 总时长必须等于各镜时长之和，每镜满足 4–15 秒的切镜规则，竖屏口径统一
    assert b["total_duration_sec"] == sum(x["duration_sec"] for x in shots)
    assert all(4 <= x["duration_sec"] <= 15 for x in shots)
    assert b["resolution"] == "720x1280"
    assert b["violations_total"] == 0


def test_job_prompt_only_without_provider(c):
    # 显式不配置生成 provider（provider="none"）：只产出提示词任务单
    j = c.post(
        "/api/jobs", json={"type": "video", "prompt": "x", "provider": "none"}
    ).json()
    assert j["provider"] == "none" and j["status"] == "prompt_only"
    # 不传 provider：走 G10 provider_routes 路由决策（默认 video 链首选 muse 桥接）
    j2 = c.post("/api/jobs", json={"type": "video", "prompt": "x"}).json()
    assert j2["provider"] == "muse" and j2["status"] == "awaiting_agent"
    assert j2["route_decision"] is not None


def test_eval():
    assert run_eval()["accuracy"] == 1.0
