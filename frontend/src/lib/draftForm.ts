// The state of a form over saved API values. Each input holds a text. The backend validates and
// converts the texts (for example "24" to 24, "" to null) and gives an error for each wrong field.
import { useState } from "react";

/** The text of each input. */
export type FormValues<Key extends string> = Record<Key, string>;

export interface DraftForm<Key extends string> {
  values: FormValues<Key>;
  /** True if an input is not the same as its saved value. */
  changed: boolean;
  isChanged: (key: Key) => boolean;
  update: (key: Key, value: string) => void;
  /** Show the saved values again. */
  discard: () => void;
}

/** The keys of an object with their types. */
export function keysOf<Key extends string>(record: Record<Key, unknown>): Key[] {
  return Object.keys(record) as Key[];
}

/** The form values of `keys`. No value is an empty text. */
export function toFormValues<Key extends string>(
  keys: readonly Key[],
  saved: Partial<Record<Key, string | number | boolean | null>>,
): FormValues<Key> {
  return Object.fromEntries(keys.map((key) => [key, String(saved[key] ?? "")])) as FormValues<Key>;
}

/** The form values as the body of a request. The API schema has the converted types, not the texts. */
export function toBody<Body extends object>(values: FormValues<keyof Body & string>): Body {
  return values as unknown as Body;
}

/** The inputs show `saved` until the admin changes one, so a refetch updates a form with no changes. */
export function useDraftForm<Key extends string>(saved: FormValues<Key>): DraftForm<Key> {
  const [draft, setDraft] = useState<FormValues<Key> | null>(null);
  const values = draft ?? saved;
  const isChanged = (key: Key) => values[key] !== saved[key];
  return {
    values,
    changed: keysOf(saved).some(isChanged),
    isChanged,
    update: (key, value) => {
      setDraft({ ...values, [key]: value });
    },
    discard: () => {
      setDraft(null);
    },
  };
}
