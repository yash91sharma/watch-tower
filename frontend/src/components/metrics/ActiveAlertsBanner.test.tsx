// Tests for ActiveAlertsBanner: hidden when empty, renders critical and normal alerts with links.
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { ActiveAlertsBanner } from "@/components/metrics/ActiveAlertsBanner";

describe("ActiveAlertsBanner", () => {
  it("renders nothing when there are no active alerts", () => {
    const { container } = render(
      <MemoryRouter>
        <ActiveAlertsBanner alerts={[]} />
      </MemoryRouter>,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders critical and normal alerts with optional inspect link", () => {
    render(
      <MemoryRouter>
        <ActiveAlertsBanner
          alerts={[
            {
              id: 1,
              alert_key: "vm:cpu",
              kind: "vm_cpu",
              severity: "critical",
              trigger: "threshold",
              title: "VM CPU high",
              message: "immich_ml uses 80% CPU.",
              detail: "VM CPU 90% for 5 min.",
              app_label: "immich",
              container_name: "immich_ml",
              path: "/containers/immich_ml",
              started_at: "2026-01-01T00:00:00Z",
            },
            {
              id: 2,
              alert_key: "vm:disk",
              kind: "vm_disk",
              severity: "normal",
              trigger: "threshold",
              title: "VM disk space high",
              message: "VM disk is 86% full.",
              detail: "VM disk 86%.",
              app_label: null,
              container_name: null,
              path: null,
              started_at: "2026-01-01T00:00:00Z",
            },
          ]}
        />
      </MemoryRouter>,
    );

    expect(screen.getByText("VM CPU high")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Inspect immich_ml" })).toHaveAttribute("href", "/containers/immich_ml");
    expect(screen.getByText("VM disk space high")).toBeInTheDocument();
  });
});

it("all text keeps the full alert color (an opacity under 1 fails the contrast check)", () => {
  const { container } = render(
    <MemoryRouter>
      <ActiveAlertsBanner
        alerts={[
          {
            id: 1,
            alert_key: "vm:disk",
            kind: "vm_disk",
            severity: "normal",
            trigger: "threshold",
            title: "VM disk space high",
            message: "VM disk is 86% full.",
            detail: "VM disk is 86% full (limit 85%).",
            app_label: null,
            container_name: null,
            path: null,
            started_at: "2026-01-01T00:00:00Z",
          },
        ]}
      />
    </MemoryRouter>,
  );

  expect(container.querySelectorAll('[class*="opacity-"]')).toHaveLength(0);
});
