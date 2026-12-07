// The groups that the admin collapsed on a page. The browser keeps them in localStorage
// under the key of the page, so each page has its own collapsed groups.
import { useState } from "react";

import { readStored, writeStored } from "@/lib/storage";

function read(key: string): string[] {
  try {
    const parsed: unknown = JSON.parse(readStored(key) ?? "[]");
    return Array.isArray(parsed) ? (parsed as string[]) : [];
  } catch {
    return [];
  }
}

/**
 * The collapsed group labels and the functions that collapse or expand the groups.
 * `open` is a label that starts expanded, also if it was collapsed (for example ?group=).
 */
export function useCollapsed(key: string, open?: string | null) {
  const [collapsed, setCollapsed] = useState(() => read(key).filter((label) => label !== open));

  function save(next: string[]) {
    writeStored(key, JSON.stringify(next));
    setCollapsed(next);
  }

  function toggle(label: string) {
    save(collapsed.includes(label) ? collapsed.filter((item) => item !== label) : [...collapsed, label]);
  }

  return {
    isOpen: (label: string) => !collapsed.includes(label),
    toggle,
    /** Collapses all the groups of the page. `labels` are the labels of all its groups. */
    collapseAll: (labels: string[]) => {
      save(labels);
    },
    expandAll: () => {
      save([]);
    },
  };
}
