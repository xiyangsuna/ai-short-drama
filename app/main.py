import os

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="AI短剧工坊", version="0.1.0")
PROJECTS: list[dict] = []
JOBS: list[dict] = []


class ProjectIn(BaseModel):
    title: str
    kind: str = "短剧"  # 短剧|短视频|漫剧
    genre: str = "都市逆袭"
    episodes: int = 1


class ScriptIn(BaseModel):
    title: str
    genre: str = "都市逆袭"
    episodes: int = 1
    characters: list[dict] = []


def engine() -> str:
    return "llm" if os.getenv("LLM_API_KEY") else "rule"


@app.get("/health")
def health():
    return {
        "status": "ok",
        "version": "0.1.0",
        "engine": engine(),
        "video_provider": os.getenv("VIDEO_PROVIDER", "none"),
    }


@app.post("/api/projects")
def create_project(p: ProjectIn):
    item = {"id": len(PROJECTS) + 1, **p.model_dump(), "status": "draft"}
    PROJECTS.append(item)
    return item


@app.get("/api/projects")
def list_projects():
    return {"items": PROJECTS, "total": len(PROJECTS)}


@app.post("/api/scripts/generate")
def generate_script(s: ScriptIn):
    eps = []
    for i in range(1, s.episodes + 1):
        eps.append(
            {
                "episode": i,
                "hook": f"第{i}集开场3秒：主角被当众羞辱，镜头特写攥紧的拳头",
                "conflict": f"{s.genre}核心冲突升级，反派步步紧逼",
                "twist": "主角亮出隐藏身份/关键证据，局势反转",
                "ending_hook": "结尾钩子：更大的对手出现，黑屏字幕「未完待续」",
                "scenes": [
                    {
                        "scene": 1,
                        "location": "公司大厅",
                        "action": "主角入场被拦",
                        "dialogue": "你也配进来？",
                    },
                    {
                        "scene": 2,
                        "location": "会议室",
                        "action": "身份揭晓",
                        "dialogue": "从今天起，这里我说了算。",
                    },
                ],
            }
        )
    return {"title": s.title, "engine": engine(), "ai_generated": True, "episodes": eps}


@app.post("/api/storyboards")
def storyboard(s: ScriptIn):
    chars = (
        "；".join(c.get("desc", c.get("name", "")) for c in s.characters)
        or "主角：25岁，黑发，西装"
    )
    shots = [
        {
            "shot": 1,
            "scale": "特写",
            "duration_sec": 3,
            "dialogue": "",
            "prompt": f"{chars}，攥紧拳头，电影感光影，竖屏9:16",
        },
        {
            "shot": 2,
            "scale": "中景",
            "duration_sec": 5,
            "dialogue": "你也配进来？",
            "prompt": f"{chars}，公司大厅对峙，竖屏9:16",
        },
        {
            "shot": 3,
            "scale": "近景",
            "duration_sec": 5,
            "dialogue": "从今天起，这里我说了算。",
            "prompt": f"{chars}，会议室主位，气场全开，竖屏9:16",
        },
    ]
    return {
        "title": s.title,
        "engine": engine(),
        "shots": shots,
        "total_duration_sec": sum(x["duration_sec"] for x in shots),
    }


@app.post("/api/jobs")
def create_job(job: dict):
    provider = os.getenv("VIDEO_PROVIDER", "none")
    item = {
        "id": len(JOBS) + 1,
        **job,
        "provider": provider,
        "status": "pending_approval" if provider != "none" else "prompt_only",
        "note": "未配置生成provider，仅产出提示词任务单"
        if provider == "none"
        else "付费生成待审批",
    }
    JOBS.append(item)
    return item


@app.get("/api/eval")
def eval_api():
    from app.eval import run_eval

    return run_eval()
