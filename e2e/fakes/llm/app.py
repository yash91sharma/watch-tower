"""Fake OpenAI-compatible LLM API for the E2E stack.

POST /v1/chat/completions answers by mode:
 - good: JSON {summary, reason, severity} (or {status: "ok"} for connection_test).
   Severity is critical if the user message has "CVE-".
 - slow: an update summary waits FAKE_LLM_SLOW_SECONDS (default 90, more than the WT
   timeout), then good. Other requests get their answer at once.
 - error: HTTP 500.
The mode starts from FAKE_LLM_MODE (default good). E2E flows change it with the control
routes under /_control. Run: uvicorn fakes.llm.app:app
"""

import asyncio
import json
import os
from typing import Annotated, Any, Literal, cast

from fastapi import Body, FastAPI, Response
from fastapi.responses import JSONResponse

Mode = Literal["good", "slow", "error"]
SUMMARY = "Fake LLM summary."
CRITICAL_REASON = "Fixes a CVE."
NORMAL_REASON = "Routine changes only."


def _schema_name(body: dict[str, Any]) -> str:
    fmt = body.get("response_format")
    if not isinstance(fmt, dict):
        return ""
    schema = cast(dict[str, Any], fmt).get("json_schema")
    if not isinstance(schema, dict):
        return ""
    name = cast(dict[str, Any], schema).get("name")
    return name if isinstance(name, str) else ""


def create_app(mode: Mode, slow_seconds: float) -> FastAPI:
    app = FastAPI(title="Fake LLM")
    start_mode = mode
    count = 0
    fail_next = 0

    @app.post("/v1/chat/completions")
    async def chat(body: Annotated[dict[str, Any], Body()]) -> Response:
        nonlocal count, fail_next
        count += 1
        if fail_next > 0:
            fail_next -= 1
            return JSONResponse({"error": "Fake LLM transient error"}, status_code=500)
        if mode == "error":
            return JSONResponse({"error": "Fake LLM error"}, status_code=500)
        if mode == "slow" and _schema_name(body) == "update_summary":
            # A real wait: the fake has no WT clock.
            await asyncio.sleep(slow_seconds)  # noqa: TID251
        if _schema_name(body) == "connection_test":
            content = json.dumps({"status": "ok"})
            return JSONResponse(
                {"choices": [{"message": {"role": "assistant", "content": content}}]}
            )
        # The user message has the release notes. The system prompt can name CVEs too.
        notes = " ".join(
            str(message.get("content", ""))
            for message in body["messages"]
            if message.get("role") == "user"
        )
        severity = "critical" if "CVE-" in notes else "normal"
        reason = CRITICAL_REASON if severity == "critical" else NORMAL_REASON
        content = json.dumps(
            {"summary": SUMMARY, "reason": reason, "severity": severity}
        )
        return JSONResponse(
            {"choices": [{"message": {"role": "assistant", "content": content}}]}
        )

    @app.put("/_control/mode", status_code=204)
    def set_mode(new_mode: Annotated[Mode, Body(embed=True, alias="mode")]) -> None:
        nonlocal mode
        mode = new_mode

    @app.put("/_control/fail-next", status_code=204)
    def set_fail_next(
        new_count: Annotated[int, Body(embed=True, alias="count", ge=0)],
    ) -> None:
        nonlocal fail_next
        fail_next = new_count

    @app.get("/_control/requests")
    def requests() -> dict[str, int]:
        return {"count": count}

    @app.post("/_control/reset", status_code=204)
    def reset() -> None:
        nonlocal mode, count, fail_next
        mode, count, fail_next = start_mode, 0, 0

    return app


def _env_mode() -> Mode:
    value = os.environ.get("FAKE_LLM_MODE", "good")
    return value if value in ("slow", "error") else "good"


app = create_app(_env_mode(), float(os.environ.get("FAKE_LLM_SLOW_SECONDS", "90")))
