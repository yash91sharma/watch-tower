"""Tests for wt.auth.passkeys: RP ID/origin checks, challenge store and WebAuthn ceremonies."""

import re

import pytest
from sqlalchemy import Engine
from sqlmodel import Session
from webauthn.helpers import bytes_to_base64url

from tests.webauthn_fake import FakeAuthenticator
from wt.auth.passkeys import (
    ADMIN_DISPLAY_NAME,
    MAX_PASSKEYS,
    MAX_PENDING_CHALLENGES,
    PasskeyChallenges,
    PasskeyError,
    PasskeyExistsError,
    PasskeyLimitError,
    PasskeyNotFoundError,
    _save_login_use,  # pyright: ignore[reportPrivateUsage]
    begin_authentication,
    begin_registration,
    delete_passkey,
    finish_authentication,
    finish_registration,
    has_passkeys,
    list_passkeys,
    rp_id_from_host,
    webauthn_origin,
)
from wt.clock import FakeClock
from wt.db.models import Passkey

USER_ID = "MDEyMzQ1Njc4OWFiY2RlZg"


def exact(message: str) -> str:
    """A pytest `match` pattern for the full error text."""
    return f"^{re.escape(message)}$"


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("wt.example.com", "wt.example.com"),
        ("WT.Example.COM:8443", "wt.example.com"),
        ("localhost:5173", "localhost"),
        ("wt", "wt"),
        (".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61]),) * 2,
    ],
)
def test_rp_id_from_host_accepts_valid_domains(host: str, expected: str) -> None:
    assert rp_id_from_host(host) == expected


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "192.168.1.50",
        "127.0.0.1:8000",
        "[::1]:8000",
        "-bad.example.com",
        "bad..example.com",
        "wt.example.com/path",
        "user@wt.example.com",
        "a" * 254,
        ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 62]),
    ],
)
def test_rp_id_from_host_rejects_invalid_hosts_and_ips(host: str | None) -> None:
    assert rp_id_from_host(host) is None


@pytest.mark.parametrize(
    ("origin", "host", "expected"),
    [
        (
            "https://wt.example.com",
            "wt.example.com",
            ("wt.example.com", "https://wt.example.com"),
        ),
        (
            "https://wt.example.com",
            "wt.example.com:443",
            ("wt.example.com", "https://wt.example.com"),
        ),
        (
            "https://wt.example.com:8443",
            "wt.example.com:8443",
            ("wt.example.com", "https://wt.example.com:8443"),
        ),
        (
            "http://localhost:5173",
            "localhost:5173",
            ("localhost", "http://localhost:5173"),
        ),
        ("http://localhost", "localhost", ("localhost", "http://localhost")),
    ],
)
def test_webauthn_origin_accepts_https_and_localhost(
    origin: str, host: str, expected: tuple[str, str]
) -> None:
    assert webauthn_origin(origin, host) == expected


@pytest.mark.parametrize(
    ("origin", "host", "match"),
    [
        (None, "wt.example.com", "Give a valid Origin header."),
        (
            "https://wt.example.com/path",
            "wt.example.com",
            "Give a valid Origin header.",
        ),
        ("https://wt.example.com", None, "Give a valid Host header."),
        ("https://wt.example.com", "wt.example.com/path", "Give a valid Host header."),
        ("https://evil.example.com", "wt.example.com", "Origin does not match Host."),
        (
            "https://wt.example.com:8443",
            "wt.example.com",
            "Origin does not match Host.",
        ),
        (
            "https://192.168.1.10",
            "192.168.1.10",
            "Passkeys need a domain name, not an IP address.",
        ),
        (
            "http://wt.example.com",
            "wt.example.com",
            "Passkeys need HTTPS (or localhost).",
        ),
    ],
)
def test_webauthn_origin_rejects_bad_headers(
    origin: str | None, host: str | None, match: str
) -> None:
    with pytest.raises(PasskeyError, match=exact(match)):
        webauthn_origin(origin, host)


def test_challenges_are_one_time_expire_evict_oldest_and_separate_pools(
    clock: FakeClock,
) -> None:
    store = PasskeyChallenges()

    first = store.issue("register", "wt.example.com", "https://wt.example.com")
    first_b64 = bytes_to_base64url(first)

    # Login pool cannot consume a register challenge, and login spam cannot evict it.
    with pytest.raises(PasskeyError):
        store.consume("login", first_b64)
    for _ in range(MAX_PENDING_CHALLENGES + 4):
        store.issue("login", "wt.example.com", "https://wt.example.com")

    popped = store.consume("register", first_b64)
    assert popped.rp_id == "wt.example.com"
    assert popped.origin == "https://wt.example.com"

    # Second consume of the same challenge fails.
    with pytest.raises(
        PasskeyError, match=exact("The passkey challenge expired or is not valid.")
    ):
        store.consume("register", first_b64)

    # Expiry at 5 minutes.
    expiring = bytes_to_base64url(
        store.issue("login", "wt.example.com", "https://wt.example.com")
    )
    clock.advance(300)
    with pytest.raises(PasskeyError):
        store.consume("login", expiring)

    # Evicts the oldest challenge when full.
    issued = [
        bytes_to_base64url(
            store.issue("login", "wt.example.com", "https://wt.example.com")
        )
        for _ in range(MAX_PENDING_CHALLENGES + 1)
    ]
    with pytest.raises(PasskeyError):
        store.consume("login", issued[0])
    assert store.consume("login", issued[-1]).rp_id == "wt.example.com"


def test_register_list_authenticate_and_delete_synced_passkey(
    db_engine: Engine, clock: FakeClock
) -> None:
    challenges = PasskeyChallenges()
    auth = FakeAuthenticator(backed_up=True, sign_count=0)

    assert not has_passkeys(db_engine, None)
    assert not has_passkeys(db_engine, "wt.example.com")

    reg_options = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    assert reg_options["rp"] == {"name": "Watch Tower", "id": "wt.example.com"}
    assert reg_options["user"]["id"] == USER_ID
    assert reg_options["excludeCredentials"] == []

    reg_cred = auth.register(
        challenge_b64=reg_options["challenge"],
        rp_id="wt.example.com",
        origin="https://wt.example.com",
        transports=["internal", "hybrid"],
    )
    saved = finish_registration(db_engine, challenges, reg_cred, "Pixel 10 Pro")
    assert saved.label == "Pixel 10 Pro"
    assert saved.backed_up is True
    assert saved.last_used is None
    assert has_passkeys(db_engine, "wt.example.com")
    assert not has_passkeys(db_engine, "other.example.com")

    # Next registration excludes the saved credential with its transports.
    reg_options_2 = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    assert reg_options_2["excludeCredentials"] == [
        {
            "id": auth.credential_id_b64,
            "type": "public-key",
            "transports": ["internal", "hybrid"],
        }
    ]

    # Authenticate updates last_used even when sign_count stays 0.
    clock.advance(60)
    login_options = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    assert login_options["allowCredentials"] == []
    assert login_options["userVerification"] == "required"

    assertion = auth.authenticate(
        challenge_b64=login_options["challenge"],
        rp_id="wt.example.com",
        origin="https://wt.example.com",
        user_handle_b64=USER_ID,
    )
    finish_authentication(db_engine, challenges, assertion)

    [listed] = list_passkeys(db_engine)
    assert listed.last_used == clock.now()

    assert delete_passkey(db_engine, saved.id) is True
    assert delete_passkey(db_engine, saved.id) is False
    assert list_passkeys(db_engine) == []


def test_hardware_key_sign_count_advances_and_rejects_replay(
    db_engine: Engine, clock: FakeClock
) -> None:
    challenges = PasskeyChallenges()
    hw = FakeAuthenticator(backed_up=False, sign_count=5)

    reg_opts = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    finish_registration(
        db_engine,
        challenges,
        hw.register(
            challenge_b64=reg_opts["challenge"],
            rp_id="wt.example.com",
            origin="https://wt.example.com",
        ),
        "YubiKey",
    )

    # Valid sign_count=6 succeeds.
    opts_1 = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    finish_authentication(
        db_engine,
        challenges,
        hw.authenticate(
            challenge_b64=opts_1["challenge"],
            rp_id="wt.example.com",
            origin="https://wt.example.com",
            sign_count=6,
        ),
    )

    # Replayed sign_count=6 fails (cloned hardware key).
    opts_2 = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    with pytest.raises(PasskeyError):
        finish_authentication(
            db_engine,
            challenges,
            hw.authenticate(
                challenge_b64=opts_2["challenge"],
                rp_id="wt.example.com",
                origin="https://wt.example.com",
                sign_count=6,
            ),
        )


def test_registration_and_authentication_error_cases(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    challenges = PasskeyChallenges()
    auth = FakeAuthenticator()

    # Begin authentication fails when no passkey exists for rp_id.
    with pytest.raises(
        PasskeyError, match=exact("No passkey is set up for this host.")
    ):
        begin_authentication(
            db_engine, challenges, "wt.example.com", "https://wt.example.com"
        )

    # Malformed credential JSON or id/rawId mismatch fails cleanly.
    with pytest.raises(
        PasskeyError, match=exact("Invalid passkey registration payload.")
    ):
        finish_registration(db_engine, challenges, {"bad": True}, "Pixel")
    with pytest.raises(PasskeyError, match=exact("Invalid passkey login payload.")):
        finish_authentication(db_engine, challenges, {"bad": True})

    opts = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    mismatched_id = auth.register(
        challenge_b64=opts["challenge"],
        rp_id="wt.example.com",
        origin="https://wt.example.com",
    )
    mismatched_id["id"] = "YWJjZGVmZ2hpamtsbW5vcA"
    with pytest.raises(
        PasskeyError, match=exact("Credential ID does not match rawId.")
    ):
        finish_registration(db_engine, challenges, mismatched_id, "Pixel")

    # UV=False fails registration (userVerification="required").
    opts_no_uv = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    with pytest.raises(PasskeyError, match=exact("Passkey registration check failed.")):
        finish_registration(
            db_engine,
            challenges,
            auth.register(
                challenge_b64=opts_no_uv["challenge"],
                rp_id="wt.example.com",
                origin="https://wt.example.com",
                uv=False,
            ),
            "Pixel",
        )

    # Register valid passkey, then test duplicate credential_id -> PasskeyExistsError.
    opts_ok = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    finish_registration(
        db_engine,
        challenges,
        auth.register(
            challenge_b64=opts_ok["challenge"],
            rp_id="wt.example.com",
            origin="https://wt.example.com",
            transports=["internal", "unknown-transport"],
        ),
        "Pixel",
    )

    opts_dup = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    with pytest.raises(
        PasskeyExistsError, match=exact("This passkey is already saved.")
    ):
        finish_registration(
            db_engine,
            challenges,
            auth.register(
                challenge_b64=opts_dup["challenge"],
                rp_id="wt.example.com",
                origin="https://wt.example.com",
            ),
            "Pixel 2",
        )

    # Unknown credential -> PasskeyNotFoundError.
    stranger = FakeAuthenticator()
    login_opts = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    with pytest.raises(PasskeyNotFoundError, match=exact("Passkey not found.")):
        finish_authentication(
            db_engine,
            challenges,
            stranger.authenticate(
                challenge_b64=login_opts["challenge"],
                rp_id="wt.example.com",
                origin="https://wt.example.com",
            ),
        )

    # Authentication id/rawId mismatch -> PasskeyError.
    login_opts_2 = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    bad_auth = auth.authenticate(
        challenge_b64=login_opts_2["challenge"],
        rp_id="wt.example.com",
        origin="https://wt.example.com",
    )
    bad_auth["id"] = "YWJjZGVmZ2hpamtsbW5vcA"
    with pytest.raises(
        PasskeyError, match=exact("Credential ID does not match rawId.")
    ):
        finish_authentication(db_engine, challenges, bad_auth)

    # Authentication UV=False fails.
    login_opts_3 = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    with pytest.raises(PasskeyError, match=exact("Passkey login check failed.")):
        finish_authentication(
            db_engine,
            challenges,
            auth.authenticate(
                challenge_b64=login_opts_3["challenge"],
                rp_id="wt.example.com",
                origin="https://wt.example.com",
                uv=False,
            ),
        )

    # Passkey deleted concurrently between lookup and counter update -> PasskeyNotFoundError.
    login_opts_4 = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    valid_assertion = auth.authenticate(
        challenge_b64=login_opts_4["challenge"],
        rp_id="wt.example.com",
        origin="https://wt.example.com",
    )

    def concurrent_fail(*_args: object) -> bool:
        return False

    monkeypatch.setattr("wt.auth.passkeys._save_login_use", concurrent_fail)
    with pytest.raises(PasskeyError, match=exact("Passkey counter check failed.")):
        finish_authentication(db_engine, challenges, valid_assertion)


def test_max_passkeys_limit_in_begin_and_finish(
    db_engine: Engine, clock: FakeClock
) -> None:
    challenges = PasskeyChallenges()
    with Session(db_engine) as session:
        for index in range(MAX_PASSKEYS - 1):
            session.add(
                Passkey(
                    credential_id=bytes_to_base64url(f"cred-{index:04d}".encode()),
                    public_key="cHVibGljLWtleQ",
                    sign_count=0,
                    rp_id="wt.example.com",
                    transports=[],
                    backed_up=True,
                    label=f"Key {index}",
                    created=clock.now(),
                )
            )
        session.commit()

    # 19 saved: begin works; add 20th concurrently before finish -> finish hits PasskeyLimitError.
    opts = begin_registration(
        db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
    )
    with Session(db_engine) as session:
        session.add(
            Passkey(
                credential_id=bytes_to_base64url(b"cred-extra-20"),
                public_key="cHVibGljLWtleQ",
                sign_count=0,
                rp_id="wt.example.com",
                transports=[],
                backed_up=True,
                label="Key 20",
                created=clock.now(),
            )
        )
        session.commit()

    auth = FakeAuthenticator()
    with pytest.raises(
        PasskeyLimitError, match=exact(f"At most {MAX_PASSKEYS} passkeys can be saved.")
    ):
        finish_registration(
            db_engine,
            challenges,
            auth.register(
                challenge_b64=opts["challenge"],
                rp_id="wt.example.com",
                origin="https://wt.example.com",
            ),
            "Key 21",
        )

    # 20 saved: begin also raises PasskeyLimitError immediately.
    with pytest.raises(
        PasskeyLimitError, match=exact(f"At most {MAX_PASSKEYS} passkeys can be saved.")
    ):
        begin_registration(
            db_engine, challenges, USER_ID, "wt.example.com", "https://wt.example.com"
        )


def _register(
    engine: Engine, challenges: PasskeyChallenges, auth: FakeAuthenticator, host: str
) -> int:
    options = begin_registration(engine, challenges, USER_ID, host, f"https://{host}")
    credential = auth.register(
        challenge_b64=options["challenge"], rp_id=host, origin=f"https://{host}"
    )
    saved = finish_registration(engine, challenges, credential, host)
    return saved.id


def test_registration_asks_for_a_discoverable_passkey_with_user_verification(
    db_engine: Engine, clock: FakeClock
) -> None:
    options = begin_registration(
        db_engine,
        PasskeyChallenges(),
        USER_ID,
        "wt.example.com",
        "https://wt.example.com",
    )

    assert options["user"]["displayName"] == ADMIN_DISPLAY_NAME
    assert options["attestation"] == "none"
    assert options["authenticatorSelection"] == {
        "residentKey": "required",
        "requireResidentKey": True,
        "userVerification": "required",
    }


def test_a_passkey_of_another_host_is_not_found(
    db_engine: Engine, clock: FakeClock
) -> None:
    """The browser does not do this. The check stops a passkey of host A on host B."""
    challenges = PasskeyChallenges()
    auth = FakeAuthenticator()
    _register(db_engine, challenges, auth, "wt.example.com")
    _register(db_engine, challenges, FakeAuthenticator(), "other.example.com")

    options = begin_authentication(
        db_engine, challenges, "other.example.com", "https://other.example.com"
    )
    assertion = auth.authenticate(
        challenge_b64=options["challenge"],
        rp_id="wt.example.com",
        origin="https://other.example.com",
    )

    with pytest.raises(PasskeyNotFoundError):
        finish_authentication(db_engine, challenges, assertion)


def test_a_login_changes_only_its_own_passkey(
    db_engine: Engine, clock: FakeClock
) -> None:
    challenges = PasskeyChallenges()
    auth = FakeAuthenticator(sign_count=0)
    _register(db_engine, challenges, auth, "wt.example.com")
    other_id = _register(db_engine, challenges, FakeAuthenticator(), "wt.example.com")

    options = begin_authentication(
        db_engine, challenges, "wt.example.com", "https://wt.example.com"
    )
    finish_authentication(
        db_engine,
        challenges,
        auth.authenticate(
            challenge_b64=options["challenge"],
            rp_id="wt.example.com",
            origin="https://wt.example.com",
        ),
    )

    with Session(db_engine) as session:
        other = session.get(Passkey, other_id)
    assert other is not None
    assert other.last_used is None


@pytest.mark.parametrize(
    ("saved_count", "old_count", "new_count", "ok"),
    [
        (0, 0, 0, True),
        (0, 0, 1, True),
        (1, 1, 2, True),
        # Another login saved the counter first.
        (6, 5, 6, False),
        (2, 0, 1, False),
    ],
)
def test_the_login_save_needs_the_counter_that_was_read(
    db_engine: Engine,
    clock: FakeClock,
    saved_count: int,
    old_count: int,
    new_count: int,
    ok: bool,
) -> None:
    with Session(db_engine) as session:
        row = Passkey(
            credential_id="Y3JlZA",
            public_key="cHVibGljLWtleQ",
            sign_count=saved_count,
            rp_id="wt.example.com",
            transports=[],
            backed_up=False,
            label="Key",
            created=clock.now(),
        )
        session.add(row)
        session.commit()
        passkey_id = row.id
    assert passkey_id is not None

    result = _save_login_use(db_engine, passkey_id, old_count, new_count, True)

    with Session(db_engine) as session:
        saved = session.get(Passkey, passkey_id)
    assert saved is not None
    assert result is ok
    assert (saved.sign_count, saved.backed_up) == (
        (new_count, True) if ok else (saved_count, False)
    )
