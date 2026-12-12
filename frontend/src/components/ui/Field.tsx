// Shared form controls with linked labels: text input, checkbox, select and TOTP code input.
import { useId, type ComponentProps } from "react";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

export function Field({ label, ...props }: { label: string } & ComponentProps<"input">) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} {...props} />
    </div>
  );
}

export function CheckboxField({
  label,
  checked,
  onChange,
  labelClassName,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  labelClassName?: string;
}) {
  const id = useId();
  return (
    <div className="flex items-center gap-2">
      <input
        id={id}
        type="checkbox"
        className="size-4 accent-primary pointer-coarse:size-5"
        checked={checked}
        onChange={(event) => {
          onChange(event.target.checked);
        }}
      />
      <Label htmlFor={id} className={cn("font-normal", labelClassName)}>
        {label}
      </Label>
    </div>
  );
}

export function SelectField({
  label,
  value,
  options,
  description,
  onChange,
}: {
  label: string;
  value: string | undefined;
  options: { value: string; label: string }[];
  description?: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <select
        id={id}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
        className="h-8 rounded-lg border bg-background px-2 text-sm pointer-coarse:h-11 pointer-coarse:px-3 pointer-coarse:text-base"
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {description && <p className="text-xs text-muted-foreground">{description}</p>}
    </div>
  );
}

/** The 6-digit code of the authenticator app. A phone shows the number keyboard. */
export const TOTP_CODE_ERROR = "Enter the 6-digit code from your authenticator app.";

export function isTotpCode(code: string): boolean {
  return /^\d{6}$/.test(code.replace(/\s/g, ""));
}

export function TotpCodeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <Field
      label="TOTP code"
      inputMode="numeric"
      autoComplete="one-time-code"
      required
      value={value}
      onChange={(event) => {
        onChange(event.target.value);
      }}
    />
  );
}
