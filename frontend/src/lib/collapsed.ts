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
  const [collapsed, setCollapsed] = useState(() => new Set(read(key).filter((label) => label !== open)));

  function save(next: Iterable<string>) {
    const set = new Set(next);
    writeStored(key, JSON.stringify([...set]));
    setCollapsed(set);
  }

  function toggle(label: string) {
    const next = new Set(collapsed);
    if (next.has(label)) next.delete(label);
    else next.add(label);
    save(next);
  }

  return {
    isOpen: (label: string) => !collapsed.has(label),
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

/**
 * The expanded labels of a page where all groups start collapsed (for example the Settings page),
 * and the functions that expand or collapse them.
 */
export function useExpanded(key: string) {
  const [expanded, setExpanded] = useState(() => new Set(read(key)));

  function save(next: Iterable<string>) {
    const set = new Set(next);
    writeStored(key, JSON.stringify([...set]));
    setExpanded(set);
  }

  return {
    isOpen: (label: string) => expanded.has(label),
    toggle: (label: string) => {
      const next = new Set(expanded);
      if (next.has(label)) next.delete(label);
      else next.add(label);
      save(next);
    },
    /** Expands `labels` and keeps the open ones open. */
    open: (labels: Iterable<string>) => {
      save([...expanded, ...labels]);
    },
    /** Expands all the groups of the page. `labels` are the labels of all its groups. */
    expandAll: (labels: string[]) => {
      save(labels);
    },
    collapseAll: () => {
      save([]);
    },
  };
}
