"""Tests for wt.versions.updates: which update rows need new notes (DB)."""

from dataclasses import asdict
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, RepoCache, Severity, SummaryStatus, Update
from wt.llm.summary import SummaryResult
from wt.versions.rules import Release
from wt.versions.updates import UpdatePlan, plan_updates, save_updates

NOTES = "## 1.2\n\nNotes 1.2\n\n## 1.1\n\nNotes 1.1"


def setup_rows(engine: Engine, tag: str) -> Container:
    """A container "web" on `tag`, and the cache of its repo with latest 1.2."""
    releases = [Release(version, f"Notes {version}") for version in ("1.2", "1.1")]
    with Session(engine) as session:
        session.add(
            RepoCache(
                repo="o/web",
                latest_tag="1.2",
                releases=[asdict(item) for item in releases],
                fetched_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.add(
            Container(
                host_id=LOCAL_HOST_ID, name="web", tag=tag, release_source="o/web"
            )
        )
        session.commit()
        return session.exec(select(Container)).one()


def add_update(engine: Engine, container_id: int, from_version: str) -> None:
    with Session(engine) as session:
        session.add(
            Update(
                container_id=container_id,
                from_version=from_version,
                to_version="1.2",
                severity=Severity.NORMAL,
                release_notes="old",
            )
        )
        session.commit()


def test_a_container_with_an_update_gets_a_plan(db_engine: Engine) -> None:
    row = setup_rows(db_engine, "1.0")
    assert row.id is not None

    assert plan_updates(db_engine, [row]) == [
        UpdatePlan(row.id, "web", "1.0", "1.2", NOTES)
    ]


def test_an_up_to_date_container_gets_no_plan(db_engine: Engine) -> None:
    row = setup_rows(db_engine, "1.2")

    assert plan_updates(db_engine, [row]) == []


def test_a_row_for_the_same_running_version_gets_no_plan(db_engine: Engine) -> None:
    row = setup_rows(db_engine, "1.0")
    assert row.id is not None
    add_update(db_engine, row.id, "1.0")

    assert plan_updates(db_engine, [row]) == []


def test_a_new_running_version_gets_a_new_plan(db_engine: Engine) -> None:
    row = setup_rows(db_engine, "1.1")
    assert row.id is not None
    add_update(db_engine, row.id, "1.0")

    assert plan_updates(db_engine, [row]) == [
        UpdatePlan(row.id, "web", "1.1", "1.2", "## 1.2\n\nNotes 1.2")
    ]


def test_a_saved_new_version_deletes_the_rows_of_older_versions(
    db_engine: Engine,
) -> None:
    web = setup_rows(db_engine, "1.0")
    assert web.id is not None
    with Session(db_engine) as session:
        # The update to 1.1 of the last check. 1.2 is now the latest.
        session.add(
            Update(
                container_id=web.id,
                from_version="1.0",
                to_version="1.1",
                severity=Severity.NORMAL,
                release_notes="Notes 1.1",
            )
        )
        session.commit()
    plan = UpdatePlan(web.id, "web", "1.0", "1.2", NOTES)
    summary = SummaryResult(Severity.NORMAL, "", "", SummaryStatus.NONE)

    save_updates(db_engine, [(plan, summary)])

    with Session(db_engine) as session:
        rows = session.exec(select(Update)).all()
    assert [(row.to_version, row.release_notes) for row in rows] == [("1.2", NOTES)]
