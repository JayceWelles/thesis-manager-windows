/**
 * Frontend XSS & injection defense helpers.
 * - Never uses dangerouslySetInnerHTML.
 * - Safely parses backend `<mark>...</mark>` search snippets into React nodes.
 * - Strictly restricts rendered URLs to http:/https: and colors to safe hex/named values.
 */

import type { ReactNode } from "react";

const HTML_ENTITY_MAP: Record<string, string> = {
  "&amp;": "&",
  "&lt;": "<",
  "&gt;": ">",
  "&quot;": '"',
  "&#x27;": "'",
  "&#39;": "'",
  "&#x2F;": "/",
};

function decodeBasicEntities(input: string): string {
  return input.replace(/&(?:amp|lt|gt|quot|#x27|#39|#x2F);/g, (m) => HTML_ENTITY_MAP[m] ?? m);
}

/**
 * Safely convert backend `make_highlighted_snippet` output (`html.escape` + `<mark>...</mark>`)
 * into pure React elements without ever invoking `dangerouslySetInnerHTML`.
 */
export function renderHighlightedSnippet(raw: string): ReactNode {
  if (!raw) return null;
  const nodes: ReactNode[] = [];
  const markRegex = /<mark>([\s\S]*?)<\/mark>/gi;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;

  while ((match = markRegex.exec(raw)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(decodeBasicEntities(raw.slice(lastIndex, match.index)));
    }
    nodes.push(
      <mark key={`hl-${keyIdx++}`} className="tm-highlight">
        {decodeBasicEntities(match[1])}
      </mark>,
    );
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < raw.length) {
    nodes.push(decodeBasicEntities(raw.slice(lastIndex)));
  }

  return nodes;
}

/** Allow only http:// or https:// URLs for clickable links (blocks javascript:, data:, vbscript:, etc.). */
export function isSafeHttpUrl(raw: string | null | undefined): boolean {
  if (!raw) return false;
  const trimmed = raw.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;
const SAFE_COLOR_KEYWORDS = new Set([
  "yellow",
  "green",
  "blue",
  "pink",
  "purple",
  "orange",
  "red",
  "gray",
]);

export function sanitizeCssColor(raw: string | null | undefined, fallback = "#3b82f6"): string {
  if (!raw) return fallback;
  const trimmed = raw.trim();
  if (HEX_COLOR_RE.test(trimmed)) return trimmed;
  if (SAFE_COLOR_KEYWORDS.has(trimmed.toLowerCase())) return trimmed.toLowerCase();
  return fallback;
}

export function annotationColorToBg(color: string): string {
  switch (color.trim().toLowerCase()) {
    case "yellow":
      return "#fef08a";
    case "green":
      return "#bbf7d0";
    case "blue":
      return "#bfdbfe";
    case "pink":
      return "#fbcfe8";
    case "purple":
      return "#ddd6fe";
    default:
      return HEX_COLOR_RE.test(color.trim()) ? color.trim() : "#fef08a";
  }
}
