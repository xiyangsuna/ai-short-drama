#!/usr/bin/env bash
# 基线验证口径（2027-01-02 定）：全量 pytest 必须在 main 的完整文件集上跑，
# 不要用缺文件的局部工作副本跑基线——tests/test_api.py 曾因只在缺该文件的
# work/ 副本上跑而长期漏测（合并后才暴露 2 条失败）。
# 用法：在仓库根目录执行 bash scripts/run_tests.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pytest tests/ -q
