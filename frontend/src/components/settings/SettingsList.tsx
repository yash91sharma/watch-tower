// Small shared pieces for the Settings management sections (Passkeys, Notifications, MCP).
import type { ReactNode } from "react";

import { Field } from "@/components/ui/Field";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { Button } from "@/components/ui/button";

/** One-row label input with a primary action button beside it. */
export function InlineAddForm({
  label,
  value,
  actionLabel,
  pending,
  disabled = false,
  onChange,
  onSubmit,
}: {
  label: string;
  value: string;
  actionLabel: string;
  pending: boolean;
  /** Disable the input and the button (for example, when there is nothing to add). */
  disabled?: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
}) {
  return (
    <div className="flex flex-wrap items-end gap-2">
      <div className="min-w-48 flex-1">
        <Field label={label} value={value} disabled={disabled} onChange={(event) => { onChange(event.target.value); }} />
      </div>
      <Button type="button" size="sm" disabled={disabled || pending || value.trim().length === 0} onClick={onSubmit}>
        {actionLabel}
      </Button>
    </div>
  );
}

/**
 * One row in a Settings item list: label, optional badges, timestamps, extra actions and Remove.
 * The text is on the left and wraps. The buttons stay on the right, on each screen size.
 */
export function SettingsItemRow({
  label,
  created,
  lastUsed,
  meta,
  actions,
  removing,
  onRemove,
}: {
  label: string;
  created: string;
  lastUsed?: string | null;
  meta?: ReactNode;
  actions?: ReactNode;
  removing: boolean;
  onRemove: () => void;
}) {
  return (
    <li className="flex items-center justify-between gap-3 px-3 py-2">
      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium break-all">{label}</span>
          {meta}
        </div>
        <p className="text-xs text-muted-foreground">
          Added <RelativeTime iso={created} />
          {lastUsed !== undefined && (
            <>
              {" · "}
              {lastUsed ? <>Last used <RelativeTime iso={lastUsed} /></> : "Never used"}
            </>
          )}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-3">
        {actions}
        <Button type="button" variant="outline" size="sm" aria-label={`Remove ${label}`} disabled={removing} onClick={onRemove}>
          Remove
        </Button>
      </div>
    </li>
  );
}
