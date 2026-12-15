#!/bin/sh
# Demo app. It uses some CPU and memory, writes log lines and answers HTTP on port 8080.
# Env:
#   MEM_MB   memory to fill (a file in the tmpfs /fill). Default 20.
#   BUSY     1: one busy loop (limit the CPU with --cpus). Default 0.
#   LOG      log style: web, json or worker. Default web.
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
    *)
      echo "10.0.0.$((n % 20 + 2)) - - \"GET /api/items?page=$((n % 6 + 1)) HTTP/1.1\" 200 $((n % 50 * 37 + 512))"
      if [ $((n % 11)) = 0 ]; then
        echo "WARN slow request: GET /api/search took 1830 ms" >&2
      fi
      ;;
  esac
  if [ -n "$EXIT" ] && [ "$n" -ge 5 ]; then
    echo "error: cannot open /backup/target: no such file" >&2
    exit "$EXIT"
  fi
  sleep 1
done
