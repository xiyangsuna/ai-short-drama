from fastapi.testclient import TestClient

from app.eval import run_eval
from app.main import app

c = TestClient(app)


def test_health():
    r = c.get("/health").json()
    assert r["status"] == "ok" and r["engine"] in ("rule", "llm")


def test_script_and_storyboard():
    s = c.post("/api/scripts/generate", json={"title": "逆袭", "episodes": 3}).json()
    assert len(s["episodes"]) == 3 and s["ai_generated"] is True
    b = c.post("/api/storyboards", json={"title": "逆袭"}).json()
    assert b["total_duration_sec"] == 13


def test_job_prompt_only_without_provider():
    j = c.post("/api/jobs", json={"kind": "video", "prompt": "x"}).json()
    assert j["status"] in ("prompt_only", "pending_approval")


def test_eval():
    assert run_eval()["accuracy"] == 1.0
