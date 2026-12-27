"""The WT image (Dockerfile, tasks 15.1 and 16.21): config, CVE scan, run checks."""

import json
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.docker.env import DOCKER, docker

pytestmark = pytest.mark.docker

REPO = Path(__file__).parents[3]
IMAGE = "wt_test/wt:local"


@pytest.fixture(scope="module")
def image() -> dict[str, Any]:
    """Build the image and give its config (docker image inspect)."""
    # No cache for the OS stage: apt-get upgrade gets the current Debian fixes.
    docker(
        "build",
        "--quiet",
        "--no-cache-filter",
        "os",
        "--build-arg",
        "VERSION=1.2.3",
        "--build-arg",
        "REVISION=abc123",
        "-t",
        IMAGE,
        str(REPO),
    )
    return json.loads(docker("image", "inspect", IMAGE))[0]["Config"]


def run_python(code: str) -> str:
    return docker("run", "--rm", "--entrypoint", "python", IMAGE, "-c", code)


def test_the_image_config(image: dict[str, Any]) -> None:
    assert image["User"] not in ("", "root", "0")
    assert image["Entrypoint"] == ["wt"]
    assert image["Cmd"] == ["serve"]
    assert "8000/tcp" in image["ExposedPorts"]
    assert "/api/health" in " ".join(image["Healthcheck"]["Test"])
    assert image["Labels"]["org.opencontainers.image.version"] == "1.2.3"
    assert image["Labels"]["org.opencontainers.image.revision"] == "abc123"
    assert image["Labels"]["org.opencontainers.image.source"].startswith(
        "https://github.com/"
    )
    # OrbStack shows this URL as the container icon. Containers get the image labels.
    assert image["Labels"]["dev.orbstack.icon"].endswith("/frontend/public/pwa-512.png")


def test_glibc_keeps_few_malloc_arenas(image: dict[str, Any]) -> None:
    """Each worker thread can get its own glibc arena, which keeps freed memory."""
    assert "MALLOC_ARENA_MAX=2" in image["Env"]


def test_the_image_has_each_file_one_time(image: dict[str, Any]) -> None:
    """The OS is 1 layer, with no old copies of the upgraded files below it. The other
    layers are the venv and /app.
    """
    assert image
    layers = json.loads(
        docker("image", "inspect", "-f", "{{json .RootFS.Layers}}", IMAGE)
    )
    assert len(layers) <= 3


def test_the_image_keeps_the_python_environment(image: dict[str, Any]) -> None:
    """The final stage starts empty, so it does not get the ENV of the Python image."""
    assert "LANG=C.UTF-8" in image["Env"]
    code = (
        "import locale, shutil;"
        "print(locale.setlocale(locale.LC_ALL, ''), locale.getencoding(),"
        " shutil.which('python'), shutil.which('wt'),"
        " 'é'.encode('cp1252'), b'\\x82\\xa0'.decode('shift_jis'))"
    )
    assert run_python(code) == (
        "C.UTF-8 UTF-8 /app/.venv/bin/python /app/.venv/bin/wt b'\\xe9' あ"
    )


def test_the_image_has_no_glibc_text_converters(image: dict[str, Any]) -> None:
    """Python has its own text codecs. The converters of glibc use 20 MB."""
    assert image
    assert run_python("import glob; print(glob.glob('/usr/lib/*/gconv'))") == "[]"


def test_the_image_has_the_frontend_the_bytecode_and_a_data_dir(
    image: dict[str, Any],
) -> None:
    assert image["Env"]
    code = (
        "import os, wt.api.static as s, wt.main as m;"
        "print((s.STATIC_DIR / 'index.html').is_file(),"
        " os.path.exists(m.__spec__.cached),"
        " os.stat('/data').st_uid == os.getuid())"
    )
    assert run_python(code) == "True True True"
    assert "serve" in docker("run", "--rm", IMAGE, "--help")


def test_the_image_has_only_the_venv_and_no_pip(image: dict[str, Any]) -> None:
    """WT is a normal package in the venv. No project files, no pip wheel."""
    assert image
    code = (
        "import importlib.util, os, sysconfig, wt;"
        "print(os.listdir('/app'),"
        " wt.__file__.startswith('/app/.venv/'),"
        " importlib.util.find_spec('pip') is None,"
        " os.path.exists(os.path.join(sysconfig.get_path('stdlib'), 'ensurepip')))"
    )
    assert run_python(code) == "['.venv'] True True False"


# Task 16.21: image checks.
TRIVY_IMAGE = "aquasec/trivy:0.58.1"
# One container for each xdist worker: two workers must not use the same name.
RUN_NAME = f"wt_test_image_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"


def test_trivy_finds_no_high_or_critical_cve(image: dict[str, Any]) -> None:
    assert image
    docker(
        "run",
        "--rm",
        "-v",
        "/var/run/docker.sock:/var/run/docker.sock",
        TRIVY_IMAGE,
        "image",
        "--quiet",
        "--exit-code",
        "1",
        "--severity",
        "HIGH,CRITICAL",
        "--ignore-unfixed",
        IMAGE,
    )


@pytest.fixture(scope="module")
def running(image: dict[str, Any]) -> Iterator[str]:
    """The image as compose.yaml runs it: read-only, /tmp tmpfs, a data volume."""
    assert image
    # No old container is fine.
    subprocess.run([DOCKER, "rm", "-f", RUN_NAME], capture_output=True, check=False)
    docker(
        "run",
        "-d",
        "--name",
        RUN_NAME,
        "--label",
        "wt.enable=false",
        "--read-only",
        "--tmpfs",
        "/tmp",  # noqa: S108 (a path in the container)
        "--security-opt",
        "no-new-privileges:true",
        "-v",
        f"{RUN_NAME}_data:/data",
        # The same health command, checked often, so that the test is fast.
        "--health-interval",
        "2s",
        IMAGE,
    )
    yield RUN_NAME
    subprocess.run([DOCKER, "rm", "-f", RUN_NAME], capture_output=True, check=False)
    subprocess.run(
        [DOCKER, "volume", "rm", "-f", f"{RUN_NAME}_data"],
        capture_output=True,
        check=False,
    )


def test_the_healthcheck_passes(running: str) -> None:
    status = ""
    for _ in range(60):
        status = docker("inspect", "-f", "{{.State.Health.Status}}", running)
        if status == "healthy":
            break
        time.sleep(1)
    assert status == "healthy"


def test_the_healthcheck_does_not_start_python(image: dict[str, Any]) -> None:
    """Docker runs it each 30 s for ever. A Python start uses 60 times more CPU."""
    assert image["Healthcheck"]["Test"][:3] == ["CMD", "bash", "-c"]


# Runs the health command (the arguments) with no server, then with a server that
# answers each status, and prints the exit codes.
_HEALTH_RESULTS = """
import http.server, subprocess, sys, threading

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def do_GET(self):
        self.send_response(self.server.status if self.path == '/api/health' else 404)
        self.send_header('Content-Length', '3')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(b'200')
    def log_message(self, *args):
        pass

def code():
    return subprocess.run(sys.argv[1:], stderr=subprocess.DEVNULL).returncode

codes = [code()]
server = http.server.ThreadingHTTPServer(('127.0.0.1', 8000), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
for status in (200, 404, 500, 503):
    server.status = status
    codes.append(code())
print(codes)
"""


def test_the_healthcheck_passes_only_for_status_200(image: dict[str, Any]) -> None:
    command: list[str] = image["Healthcheck"]["Test"][1:]
    output = docker(
        "run",
        "--rm",
        "--entrypoint",
        "python",
        IMAGE,
        "-c",
        _HEALTH_RESULTS,
        *command,
    )
    assert output == "[1, 0, 1, 1, 1]"


def test_only_data_and_tmp_are_writable(running: str) -> None:
    code = (
        "import os\n"
        "for d in ['/', '/app', '/app/.venv', '/usr', '/etc', '/data', '/tmp']:\n"
        "    try:\n"
        "        open(os.path.join(d, 'wt-write-test'), 'w').close()\n"
        "        os.remove(os.path.join(d, 'wt-write-test'))\n"
        "        print(d)\n"
        "    except OSError:\n"
        "        pass\n"
    )
    writable = docker("exec", running, "python", "-c", code).split()

    assert writable == ["/data", "/tmp"]  # noqa: S108 (paths in the container)


def test_the_built_js_and_css_have_gzip_copies(image: dict[str, Any]) -> None:
    """WT sends the gzip copy to browsers that accept it (wt.api.static).

    The Dockerfile compresses only the files over 1 KiB. WT sends a smaller file as it is.
    """
    assert image
    code = (
        "import wt.api.static as s;"
        "files = [f for f in (s.STATIC_DIR / 'assets').iterdir()"
        " if f.suffix in ('.js', '.css') and f.stat().st_size > 1024];"
        "print(bool(files), all(f.with_name(f.name + '.gz').is_file() for f in files))"
    )
    assert run_python(code) == "True True"


# Read the ELF section names of each .so file (64-bit, little-endian: amd64 and arm64).
_DEBUG_SECTIONS = """
import pathlib, struct

def sections(data):
    shoff, = struct.unpack_from('<Q', data, 0x28)
    size, count, names = struct.unpack_from('<HHH', data, 0x3A)
    headers = [shoff + i * size for i in range(count)]
    strtab, = struct.unpack_from('<Q', data, headers[names] + 0x18)
    for header in headers:
        name, = struct.unpack_from('<I', data, header)
        yield data[strtab + name:data.index(b'\\0', strtab + name)].decode()

files = list(pathlib.Path('/app/.venv').rglob('*.so'))
debug = [str(f) for f in files if any(s.startswith('.debug_') for s in sections(f.read_bytes()))]
print(bool(files), debug)
"""


def test_the_venv_so_files_have_no_debug_sections(image: dict[str, Any]) -> None:
    """The build strips the debug data, so that the image is smaller."""
    assert image
    assert run_python(_DEBUG_SECTIONS) == "True []"


def test_the_frontend_has_only_the_latin_fonts(image: dict[str, Any]) -> None:
    """The PWA caches each font file. WT has only the latin and latin-ext subsets."""
    assert image
    code = (
        "import wt.api.static as s;"
        "print(sorted(f.stem[:-9]"  # The name without '-<8-character hash>'.
        " for f in (s.STATIC_DIR / 'assets').glob('*.woff2')))"
    )
    assert run_python(code) == str(
        ["geist-latin-ext-wght-normal", "geist-latin-wght-normal"]
    )
