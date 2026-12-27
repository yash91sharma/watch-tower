// Typed API client (openapi-fetch with the generated types). Same-origin cookies + per-tab Bearer token.
import createClient, { type Middleware } from "openapi-fetch";

import type { paths } from "@/api/schema";
import { getTabToken } from "@/api/tabToken";

/** A 422 error for one field. */
interface FieldError {
  field: string;
  message: string;
}

/** An API error: the HTTP status, the WT error detail, the field errors (422) and Retry-After (429). */
export class ApiError extends Error {
  readonly status: number;
  readonly fields: FieldError[];
  /** Seconds to wait, from the Retry-After header. */
  readonly retryAfter: number | null;
  /** True when the backend asks for step-up confirmation (403 + X-WT-Reauth-Required). */
  readonly reauthRequired: boolean;

  constructor(
    status: number,
    message: string,
    {
      fields = [],
      retryAfter = null,
      reauthRequired = false,
    }: { fields?: FieldError[]; retryAfter?: number | null; reauthRequired?: boolean } = {},
  ) {
    super(message);
    this.status = status;
    this.fields = fields;
    this.retryAfter = retryAfter;
    this.reauthRequired = reauthRequired;
  }
}

let unauthorized: () => void = () => undefined;

/** The app sets what a 401 does (clear session cache and open /login). */
export function onUnauthorized(handler: () => void) {
  unauthorized = handler;
}

/** Trigger the registered 401 handler (used by fetch SSE and download helpers too). */
export function triggerUnauthorized() {
  unauthorized();
}

const PUBLIC_AUTH_PREFIXES = ["/api/auth/login", "/api/auth/passkey/", "/api/auth/setup/"];

function isPublicAuthPath(pathname: string): boolean {
  return PUBLIC_AUTH_PREFIXES.some((prefix) => pathname.startsWith(prefix));
}

const attachAuth: Middleware = {
  onRequest({ request }) {
    const token = getTabToken();
    if (token && !request.headers.has("Authorization")) {
      request.headers.set("Authorization", `Bearer ${token}`);
    }
    return request;
  },
};

const loginOn401: Middleware = {
  onResponse({ request, response }) {
    // A failed login is also a 401. All other routes (including /api/auth/keepalive) lock and open /login.
    if (response.status === 401 && !isPublicAuthPath(new URL(request.url).pathname)) {
      unauthorized();
    }
  },
};

export const api = createClient<paths>({
  baseUrl: window.location.origin,
  credentials: "same-origin",
  // Look up fetch at call time, so that test tools (MSW) can replace it.
  fetch: (request) => globalThis.fetch(request),
});
api.use(attachAuth);
api.use(loginOn401);

interface Result<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** The error text of a response with no WT detail. HTTP/2 has no status text. */
function statusMessage(response: Response): string {
  return response.statusText || `HTTP ${String(response.status)}`;
}

/**
 * The ApiError of a failed response. `body` is its parsed body. WT sends {error, detail}: the
 * detail is a text, or the field errors for a 422. Other servers (a proxy) send no JSON.
 */
export function responseError(response: Response, body: unknown): ApiError {
  const { error, detail } = (body ?? {}) as { error?: string; detail?: unknown };
  const retryAfterHeader = response.headers.get("Retry-After");
  const retryAfter = retryAfterHeader === null ? null : Number(retryAfterHeader);
  if (Array.isArray(detail)) {
    return new ApiError(response.status, error ?? statusMessage(response), { fields: detail as FieldError[], retryAfter });
  }
  const message = typeof detail === "string" ? detail : statusMessage(response);
  const reauthRequired = response.status === 403 && response.headers.get("X-WT-Reauth-Required") === "true";
  return new ApiError(response.status, message, { retryAfter, reauthRequired });
}

/** The data of a result (undefined for a 204), or an ApiError. For TanStack Query functions. */
export function unwrap<T>(result: Result<T>): T {
  if (!result.response.ok) throw responseError(result.response, result.error);
  return result.data as T;
}

/**
 * The retry rule of the queries: try again after a network or server error (WT can
 * restart), at most 3 times. A 4xx (for example "No container") does not change, so the
 * page shows it at once.
 */
export function shouldRetry(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && error.status < 500) return false;
  return failureCount < 3;
}
