import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 每个测试会话用独立的临时数据库文件，避免污染真实 ./data/drama.db
_TMP = tempfile.mkdtemp(prefix="drama-test-")
os.environ["DRAMA_DB_PATH"] = str(Path(_TMP) / "test.db")
os.environ.pop("LLM_API_KEY", None)
os.environ.pop("VIDEO_PROVIDER", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def project(client):
    resp = client.post("/api/projects", json={
        "title": "测试短剧", "kind": "短剧", "genre": "都市逆袭", "episodes": 2})
    assert resp.status_code == 200
    return resp.json()
