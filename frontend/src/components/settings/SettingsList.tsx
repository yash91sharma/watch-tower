// Small shared pieces for the Settings management sections (Passkeys, Notifications, MCP).
import { type ReactNode, useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { MutedText } from "@/components/ui/MutedText";
import { RelativeTime } from "@/components/ui/RelativeTime";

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
        <Field label={label} value={value} disabled={disabled} onChange={onChange} />
      </div>
      <Button type="button" size="sm" disabled={disabled || pending || value.trim().length === 0} onClick={onSubmit}>
        {actionLabel}
      </Button>
    </div>
  );
}

/** The card with the rows of a list. */
export function ItemList({ children }: { children: ReactNode }) {
  return <ul className="divide-y rounded-xl border bg-card text-sm shadow-xs">{children}</ul>;
}

/**
 * One row in a Settings item list: label, optional badges, timestamps, extra actions and Remove.
 * The text is on the left and wraps. The buttons stay on the right, on each screen size.
 * Remove asks first. `removeEffect` tells what the admin loses.
 */
export function SettingsItemRow({
  label,
  created,
  lastUsed,
  meta,
  actions,
  removing,
  removeEffect,
  onRemove,
}: {
  label: string;
  created: string;
  lastUsed?: string | null;
  meta?: ReactNode;
  actions?: ReactNode;
  removing: boolean;
  removeEffect: string;
  onRemove: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  return (
    <li className="flex items-center justify-between gap-3 px-3 py-2">
      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium break-all">{label}</span>
          {meta}
        </div>
        <MutedText small>
          Added <RelativeTime iso={created} />
          {lastUsed !== undefined && (
            <>
              {" · "}
              {lastUsed ? <>Last used <RelativeTime iso={lastUsed} /></> : "Never used"}
            </>
          )}
        </MutedText>
      </div>
      <div className="flex shrink-0 items-center gap-3">
        {actions}
        <Button
          type="button"
          variant="outline"
          size="sm"
          aria-label={`Remove ${label}`}
          disabled={removing}
          onClick={() => {
            setConfirming(true);
          }}
        >
          Remove
        </Button>
        <ConfirmDialog
          open={confirming}
          title={`Remove ${label}?`}
          description={removeEffect}
          confirmLabel="Remove"
          onConfirm={() => {
            setConfirming(false);
            onRemove();
          }}
          onCancel={() => {
            setConfirming(false);
          }}
        />
      </div>
    </li>
  );
}
