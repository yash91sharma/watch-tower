"""Tests for the UI settings in wt.config."""

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine
from sqlmodel import Session

from tests.wait import wait_until
from wt.bus import Bus, Topic
from wt.config import (
    Settings,
    load_settings,
    minutes_label,
    save_settings,
    watch_settings,
)
from wt.db.models import Setting


def test_defaults_on_an_empty_db(db_engine: Engine) -> None:
    settings = load_settings(db_engine)

    assert settings == Settings(
        check_interval_hours=24,
        restart_count=3,
        restart_window_minutes=10,
        llm_url=None,
        llm_model=None,
        metrics_interval_seconds=10,
        alert_preset="medium",
        traffic_alert_preset="medium",
        uptime_interval_minutes=360,
        uptime_failures=3,
        crash_alert=True,
        crash_wait_minutes=5,
    )


def test_save_and_load(db_engine: Engine) -> None:
    settings = Settings(
        check_interval_hours=6,
        restart_count=5,
        restart_window_minutes=15,
        llm_url="http://ollama:11434/",
        llm_model="qwen3:4b",
        metrics_interval_seconds=30,
        alert_preset="high",
        traffic_alert_preset="low",
        uptime_interval_minutes=30,
        uptime_failures=1,
        crash_alert=False,
        crash_wait_minutes=60,
    )

    save_settings(db_engine, settings)

    loaded = load_settings(db_engine)
    assert loaded == settings
    assert loaded.llm_url == "http://ollama:11434"


def test_save_twice_keeps_one_row_per_key(db_engine: Engine) -> None:
    save_settings(db_engine, Settings(check_interval_hours=6))
    save_settings(db_engine, Settings(check_interval_hours=8))

    assert load_settings(db_engine).check_interval_hours == 8
    with Session(db_engine) as session:
        assert session.get(Setting, "check_interval_hours") is not None


def test_unknown_keys_in_the_db_are_ignored(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        session.add(Setting(key="old_setting", value=1))
        session.add(Setting(key="ntfy_url", value="https://ntfy.example.com"))
        session.add(Setting(key="ntfy_topic", value="wt"))
        session.add(Setting(key="public_url", value="https://wt.example.com"))
        session.commit()

    assert load_settings(db_engine) == Settings()


def test_empty_strings_mean_not_set() -> None:
    settings = Settings.model_validate({"llm_url": " ", "llm_model": ""})

    assert settings.llm_url is None
    assert settings.llm_model is None


def test_the_form_text_of_the_interval_is_a_number() -> None:
    # The settings form sends the text of each input.
    settings = Settings.model_validate(
        {"metrics_interval_seconds": "30", "uptime_interval_minutes": "720"}
    )

    assert settings.metrics_interval_seconds == 30
    assert settings.uptime_interval_minutes == 720


@pytest.mark.parametrize(
    "values",
    [
        {"check_interval_hours": 0},
        {"restart_count": 1},
        {"restart_window_minutes": 0},
        # Upper limits: a very big number does not load back from SQLite (a float).
        {"check_interval_hours": 721},
        {"restart_count": 101},
        {"restart_window_minutes": 1441},
        {"restart_count": 1.7054105166433223e21},
        {"llm_url": "ftp://llm.example.com"},
        {"llm_url": "https://"},
        {"llm_url": "https://user:pass@llm.example.com"},
        {"llm_url": "https://llm.example.com/path?a=1"},
        {"llm_url": "https://llm.example.com/path#frag"},
        {"llm_url": "https://llm.example.com:99999"},
        {"llm_url": "https://llm.example.com/bad url"},
        {"llm_url": "https://llm.example.com\r\nX-Injected: 1"},
        {"llm_url": "ollama:11434"},
        {"llm_url": "http://llm:8000#override"},
        {"llm_model": "x" * 201},
        {"ntfy_url": "https://ntfy.example.com"},
        {"ntfy_topic": "wt"},
        {"public_url": "https://wt.example.com"},
        {"unknown": 1},
        # The poll interval is one of 5, 10, 15, 30, 60 s.
        {"metrics_interval_seconds": 0},
        {"metrics_interval_seconds": 7},
        {"metrics_interval_seconds": 120},
        {"metrics_interval_seconds": "x"},
        {"alert_preset": "extreme"},
        {"alert_preset": 1},
        {"traffic_alert_preset": "extreme"},
        # The uptime interval is one of 30 min, 1 h, 6 h, 12 h, 24 h.
        {"uptime_interval_minutes": 0},
        {"uptime_interval_minutes": 45},
        {"uptime_interval_minutes": 2880},
        {"uptime_failures": 0},
        {"uptime_failures": 11},
        {"crash_wait_minutes": 0},
        {"crash_wait_minutes": 1441},
        {"crash_alert": "maybe"},
    ],
)
def test_bad_values_fail(values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(values)


def test_the_upper_limits_save_and_load(db_engine: Engine) -> None:
    settings = Settings(
        check_interval_hours=720,
        restart_count=100,
        restart_window_minutes=1440,
        uptime_interval_minutes=1440,
        uptime_failures=10,
        crash_wait_minutes=1440,
    )

    save_settings(db_engine, settings)

    assert load_settings(db_engine) == settings


@pytest.mark.anyio
async def test_watch_settings_awaits_the_change_with_the_new_settings(
    db_engine: Engine,
) -> None:
    bus, seen = Bus(), asyncio.Queue[Settings]()

    async def on_change(settings: Settings) -> None:
        await seen.put(settings)

    task = asyncio.create_task(watch_settings(db_engine, bus, on_change))
    await wait_until(lambda: bus.subscriber_count == 1)
    save_settings(db_engine, Settings(metrics_interval_seconds=60))
    bus.publish(Topic.SETTINGS)

    async with asyncio.timeout(5):
        changed = await seen.get()
    task.cancel()

    assert changed.metrics_interval_seconds == 60


@pytest.mark.parametrize(
    ("minutes", "label"),
    [(1, "1 min"), (30, "30 min"), (60, "1 h"), (90, "90 min"), (1440, "24 h")],
)
def test_minutes_label(minutes: int, label: str) -> None:
    assert minutes_label(minutes) == label
