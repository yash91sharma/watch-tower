// Authenticated file download using fetch() + Blob URL so the per-tab Bearer token is sent.
import { useState } from "react";

import { ApiError, triggerUnauthorized } from "@/api/client";
import { authHeaders } from "@/lib/sessionLock";

function filenameFromHeader(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const match = /filename="([^"]+)"/.exec(header);
  return match?.[1] ?? fallback;
}

/** Download an API file using the active tab session and save it in the browser. */
export async function downloadFile(url: string, fallbackName: string): Promise<void> {
  const response = await globalThis.fetch(url, {
    credentials: "same-origin",
    headers: authHeaders(),
  });
  if (response.status === 401) {
    triggerUnauthorized();
    return;
  }
  if (!response.ok) {
    throw new ApiError(response.status, response.statusText);
  }
  const filename = filenameFromHeader(response.headers.get("content-disposition"), fallbackName);
  const blobUrl = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = blobUrl;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(blobUrl);
}

/** The state of one download button: `start` it, show `pending` and `error`. */
export interface Download {
  start: () => void;
  pending: boolean;
  error: Error | null;
}

/** Download `url` on `start`. A new start clears the last error. */
export function useDownload(url: string, fallbackName: string): Download {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  async function run() {
    setError(null);
    setPending(true);
    try {
      await downloadFile(url, fallbackName);
    } catch (caught) {
      setError(caught as Error);
    } finally {
      setPending(false);
    }
  }

  return { start: () => void run(), pending, error };
}
