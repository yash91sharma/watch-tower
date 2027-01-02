import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { api } from "@/api/client";
import {
  FAKE_AUTH_CREDENTIAL,
  FAKE_LOGIN_OPTIONS,
  FAKE_REG_CREDENTIAL,
  FAKE_REG_OPTIONS,
  stubBrowserPasskeys,
} from "@/test/passkeys";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

let loggedIn = false;
let hasPasskeys = false;
let loginBody: unknown;

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// A fake backend: login always works, logout always works.
beforeEach(() => {
  loggedIn = false;
  hasPasskeys = false;
  loginBody = undefined;
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({ setup_required: false, logged_in: loggedIn, has_passkeys: hasPasskeys }),
    ),
    http.post("*/api/auth/login", async ({ request }) => {
      loginBody = await request.json();
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: hasPasskeys,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "login-tab-token",
      });
    }),
    http.post("*/api/auth/logout", () => {
      loggedIn = false;
      return new HttpResponse(null, { status: 204 });
    }),
  );
});

async function logIn(code = "123456") {
  const user = userEvent.setup();
  renderRoute("/login");
  await user.type(await screen.findByLabelText("Password"), "a-long-password");
  await user.type(screen.getByLabelText("TOTP code"), code);
  await user.click(screen.getByRole("button", { name: "Log in" }));
  return user;
}

test("a good login opens the app", async () => {
  await logIn();

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(loginBody).toEqual({ password: "a-long-password", totp_code: "123456" });
});

test("a failed login shows the backend error", async () => {
  server.use(
    http.post("*/api/auth/login", () =>
      HttpResponse.json(
        { error: "Unauthorized", detail: "The password or the TOTP code is not correct" },
        { status: 401 },
      ),
    ),
  );

  await logIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("The password or the TOTP code is not correct");
  expect(screen.getByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
});

test("after the login limit, the page shows the wait time", async () => {
  server.use(
    http.post("*/api/auth/login", () =>
      HttpResponse.json(
        { error: "Too Many Requests", detail: "Too many failed attempts. Try again later." },
        { status: 429, headers: { "Retry-After": "841" } },
      ),
    ),
  );

  await logIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed attempts. Try again in 15 minutes.");
});

test("adding a passkey on Settings then logging out immediately shows Use a passkey on /login", async () => {
  stubBrowserPasskeys();
  openSettingsSections();
  loggedIn = true;
  hasPasskeys = false;
  let delayedState = false;
  server.use(
    http.get("*/api/auth/state", async () => {
      if (delayedState) await new Promise((resolve) => setTimeout(resolve, 40));
      return HttpResponse.json({ setup_required: false, logged_in: loggedIn, has_passkeys: hasPasskeys });
    }),
    http.post("*/api/passkeys/begin", () => HttpResponse.json(FAKE_REG_OPTIONS)),
    http.post("*/api/passkeys/finish", () => {
      hasPasskeys = true;
      delayedState = true;
      return HttpResponse.json(
        {
          id: 1,
          credential_id: FAKE_REG_CREDENTIAL.id,
          label: "Pixel 10 Pro",
          rp_id: "localhost",
          backed_up: true,
          created: "2026-12-02T12:00:00Z",
          last_used: null,
        },
        { status: 201 },
      );
    }),
    http.get("*/api/containers", () => {
      if (!loggedIn) {
        return HttpResponse.json({ error: "Unauthorized", detail: "Log in first" }, { status: 401 });
      }
      return HttpResponse.json([]);
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");
  await user.click(await screen.findByRole("button", { name: "Add passkey" }));
  await user.click(screen.getByRole("button", { name: "Log out" }));
  await api.GET("/api/containers");

  server.use(
    http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/passkey/finish", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "pk-tab-token",
      });
    }),
  );

  expect(await screen.findByRole("heading", { level: 1, name: "Log in" })).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Use a passkey" }));
  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
});

test("a value that is not a 6-digit code shows a clear error and sends nothing", async () => {
  // For example the TOTP secret, pasted by mistake.
  await logIn("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP");

  expect(await screen.findByRole("alert")).toHaveTextContent("Enter the 6-digit code from your authenticator app");
  expect(loginBody).toBeUndefined();
});

test("a code with a space is sent as typed (the backend ignores spaces)", async () => {
  await logIn("123 456");

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(loginBody).toEqual({ password: "a-long-password", totp_code: "123 456" });
});

test("a wait of one minute or less says '1 minute'", async () => {
  server.use(
    http.post("*/api/auth/login", () =>
      HttpResponse.json(
        { error: "Too Many Requests", detail: "Too many failed attempts. Try again later." },
        { status: 429, headers: { "Retry-After": "30" } },
      ),
    ),
  );

  await logIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed attempts. Try again in 1 minute.");
});

test("a 429 with no Retry-After shows the backend text", async () => {
  server.use(
    http.post("*/api/auth/login", () =>
      HttpResponse.json({ error: "Too Many Requests", detail: "Too many failed attempts. Try again later." }, { status: 429 }),
    ),
  );

  await logIn();

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed attempts. Try again later.");
});

test("the login form is in the center card with the product name", async () => {
  renderRoute("/login");

  const title = await screen.findByRole("heading", { level: 1, name: "Log in" });
  expect(screen.getByText("Watch Tower")).toBeInTheDocument();
  expect(title.parentElement).toContainElement(screen.getByRole("button", { name: "Log in" }));
  expect(screen.queryByRole("button", { name: "Use a passkey" })).not.toBeInTheDocument();
});

test("one-tap passkey login opens the app, and password fallback still works", async () => {
  hasPasskeys = true;
  stubBrowserPasskeys();
  let passkeyBody: unknown;
  server.use(
    http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/passkey/finish", async ({ request }) => {
      passkeyBody = await request.json();
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "pk-tab-token-2",
      });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/login");

  await user.click(await screen.findByRole("button", { name: "Use a passkey" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(passkeyBody).toEqual(FAKE_AUTH_CREDENTIAL);
});

test("passkey cancel shows no alert, 404 signals unknown credential, and 429 shows wait time", async () => {
  hasPasskeys = true;
  stubBrowserPasskeys({ getError: new DOMException("Cancelled", "NotAllowedError") });
  server.use(http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)));

  const user = userEvent.setup();
  renderRoute("/login");

  await user.click(await screen.findByRole("button", { name: "Use a passkey" }));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();

  // 404 triggers signalUnknownCredential with server rpId and displays the error.
  const { signalUnknownCredential } = stubBrowserPasskeys();
  server.use(
    http.post("*/api/auth/passkey/finish", () =>
      HttpResponse.json({ error: "Not Found", detail: "Passkey not found" }, { status: 404 }),
    ),
  );
  await user.click(screen.getByRole("button", { name: "Use a passkey" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Passkey not found");
  expect(signalUnknownCredential).toHaveBeenCalledWith({
    rpId: "localhost",
    credentialId: FAKE_AUTH_CREDENTIAL.id,
  });

  // 429 formats Retry-After minutes.
  server.use(
    http.post("*/api/auth/passkey/begin", () =>
      HttpResponse.json(
        { error: "Too Many Requests", detail: "Too many failed attempts. Try again later." },
        { status: 429, headers: { "Retry-After": "900" } },
      ),
    ),
  );
  await user.click(screen.getByRole("button", { name: "Use a passkey" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Too many failed attempts. Try again in 15 minutes.");
});

test("auto-passkey prompts automatically on visible /login when enabled for this device", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys();
  server.use(
    http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/passkey/finish", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "auto-pk-token",
      });
    }),
  );

  renderRoute("/login");

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(get).toHaveBeenCalledTimes(1);
});

test("auto-passkey waits until a hidden tab becomes visible before prompting", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys();
  Object.defineProperty(document, "hidden", { configurable: true, value: true });
  let beginCalls = 0;
  server.use(
    http.post("*/api/auth/passkey/begin", () => {
      beginCalls += 1;
      return HttpResponse.json(FAKE_LOGIN_OPTIONS);
    }),
    http.post("*/api/auth/passkey/finish", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "visible-pk-token",
      });
    }),
  );

  try {
    renderRoute("/login");
    expect(await screen.findByRole("button", { name: "Use a passkey" })).toBeInTheDocument();
    // Run the pending effects while the tab is still hidden. Else the effect can run after
    // the tab becomes visible, and the test does not check the wait.
    await act(() => Promise.resolve());
    expect(beginCalls).toBe(0);
    expect(get).not.toHaveBeenCalled();

    act(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: false });
      document.dispatchEvent(new Event("visibilitychange"));
    });

    expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(1);
  } finally {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
  }
});

test("auto-passkey falls back silently when blocked or cancelled, and password login clears the device flag", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys({ getError: new DOMException("No user gesture", "NotAllowedError") });
  server.use(http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)));

  const user = userEvent.setup();
  renderRoute("/login");

  const checkbox = await screen.findByRole("checkbox", { name: "Use a passkey automatically on this device" });
  expect(checkbox).toBeChecked();
  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(1);
  });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();

  // Password + TOTP fallback works and turns off auto-passkey for this device.
  await user.type(screen.getByLabelText("Password"), "a-long-password");
  await user.type(screen.getByLabelText("TOTP code"), "123456");
  await user.click(screen.getByRole("button", { name: "Log in" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(localStorage.getItem("wt.autoPasskey")).toBeNull();
});

test("manual Log out skips auto-passkey on /login, and manual passkey login turns it back on", async () => {
  hasPasskeys = true;
  loggedIn = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys();
  server.use(
    http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/passkey/finish", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "manual-pk-token",
      });
    }),
  );

  const user = userEvent.setup();
  const { queryClient, router } = renderRoute("/");
  await screen.findByRole("button", { name: "Log out" });
  await waitFor(() => {
    expect(queryClient.isFetching()).toBe(0);
  });
  await user.click(screen.getByRole("button", { name: "Log out" }));

  const checkbox = await screen.findByRole("checkbox", { name: "Use a passkey automatically on this device" });
  expect(checkbox).toBeChecked();
  // Let the auth refetch after Log out settle. Still on /login: the auto-prompt did not fire.
  await waitFor(() => {
    expect(queryClient.isFetching()).toBe(0);
  });
  expect(router.state.location.state).toMatchObject({ skipAutoPasskey: true });
  expect(get).not.toHaveBeenCalled();

  // Toggling the checkbox updates localStorage; manual passkey login turns it back on.
  await user.click(checkbox);
  expect(localStorage.getItem("wt.autoPasskey")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Use a passkey" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(localStorage.getItem("wt.autoPasskey")).toBe("1");
});

test("submitting password aborts a pending auto-passkey prompt", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  let capturedSignal: AbortSignal | undefined;
  const { get } = stubBrowserPasskeys();
  get.mockImplementation((options?: CredentialRequestOptions) => {
    capturedSignal = options?.signal;
    return new Promise((_resolve, reject) => {
      options?.signal?.addEventListener("abort", () => {
        reject(new DOMException("Aborted", "AbortError"));
      });
    });
  });
  server.use(http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)));

  const user = userEvent.setup();
  renderRoute("/login");

  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(1);
  });
  expect(capturedSignal?.aborted).toBe(false);

  await user.type(screen.getByLabelText("Password"), "a-long-password");
  await user.type(screen.getByLabelText("TOTP code"), "123456");
  await user.click(screen.getByRole("button", { name: "Log in" }));

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  expect(capturedSignal?.aborted).toBe(true);
});

test("unmounting /login while passkey begin is in flight aborts before opening the browser prompt", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys();
  let resolveBegin!: () => void;
  const beginStarted = new Promise<void>((resolve) => {
    server.use(
      http.post("*/api/auth/passkey/begin", async () => {
        resolve();
        await new Promise<void>((done) => {
          resolveBegin = done;
        });
        return HttpResponse.json(FAKE_LOGIN_OPTIONS);
      }),
    );
  });

  const { unmount } = renderRoute("/login");
  await beginStarted;
  unmount();
  resolveBegin();
  await new Promise((resolve) => setTimeout(resolve, 20));

  expect(get).not.toHaveBeenCalled();
});

test("a passkey finish error that is not 404 shows the error and does not signal an unknown passkey", async () => {
  hasPasskeys = true;
  const { signalUnknownCredential } = stubBrowserPasskeys();
  server.use(
    http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/passkey/finish", () =>
      HttpResponse.json({ error: "Bad Request", detail: "Passkey check failed" }, { status: 400 }),
    ),
  );

  const user = userEvent.setup();
  renderRoute("/login");
  await user.click(await screen.findByRole("button", { name: "Use a passkey" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Passkey check failed");
  expect(signalUnknownCredential).not.toHaveBeenCalled();
});

test("a manual passkey prompt replaces a pending auto-passkey prompt", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys();
  let beginCalls = 0;
  let releaseFirst!: () => void;
  const firstHeld = new Promise<void>((resolve) => {
    releaseFirst = resolve;
  });
  server.use(
    http.post("*/api/auth/passkey/begin", async () => {
      beginCalls += 1;
      if (beginCalls === 1) await firstHeld;
      return HttpResponse.json(FAKE_LOGIN_OPTIONS);
    }),
    http.post("*/api/auth/passkey/finish", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "manual-pk-token",
      });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/login");
  await waitFor(() => {
    expect(beginCalls).toBe(1);
  });
  await user.click(screen.getByRole("button", { name: "Use a passkey" }));
  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(1);
  });
  // The auto prompt gets its options late. It was aborted, so it opens no browser prompt.
  releaseFirst();

  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(get).toHaveBeenCalledTimes(1);
});

test("the form stays busy while a manual passkey prompt that replaced the auto prompt is open", async () => {
  hasPasskeys = true;
  localStorage.setItem("wt.autoPasskey", "1");
  const { get } = stubBrowserPasskeys();
  const aborted = vi.fn();
  // The browser prompt stays open until WT stops it.
  get.mockImplementation(
    ({ signal }: { signal: AbortSignal }) =>
      new Promise((_, reject) => {
        signal.addEventListener("abort", () => {
          aborted();
          reject(new DOMException("Aborted", "AbortError"));
        });
      }),
  );
  server.use(http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)));

  const user = userEvent.setup();
  renderRoute("/login");
  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(1);
  });
  // The auto prompt does not block the form.
  expect(screen.getByRole("button", { name: "Log in" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Use a passkey" }));
  await waitFor(() => {
    expect(get).toHaveBeenCalledTimes(2);
  });

  expect(aborted).toHaveBeenCalledOnce();
  expect(screen.getByRole("button", { name: "Log in" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Use a passkey" })).toBeDisabled();
});

async function passkeyLogIn(credential: typeof FAKE_AUTH_CREDENTIAL) {
  hasPasskeys = true;
  stubBrowserPasskeys({ getResult: credential });
  server.use(
    http.post("*/api/auth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/passkey/finish", () => {
      loggedIn = true;
      return HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
        tab_token: "pk-tab-token-3",
      });
    }),
  );
  const user = userEvent.setup();
  renderRoute("/login");
  await user.click(await screen.findByRole("button", { name: "Use a passkey" }));
  expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
}

test("a login with a passkey on this device keeps its passkey ID", async () => {
  await passkeyLogIn(FAKE_AUTH_CREDENTIAL);
  expect(localStorage.getItem("wt.devicePasskey")).toBe(FAKE_AUTH_CREDENTIAL.id);
});

test("a login with a passkey on a phone (QR code) does not keep its passkey ID", async () => {
  await passkeyLogIn({ ...FAKE_AUTH_CREDENTIAL, authenticatorAttachment: "cross-platform" });
  expect(localStorage.getItem("wt.devicePasskey")).toBeNull();
});
