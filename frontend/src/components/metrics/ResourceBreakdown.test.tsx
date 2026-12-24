// Tests for ResourceBreakdown: tabs, app links, other/overhead slices and empty state.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { ResourceBreakdown } from "@/components/metrics/ResourceBreakdown";

describe("ResourceBreakdown", () => {
  it("switches tabs and shows app links, other, overhead and empty states", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <ResourceBreakdown
          breakdown={{
            cpu: [
              { key: "app:immich", label: "immich", value_label: "50% (4.0 cores)", share_percent: 60, kind: "app", path: "/apps?group=immich" },
              { key: "other", label: "Other apps", value_label: "10% (0.80 core)", share_percent: 20, kind: "other", path: null },
              { key: "overhead", label: "VM overhead", value_label: "10% (0.80 core)", share_percent: 20, kind: "overhead", path: null },
            ],
            memory: [
              { key: "container:db", label: "db", value_label: "2.0 GiB", share_percent: 100, kind: "app", path: "/containers/db" },
            ],
            disk_io: [],
            requests: [],
            errors: [],
          }}
        />
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "immich" })).toHaveAttribute("href", "/apps?group=immich");
    expect(screen.getByText("Other apps")).toBeInTheDocument();
    expect(screen.getByText("VM overhead")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Memory" }));
    expect(screen.getByRole("link", { name: "db" })).toHaveAttribute("href", "/containers/db");

    await user.click(screen.getByRole("tab", { name: "Disk I/O" }));
    expect(screen.getByText("No Disk I/O usage values yet.")).toBeInTheDocument();

    // Keyboard navigation follows WAI-ARIA tablist keys and ignores other keys.
    await user.keyboard("x");
    expect(screen.getByRole("tab", { name: "Disk I/O" })).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Requests" })).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "Disk I/O" })).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{Home}");
    expect(screen.getByRole("tab", { name: "CPU" })).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{End}");
    expect(screen.getByRole("tab", { name: "Errors" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("No server errors or error lines in the last hour.")).toBeInTheDocument();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "CPU" })).toHaveAttribute("aria-selected", "true");
  });

  it("the Requests tab shows the requests of the last hour by app", async () => {
    const user = userEvent.setup();
    const requests = [
      { key: "app:photos", label: "photos", value_label: "1,200", share_percent: 97.6, kind: "app" as const, path: "/apps?group=photos" },
      { key: "container:wiki", label: "wiki", value_label: "30", share_percent: 2.4, kind: "app" as const, path: "/containers/wiki" },
    ];
    render(
      <MemoryRouter>
        <ResourceBreakdown breakdown={{ cpu: [], memory: [], disk_io: [], requests, errors: [] }} />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("tab", { name: "Requests" }));

    expect(screen.getByText("The last hour.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "photos" })).toHaveAttribute("href", "/apps?group=photos");
    expect(screen.getByText("1,200 (97.6%)")).toBeInTheDocument();
  });
});
