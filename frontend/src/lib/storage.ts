// Safe localStorage access. Some browser modes block the storage: then a read gives no
// value and a write does nothing, so the app uses its defaults.

/** The kept value of `key`. null if there is no value or the storage is blocked. */
export function readStored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Keep `value` under `key`. null removes the value. A blocked storage does nothing. */
export function writeStored(key: string, value: string | null): void {
  try {
    if (value === null) {
      localStorage.removeItem(key);
    } else {
      localStorage.setItem(key, value);
    }
  } catch {
    // The storage is blocked: the app uses the defaults.
  }
}
