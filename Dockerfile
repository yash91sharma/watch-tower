# WT image. Node builds the frontend. python:3.15-slim runs the backend and serves the
# frontend files. Pinned base images.
# Build: docker build --build-arg VERSION=0.0.0 --build-arg REVISION=$(git rev-parse HEAD) .
FROM ghcr.io/astral-sh/uv:0.13.7 AS uv

FROM node:26.13.0-trixie-slim AS frontend
ARG PNPM_VERSION=12.16.1
RUN npm install -g pnpm@${PNPM_VERSION} && npm cache clean --force
WORKDIR /frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
# gzip copies of the text files over 1 KiB. WT sends them to browsers that accept gzip.
RUN pnpm build \
    && find dist -type f -size +1k \
       \( -name '*.js' -o -name '*.css' -o -name '*.html' -o -name '*.svg' -o -name '*.webmanifest' \) \
       -exec gzip -9 --keep {} +

FROM python:3.15.2-slim-trixie AS backend
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# strip (binutils) is only in this build stage.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends binutils \
    && rm -rf /var/lib/apt/lists/*
# Deps first, so that a code change does not install them again.
# Then remove the debug data from the compiled modules (WT does not use it): a smaller image.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project \
    && find .venv -name '*.so' -exec strip --strip-debug {} +
COPY backend/wt ./wt
COPY --from=frontend /frontend/dist ./wt/static
# Install WT as a normal package (not editable), so that the final image needs only the venv.
# UV_COMPILE_BYTECODE compiles WT too, because the root filesystem is read-only at run time.
RUN uv sync --frozen --no-dev --no-editable

# The files of the final image, without the venv.
FROM python:3.15.2-slim-trixie AS os
ARG REVISION=unknown
# Install the Debian security fixes that the base image does not have yet (for example,
# zlib1g CVE-2026-76844 and CVE-2026-85091). A new REVISION runs this step again. The
# image test builds this stage with no cache (--no-cache-filter os).
# WT does not need pip or the ensurepip wheel at run time. Their vendored packages
# (urllib3, msgpack) had CVEs. Keep `python -m pip uninstall`: it writes the .pyc files of
# the stdlib modules that it uses (urllib, http, ssl). Then WT starts faster.
# gconv: the text converters of glibc (20 MB). Python has its own.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes --quiet pip \
    && rm -rf /usr/local/lib/python3.15/ensurepip /usr/lib/*/gconv \
    && useradd --system --user-group --uid 10001 --no-create-home --home-dir /nonexistent wt \
    && install -d -o wt -g wt -m 700 /data

# Start empty and copy the files as 1 layer. With `FROM os`, the image also has the old
# copies of the upgraded and the deleted files, in the layers below (about 50 MB).
FROM scratch AS runtime
COPY --from=os / /
COPY --from=backend /app/.venv /app/.venv
ARG VERSION=0.0.0
ARG REVISION=unknown
# dev.orbstack.icon: OrbStack shows this URL as the icon of the WT container.
LABEL org.opencontainers.image.source="https://github.com/yash91sharma/watch-tower" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      dev.orbstack.icon="https://raw.githubusercontent.com/yash91sharma/watch-tower/main/frontend/public/pwa-512.png"
# PATH and LANG: an empty stage does not have the ENV of the Python image.
ENV PATH="/app/.venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin" \
    LANG=C.UTF-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# glibc can give each thread (asyncio.to_thread, FastAPI sync routes) its own malloc arena.
# Each arena keeps freed memory. 2 arenas use less memory, and the GIL makes the threads
# take turns anyway.
ENV MALLOC_ARENA_MAX=2
WORKDIR /app
USER wt
EXPOSE 8000
# bash, not Python: a Python start uses about 30 ms of CPU, each 30 s. bash opens the
# connection itself (/dev/tcp) and reads the answer to its end.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8000 && printf 'GET /api/health HTTP/1.0\\r\\nHost: 127.0.0.1\\r\\n\\r\\n' >&3 && { read -r -d '' -t 4 answer <&3; [[ $answer == 'HTTP/1.1 200 '* ]]; }"]
ENTRYPOINT ["wt"]
CMD ["serve"]
