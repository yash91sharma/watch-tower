// Tests for NotificationBell: unread badge, mark-read on open, navigation, clear one and clear all.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { NotificationBell } from "@/components/shell/NotificationBell";
import { answerDialog } from "@/test/confirm";
import { notificationsOut } from "@/test/fixtures";
import { server } from "@/test/server";

function renderBell(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("NotificationBell", () => {
  it("shows empty state when there are no notifications", async () => {
    const user = userEvent.setup();
    renderBell(<NotificationBell />);

    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });

  it("shows unread badge, marks read on open, clears one and clears all", async () => {
    const user = userEvent.setup();
    let markedRead = false;
    const deleted: number[] = [];
    let clearedAll = false;
    let items = [
      {
        id: 1,
        kind: "alert" as const,
        kind_label: "Alert",
        priority: "high" as const,
        title: "VM CPU high",
        body: "immich_ml uses 80% CPU.",
        path: "/containers/immich_ml",
        created_at: "2026-01-01T00:00:00Z",
        read: false,
      },
      {
        id: 2,
        kind: "update" as const,
        kind_label: "Update",
        priority: "default" as const,
        title: "Update: web 1.0 -> 1.1",
        body: "Fixes a crash.",
        path: "/containers/web",
        created_at: "2026-01-01T00:00:00Z",
        read: false,
      },
    ];
    let unread = 12;

    server.use(
      http.get("*/api/notifications", () => HttpResponse.json(notificationsOut({ unread_count: unread, items }))),
      http.post("*/api/notifications/read", () => {
        markedRead = true;
        unread = 0;
        items = items.map((item) => ({ ...item, read: true }));
        return new HttpResponse(null, { status: 204 });
      }),
      http.delete("*/api/notifications/:id", ({ params }) => {
        const id = Number(params.id);
        deleted.push(id);
        items = items.filter((item) => item.id !== id);
        return new HttpResponse(null, { status: 204 });
      }),
      http.delete("*/api/notifications", () => {
        clearedAll = true;
        items = [];
        return new HttpResponse(null, { status: 204 });
      }),
    );

    renderBell(<NotificationBell />);

    const trigger = await screen.findByRole("button", { name: "Notifications, 12 unread" });
    expect(trigger).toHaveTextContent("9+");

    await user.click(trigger);
    expect(await screen.findByText("VM CPU high")).toBeInTheDocument();
    expect(screen.getByText("Update: web 1.0 -> 1.1")).toBeInTheDocument();
    await waitFor(() => {
      expect(markedRead).toBe(true);
    });

    await user.click(screen.getByRole("button", { name: "Clear notification VM CPU high" }));
    await waitFor(() => {
      expect(deleted).toEqual([1]);
    });

    // Cancel keeps the notifications and the open list.
    await user.click(screen.getByRole("button", { name: "Clear all" }));
    await answerDialog(user, "Clear all notifications?", "Cancel");
    expect(clearedAll).toBe(false);
    expect(screen.getByText("Update: web 1.0 -> 1.1")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear all" }));
    await answerDialog(user, "Clear all notifications?", "Clear all");
    await waitFor(() => {
      expect(clearedAll).toBe(true);
    });
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });

  it("closes popover when clicking a notification link", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("*/api/notifications", () =>
        HttpResponse.json(
          notificationsOut({
            unread_count: 1,
            items: [
              {
                id: 5,
                kind: "health",
                kind_label: "Health",
                priority: "high",
                title: "web is unhealthy",
                body: "web is unhealthy",
                path: "/containers/web",
                created_at: "2026-01-01T00:00:00Z",
                read: false,
              },
            ],
          }),
        ),
      ),
    );
    renderBell(<NotificationBell />);
    const trigger = await screen.findByRole("button", { name: "Notifications, 1 unread" });
    expect(trigger).toHaveTextContent("1");
    await user.click(trigger);
    await user.click(await screen.findByRole("link", { name: /web is unhealthy/i }));
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Notifications" })).not.toBeInTheDocument();
    });
  });

  it("marks the new notifications until the list closes", async () => {
    const user = userEvent.setup();
    const base = {
      kind: "update" as const,
      kind_label: "Update",
      priority: "default" as const,
      body: "Fixes a crash.",
      path: "/containers/web",
      created_at: "2026-01-01T00:00:00Z",
    };
    let items = [
      { ...base, id: 2, title: "Second", read: false },
      { ...base, id: 1, title: "First", read: true },
    ];
    server.use(
      http.get("*/api/notifications", () =>
        HttpResponse.json(notificationsOut({ unread_count: items.filter((item) => !item.read).length, items })),
      ),
      http.post("*/api/notifications/read", () => {
        items = items.map((item) => ({ ...item, read: true }));
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderBell(<NotificationBell />);
    const rows = () => screen.getAllByRole("listitem").map((row) => within(row).queryByText("New") !== null);

    await user.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
    // The badge goes away when WT has marked all as read. The mark in the list stays.
    expect(await screen.findByLabelText("Notifications")).toBeInTheDocument();
    expect(rows()).toEqual([true, false]);

    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(rows()).toEqual([false, false]);
  });

  it.each([
    { name: "one time after the mark as read", status: 204 },
    { name: "also when the mark as read fails", status: 500 },
  ])("gets the list $name", async ({ status }) => {
    const user = userEvent.setup();
    const requests: string[] = [];
    server.use(
      http.get("*/api/notifications", () => {
        requests.push("list");
        return HttpResponse.json(notificationsOut({ unread_count: 1 }));
      }),
      http.post("*/api/notifications/read", () => {
        requests.push("read");
        return new HttpResponse(null, { status });
      }),
    );
    renderBell(<NotificationBell />);

    await user.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
    await waitFor(() => {
      expect(requests).toEqual(["list", "read", "list"]);
    });
  });

  it("gets the list when it opens with no unread notifications", async () => {
    const user = userEvent.setup();
    let lists = 0;
    server.use(
      http.get("*/api/notifications", () => {
        lists += 1;
        return HttpResponse.json(notificationsOut({ unread_count: 0 }));
      }),
    );
    renderBell(<NotificationBell />);
    await waitFor(() => {
      expect(lists).toBe(1);
    });

    await user.click(screen.getByRole("button", { name: "Notifications" }));
    await waitFor(() => {
      expect(lists).toBe(2);
    });
  });
});
