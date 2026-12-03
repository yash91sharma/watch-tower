"""Release source parsing and URL formatting (pure): GitHub and Docker Hub."""

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import quote, urlsplit

# "owner/repo" on GitHub. Owners have letters, digits and "-". Repos also "." and "_"
# (at least one non-dot character, so "." and ".." are rejected).
_GITHUB_REPO = r"[A-Za-z0-9-]+/[A-Za-z0-9._-]*[A-Za-z0-9_-][A-Za-z0-9._-]*"
# "namespace/repo" on Docker Hub: lower case. Namespaces have letters and digits only.
_HUB_REPO = r"[a-z0-9]+/[a-z0-9]+(?:[._-][a-z0-9]+)*"
# A stored release source: "owner/repo" (GitHub) or "dockerhub:namespace/repo".
DOCKERHUB_PREFIX = "dockerhub:"
SOURCE_PATTERN = rf"^(?:{_GITHUB_REPO}|{DOCKERHUB_PREFIX}{_HUB_REPO})$"
_REPO = re.compile(_GITHUB_REPO)
_HUB = re.compile(_HUB_REPO)
_GITHUB_HOSTS = {"github.com", "www.github.com"}
_HUB_HOSTS = {"hub.docker.com", "www.hub.docker.com"}
# Image name prefixes of Docker Hub. An image with no registry is on Docker Hub too.
_HUB_REGISTRIES = ("docker.io/", "index.docker.io/", "registry-1.docker.io/")


class SourceKind(StrEnum):
    GITHUB = "github"
    DOCKERHUB = "dockerhub"


@dataclass(frozen=True)
class Source:
    """A stored release source, split into its kind and its repo name."""

    kind: SourceKind
    # "owner/repo" (GitHub) or "namespace/repo" (Docker Hub).
    name: str

    def release_url(self, tag: str) -> str:
        """The web page of the version `tag`."""
        if self.kind is SourceKind.GITHUB:
            return f"https://github.com/{self.name}/releases/tag/{quote(tag, safe='')}"
        namespace, _, repo = self.name.partition("/")
        page = f"_/{repo}" if namespace == "library" else f"r/{self.name}"
        return f"https://hub.docker.com/{page}/tags?name={quote(tag, safe='')}"


def release_source(value: str | None) -> str | None:
    """Give the stored release source from a URL or a short form. Else None.

    GitHub: a github.com URL or "owner/repo" gives "owner/repo". Docker Hub: a
    hub.docker.com URL or "dockerhub:namespace/repo" gives "dockerhub:namespace/repo".
    """
    value = (value or "").strip()
    if "://" in value:
        return _source_from_url(value)
    if value.startswith(DOCKERHUB_PREFIX):
        return value if _HUB.fullmatch(value.removeprefix(DOCKERHUB_PREFIX)) else None
    value = value.removesuffix(".git")
    return value if _REPO.fullmatch(value) else None


def _source_from_url(value: str) -> str | None:
    try:
        url = urlsplit(value)
        host = url.hostname
    except ValueError:
        return None
    parts = [part for part in url.path.split("/") if part]
    if url.scheme not in ("http", "https"):
        return None
    if host in _GITHUB_HOSTS and len(parts) >= 2:
        repo = f"{parts[0]}/{parts[1]}".removesuffix(".git")
        return repo if _REPO.fullmatch(repo) else None
    if host in _HUB_HOSTS and len(parts) >= 2 and parts[0] in ("r", "_"):
        # "/_/nginx" is an official image: "library/nginx".
        repo = f"library/{parts[1]}" if parts[0] == "_" else "/".join(parts[1:3])
        return f"{DOCKERHUB_PREFIX}{repo}" if _HUB.fullmatch(repo) else None
    return None


def dockerhub_source(image: str) -> str | None:
    """The Docker Hub source of an image name (no tag), for example "nginx" gives
    "dockerhub:library/nginx". None for an image on an other registry.
    """
    for registry in _HUB_REGISTRIES:
        if image.startswith(registry):
            image = image.removeprefix(registry)
            break
    parts = image.split("/")
    if parts[0] == "localhost":
        return None
    if len(parts) == 1:
        parts = ["library", *parts]
    repo = "/".join(parts)
    # A registry host with "." or ":" ("ghcr.io", "localhost:5000") does not match _HUB.
    return f"{DOCKERHUB_PREFIX}{repo}" if _HUB.fullmatch(repo) else None


def parse_source(stored: str) -> Source:
    """Split a stored release source (a value that release_source gave)."""
    if stored.startswith(DOCKERHUB_PREFIX):
        return Source(SourceKind.DOCKERHUB, stored.removeprefix(DOCKERHUB_PREFIX))
    return Source(SourceKind.GITHUB, stored)
