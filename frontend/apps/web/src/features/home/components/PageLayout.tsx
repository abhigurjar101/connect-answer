import { useEffect } from "react";
import type { ReactNode } from "react";
import { useLocation } from "react-router-dom";

import { ChatLauncher } from "../../concierge/ChatLauncher";
import { contactHref } from "../content";
import { SiteFooter } from "./Company";
import { ArrowIcon } from "./primitives";
import { SiteHeader } from "./SiteHeader";

const SITE_NAME = "Connect Answer";

/** Shared frame for every public page: header, footer, chat launcher. */
export function PageLayout({ title, children }: { title?: string; children: ReactNode }) {
  const { pathname, hash } = useLocation();

  useEffect(() => {
    document.title = title
      ? `${title} | ${SITE_NAME}`
      : `${SITE_NAME} | AI employees for DME, medical and business teams`;
  }, [title]);

  // A new page starts at the top; a link with a #section goes to that section.
  useEffect(() => {
    const target = hash ? document.getElementById(hash.slice(1)) : null;
    if (target) {
      target.scrollIntoView({ block: "start" });
    } else {
      window.scrollTo(0, 0);
    }
  }, [pathname, hash]);

  return (
    <div className="landing">
      <a className="skip" href="#content">
        Skip to content
      </a>
      <SiteHeader />
      <main id="content">{children}</main>
      <SiteFooter />
      <ChatLauncher />
    </div>
  );
}

export type PageTone = "night" | "cocoa" | "plum" | "clay";

/** The coloured opening band of an inner page. Each page has its own tone. */
export function PageHero({
  tone,
  eyebrow,
  children,
  lede,
}: {
  tone: PageTone;
  eyebrow: string;
  children: ReactNode;
  lede: string;
}) {
  return (
    <section className="page-hero" data-tone={tone} id="top">
      <div className="wrap">
        <p className="eyebrow">{eyebrow}</p>
        <h1>{children}</h1>
        <p className="page-hero-lede">{lede}</p>
        <a className="button button-bright button-lg" href={contactHref}>
          Book an intro call <ArrowIcon />
        </a>
      </div>
    </section>
  );
}
