#!/bin/sh
# Demo app. It uses some CPU and memory, writes log lines and answers HTTP on port 8080.
# Env:
#   MEM_MB   memory to fill (a file in the tmpfs /fill). Default 20.
#   BUSY     1: one busy loop (limit the CPU with --cpus). Default 0.
#   LOG      log style: web, json, worker or traefik (JSON access lines for some demo apps).
#            Default web.
#   EXIT     exit with this code after 5 s (a crash). Default: no exit.

trap 'exit 0' TERM INT

head -c "$((${MEM_MB:-20} * 1024 * 1024))" /dev/zero > /fill/data 2>/dev/null
if [ "${BUSY:-0}" = 1 ]; then
  while :; do :; done &
fi
mkdir -p /www && echo ok > /www/health
httpd -p 8080 -h /www

n=0
while true; do
  n=$((n + 1))
  case "${LOG:-web}" in
    json)
      echo "{\"level\":\"info\",\"msg\":\"job done\",\"job\":\"thumbnail\",\"id\":$n,\"ms\":$((n % 7 * 13 + 40))}"
      if [ $((n % 9)) = 0 ]; then
        echo "{\"level\":\"warn\",\"msg\":\"slow job\",\"job\":\"face-detect\",\"id\":$n,\"ms\":2140}" >&2
      fi
      ;;
    worker)
      echo "worker: task $n done in $((n % 5 + 1))s"
      ;;
    traefik)
      # Some requests to the demo apps each second: a few 502 for photos-server, a few
      # 401 for home-hub, and a host that is not a container (a NAS).
      for host in photos-server:2283 media-server:8096 docs-app:3000 home-hub:8123; do
        status=200
        ms=$((n % 9 * 23 + 35))
        case "$host" in
          photos-server*) ms=$((ms + 120)); if [ $((n % 97)) = 0 ]; then status=502; fi ;;
          media-server*) ms=$((ms * 3)) ;;
          home-hub*) if [ $((n % 23)) = 0 ]; then status=401; fi ;;
        esac
        echo "{\"ClientHost\":\"192.168.1.$((n % 30 + 10))\",\"DownstreamStatus\":$status,\"Duration\":$((ms * 1000000)),\"RequestMethod\":\"GET\",\"RequestPath\":\"/api/items/$n\",\"RouterName\":\"${host%%:*}@file\",\"ServiceURL\":\"http://$host\",\"level\":\"info\",\"msg\":\"\"}"
      done
      if [ $((n % 13)) = 0 ]; then
        echo "{\"ClientHost\":\"192.168.1.20\",\"DownstreamStatus\":200,\"Duration\":12000000,\"RequestMethod\":\"GET\",\"RequestPath\":\"/\",\"RouterName\":\"nas@file\",\"ServiceURL\":\"http://192.168.1.50:5000\",\"level\":\"info\",\"msg\":\"\"}"
      fi
      ;;
    *)
      echo "10.0.0.$((n % 20 + 2)) - - \"GET /api/items?page=$((n % 6 + 1)) HTTP/1.1\" 200 $((n % 50 * 37 + 512))"
      if [ $((n % 11)) = 0 ]; then
        echo "WARN slow request: GET /api/search took 1830 ms" >&2
      fi
      if [ $((n % 241)) = 0 ]; then
        echo "ERROR db query failed: timeout after 5000 ms (query id $n)" >&2
      fi
      ;;
  esac
  if [ -n "$EXIT" ] && [ "$n" -ge 5 ]; then
    echo "error: cannot open /backup/target: no such file" >&2
    exit "$EXIT"
  fi
  sleep 1
done
