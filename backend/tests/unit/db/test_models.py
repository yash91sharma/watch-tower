"""Tests for the tables in wt.db.models."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, select

from wt.db.models import (
    Admin,
    AuthSession,
    Container,
    ContainerSample,
    Event,
    EventKind,
    Host,
    MetricTier,
    Passkey,
    PushSubscription,
    RepoCache,
    Setting,
    Severity,
    Update,
    VmSample,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def add_container(session: Session, name: str = "app") -> Container:
    if session.get(Host, 1) is None:
        session.add(Host(id=1, name="local"))
        session.commit()
    container = Container(host_id=1, name=name)
    session.add(container)
    session.commit()
    return container


def add_twice(engine: Engine, first: SQLModel, second: SQLModel) -> None:
    """Add `first`, then check that the DB rejects `second`."""
    with Session(engine) as session:
        session.add(first)
        session.commit()
    with Session(engine) as session:
        session.add(second)
        with pytest.raises(IntegrityError):
            session.commit()


def test_container_defaults(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        container = add_container(session)

        assert container.id is not None
        assert container.docker_id is None
        assert container.image is None
        assert container.tag is None
        assert container.enabled is True
        assert container.source_confirmed is False
        # No health overrides: the Settings defaults apply.
        assert container.uptime_url is None
        assert container.uptime_interval_minutes is None
        assert container.uptime_failures is None
        assert container.crash_alert is None
        assert container.crash_wait_minutes is None


def test_container_name_is_unique_per_host(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        add_container(session, "app")
        session.add(Container(host_id=1, name="app"))
        with pytest.raises(IntegrityError):
            session.commit()


def test_same_container_name_on_two_hosts(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        add_container(session, "app")
        session.add(Host(id=2, name="other"))
        session.commit()
        session.add(Container(host_id=2, name="app"))
        session.commit()


def test_container_needs_a_host(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        session.add(Container(host_id=99, name="app"))
        with pytest.raises(IntegrityError):
            session.commit()


def test_update_is_unique_per_container_and_version(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        container_id = add_container(session).id
    assert container_id is not None

    def update() -> Update:
        return Update(
            container_id=container_id,
            from_version="1.0",
            to_version="1.1",
            severity=Severity.NORMAL,
            release_notes="Fixes",
        )

    add_twice(db_engine, update(), update())


def test_primary_keys_reject_duplicates(db_engine: Engine) -> None:
    add_twice(db_engine, RepoCache(repo="a/b"), RepoCache(repo="a/b"))
    add_twice(db_engine, Setting(key="k", value=1), Setting(key="k", value=2))
    add_twice(
        db_engine,
        AuthSession(
            token_hash="h",
            browser_hash="b",
            created=T0,
            expires=T0,
            last_seen=T0,
            verified_at=T0,
        ),
        AuthSession(
            token_hash="h",
            browser_hash="b",
            created=T0,
            expires=T0,
            last_seen=T0,
            verified_at=T0,
        ),
    )


def test_times_come_back_in_utc(db_engine: Engine) -> None:
    plus_two = timezone(timedelta(hours=2))
    with Session(db_engine) as session:
        container_id = add_container(session).id
        assert container_id is not None
        session.add(
            Event(
                container_id=container_id,
                kind=EventKind.BECAME_UNHEALTHY,
                time=datetime(2026, 1, 1, 2, 0, tzinfo=plus_two),
            )
        )
        session.commit()

    with Session(db_engine) as session:
        event = session.exec(select(Event)).one()

    assert event.time == T0
    assert event.time.tzinfo == UTC
    assert event.kind is EventKind.BECAME_UNHEALTHY


def test_naive_time_is_rejected(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        session.add(
            AuthSession(
                token_hash="h",
                browser_hash="b",
                created=T0,
                expires=T0,
                last_seen=datetime(2026, 1, 1),
                verified_at=T0,
            )
        )
        with pytest.raises(Exception, match="timezone"):
            session.commit()


def test_json_values_round_trip(db_engine: Engine) -> None:
    releases = [{"tag": "v1.1", "body": "Fixes", "draft": False}]
    with Session(db_engine) as session:
        session.add(RepoCache(repo="a/b", releases=releases, fetched_at=T0))
        session.add(Setting(key="check_interval_hours", value=24))
        session.add(Admin(password_hash="hash", totp_secret="secret", last_totp_step=5))
        session.commit()

    with Session(db_engine) as session:
        cache = session.get(RepoCache, "a/b")
        setting = session.get(Setting, "check_interval_hours")

    assert cache is not None
    assert cache.releases == releases
    assert setting is not None
    assert setting.value == 24


def test_enums_are_stored_as_values(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        container_id = add_container(session).id
        assert container_id is not None
        session.add(
            Event(container_id=container_id, kind=EventKind.RESTART_LOOP, time=T0)
        )
        session.add(
            Update(
                container_id=container_id,
                from_version="1.0",
                to_version="1.1",
                severity=Severity.CRITICAL,
                release_notes="CVE-2026-1",
            )
        )
        session.commit()

    with db_engine.connect() as conn:
        kind = conn.execute(text("SELECT kind FROM event")).scalar_one()
        severity = conn.execute(text('SELECT severity FROM "update"')).scalar_one()
    assert (kind, severity) == ("restart_loop", "critical")


def vm_sample(tier: MetricTier = MetricTier.MINUTE) -> VmSample:
    return VmSample(
        host_id=1,
        tier=tier,
        time=T0,
        cpu_percent=None,
        mem_used=1,
        mem_total=2,
        swap_used=0,
        swap_total=0,
        load_1=0.5,
        load_5=0.4,
        load_15=0.3,
        disk_used=1,
        disk_total=2,
        disk_read_bps=None,
        disk_write_bps=None,
        net_rx_bps=None,
        net_tx_bps=None,
    )


def container_sample(container_id: int) -> ContainerSample:
    return ContainerSample(
        container_id=container_id,
        tier=MetricTier.MINUTE,
        time=T0,
        cpu_percent=1.5,
        mem_used=100,
        mem_limit=1000,
        net_rx_bps=None,
        net_tx_bps=None,
        disk_read_bps=None,
        disk_write_bps=None,
    )


def test_a_sample_is_unique_per_target_tier_and_time(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        container_id = add_container(session).id
    assert container_id is not None

    add_twice(db_engine, vm_sample(), vm_sample())
    add_twice(db_engine, container_sample(container_id), container_sample(container_id))
    with Session(db_engine) as session:
        session.add(vm_sample(MetricTier.HOUR))
        session.commit()
        assert len(session.exec(select(VmSample)).all()) == 2


def test_the_tier_is_stored_as_its_value(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        add_container(session)
        session.add(vm_sample(MetricTier.QUARTER))
        session.commit()

    with db_engine.connect() as conn:
        assert conn.execute(text("SELECT tier FROM vm_sample")).scalar_one() == "15m"


def test_a_container_delete_deletes_its_samples(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        container = add_container(session)
        assert container.id is not None
        session.add(container_sample(container.id))
        session.commit()
        session.delete(container)
        session.commit()

        assert session.exec(select(ContainerSample)).all() == []


def test_push_subscription_endpoint_hash_is_unique(db_engine: Engine) -> None:
    def sub() -> PushSubscription:
        return PushSubscription(
            endpoint_hash="abc123",
            endpoint="https://fcm.googleapis.com/fcm/send/token",
            p256dh="pub",
            auth="auth",
            label="Pixel 10 Pro",
            created=T0,
        )

    add_twice(db_engine, sub(), sub())


def test_passkey_credential_id_is_unique_and_round_trips(db_engine: Engine) -> None:
    def key(last_used: datetime | None = None) -> Passkey:
        return Passkey(
            credential_id="dGVzdC1jcmVkLTE",
            public_key="cHVibGljLWtleS0x",
            sign_count=0,
            rp_id="wt.example.com",
            transports=["internal", "hybrid"],
            backed_up=True,
            label="Pixel 10 Pro",
            created=T0,
            last_used=last_used,
        )

    add_twice(db_engine, key(), key(last_used=T0))
    with Session(db_engine) as session:
        saved = session.exec(select(Passkey)).one()

    assert saved.id is not None
    assert saved.transports == ["internal", "hybrid"]
    assert saved.backed_up is True
    assert saved.created == T0
    assert saved.last_used is None


@pytest.mark.parametrize(
    "kind",
    [EventKind.DOWN, EventKind.UP, EventKind.CRASHED, EventKind.CRASH_RECOVERED],
)
def test_health_check_event_kinds_save_and_load(
    db_engine: Engine, kind: EventKind
) -> None:
    with Session(db_engine) as session:
        container_id = add_container(session).id
        assert container_id is not None
        session.add(Event(container_id=container_id, kind=kind, time=T0))
        session.commit()

    with Session(db_engine) as session:
        assert session.exec(select(Event)).one().kind is kind
