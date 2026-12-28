import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { PasskeyItem } from "@/api/types";
import { answerDialog } from "@/test/confirm";
import { FAKE_REG_CREDENTIAL, FAKE_REG_OPTIONS, stubBrowserPasskeys } from "@/test/passkeys";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";
import { openSettingsSections } from "@/test/settings";

// The Settings page opens its sections only on a click: open all of them first.
beforeEach(() => {
  openSettingsSections();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("unsupported browser shows help text and existing passkeys", async () => {
  stubBrowserPasskeys({ supported: false });
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({
        rp_id: "wt.example.com",
        user_id: "MDEyMzQ1Njc4OWFiY2RlZg",
        passkeys: [
          {
            id: 1,
            credential_id: "dGVzdC1jcmVkLTE",
            label: "Pixel 10 Pro",
            rp_id: "wt.example.com",
            backed_up: true,
            created: "2026-12-01T10:00:00Z",
            last_used: "2026-12-02T11:00:00Z",
          },
        ],
      }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  expect(await section.findByText(/does not support passkeys/)).toBeInTheDocument();
  expect(section.getByText("Pixel 10 Pro")).toBeInTheDocument();
  expect(section.getByText("Synced")).toBeInTheDocument();
  expect(section.getByText(/Last used/)).toBeInTheDocument();
});

test("IP address host hides add form and explains domain requirement", async () => {
  stubBrowserPasskeys();
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({
        rp_id: null,
        user_id: "MDEyMzQ1Njc4OWFiY2RlZg",
        passkeys: [],
      }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  expect(await section.findByText(/domain name/)).toBeInTheDocument();
  expect(section.getByText("No passkeys saved.")).toBeInTheDocument();
});

test("add, sync accepted credentials, cancel, error signal, and remove work end to end", async () => {
  const { signalAllAcceptedCredentials, signalUnknownCredential } = stubBrowserPasskeys();
  let passkeys: PasskeyItem[] = [];
  let finishBody: unknown;

  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({
        rp_id: "localhost",
        user_id: "MDEyMzQ1Njc4OWFiY2RlZg",
        passkeys,
      }),
    ),
    http.post("*/api/passkeys/begin", () => HttpResponse.json(FAKE_REG_OPTIONS)),
    http.post("*/api/passkeys/finish", async ({ request }) => {
      finishBody = await request.json();
      const item: PasskeyItem = {
        id: 3,
        credential_id: FAKE_REG_CREDENTIAL.id,
        label: "Pixel 10 Pro",
        rp_id: "localhost",
        backed_up: false,
        created: "2026-12-02T12:00:00Z",
        last_used: null,
      };
      passkeys = [
        item,
        {
          id: 4,
          credential_id: "b3RoZXItaG9zdC1rZXk",
          label: "Other Host Key",
          rp_id: "other.example.com",
          backed_up: true,
          created: "2026-12-02T12:00:00Z",
          last_used: null,
        },
      ];
      return HttpResponse.json(item, { status: 201 });
    }),
    http.delete("*/api/passkeys/:id", () => {
      passkeys = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  const input = await section.findByLabelText("Passkey name");
  await waitFor(() => {
    expect(signalAllAcceptedCredentials).toHaveBeenCalledWith({
      rpId: "localhost",
      userId: "MDEyMzQ1Njc4OWFiY2RlZg",
      allAcceptedCredentialIds: [],
    });
  });

  await user.clear(input);
  await user.type(input, "Pixel 10 Pro");
  await user.click(section.getByRole("button", { name: "Add passkey" }));

  expect(await section.findByText("Pixel 10 Pro")).toBeInTheDocument();
  expect(section.getAllByText(/Never used/)).toHaveLength(2);
  expect(finishBody).toEqual({
    label: "Pixel 10 Pro",
    credential: FAKE_REG_CREDENTIAL,
  });

  // Adding a passkey turns on automatic passkey login for this device, and the checkbox toggles it.
  const autoCheckbox = section.getByRole("checkbox", { name: "Use a passkey automatically on this device" });
  expect(autoCheckbox).toBeChecked();
  expect(localStorage.getItem("wt.autoPasskey")).toBe("1");
  await user.click(autoCheckbox);
  expect(autoCheckbox).not.toBeChecked();
  expect(localStorage.getItem("wt.autoPasskey")).toBeNull();

  // Syncs only credential IDs matching rp_id="localhost".
  await waitFor(() => {
    expect(signalAllAcceptedCredentials).toHaveBeenLastCalledWith({
      rpId: "localhost",
      userId: "MDEyMzQ1Njc4OWFiY2RlZg",
      allAcceptedCredentialIds: [FAKE_REG_CREDENTIAL.id],
    });
  });

  // Remove deletes the passkey and syncs the empty list.
  await user.click(section.getByRole("button", { name: "Remove Pixel 10 Pro" }));
  await answerDialog(user, "Remove Pixel 10 Pro?", "Remove");
  expect(await section.findByText("No passkeys saved.")).toBeInTheDocument();
  expect(signalUnknownCredential).not.toHaveBeenCalled();
});

test("cancelled prompt shows no alert, and failed server finish signals unknown credential", async () => {
  stubBrowserPasskeys({ createError: new DOMException("Cancelled", "NotAllowedError") });
  server.use(http.post("*/api/passkeys/begin", () => HttpResponse.json(FAKE_REG_OPTIONS)));

  const user = userEvent.setup();
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  await user.click(await section.findByRole("button", { name: "Add passkey" }));
  expect(section.queryByRole("alert")).not.toBeInTheDocument();

  // Now server finish fails -> signals unknown credential and renders error.
  const { signalUnknownCredential } = stubBrowserPasskeys();
  server.use(
    http.post("*/api/passkeys/finish", () =>
      HttpResponse.json({ error: "Conflict", detail: "This passkey is already saved." }, { status: 409 }),
    ),
  );
  await user.click(section.getByRole("button", { name: "Add passkey" }));

  expect(await section.findByRole("alert")).toHaveTextContent("This passkey is already saved.");
  expect(signalUnknownCredential).toHaveBeenCalledWith({
    rpId: "localhost",
    credentialId: FAKE_REG_CREDENTIAL.id,
  });
});

test("passkey load error shows inside the Passkeys section", async () => {
  stubBrowserPasskeys();
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({ error: "Internal Server Error", detail: "Cannot load passkeys." }, { status: 500 }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  expect(await section.findByRole("alert")).toHaveTextContent("Cannot load passkeys.");
});

test("reauth-required 403 opens confirmation dialog and retries add and remove passkey", async () => {
  stubBrowserPasskeys();
  let verified = false;
  let passkeys: PasskeyItem[] = [];
  const reauthResponse = () =>
    HttpResponse.json(
      { error: "Forbidden", detail: "Confirm your identity to continue." },
      { status: 403, headers: { "X-WT-Reauth-Required": "true" } },
    );

  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({ rp_id: "localhost", user_id: "MDEyMzQ1Njc4OWFiY2RlZg", passkeys }),
    ),
    http.post("*/api/passkeys/begin", () => (verified ? HttpResponse.json(FAKE_REG_OPTIONS) : reauthResponse())),
    http.post("*/api/passkeys/finish", () => {
      const item: PasskeyItem = {
        id: 7,
        credential_id: FAKE_REG_CREDENTIAL.id,
        label: "Pixel",
        rp_id: "localhost",
        backed_up: true,
        created: "2026-12-02T12:00:00Z",
        last_used: null,
      };
      passkeys = [item];
      return HttpResponse.json(item, { status: 201 });
    }),
    http.delete("*/api/passkeys/:id", () => {
      if (!verified) return reauthResponse();
      passkeys = [];
      return new HttpResponse(null, { status: 204 });
    }),
    http.post("*/api/auth/reauth/password", () => {
      verified = true;
      return HttpResponse.json({
        expires_at: "2026-01-01T00:05:00Z",
        verified_until: "2026-01-01T00:05:00Z",
      });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "Passkeys" }));

  const nameInput = await section.findByLabelText("Passkey name");
  await user.clear(nameInput);
  await user.type(nameInput, "Pixel");
  await user.click(section.getByRole("button", { name: "Add passkey" }));

  const dialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  await user.type(dialog.getByLabelText("Password"), "a long admin password");
  await user.type(dialog.getByLabelText("TOTP code"), "123456");
  await user.click(dialog.getByRole("button", { name: "Confirm" }));

  expect(await section.findByText("Pixel")).toBeInTheDocument();

  // Expire step-up window and click Remove -> cancelling closes dialog without deleting.
  verified = false;
  await user.click(section.getByRole("button", { name: "Remove Pixel" }));
  await answerDialog(user, "Remove Pixel?", "Remove");
  const cancelDialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  await user.click(cancelDialog.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog", { name: "Confirm your identity" })).not.toBeInTheDocument();
  expect(section.getByText("Pixel")).toBeInTheDocument();

  // Try Remove again and confirm -> retries delete cleanly.
  await user.click(section.getByRole("button", { name: "Remove Pixel" }));
  await answerDialog(user, "Remove Pixel?", "Remove");
  const removeDialog = within(await screen.findByRole("dialog", { name: "Confirm your identity" }));
  await user.type(removeDialog.getByLabelText("Password"), "a long admin password");
  await user.type(removeDialog.getByLabelText("TOTP code"), "123456");
  await user.click(removeDialog.getByRole("button", { name: "Confirm" }));

  expect(await section.findByText("No passkeys saved.")).toBeInTheDocument();
});

test("each passkey row keeps its text on the left and Remove on the right", async () => {
  stubBrowserPasskeys({ supported: false });
  const passkey = (id: number, label: string): PasskeyItem => ({
    id,
    credential_id: `cred-${String(id)}`,
    label,
    rp_id: "wt.example.com",
    backed_up: true,
    created: "2026-12-01T10:00:00Z",
    last_used: "2026-12-02T11:00:00Z",
  });
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({
        rp_id: "wt.example.com",
        user_id: "MDEyMzQ1Njc4OWFiY2RlZg",
        passkeys: [passkey(1, "macbookpro14"), passkey(2, "a-very-long-passkey-name-for-a-phone")],
      }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  for (const label of ["macbookpro14", "a-very-long-passkey-name-for-a-phone"]) {
    const remove = await section.findByRole("button", { name: `Remove ${label}` });
    const row = remove.closest("li");
    // No wrap: Remove does not move under the text on a narrow screen. The text wraps.
    expect(row).not.toHaveClass("flex-wrap");
    expect(remove.parentElement).toHaveClass("shrink-0");
    expect(section.getByText(label).closest("li > div")).toHaveClass("min-w-0", "flex-1");
  }
});

function devicePasskey(rpId = "localhost"): PasskeyItem {
  return {
    id: 3,
    credential_id: FAKE_REG_CREDENTIAL.id,
    label: "Pixel 10 Pro",
    rp_id: rpId,
    backed_up: true,
    created: "2026-12-02T12:00:00Z",
    last_used: null,
  };
}

test("after a passkey is added on this device, the add form is disabled until the passkey is removed", async () => {
  stubBrowserPasskeys();
  let passkeys: PasskeyItem[] = [];
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({ rp_id: "localhost", user_id: "MDEyMzQ1Njc4OWFiY2RlZg", passkeys }),
    ),
    http.post("*/api/passkeys/begin", () => HttpResponse.json(FAKE_REG_OPTIONS)),
    http.post("*/api/passkeys/finish", () => {
      passkeys = [devicePasskey()];
      return HttpResponse.json(passkeys[0], { status: 201 });
    }),
    http.delete("*/api/passkeys/:id", () => {
      passkeys = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  await user.click(await section.findByRole("button", { name: "Add passkey" }));

  expect(await section.findByRole("button", { name: "Already enrolled" })).toBeDisabled();
  expect(section.getByLabelText("Passkey name")).toBeDisabled();
  expect(section.queryByRole("button", { name: "Add passkey" })).not.toBeInTheDocument();

  await user.click(section.getByRole("button", { name: "Remove Pixel 10 Pro" }));
  await answerDialog(user, "Remove Pixel 10 Pro?", "Remove");
  expect(await section.findByRole("button", { name: "Add passkey" })).toBeEnabled();
  expect(section.getByLabelText("Passkey name")).toBeEnabled();
});

test("a passkey made on a phone or a security key does not disable the add form", async () => {
  stubBrowserPasskeys({ createResult: { ...FAKE_REG_CREDENTIAL, authenticatorAttachment: "cross-platform" } });
  let passkeys: PasskeyItem[] = [];
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({ rp_id: "localhost", user_id: "MDEyMzQ1Njc4OWFiY2RlZg", passkeys }),
    ),
    http.post("*/api/passkeys/begin", () => HttpResponse.json(FAKE_REG_OPTIONS)),
    http.post("*/api/passkeys/finish", () => {
      passkeys = [devicePasskey()];
      return HttpResponse.json(passkeys[0], { status: 201 });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/settings");
  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  await user.click(await section.findByRole("button", { name: "Add passkey" }));

  expect(await section.findByText("Pixel 10 Pro")).toBeInTheDocument();
  expect(section.getByRole("button", { name: "Add passkey" })).toBeEnabled();
  expect(section.queryByRole("button", { name: "Already enrolled" })).not.toBeInTheDocument();
});

test("the add form stays on when the device passkey is not saved for this domain", async () => {
  stubBrowserPasskeys();
  localStorage.setItem("wt.devicePasskey", FAKE_REG_CREDENTIAL.id);
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({
        rp_id: "localhost",
        user_id: "MDEyMzQ1Njc4OWFiY2RlZg",
        passkeys: [devicePasskey("other.example.com")],
      }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  expect(await section.findByRole("button", { name: "Add passkey" })).toBeEnabled();
  expect(section.queryByRole("button", { name: "Already enrolled" })).not.toBeInTheDocument();
});

test("a device that logged in with its passkey shows the add form as already enrolled", async () => {
  stubBrowserPasskeys();
  localStorage.setItem("wt.devicePasskey", FAKE_REG_CREDENTIAL.id);
  server.use(
    http.get("*/api/passkeys", () =>
      HttpResponse.json({ rp_id: "localhost", user_id: "MDEyMzQ1Njc4OWFiY2RlZg", passkeys: [devicePasskey()] }),
    ),
  );
  renderRoute("/settings");

  const section = within(await screen.findByRole("region", { name: "Passkeys" }));
  expect(await section.findByRole("button", { name: "Already enrolled" })).toBeDisabled();
  expect(section.getByLabelText("Passkey name")).toBeDisabled();
});
