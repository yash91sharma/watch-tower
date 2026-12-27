// The open and closed groups of a page. The browser keeps them in localStorage under the key of
// the page, so each page has its own groups.
import { useState } from "react";

import { readStored, writeStored } from "@/lib/storage";

function readLabels(key: string): string[] {
  try {
    const parsed: unknown = JSON.parse(readStored(key) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((label: unknown) => typeof label === "string") : [];
  } catch {
    return [];
  }
}

/** A set of labels in localStorage. `skip` is a kept label that the set does not start with. */
function useStoredLabels(key: string, skip?: string | null) {
  const [labels, setLabels] = useState(() => new Set(readLabels(key).filter((label) => label !== skip)));

  function save(next: Iterable<string>) {
    const set = new Set(next);
    writeStored(key, JSON.stringify([...set]));
    setLabels(set);
  }

  function toggle(label: string) {
    const next = new Set(labels);
    if (!next.delete(label)) next.add(label);
    save(next);
  }

  return { labels, save, toggle };
}

/**
 * The groups of a page where all groups start open. The browser keeps the collapsed ones.
 * `open` is a label that starts open, also if it was collapsed (for example ?group=).
 */
export function useCollapsed(key: string, open?: string | null) {
  const { labels: collapsed, save, toggle } = useStoredLabels(key, open);
  return {
    isOpen: (label: string) => !collapsed.has(label),
    toggle,
    /** `labels` are the labels of all the groups of the page. */
    collapseAll: (labels: string[]) => {
      save(labels);
    },
    expandAll: () => {
      save([]);
    },
  };
}

/** The groups of a page where all groups start closed (Settings). The browser keeps the open ones. */
export function useExpanded(key: string) {
  const { labels: expanded, save, toggle } = useStoredLabels(key);
  return {
    isOpen: (label: string) => expanded.has(label),
    toggle,
    /** Open `labels` and keep the open ones open. */
    open: (labels: Iterable<string>) => {
      save([...expanded, ...labels]);
    },
    /** `labels` are the labels of all the groups of the page. */
    expandAll: (labels: string[]) => {
      save(labels);
    },
    collapseAll: () => {
      save([]);
    },
  };
}
