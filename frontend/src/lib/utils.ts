import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/** Joins class names. Later Tailwind classes override earlier ones. */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * The classes of a list or chart area that shows old data while new data loads: a slow,
 * soft fade while busy. When the new data comes, the area fades back in.
 */
export function busyFade(busy: boolean): string {
  return cn("transition-opacity duration-300 ease-out motion-reduce:transition-none", busy && "opacity-50");
}

/** The count and the word for it: "1 container", "2 containers". */
export function plural(count: number, one: string, many: string): string {
  return `${String(count)} ${count === 1 ? one : many}`;
}
