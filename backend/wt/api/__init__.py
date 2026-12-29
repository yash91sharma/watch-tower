"""HTTP API: routes and SSE. All routes are under /api.

Only /api/health, /api/auth/* and /api/push/send (bearer token) are public. All other
routes go on the `protected` router, which needs a session.
"""

from fastapi import APIRouter, Depends

from wt.api import (
    alert_config,
    auth,
    checks,
    config_file,
    containers,
    health,
    health_config,
    logs,
    mcp_tokens,
    metrics,
    notifications,
    passkeys,
    push,
    settings,
    stream,
)
from wt.api.deps import require_session
from wt.api.errors import ErrorBody

# The OpenAPI schema shows the WT error shape for all errors.
ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    422: {"model": ErrorBody, "description": "Validation error"},
    "default": {"model": ErrorBody, "description": "Error"},
}

# The most bytes of a request body. FastAPI reads the body before the login check, so a
# large body with no login could fill the memory.
MAX_BODY_BYTES = 65_536

router = APIRouter(
    prefix="/api", responses=ERROR_RESPONSES, max_body_size=MAX_BODY_BYTES
)
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(push.public_router)

protected = APIRouter(dependencies=[Depends(require_session)])
protected.include_router(settings.router)
protected.include_router(passkeys.router)
protected.include_router(mcp_tokens.router)
protected.include_router(push.router)
protected.include_router(config_file.router)
protected.include_router(checks.router)
protected.include_router(containers.router)
protected.include_router(health_config.router)
protected.include_router(alert_config.router)
protected.include_router(logs.router)
protected.include_router(metrics.router)
protected.include_router(notifications.router)
protected.include_router(stream.router)

router.include_router(protected)
