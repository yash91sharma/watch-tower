#!/usr/bin/env bash
# Mutation test (task 16.23, run by hand): mutmut on wt/versions, wt/health, wt/notify and the
# security code (see [tool.mutmut] in backend/pyproject.toml). Run it in wt_dev. It fails if
# the score is < 80%.
# A timeout counts as killed. See the survived mutants with: uv run mutmut results
set -euo pipefail
cd "$(dirname "$0")/../backend"
# mutmut runs the tests in backend/mutants, where the pytest path "../e2e" is wrong.
PYTHONPATH="$(cd ../e2e && pwd)"
export PYTHONPATH

rm -rf mutants
uv run mutmut run
uv run mutmut export-cicd-stats
uv run python - <<'EOF'
import json
import sys

stats = json.load(open("mutants/mutmut-cicd-stats.json"))
score = (stats["killed"] + stats["timeout"]) / stats["total"]
print(f"Mutation score: {score:.1%} ({stats['survived']} survived of {stats['total']})")
sys.exit(0 if score >= 0.8 else 1)
EOF
