"""Repo cache: the last fetch for each release source, in the `repo_cache` table.

GitHub: one row per repo. WT gets the release list only when the latest tag changes. A
failed fetch, or a latest tag that is not a version, saves the error text. A good fetch
clears it. For an error, WT saves no ETag, so that the next run gets the full answer
again (not a 304).

Docker Hub: one row per repo and tag kind (see cache_key). The row keeps the tags of
that kind, with no release notes.
"""

from collections.abc import Awaitable, Callable, Collection
from typing import Any, cast

from sqlalchemy import Engine
from sqlalchemy.orm import QueryableAttribute, defer
from sqlalchemy.sql.base import ExecutableOption
from sqlmodel import Session, col, select

from wt import clock
from wt.db.models import RepoCache
from wt.versions.dockerhub import DockerHub
from wt.versions.fetch import FetchError, RateLimitedError
from wt.versions.github import Fetched, GitHub, NoRelease, NotModified
from wt.versions.rules import (
    Release,
    filter_flavor,
    flavor_name,
    is_version_tag,
)
from wt.versions.source import SourceKind, parse_source


def cache_key(source: str | None, tag: str | None) -> str:
    """The repo cache row of a container. "" with no source.

    GitHub: the source. Docker Hub: the source and the tag kind, for example
    "dockerhub:library/postgres@2-alpine", because each tag kind has its own latest tag.
    """
    if not source:
        return ""
    kind = flavor_name(tag) if tag else None
    if parse_source(source).kind is SourceKind.GITHUB or kind is None:
        return source
    return f"{source}@{kind}"


def cached_releases(cache: RepoCache) -> list[Release]:
    return [Release(**item) for item in cache.releases]


def status_caches(session: Session) -> dict[str, RepoCache]:
    """All repo caches by repo, for the version status. One query.

    The release lists are big and the status does not use them, so they are not loaded.
    Do not read `releases` from these rows after the session closes.
    """
    rows = session.exec(select(RepoCache).options(_without_releases()))
    return {row.repo: row for row in rows}


def status_cache(session: Session, key: str) -> RepoCache | None:
    """One repo cache by key, with `releases` deferred. None if missing or empty key."""
    if not key:
        return None
    return session.exec(
        select(RepoCache).where(RepoCache.repo == key).options(_without_releases())
    ).first()


def _without_releases() -> ExecutableOption:
    # SQLModel types the column as a list. It is a mapped attribute at run time.
    return defer(cast(QueryableAttribute[Any], RepoCache.releases))


def load_releases(session: Session, repos: Collection[str]) -> dict[str, list[Release]]:
    """The release list of each repo, with the notes."""
    if not repos:
        return {}
    rows = session.exec(
        select(RepoCache)
        .where(col(RepoCache.repo).in_(repos))
        # The session can have these rows already, with no releases (status_caches).
        .execution_options(populate_existing=True)
    )
    return {row.repo: cached_releases(row) for row in rows}


async def update_repo_cache(cache: RepoCache, github: GitHub, repo: str) -> None:
    """Fetch the latest release of `repo` and mutate `cache` in place."""
    latest = await github.latest(repo, cache.etag)
    match latest:
        case NotModified():
            cache.error = None
        case NoRelease():
            _set_error(cache, "The repo has no release on GitHub")
        case Fetched(release=release) if not is_version_tag(release.tag):
            _set_error(
                cache, f"The latest release tag {release.tag!r} is not a version"
            )
        case _:
            # Fetched with a valid version tag.
            tag = latest.release.tag
            if tag != cache.latest_tag or not cache.releases:
                releases = await github.releases(repo)
                cache.releases = [item.to_dict() for item in releases]
            cache.latest_tag, cache.etag, cache.error = tag, latest.etag, None


async def update_tags_cache(
    cache: RepoCache, hub: DockerHub, repo: str, running: str
) -> None:
    """Fetch Docker Hub tags of `repo` and mutate `cache` in place."""
    tags = await hub.tags(repo)
    latest, matched = filter_flavor(tags, running)
    if latest is None:
        _set_error(cache, "Docker Hub has no tag of the same kind as the running tag")
    else:
        cache.releases = [Release(tag, "").to_dict() for tag in matched]
        cache.latest_tag, cache.error = latest, None


async def refresh_one_cache(
    cache: RepoCache, update: Callable[[RepoCache], Awaitable[None]]
) -> None:
    """Run `update(cache)`, turning `FetchError` into `cache.error` and stamping time.

    A rate limit is not a result: the cache does not change, and the caller gets the error.
    """
    try:
        await update(cache)
    except RateLimitedError:
        raise
    except FetchError as error:
        cache.error = str(error)
    cache.fetched_at = clock.now()


def load_cache(engine: Engine, key: str) -> RepoCache:
    """The `RepoCache` row for `key`, or a new blank row."""
    with Session(engine) as session:
        return session.get(RepoCache, key) or RepoCache(repo=key)


def save_cache(engine: Engine, cache: RepoCache) -> None:
    """Add or change the row."""
    with Session(engine) as session:
        session.merge(cache)
        session.commit()


def _set_error(cache: RepoCache, text: str) -> None:
    cache.latest_tag, cache.etag, cache.error = None, None, text
