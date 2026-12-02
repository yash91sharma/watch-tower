"""The `wt` command: serve, reset-admin, revoke-sessions, notify, openapi."""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence

import uvicorn
from pydantic import ValidationError

from wt.api.push import PushSendIn
from wt.auth import reset
from wt.config import Env, configure_logging
from wt.db import open_db
from wt.main import create_app
from wt.notify.messages import Message
from wt.notify.push import has_subscriptions, send_all

PORT = 8000


def serve(_args: argparse.Namespace) -> None:
    """Start the API and the workers."""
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
    """Delete the admin password, TOTP secret, sessions and push subscriptions."""
    engine = open_db(Env().data_dir)
    try:
        reset.reset_admin(engine)
    finally:
        engine.dispose()
    print(f"The admin is reset. {reset.NEXT_STEP}")


def revoke_sessions(_args: argparse.Namespace) -> None:
    """Delete all login sessions. Keeps the admin password and TOTP secret."""
    engine = open_db(Env().data_dir)
    try:
        reset.revoke_sessions(engine)
    finally:
        engine.dispose()
    print("All sessions are revoked.")


def notify(args: argparse.Namespace) -> None:
    """Send a Web Push notification to all subscribed devices."""
    try:
        payload = PushSendIn.model_validate(
            {
                "title": args.title,
                "body": args.body,
                "priority": args.priority,
                "path": args.path,
            }
        )
    except ValidationError as error:
        print(error.errors()[0]["msg"], file=sys.stderr)
        raise SystemExit(2) from None

    env = Env()
    engine = open_db(env.data_dir)
    try:
        if not has_subscriptions(engine):
            print("No device is subscribed to notifications.", file=sys.stderr)
            raise SystemExit(1)
        message = Message(
            title=payload.title,
            body=payload.body,
            path=payload.path,
            priority=payload.priority,
        )
        if not asyncio.run(send_all(message, engine, env)):
            print("No device accepted the notification.", file=sys.stderr)
            raise SystemExit(1)
    finally:
        engine.dispose()
    print("Notification sent.")


def openapi(_args: argparse.Namespace) -> None:
    """Write the OpenAPI schema (JSON) to stdout. `pnpm gen:api` makes the TS types from it."""
    schema = create_app(Env()).openapi()
    print(json.dumps(schema, indent=2))


# Subcommand name -> (help text, function).
COMMANDS: dict[str, tuple[str, Callable[[argparse.Namespace], None]]] = {
    "serve": ("Start the API and the workers.", serve),
    "reset-admin": (
        "Delete the admin password, TOTP, sessions and push subscriptions.",
        reset_admin,
    ),
    "revoke-sessions": ("Delete all login sessions.", revoke_sessions),
    "notify": ("Send a Web Push notification to subscribed devices.", notify),
    "openapi": ("Write the OpenAPI schema to stdout.", openapi),
}


def build_parser() -> argparse.ArgumentParser:
    """Make the parser for the `wt` command and its subcommands."""
    parser = argparse.ArgumentParser(prog="wt", description="Watch Tower.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, (help_text, _) in COMMANDS.items():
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
    args = build_parser().parse_args(argv)
    COMMANDS[args.command][1](args)
