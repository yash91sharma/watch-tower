import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";

import type { ContainerDetail } from "@/api/types";
import { containerDetail } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

function answer(detail: ContainerDetail) {
  server.use(http.get("*/api/containers/:name", () => HttpResponse.json(detail)));
}

async function block() {
  return within(await screen.findByRole("region", { name: "Update" }));
}

test("the block shows the latest version, the severity, the summary and the notes", async () => {
  answer(
    containerDetail({
      status: "update",
      latest_url: "https://github.com/nginx/nginx/releases/tag/1.4.0",
      update: {
        from_version: "1.2.0",
        to_version: "1.4.0",
        severity: "critical",
        summary: "Fixes CVE-2026-1.",
        summary_status: "ok",
        severity_reason: "Fixes a remote code execution vulnerability.",
        release_notes: "## 1.4.0\n- Fix CVE-2026-1\n\n## 1.3.0\n- New UI",
      },
    }),
  );
  renderRoute("/containers/web");

  const update = await block();
  // The page shows the running version above the block.
  expect(update.queryByText("Running")).not.toBeInTheDocument();
  expect(update.getByRole("link", { name: "1.4.0" })).toHaveAttribute(
    "href",
    "https://github.com/nginx/nginx/releases/tag/1.4.0",
  );
  expect(update.getByText("critical")).toBeInTheDocument();
  expect(update.getByText("Fixes a remote code execution vulnerability.")).toBeInTheDocument();
  expect(update.getByText("Fixes CVE-2026-1.")).toBeInTheDocument();
  expect(update.queryByText("Update available - summary not available.")).not.toBeInTheDocument();
  expect(update.getByTestId("release-notes").textContent).toBe("## 1.4.0\n- Fix CVE-2026-1\n\n## 1.3.0\n- New UI");
});

test("with no release page, the latest version is plain text", async () => {
  answer(
    containerDetail({
      status: "update",
      latest_url: null,
      update: {
        from_version: "1.0.0",
        to_version: "1.1.0",
        severity: "normal",
        summary: "",
        summary_status: "none",
        severity_reason: "",
        release_notes: "",
      },
    }),
  );
  renderRoute("/containers/web");

  const update = await block();
  expect(update.getByText("1.1.0")).toBeInTheDocument();
  expect(update.queryByRole("link")).not.toBeInTheDocument();
});

test("failed LLM summary shows summary-not-available notice", async () => {
  answer(
    containerDetail({
      status: "update",
      update: {
        from_version: "1.0.0",
        to_version: "1.1.0",
        severity: "normal",
        summary: "",
        summary_status: "failed",
        severity_reason: "",
        release_notes: "## 1.1.0\n- Fix bug",
      },
    }),
  );
  renderRoute("/containers/web");

  const update = await block();
  expect(update.getByText("Update available - summary not available.")).toBeInTheDocument();
  expect(update.getByTestId("release-notes")).toHaveTextContent("- Fix bug");
});

test("release notes show as plain text, not as HTML", async () => {
  answer(
    containerDetail({
      status: "update",
      update: {
        from_version: "1.0.0",
        to_version: "1.1.0",
        severity: "normal",
        summary: "",
        summary_status: "none",
        severity_reason: "",
        release_notes: '<img src=x onerror="alert(1)"><b>bold</b>',
      },
    }),
  );
  renderRoute("/containers/web");

  const notes = (await block()).getByTestId("release-notes");
  expect(notes.textContent).toBe('<img src=x onerror="alert(1)"><b>bold</b>');
  expect(notes.querySelector("img, b")).toBeNull();
});

test("with no update, the block shows the status", async () => {
  answer(containerDetail({ status: "up to date", update: null }));
  renderRoute("/containers/web");

  expect((await block()).getByText("No update. Status: up to date.")).toBeInTheDocument();
});

test.each([
  ["no source", "WT does not check this container, because it has no release source."],
  ["no check", "WT cannot check this container, because its tag is not a version."],
  ["not checked", "WT has no check result for this container yet."],
] as const)("with the status '%s', the block does not say that there is no update", async (status, text) => {
  answer(containerDetail({ status, update: null }));
  renderRoute("/containers/web");

  const update = await block();
  expect(update.getByText(text, { exact: false })).toBeInTheDocument();
  expect(update.queryByText(/^No update/)).not.toBeInTheDocument();
});

test("with no release source, a link goes to the form that sets it", async () => {
  answer(containerDetail({ status: "no source", release_source: null, update: null }));
  renderRoute("/containers/web");

  const link = (await block()).getByRole("link", { name: "Add a release source" });
  const form = screen.getByRole("region", { name: "Release source" });
  expect(form).toHaveAttribute("id", "release-source");
  expect(link).toHaveAttribute("href", "/containers/web#release-source");
});

test("status update with no update row says that the next check gets the notes", async () => {
  // For example after a release source change: the repo is known, the notes are not made yet.
  answer(containerDetail({ status: "update", update: null }));
  renderRoute("/containers/web");

  expect(
    (await block()).getByText("A new version is available. The next check gets the release notes."),
  ).toBeInTheDocument();
});

test("a failed check shows its reason, and does not say that there is no update", async () => {
  answer(containerDetail({ status: "error", status_detail: "The repo has no release on GitHub", update: null }));
  renderRoute("/containers/web");

  const update = await block();
  expect(update.getByText("The last check failed: The repo has no release on GitHub")).toBeInTheDocument();
  expect(update.queryByText(/^No update/)).not.toBeInTheDocument();
});
