.PHONY: setup run test lint format check eval docker frontend
setup:
	python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
run:
	.venv/bin/uvicorn app.main:app --port 8000
frontend:
	cd frontend && npm install && npm run dev
test:
	.venv/bin/python -m pytest tests -q
lint:
	.venv/bin/ruff check app tests
format:
	.venv/bin/ruff format app tests
check: lint
	.venv/bin/ruff format --check app tests
	.venv/bin/python -m pytest tests -q
eval:
	.venv/bin/python -c "from app.eval import run_eval;print(run_eval())"
docker:
	docker compose up --build
