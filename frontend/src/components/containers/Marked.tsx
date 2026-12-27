import { highlight } from "@/lib/logs";

/** The text with the matches of the search marked. */
export function Marked({ text, query }: { text: string; query: string }) {
  return highlight(text, query).map((part, index) =>
    part.match ? (
      <mark key={index} className="rounded-sm bg-yellow-200 text-black">
        {part.text}
      </mark>
    ) : (
      part.text
    ),
  );
}
