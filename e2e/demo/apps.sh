#!/bin/sh
# Starts the demo containers in the demo Docker (Docker-in-Docker). run.sh copies it and
# app/ to /demo in the dind container and runs it there. A group is the Compose project
# label, as with `docker compose`.
set -eu

# build IMAGE [SOURCE_REPO]: the demo app with a version tag and a release source label.
build() {
  if [ -n "${2:-}" ]; then
    docker build -q -t "$1" --label "org.opencontainers.image.source=https://github.com/$2" /demo/app > /dev/null
  else
    docker build -q -t "$1" /demo/app > /dev/null
  fi
}

# run NAME PROJECT IMAGE [docker run options]. PROJECT "-": no group.
run() {
  name=$1 project=$2 image=$3
  shift 3
  if [ "$project" = "-" ]; then
    docker run -d --name "$name" --tmpfs /fill:size=600m "$@" "$image" > /dev/null
  else
    docker run -d --name "$name" --tmpfs /fill:size=600m \
      --label "com.docker.compose.project=$project" "$@" "$image" > /dev/null
  fi
}

hc="wget -q -O /dev/null http://127.0.0.1:8080/health"

docker rm -f $(docker ps -aq) > /dev/null 2>&1 || true

build demo/photos-server:1.8.2 demo/photos
build demo/photos-ml:1.8.2 demo/photos
build demo/postgres:16.4-alpine demo/postgres
build demo/redis:7.4.1 demo/redis
build demo/media-server:10.9.11 demo/media-server
build demo/media-requests:2.1.0 demo/media-requests
build demo/home-hub:2026.11.3 demo/home-hub
build demo/mqtt:2.0.20 demo/mqtt
build demo/docs:2.13.5 demo/docs
build demo/dns:v5.18.2 demo/dns
build demo/backup:0.17.3 demo/backup
# The image name ends with "traefik": WT reads its log as the access log.
build demo/traefik:v3.3.5

run photos-server photos demo/photos-server:1.8.2 -e MEM_MB=260 -e BUSY=1 --cpus=0.12 --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
run photos-ml photos demo/photos-ml:1.8.2 -e MEM_MB=380 -e BUSY=1 --cpus=0.25 -e LOG=json --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
run photos-db photos demo/postgres:16.4-alpine -e MEM_MB=120 -e BUSY=1 --cpus=0.04 -e LOG=worker --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
run photos-redis photos demo/redis:7.4.1 -e MEM_MB=25 -e LOG=worker --restart=unless-stopped
run media-server media demo/media-server:10.9.11 -e MEM_MB=220 -e BUSY=1 --cpus=0.08 --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
run media-requests media demo/media-requests:2.1.0 -e MEM_MB=90 --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
# Unhealthy: its Docker healthcheck fails.
run home-hub home demo/home-hub:2026.11.3 -e MEM_MB=180 -e BUSY=1 --cpus=0.05 \
  --health-cmd="test -f /no-such-file" --health-interval=5s --health-retries=1 --restart=unless-stopped
run mqtt home demo/mqtt:2.0.20 -e MEM_MB=12 -e LOG=worker --restart=unless-stopped
run docs-app docs demo/docs:2.13.5 -e MEM_MB=160 --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
run docs-worker docs demo/docs:2.13.5 -e MEM_MB=70 -e LOG=worker --restart=unless-stopped
run dns - demo/dns:v5.18.2 -e MEM_MB=30 --health-cmd="$hc" --health-interval=10s --restart=unless-stopped
# The demo access log: JSON access lines for photos-server, media-server, docs-app and home-hub.
run traefik - demo/traefik:v3.3.5 -e MEM_MB=40 -e LOG=traefik --restart=unless-stopped
# Crashed: it exits with code 1 and does not start again.
run backup - demo/backup:0.17.3 -e MEM_MB=10 -e LOG=worker -e EXIT=1

echo "Demo containers:"
docker ps -a --format '{{.Names}}\t{{.Status}}'
