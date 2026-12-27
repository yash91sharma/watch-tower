"""The `wt` command: serve, reset-admin, revoke-sessions, notify, openapi."""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from pydantic import ValidationError
from sqlalchemy import Engine

from wt.auth import admin, sessions
from wt.config import Env, configure_logging
from wt.db import open_db

PORT = 8000


@contextmanager
def _db(data_dir: Path) -> Generator[Engine]:
    engine = open_db(data_dir)
    try:
        yield engine
    finally:
        engine.dispose()


def serve(_args: argparse.Namespace) -> None:
    """Start the API and the workers."""
    from wt.main import create_app

    env = Env()
    configure_logging(env.log_level)
    uvicorn.run(
        create_app(env),
        # All interfaces in the container. Docker publishes the port.
        host="0.0.0.0",  # noqa: S104
        port=PORT,
        workers=1,
        # WT does not use X-Forwarded-*. No WT feature needs the client IP.
        proxy_headers=False,
        server_header=False,
        # Use the WT log setup.
        log_config=None,
    )


def reset_admin(_args: argparse.Namespace) -> None:
    """Delete the admin password, TOTP secret, passkeys, sessions, push subscriptions, and MCP tokens."""
    with _db(Env().data_dir) as engine:
        admin.reset_admin(engine)
    print(
        "The admin is reset. Restart WT (docker restart wt). "
        "Then get the setup token from the WT log."
    )


def revoke_sessions(_args: argparse.Namespace) -> None:
    """Delete all login sessions. Keeps the admin password, TOTP secret and passkeys."""
    with _db(Env().data_dir) as engine:
        sessions.delete_all_sessions(engine)
    print("All sessions are revoked.")


def notify(args: argparse.Namespace) -> None:
    """Send a Web Push notification to all subscribed devices."""
    from wt.notify.dispatch import notify_custom
    from wt.notify.messages import PushSendIn
    from wt.notify.queue import PushQueue

    try:
        payload = PushSendIn(
            title=args.title,
            body=args.body,
            priority=args.priority,
            path=args.path,
        )
    except ValidationError as error:
        print(error.errors()[0]["msg"], file=sys.stderr)
        raise SystemExit(2) from None

    env = Env()
    message = payload.to_message()
    with _db(env.data_dir) as engine:
        # This process stops after the send, so it cannot try again later.
        queue = PushQueue(engine, env)
        status = asyncio.run(notify_custom(message, queue, engine, retry=False))
    if status == "no_subscriptions":
        print("No device is subscribed to notifications.", file=sys.stderr)
        raise SystemExit(1)
    if status == "failed":
        print("No device accepted the notification.", file=sys.stderr)
        raise SystemExit(1)
    print("Notification sent.")


def openapi(_args: argparse.Namespace) -> None:
    """Write the OpenAPI schema (JSON) to stdout. `pnpm gen:api` makes the TS types from it."""
    from wt.main import create_app

    schema = create_app(Env()).openapi()
    print(json.dumps(schema, indent=2))


# Subcommand name -> (help text, function).
_COMMANDS: dict[str, tuple[str, Callable[[argparse.Namespace], None]]] = {
    "serve": ("Start the API and the workers.", serve),
    "reset-admin": (
        "Delete the admin password, TOTP, passkeys, sessions, push subscriptions and MCP tokens.",
        reset_admin,
    ),
    "revoke-sessions": ("Delete all login sessions.", revoke_sessions),
    "notify": ("Send a Web Push notification to subscribed devices.", notify),
    "openapi": ("Write the OpenAPI schema to stdout.", openapi),
}


def _build_parser() -> argparse.ArgumentParser:
    """Make the parser for the `wt` command and its subcommands."""
    parser = argparse.ArgumentParser(prog="wt", description="Watch Tower.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, (help_text, _) in _COMMANDS.items():
        sub = subparsers.add_parser(name, help=help_text, description=help_text)
        if name == "notify":
            sub.add_argument("--title", required=True, help="Notification title.")
            sub.add_argument("--body", required=True, help="Notification body.")
            sub.add_argument(
                "--priority",
                choices=["default", "high"],
                default="default",
                help="Notification priority.",
            )
            sub.add_argument(
                "--path",
                default="/",
                help="Relative WT path opened on click.",
            )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Run the `wt` command. `argv` is for tests. The default is `sys.argv[1:]`."""
    args = _build_parser().parse_args(argv)
    _COMMANDS[args.command][1](args)
