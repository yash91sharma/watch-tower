// Copy a text, and tell the user the result.
import { useState } from "react";

/** `status` is the text to show after a copy. It is empty before the first copy. */
export function useCopy() {
  const [status, setStatus] = useState("");

  async function write(text: string, done: string) {
    try {
      await navigator.clipboard.writeText(text);
      setStatus(done);
    } catch {
      setStatus("Copy failed.");
    }
  }

  return {
    status,
    /** Copy `text`, then show `done`. */
    copy: (text: string, done: string) => void write(text, done),
    clear: () => {
      setStatus("");
    },
  };
}
