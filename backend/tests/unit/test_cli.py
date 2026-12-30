"""Tests for the `wt` command."""

import asyncio
import logging
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi import FastAPI

from wt.bus import Bus, Message, Topic
from wt.cli import main

SUBCOMMANDS = ["serve", "reset-admin", "revoke-sessions", "notify", "openapi"]


def test_help_lists_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])

    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in SUBCOMMANDS:
        assert name in out


def test_no_subcommand_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main([])

    assert exc.value.code == 2
    assert "required" in capsys.readouterr().err


def test_script_is_installed() -> None:
    script = Path(sys.executable).with_name("wt")

    result = subprocess.run(
        [script, "--help"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    for name in SUBCOMMANDS:
        assert name in result.stdout


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_logging")
def test_serve_runs_uvicorn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    configs: list[uvicorn.Config] = []

    def fake_run(self: uvicorn.Server) -> None:
        configs.append(self.config)
        self.started = True

    monkeypatch.setattr("wt.cli.uvicorn.Server.run", fake_run)
    monkeypatch.setenv("WT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WT_LOG_LEVEL", "WARNING")

    main(["serve"])

    [config] = configs
    assert isinstance(config.app, FastAPI)
    assert (config.host, config.port, config.workers) == ("0.0.0.0", 8000, 1)  # noqa: S104
    assert not config.proxy_headers
    assert not config.server_header
    assert config.log_config is None
    # With a page open, WT stops before Docker kills it (10 s).
    assert config.timeout_graceful_shutdown == 1
    assert logging.getLogger().level == logging.WARNING


@pytest.mark.usefixtures("restore_logging")
def test_serve_gives_an_exit_code_when_the_server_does_not_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fake_run(self: uvicorn.Server) -> None:
        pass

    monkeypatch.setattr("wt.cli.uvicorn.Server.run", fake_run)
    monkeypatch.setenv("WT_DATA_DIR", str(tmp_path))

    with pytest.raises(SystemExit) as exc:
        main(["serve"])

    assert exc.value.code == 3


@pytest.mark.usefixtures("restore_logging")
def test_a_stop_ends_the_live_streams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An open page does not close its stream, and Docker kills WT after 10 s."""
    messages: list[Message] = []

    async def fake_shutdown(self: uvicorn.Server, sockets: object = None) -> None:
        pass

    def fake_run(self: uvicorn.Server) -> None:
        self.started = True

        async def stop() -> None:
            app = self.config.app
            assert isinstance(app, FastAPI)
            bus = Bus()
            app.state.ctx = SimpleNamespace(bus=bus)
            with bus.subscribe([Topic.AUTH]) as subscription:
                await self.shutdown()
                messages.append(await subscription.get())

        asyncio.run(stop())

    monkeypatch.setattr("wt.cli.uvicorn.Server.shutdown", fake_shutdown)
    monkeypatch.setattr("wt.cli.uvicorn.Server.run", fake_run)
    monkeypatch.setenv("WT_DATA_DIR", str(tmp_path))

    main(["serve"])

    assert messages == [Message(Topic.AUTH, {"token_hash": None})]


def test_revoke_sessions_deletes_sessions_and_keeps_admin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from sqlmodel import Session, select

    from wt.auth import sessions
    from wt.auth.admin import create_admin
    from wt.clock import now
    from wt.db import open_db
    from wt.db.models import Admin, AuthSession, Passkey, PushSubscription

    monkeypatch.setenv("WT_DATA_DIR", str(tmp_path))
    engine = open_db(tmp_path)
    create_admin(engine, "hash", "SECRET", 1)
    sessions.create_session(engine, sessions.new_browser_token())
    with Session(engine) as session:
        session.add(
            PushSubscription(
                endpoint_hash="h1",
                endpoint="https://fcm.googleapis.com/fcm/send/1",
                p256dh="p",
                auth="a",
                label="Pixel",
                created=now(),
            )
        )
        session.add(
            Passkey(
                credential_id="dGVzdC1jcmVkLTE",
                public_key="cHVibGljLWtleS0x",
                sign_count=0,
                rp_id="wt.example.com",
                transports=["internal"],
                backed_up=True,
                label="Pixel 10 Pro",
                created=now(),
            )
        )
        session.commit()
    engine.dispose()

    main(["revoke-sessions"])

    out = capsys.readouterr().out
    assert "revoked" in out.lower()
    engine = open_db(tmp_path)
    try:
        with Session(engine) as session:
            assert session.exec(select(Admin)).first() is not None
            assert session.exec(select(AuthSession)).first() is None
            assert session.exec(select(PushSubscription)).first() is not None
            assert session.exec(select(Passkey)).first() is not None
    finally:
        engine.dispose()


def test_notify_cli_sends_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import httpx
    import respx
    from fakes.push.crypto import make_subscriber

    from wt.db import open_db
    from wt.notify.push import save_subscription

    push_url = "http://push.test:8000"
    endpoint = f"{push_url}/sub/1"
    monkeypatch.setenv("WT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WT_PUSH_TEST_URL", push_url)

    # 0 subscriptions -> exits 1.
    with pytest.raises(SystemExit) as exc:
        main(["notify", "--title", "Backup", "--body", "Done"])
    assert exc.value.code == 1
    assert "No device is subscribed" in capsys.readouterr().err

    # Invalid path -> exits 2.
    with pytest.raises(SystemExit) as exc:
        main(["notify", "--title", "Backup", "--body", "Done", "--path", "http://evil"])
    assert exc.value.code == 2

    # Add a subscription -> 201 exits 0, 500 exits 1.
    engine = open_db(tmp_path)
    _, pub, auth = make_subscriber()
    save_subscription(engine, endpoint, pub, auth, "Pixel", None)
    engine.dispose()

    with respx.mock:
        respx.post(endpoint).mock(return_value=httpx.Response(201))
        main(
            [
                "notify",
                "--title",
                "Backup",
                "--body",
                "Done",
                "--priority",
                "high",
                "--path",
                "/apps",
            ]
        )
    assert "Notification sent." in capsys.readouterr().out

    with respx.mock:
        respx.post(endpoint).mock(return_value=httpx.Response(500))
        with pytest.raises(SystemExit) as exc:
            main(["notify", "--title", "Backup", "--body", "Done"])
    assert exc.value.code == 1
    assert "No device accepted" in capsys.readouterr().err
