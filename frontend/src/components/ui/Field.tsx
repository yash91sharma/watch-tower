// Form controls with linked labels. Each `onChange` gives the new value, not the event.
// `help` (for example an (i) button) shows next to the label.
import { useId, type ComponentProps, type ReactNode } from "react";

import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { MutedText } from "@/components/ui/MutedText";
import { Select, type SelectOption } from "@/components/ui/select";
import { cn } from "@/lib/utils";

type FieldProps = Omit<ComponentProps<"input">, "onChange"> & {
  label: string;
  help?: ReactNode;
  onChange?: (value: string) => void;
};

export function Field({ label, help, onChange, ...props }: FieldProps) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <FieldLabel id={id} label={label} help={help} />
      <Input
        id={id}
        onChange={(event) => {
          onChange?.(event.target.value);
        }}
        {...props}
      />
    </div>
  );
}

/** A file input. `onFile` gets the file that the user selects. */
export function FileField({ label, accept, onFile }: { label: string; accept: string; onFile: (file: File) => void }) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <FieldLabel id={id} label={label} />
      <Input
        id={id}
        type="file"
        accept={accept}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) onFile(file);
        }}
      />
    </div>
  );
}

interface CheckboxFieldProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  labelClassName?: string;
}

export function CheckboxField({ label, checked, onChange, labelClassName }: CheckboxFieldProps) {
  const id = useId();
  return (
    <div className="flex items-center gap-2">
      <Checkbox id={id} checked={checked} onChange={onChange} />
      <Label htmlFor={id} className={cn("font-normal", labelClassName)}>
        {label}
      </Label>
    </div>
  );
}

interface SelectFieldProps {
  label: string;
  value: string;
  options: readonly SelectOption[];
  /** The text under the select, for example what the selected value does. */
  description?: string;
  help?: ReactNode;
  onChange: (value: string) => void;
}

export function SelectField({ label, value, options, description, help, onChange }: SelectFieldProps) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <FieldLabel id={id} label={label} help={help} />
      <Select id={id} value={value} options={options} onChange={onChange} />
      {description && <MutedText small>{description}</MutedText>}
    </div>
  );
}

/** The help is not in the label: a click on it must not focus the control. */
function FieldLabel({ id, label, help }: { id: string; label: string; help?: ReactNode }) {
  if (!help) return <Label htmlFor={id}>{label}</Label>;
  return (
    <div className="flex items-center gap-1">
      <Label htmlFor={id}>{label}</Label>
      {help}
    </div>
  );
}

export const TOTP_CODE_ERROR = "Enter the 6-digit code from your authenticator app.";

export function isTotpCode(code: string): boolean {
  return /^\d{6}$/.test(code.replace(/\s/g, ""));
}

/** The 6-digit code of the authenticator app. A phone shows the number keyboard. */
export function TotpCodeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <Field
      label="TOTP code"
      inputMode="numeric"
      autoComplete="one-time-code"
      required
      value={value}
      onChange={onChange}
    />
  );
}
