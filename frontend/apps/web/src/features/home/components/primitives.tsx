import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";

import logoOnDark from "../assets/brand/connect-answer-on-dark.svg";
import logoOnLight from "../assets/brand/connect-answer-on-light.svg";
import type { Tone } from "../content";

export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true" focusable="false">
      <rect x="1" y="1" width="16" height="16" rx="4" fill="var(--color-accent-bright)" />
      <rect
        x="11"
        y="11"
        width="16"
        height="16"
        rx="4"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
      />
    </svg>
  );
}

/**
 * The Connect Answer logo in the page palette. Both versions are rendered and
 * CSS shows the one that suits the background behind it.
 */
export function BrandLogo() {
  return (
    <span className="brand-logo">
      <img className="brand-logo-dark" src={logoOnDark} alt="Connect Answer" width="199" height="46" />
      <img
        className="brand-logo-light"
        src={logoOnLight}
        alt="Connect Answer"
        width="199"
        height="46"
      />
    </span>
  );
}

export function ArrowIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d="M3 8h9M8.5 4.5 12 8l-3.5 3.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const toneLabel: Record<Tone, string> = {
  ok: "Complete",
  flag: "Needs attention",
  info: "In progress",
};

export function ToneDot({ tone }: { tone: Tone }) {
  return (
    <span className={`tone-dot tone-${tone}`} role="img" aria-label={toneLabel[tone]}>
      {tone === "ok" ? (
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path
            d="M2 5.2 4.2 7.4 8 3"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ) : null}
      {tone === "flag" ? (
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M5 2.2v3.4M5 7.6v.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      ) : null}
    </span>
  );
}

export function Chip({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`chip chip-${tone}`}>{children}</span>;
}

/** Fades content in the first time it scrolls into view. */
export function Reveal({
  children,
  className,
  delay = 0,
}: {
  children: ReactNode;
  className?: string;
  delay?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "0px 0px -8% 0px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      className={["reveal", className].filter(Boolean).join(" ")}
      data-visible={visible}
      style={delay ? { transitionDelay: `${delay}ms` } : undefined}
    >
      {children}
    </div>
  );
}

export function SectionHeading({
  eyebrow,
  children,
  lede,
}: {
  eyebrow: string;
  children: ReactNode;
  lede?: ReactNode;
}) {
  return (
    <header className="section-heading">
      <p className="eyebrow">{eyebrow}</p>
      <h2>{children}</h2>
      {lede ? <p className="lede">{lede}</p> : null}
    </header>
  );
}
