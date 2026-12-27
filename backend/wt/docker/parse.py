"""Parse rules for Docker data (pure functions): name, time, Compose project, exclude
label and image reference.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

PROJECT_LABEL = "com.docker.compose.project"
ENABLE_LABEL = "wt.enable"
SOURCE_LABEL = "org.opencontainers.image.source"
# The group of the containers with no Compose project.
OTHER_GROUP = "Other"

_IMAGE_ID = re.compile(r"^(sha256:)?[0-9a-f]{64}$")


class InvalidImageRefError(ValueError):
    pass


@dataclass(frozen=True)
class ImageRef:
    # The image name with the registry, for example "ghcr.io/owner/app". Empty for an image id.
    repo: str
    # None if the reference has only a digest.
    tag: str | None
    digest: str | None


def container_name(raw: str) -> str:
    """Docker names start with "/". WT names do not."""
    return raw.lstrip("/")


def container_path(name: str) -> str:
    """The page of a container in the UI."""
    return f"/containers/{quote(name, safe='')}"


def docker_time(stamp: str) -> datetime | None:
    """A Docker time in UTC, for example "2026-11-20T01:42:46.871458168Z". None if it
    is not a Docker time. Docker gives ns. Python keeps µs, so the rest is cut.
    """
    if not stamp.endswith("Z"):
        return None
    seconds, _, fraction = stamp[:-1].partition(".")
    try:
        time = datetime.fromisoformat(seconds).replace(tzinfo=UTC)
    except ValueError:
        return None
    if fraction.isdigit():
        time = time.replace(microsecond=int(fraction[:6].ljust(6, "0")))
    return time


def compose_project(labels: Mapping[str, str]) -> str | None:
    return labels.get(PROJECT_LABEL) or None


def group_label(project: str | None) -> str:
    """The group of a container in the list: its Compose project, or "Other"."""
    return project or OTHER_GROUP


def is_excluded(labels: Mapping[str, str]) -> bool:
    """True if the label wt.enable is "false" (any case)."""
    return labels.get(ENABLE_LABEL, "").strip().lower() == "false"


def parse_image(ref: str) -> ImageRef:
    """Split an image reference into repo, tag and digest. No tag and no digest: "latest"."""
    ref = ref.strip()
    if _IMAGE_ID.match(ref):
        return ImageRef("", None, ref if ref.startswith("sha256:") else f"sha256:{ref}")
    name, _, digest = ref.partition("@")
    # A ":" after the last "/" starts the tag. A ":" before it is a registry port.
    colon = name.rfind(":")
    if colon > name.rfind("/"):
        repo, tag = name[:colon], name[colon + 1 :]
        if not tag:
            raise InvalidImageRefError(f"Empty tag in {ref!r}")
    else:
        repo, tag = name, None
    if not repo or ("@" in ref and not digest):
        raise InvalidImageRefError(f"Not an image reference: {ref!r}")
    if tag is None and not digest:
        tag = "latest"
    return ImageRef(repo, tag, digest or None)
