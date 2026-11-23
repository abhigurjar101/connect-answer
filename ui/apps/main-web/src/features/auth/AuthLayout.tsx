import { BrandLogo } from "@connect/ui-web";
import { useEffect } from "react";
import type { ReactNode } from "react";

import { env } from "../../lib/env";
import panelImage from "./assets/hero.jpg";

const points = [
  "Orders, scheduling, and billing on one record",
  "AI employees that hand off to a person when the work calls for one",
  "For DME, medical providers and other businesses",
];

/**
 * Two panels: the brand on the left, the form on the right. On a phone the brand becomes
 * a banner. "Home" is the public site, which is marketing-web.
 */
export function AuthLayout({ title, children }: { title: string; children: ReactNode }) {
  useEffect(() => {
    document.title = `${title} | Connect Answer`;
    window.scrollTo(0, 0);
  }, [title]);

  return (
    <div className="landing auth">
      <a className="skip" href="#content">
        Skip to content
      </a>
      <aside className="auth-panel">
        <img className="auth-panel-image" src={panelImage} alt="" />
        <div className="auth-panel-scrim" aria-hidden="true" />
        <a className="auth-panel-logo" href={`${env.marketingUrl}/`} aria-label="Connect Answer home">
          <BrandLogo />
        </a>
        <div className="auth-panel-copy">
          <p className="eyebrow">Built to connect</p>
          <p className="auth-panel-line">
            Everything a DME runs, <em>in one system.</em>
          </p>
          <ul className="auth-points">
            {points.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
        </div>
      </aside>
      <main className="auth-main" id="content">
        <div className="auth-card">{children}</div>
        <a className="auth-back" href={`${env.marketingUrl}/`}>
          <span aria-hidden="true">←</span> Back to home
        </a>
      </main>
    </div>
  );
}
