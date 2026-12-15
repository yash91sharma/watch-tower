"""The built frontend: static files and the SPA fallback.

There is no catch-all route. When no route matches (404), a GET or HEAD outside /api gets
the file from the static dir, or index.html (the React app reads the path). A missing file
in assets/ and all other 404s get the JSON error.
"""

import asyncio
import logging
import mimetypes
import os
import stat
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from starlette.exceptions import HTTPException

from wt.api.deps import is_backend_path
from wt.api.errors import error_response

log = logging.getLogger(__name__)

# The Dockerfile copies the frontend build here.
STATIC_DIR = Path(__file__).parents[1] / "static"

# Vite puts files with a content hash in their names in assets/.
IMMUTABLE = "public, max-age=31536000, immutable"


def install(app: FastAPI, static_dir: Path) -> None:
    """Serve the frontend from `static_dir`. If it does not exist, only the API works."""
    root = static_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        log.warning("No frontend at %s. Only the API works.", root)

    async def not_found(request: Request, exc: Exception) -> Response:
        path = request.url.path
        if request.method in ("GET", "HEAD") and not is_backend_path(path):
            gzip_ok = _accepts_gzip(request.headers.get("accept-encoding", ""))
            response = await asyncio.to_thread(
                _file_response, root, path.lstrip("/"), index, gzip_ok
            )
            if response is not None:
                return response
        if isinstance(exc, HTTPException):
            return error_response(404, str(exc.detail), exc.headers)
        return error_response(404, "Not Found")

    app.add_exception_handler(404, not_found)


def _stat_file(path: Path) -> os.stat_result | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def _file_response(
    root: Path, relative: str, index: Path, gzip_ok: bool
) -> FileResponse | None:
    """Resolve the file (or SPA index.html) and its stat_result off the event loop."""
    file_stat = _stat_file(index)
    if file_stat is None:
        return None
    file = index
    try:
        candidate = (root / relative).resolve()
    except ValueError:  # For example a null byte in the path: it is not a file.
        candidate = None
    if (
        candidate is not None
        and candidate.is_relative_to(root)
        and (cand_stat := _stat_file(candidate)) is not None
    ):
        file, file_stat = candidate, cand_stat
    elif relative == "assets" or relative.startswith("assets/"):
        # A missing build file: no index.html, which the browser cannot use as JS or CSS.
        return None
    immutable = file.is_relative_to(root / "assets")
    headers = {"Cache-Control": IMMUTABLE if immutable else "no-cache"}
    compressed = file.with_name(f"{file.name}.gz")
    compressed_stat = _stat_file(compressed)
    if compressed_stat is None:
        return FileResponse(file, headers=headers, stat_result=file_stat)
    headers["Vary"] = "Accept-Encoding"
    if not gzip_ok:
        return FileResponse(file, headers=headers, stat_result=file_stat)
    headers["Content-Encoding"] = "gzip"
    media_type, _ = mimetypes.guess_type(file.name)
    return FileResponse(
        compressed, media_type=media_type, headers=headers, stat_result=compressed_stat
    )


def _accepts_gzip(accept_encoding: str) -> bool:
    """True if the Accept-Encoding header has gzip, with no "q=0"."""
    for item in accept_encoding.split(","):
        name, _, params = item.partition(";")
        if name.strip().lower() == "gzip" and params.replace(" ", "") != "q=0":
            return True
    return False
