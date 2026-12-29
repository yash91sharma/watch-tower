import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, expect, test } from "vitest";

import { openContainerSections } from "@/test/containerSections";
import { containerDetail } from "@/test/fixtures";
import { renderRoute } from "@/test/render";
import { server } from "@/test/server";

let saved: { source: string | null; confirmed: boolean }[] = [];

// A fake backend that keeps the release source.
function start(source: string | null, confirmed: boolean) {
  let current = { release_source: source, source_confirmed: confirmed };
  server.use(
    http.get("*/api/containers/:name", () => HttpResponse.json(containerDetail(current))),
    http.put("*/api/containers/:name/release-source", async ({ request }) => {
      const body = (await request.json()) as { source: string | null; confirmed: boolean };
      saved.push(body);
      current = { release_source: body.source, source_confirmed: body.confirmed || body.source === null };
      return HttpResponse.json({ name: "web", ...current });
    }),
  );
  const user = userEvent.setup();
  renderRoute("/containers/web");
  return user;
}

async function section() {
  return within(await screen.findByRole("region", { name: "Release source" }));
}

beforeEach(() => {
  openContainerSections();
  saved = [];
});

test("the form shows the value and not confirmed", async () => {
  start("https://github.com/nginx/nginx", false);

  const form = await section();
  expect(form.getByText("https://github.com/nginx/nginx")).toBeInTheDocument();
  expect(form.getByText("not confirmed")).toBeInTheDocument();
});

test("confirm sends the value, and not confirmed goes", async () => {
  const user = start("nginx/nginx", false);
  const form = await section();

  await user.click(form.getByRole("button", { name: "Confirm" }));

  expect(saved).toEqual([{ source: "nginx/nginx", confirmed: true }]);
  await waitFor(() => {
    expect(form.queryByText("not confirmed")).not.toBeInTheDocument();
  });
  expect(form.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
});

test("edit saves a new value as confirmed", async () => {
  const user = start("nginx/nginx", true);
  const form = await section();

  await user.click(form.getByRole("button", { name: "Edit" }));
  const input = form.getByLabelText("GitHub or Docker Hub URL");
  expect(input).toHaveValue("nginx/nginx");
  await user.clear(input);
  await user.type(input, "acme/web");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(saved).toEqual([{ source: "acme/web", confirmed: true }]);
  expect(await form.findByText("acme/web")).toBeInTheDocument();
});

test("after Save the new source shows at once, before the refetch ends", async () => {
  const user = start("nginx/nginx", false);
  const form = await section();
  server.use(http.get("*/api/containers/:name", () => delay("infinite")));

  await user.click(form.getByRole("button", { name: "Edit" }));
  await user.clear(form.getByLabelText("GitHub or Docker Hub URL"));
  await user.type(form.getByLabelText("GitHub or Docker Hub URL"), "acme/web");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByText("acme/web")).toBeInTheDocument();
  expect(form.queryByText("not confirmed")).not.toBeInTheDocument();
});

test("an empty value clears the source", async () => {
  const user = start("nginx/nginx", true);
  const form = await section();

  await user.click(form.getByRole("button", { name: "Edit" }));
  await user.clear(form.getByLabelText("GitHub or Docker Hub URL"));
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(saved).toEqual([{ source: null, confirmed: true }]);
  expect(await form.findByText("No release source")).toBeInTheDocument();
});

test("cancel ends the edit with no change", async () => {
  const user = start("nginx/nginx", true);
  const form = await section();

  await user.click(form.getByRole("button", { name: "Edit" }));
  await user.click(form.getByRole("button", { name: "Cancel" }));

  expect(form.getByText("nginx/nginx")).toBeInTheDocument();
  expect(saved).toEqual([]);
});

test("a bad value shows the field error", async () => {
  const user = start("nginx/nginx", true);
  server.use(
    http.put("*/api/containers/:name/release-source", () =>
      HttpResponse.json(
        { error: "Unprocessable Content", detail: [{ field: "source", message: "Give a GitHub or Docker Hub URL" }] },
        { status: 422 },
      ),
    ),
  );
  const form = await section();

  await user.click(form.getByRole("button", { name: "Edit" }));
  await user.type(form.getByLabelText("GitHub or Docker Hub URL"), "x");
  await user.click(form.getByRole("button", { name: "Save" }));

  expect(await form.findByRole("alert")).toHaveTextContent("source: Give a GitHub or Docker Hub URL");
});

test("with no source, the page says so and edit starts with an empty value", async () => {
  const user = start(null, false);
  const form = await section();

  expect(form.getByText("No release source")).toBeInTheDocument();
  // Nothing to confirm.
  expect(form.queryByText("not confirmed")).not.toBeInTheDocument();
  expect(form.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
  await user.click(form.getByRole("button", { name: "Edit" }));

  expect(form.getByLabelText("GitHub or Docker Hub URL")).toHaveValue("");
});

test("the (i) button tells what the release source does, and shows what to enter, with a GitHub and a Docker Hub example", async () => {
  const user = start("nginx/nginx", false);
  const form = await section();

  await user.click(form.getByRole("button", { name: "What to enter" }));

  const help = await screen.findByRole("dialog", { name: "What to enter" });
  expect(help).toHaveTextContent("WT looks for new versions of the app at this URL.");
  expect(help).toHaveTextContent("With no URL, WT does no update check");
  expect(help).toHaveTextContent("https://github.com/immich-app/immich");
  expect(help).toHaveTextContent("https://hub.docker.com/r/searxng/searxng");
  await user.keyboard("{Escape}");
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

test("the (i) button is there in the edit form too", async () => {
  const user = start("nginx/nginx", true);
  const form = await section();

  await user.click(form.getByRole("button", { name: "Edit" }));

  expect(form.getByRole("button", { name: "What to enter" })).toBeInTheDocument();
});
