#!/bin/sh
# Test app. It writes one log line each second. Env MODE: "normal", "json",
# "levels" (JSON, a warning with colors, and an error with a stack trace), "fast" (1,000
# lines each second) or "http" (also an HTTP server on port 8080: / gives 200,
# /cgi-bin/fail gives 500, /cgi-bin/upload reads the request body).
#   Unhealthy:  docker exec <name> rm /tmp/ok        (back: touch /tmp/ok)
#   Crash K times (with restart: on-failure):
#               docker exec <name> sh -c 'echo K > /tmp/crash'
#               The app exits now and on the next K-1 starts, then runs.
#   Out of memory (with a memory limit): docker exec <name> touch /tmp/oom
#               The kernel kills the app 1 time.

trap 'exit 0' TERM INT

crash_if_asked() {
  if [ -f /tmp/crash ]; then
    left=$(cat /tmp/crash)
    if [ "$left" -gt 0 ] 2>/dev/null; then
      echo $((left - 1)) > /tmp/crash
      echo "crash, $((left - 1)) more" >&2
      exit 1
    fi
  fi
}

use_memory_if_asked() {
  if [ -f /tmp/oom ]; then
    rm /tmp/oom
    # 200 MB in the memory of this shell (PID 1).
    x=$(head -c 200000000 /dev/zero | tr '\0' a)
  fi
}

start_http() {
  mkdir -p /tmp/www/cgi-bin
  echo ok > /tmp/www/index.html
  printf '#!/bin/sh\nprintf "Status: 500 Internal Server Error\\r\\n\\r\\nfail\\n"\n' \
    > /tmp/www/cgi-bin/fail
  # Reads the full request body.
  printf '#!/bin/sh\ncat > /dev/null\nprintf "Status: 200 OK\\r\\n\\r\\nok\\n"\n' \
    > /tmp/www/cgi-bin/upload
  chmod +x /tmp/www/cgi-bin/fail /tmp/www/cgi-bin/upload
  httpd -p 8080 -h /tmp/www
}

crash_if_asked
if [ "$MODE" = "http" ]; then
  start_http
fi
touch /tmp/ok
n=0
while true; do
  n=$((n + 1))
  if [ "$MODE" = "json" ]; then
    echo "{\"level\":\"info\",\"n\":$n,\"msg\":\"tick\"}"
    echo "error line $n" >&2
  elif [ "$MODE" = "levels" ]; then
    echo "{\"level\":\"info\",\"n\":$n,\"msg\":\"tick\"}"
    printf '\033[33m%s WARN\033[39m job %s is slow\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$n"
    printf 'error line %s\n    at run (/app/job.js:41:7)\n    at tick (/app/job.js:9:3)\n' "$n" >&2
  elif [ "$MODE" = "fast" ]; then
    # 1,000 lines per second (the footprint test, task 16.22).
    i=0
    while [ "$i" -lt 1000 ]; do
      echo "fast $n.$i"
      i=$((i + 1))
    done
  else
    echo "tick $n"
  fi
  sleep 1
  crash_if_asked
  use_memory_if_asked
done
