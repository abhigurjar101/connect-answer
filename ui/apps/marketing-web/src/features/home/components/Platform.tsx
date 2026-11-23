import { useState } from "react";
import type { KeyboardEvent } from "react";

import { clientLogos, contactHref, platformModules, proofStats } from "../content";
import { ArrowIcon, Chip, Reveal, SectionHeading, ToneDot } from "./primitives";

/** Slim proof strip under the hero: three stats, then one row of client logos. */
export function ProofStrip() {
  return (
    <section className="proof" aria-label="Experience and clients">
      <div className="wrap">
        <dl className="proof-stats">
          {proofStats.map((stat) => (
            <div key={stat.label}>
              <dt>{stat.label}</dt>
              <dd>{stat.value}</dd>
            </div>
          ))}
        </dl>
        <div className="proof-logos">
          <p className="proof-label">Trusted by</p>
          <ul>
            {clientLogos.map((logo) => (
              <li key={logo.name}>
                <img src={logo.src} alt={logo.name} loading="lazy" />
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

/** The client logo row on its own, for the customers page. */
export function ClientLogos() {
  return (
    <section className="proof" aria-label="Clients">
      <div className="wrap">
        <div className="proof-logos proof-logos-solo">
          <p className="proof-label">Trusted by</p>
          <ul>
            {clientLogos.map((logo) => (
              <li key={logo.name}>
                <img src={logo.src} alt={logo.name} loading="lazy" />
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

export function Modules() {
  const [active, setActive] = useState(0);
  const current = platformModules[active] ?? platformModules[0];
  if (!current) {
    return null;
  }

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === "ArrowDown" || event.key === "ArrowRight" ? 1 : -1;
    if (!["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft"].includes(event.key)) {
      return;
    }
    event.preventDefault();
    const next = (active + step + platformModules.length) % platformModules.length;
    setActive(next);
    const target = platformModules[next];
    if (target) {
      document.getElementById(`module-tab-${target.id}`)?.focus();
    }
  };

  return (
    <section className="section section-deep" id="platform">
      <div className="wrap">
        <Reveal>
          <SectionHeading
            eyebrow="Six connected modules"
            lede="Start with the one that hurts most. Each module works on its own and shares its data with the rest."
          >
            Everything a DME runs on, <em>talking to each other</em>
          </SectionHeading>
        </Reveal>
        <div className="modules">
          <div
            className="modules-tabs"
            role="tablist"
            aria-label="Platform modules"
            aria-orientation="vertical"
            onKeyDown={onKeyDown}
          >
            {platformModules.map((module, index) => (
              <button
                key={module.id}
                type="button"
                role="tab"
                id={`module-tab-${module.id}`}
                aria-selected={index === active}
                aria-controls="module-panel"
                tabIndex={index === active ? 0 : -1}
                onClick={() => setActive(index)}
              >
                <span className="modules-tab-index">0{index + 1}</span>
                {module.name}
              </button>
            ))}
          </div>
          <div
            className="modules-panel"
            role="tabpanel"
            id="module-panel"
            aria-labelledby={`module-tab-${current.id}`}
            key={current.id}
          >
            <div className="modules-panel-copy">
              <h3>{current.headline}</h3>
              <p>{current.body}</p>
              <ul className="check-list">
                {current.capabilities.map((capability) => (
                  <li key={capability}>
                    <ToneDot tone="ok" />
                    {capability}
                  </li>
                ))}
              </ul>
              <a className="text-link" href={contactHref}>
                Talk through {current.name} <ArrowIcon />
              </a>
            </div>
            <div className="modules-preview" aria-label="Sample data preview">
              <p className="modules-preview-title">
                {current.name} <span>Sample data</span>
              </p>
              <ul>
                {current.preview.map((row) => (
                  <li key={row.label}>
                    <span>{row.label}</span>
                    <Chip tone={row.tone}>{row.status}</Chip>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
