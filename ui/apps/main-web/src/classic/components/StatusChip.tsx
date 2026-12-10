/**
 * A classic status chip: a rounded tag tinted by what the status means. The tone is
 * guessed from common words (completed, cancelled, on hold, open...) unless given.
 */
export type ChipTone = "success" | "error" | "warning" | "info" | "blue" | "neutral";

const WORDS: [RegExp, ChipTone][] = [
  [/(cancel|void|reject|denied|deny|fail|error|expired|inactive|closed lost)/i, "error"],
  [/(hold|pending|wait|review|due|overdue|draft|partial)/i, "warning"],
  [/(done|complete|approved|paid|active|delivered|shipped|verified|eligible|won)/i, "success"],
  [/(open|new|submitted|sent|scheduled|in progress)/i, "info"],
];

export function toneOf(status: string): ChipTone {
  for (const [pattern, tone] of WORDS) if (pattern.test(status)) return tone;
  return "neutral";
}

export function StatusChip({ status, label, tone }: { status: string; label?: string; tone?: ChipTone }) {
  const words = label ?? status.replace(/_/g, " ").replace(/^\w/, (first) => first.toUpperCase());
  return (
    <span className="cc-chip" data-tone={tone ?? toneOf(status)}>
      {words}
    </span>
  );
}
