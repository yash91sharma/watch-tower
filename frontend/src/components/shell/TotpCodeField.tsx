// The input of the TOTP code, and its check before the form goes to WT.
import { Field } from "@/components/ui/Field";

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
