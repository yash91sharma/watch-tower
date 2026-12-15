#!/usr/bin/env bash
# Makes the README screenshots (docs/screenshots/). Run it in wt_dev: bash e2e/demo/run.sh
# 1. Start the demo stack from zero: WT reads a separate Docker (dind), so the screenshots
#    show only the demo containers, never the containers of the dev host.
# 2. Start the demo containers (apps.sh), wait until WT has them, add the demo history.
# 3. Take the screenshots with the E2E Playwright runner. 4. Stop the demo stack.
set -euo pipefail
cd "$(dirname "$0")"

docker compose down --volumes --remove-orphans
docker compose up -d --build --wait
docker exec wt_test_demo_dind mkdir -p /demo
docker cp app wt_test_demo_dind:/demo/app
docker cp apps.sh wt_test_demo_dind:/demo/apps.sh
docker exec wt_test_demo_dind sh /demo/apps.sh

echo "Wait until WT has all demo containers"
for _ in $(seq 60); do
  if docker exec -i wt_test_demo_wt python - < seed.py; then break; fi
  sleep 2
done

docker build -q -f ../playwright.Dockerfile -t wt_test/playwright .. > /dev/null
docker rm -f wt_test_demo_playwright > /dev/null 2>&1 || true
status=0
docker run --name wt_test_demo_playwright --label wt.enable=false --network wt_test_demo_demo \
  -v /var/run/docker.sock:/var/run/docker.sock wt_test/playwright --config demo/playwright.config.ts || status=$?

if [ "$status" = 0 ]; then
  mkdir -p ../../docs/screenshots
  docker cp wt_test_demo_playwright:/e2e/demo/out/. ../../docs/screenshots/
  ls -la ../../docs/screenshots
else
  # The error context and trace, to e2e/test-results/ (Git ignores it).
  rm -rf ../test-results
  docker cp wt_test_demo_playwright:/e2e/test-results ../test-results > /dev/null 2>&1 || true
fi
docker rm -f wt_test_demo_playwright > /dev/null
docker compose down --volumes --remove-orphans
exit "$status"
