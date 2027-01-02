import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, expect, test, vi } from "vitest";

import { ReauthDialog } from "@/components/settings/ReauthDialog";
import { FAKE_AUTH_CREDENTIAL, FAKE_LOGIN_OPTIONS, stubBrowserPasskeys } from "@/test/passkeys";
import { server } from "@/test/server";

function renderDialog(props: { open: boolean; onOpenChange: (open: boolean) => void; onConfirmed: () => void }) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <ReauthDialog {...props} />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("confirms identity with password and TOTP, validates code, and shows errors", async () => {
  stubBrowserPasskeys({ supported: false });
  let attempts = 0;
  server.use(
    http.post("*/api/auth/reauth/password", () => {
      attempts += 1;
      if (attempts === 1) {
        return HttpResponse.json(
          { error: "Forbidden", detail: "The password or the TOTP code is not correct" },
          { status: 403 },
        );
      }
      if (attempts === 2) {
        return HttpResponse.json(
          { error: "Too Many Requests", detail: "Too many failed attempts. Try again later." },
          { status: 429, headers: { "Retry-After": "900" } },
        );
      }
      return HttpResponse.json({
        expires_at: "2026-01-01T00:05:00Z",
        verified_until: "2026-01-01T00:05:00Z",
      });
    }),
  );

  const onOpenChange = vi.fn();
  const onConfirmed = vi.fn();
  const user = userEvent.setup();
  renderDialog({ open: true, onOpenChange, onConfirmed });

  const dialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  expect(dialog.queryByRole("button", { name: "Use a passkey" })).not.toBeInTheDocument();

  await user.type(dialog.getByLabelText("Password"), "a long admin password");
  await user.type(dialog.getByLabelText("TOTP code"), "12");
  await user.click(dialog.getByRole("button", { name: "Confirm" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("Enter the 6-digit code from your authenticator app.");

  await user.clear(dialog.getByLabelText("TOTP code"));
  await user.type(dialog.getByLabelText("TOTP code"), "123456");
  await user.click(dialog.getByRole("button", { name: "Confirm" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("The password or the TOTP code is not correct");

  await user.click(dialog.getByRole("button", { name: "Confirm" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("Too many failed attempts. Try again in 15 minutes.");

  await user.click(dialog.getByRole("button", { name: "Confirm" }));
  expect(onConfirmed).toHaveBeenCalledTimes(1);
});

test("confirms identity with a passkey, ignores cancel, and signals 404 unknown passkey", async () => {
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
      }),
    ),
    http.post("*/api/auth/reauth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
  );

  // First attempt: user cancels browser prompt -> no alert shown.
  stubBrowserPasskeys({ getError: new DOMException("Cancelled", "NotAllowedError") });
  const onOpenChange = vi.fn();
  const onConfirmed = vi.fn();
  const user = userEvent.setup();
  renderDialog({ open: true, onOpenChange, onConfirmed });

  const dialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  const passkeyBtn = await dialog.findByRole("button", { name: "Use a passkey" });
  await user.click(passkeyBtn);
  expect(dialog.queryByRole("alert")).not.toBeInTheDocument();

  // Second attempt: 404 -> calls signalUnknownCredential and shows error.
  const { signalUnknownCredential } = stubBrowserPasskeys();
  server.use(
    http.post("*/api/auth/reauth/passkey/finish", () =>
      HttpResponse.json({ error: "Not Found", detail: "Passkey not found" }, { status: 404 }),
    ),
  );
  await user.click(passkeyBtn);
  expect(await dialog.findByRole("alert")).toHaveTextContent("Passkey not found");
  expect(signalUnknownCredential).toHaveBeenCalledWith({
    rpId: "localhost",
    credentialId: FAKE_AUTH_CREDENTIAL.id,
  });

  // Third attempt: succeeds and calls onConfirmed.
  server.use(
    http.post("*/api/auth/reauth/passkey/finish", () =>
      HttpResponse.json({
        expires_at: "2026-01-01T00:05:00Z",
        verified_until: "2026-01-01T00:05:00Z",
      }),
    ),
  );
  await user.click(passkeyBtn);
  expect(onConfirmed).toHaveBeenCalledTimes(1);

  // Cancel closes the dialog cleanly.
  await user.click(dialog.getByRole("button", { name: "Cancel" }));
  expect(onOpenChange).toHaveBeenCalledWith(false);
});

test.each(["password", "passkey"])("a dialog that closes before the %s answer does not confirm", async (method) => {
  stubBrowserPasskeys();
  let answer!: () => void;
  const held = new Promise<void>((resolve) => {
    answer = resolve;
  });
  const requested = vi.fn();
  const answered = vi.fn();
  const finish = async () => {
    requested();
    await held;
    answered();
    return HttpResponse.json({ expires_at: "2026-01-01T00:05:00Z", verified_until: "2026-01-01T00:05:00Z" });
  };
  server.use(
    http.get("*/api/auth/state", () =>
      HttpResponse.json({
        setup_required: false,
        logged_in: true,
        has_passkeys: true,
        idle_timeout_seconds: 300,
        expires_at: "2026-01-01T00:05:00Z",
      }),
    ),
    http.post("*/api/auth/reauth/passkey/begin", () => HttpResponse.json(FAKE_LOGIN_OPTIONS)),
    http.post("*/api/auth/reauth/passkey/finish", finish),
    http.post("*/api/auth/reauth/password", finish),
  );
  const onConfirmed = vi.fn();
  const user = userEvent.setup();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const dialogWith = (open: boolean) => (
    <QueryClientProvider client={queryClient}>
      <ReauthDialog open={open} onOpenChange={vi.fn()} onConfirmed={onConfirmed} />
    </QueryClientProvider>
  );
  const { rerender } = render(dialogWith(true));

  if (method === "passkey") {
    await user.click(await screen.findByRole("button", { name: "Use a passkey" }));
  } else {
    await user.type(await screen.findByLabelText("Password"), "a long admin password");
    await user.type(screen.getByLabelText("TOTP code"), "123456");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
  }
  await waitFor(() => {
    expect(requested).toHaveBeenCalledOnce();
  });
  rerender(dialogWith(false));
  answer();
  await waitFor(() => {
    expect(answered).toHaveBeenCalledOnce();
  });
  await waitFor(() => {
    expect(queryClient.isMutating()).toBe(0);
  });

  expect(onConfirmed).not.toHaveBeenCalled();
});
