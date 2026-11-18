import { contactHref, heroOrder } from "../content";
import { HeroMedia, hasHeroMedia } from "./HeroMedia";
import { ArrowIcon, Chip, Reveal, SectionHeading, ToneDot } from "./primitives";

/** The opening screen: one message and two actions over the footage. */
export function Hero() {
  return (
    <section className="hero" id="top" data-media={hasHeroMedia}>
      <HeroMedia />
      <div className="hero-glow" aria-hidden="true" />
      <div className="wrap">
        <div className="hero-copy">
          <p className="eyebrow">Built to connect</p>
          <h1>
            <span className="hero-line">From fax to booked setup,</span>{" "}
            <em className="hero-line">without the chase.</em>
          </h1>
          <p className="hero-lede">
            AI employees for DME, medical providers and other businesses. Connect Answer puts them to work across
            orders, therapy, billing, and growth, on one platform configured around how your
            organization works.
          </p>
          <div className="hero-actions">
            <a className="button button-bright button-lg" href={contactHref}>
              Book an intro call
            </a>
            <a className="button button-ghost button-lg" href="#ai-employees">
              See the workflows <ArrowIcon />
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}

/** Directly under the hero: one order, the page it came from, and why it was flagged. */
export function OrderProof() {
  return (
    <section className="section order-proof" id="how-it-decides">
      <div className="wrap order-proof-grid">
        <Reveal>
          <SectionHeading
            eyebrow="How it decides"
            lede="An AI employee reads the paperwork, shows what it found on the page, and says in plain words why something needs a person."
          >
            Every flag comes with <em>its reason.</em>
          </SectionHeading>
        </Reveal>

        <div className="hero-stage" aria-label="Product preview with sample data">
          <article className="order-card">
            <header className="order-card-head">
              <div>
                <p className="order-card-kicker">Intake</p>
                <h3>{heroOrder.title}</h3>
                <p className="order-card-source">{heroOrder.source}</p>
              </div>
              <Chip tone="flag">1 item needs you</Chip>
            </header>
            <div className="order-body">
              <div className="fax-page" aria-label={`${heroOrder.page.label}, shown as a sketch`}>
                <p className="fax-page-label">{heroOrder.page.label}</p>
                <span className="fax-line" style={{ width: "70%" }} />
                <span className="fax-line" style={{ width: "90%" }} />
                <p className="fax-read">{heroOrder.page.read}</p>
                <span className="fax-line" style={{ width: "80%" }} />
                <span className="fax-line" style={{ width: "55%" }} />
                <p className="fax-missing">
                  {heroOrder.page.missing}
                  <span aria-hidden="true" />
                </p>
              </div>
              <div>
                <dl className="order-fields">
                  {heroOrder.fields.map((field) => (
                    <div key={field.label} className={field.tone === "flag" ? "is-flag" : undefined}>
                      <dt>{field.label}</dt>
                      <dd>
                        {field.value} <ToneDot tone={field.tone} />
                      </dd>
                    </div>
                  ))}
                </dl>
                <div className="order-reason">
                  <p className="order-reason-title">Why this was flagged</p>
                  <p>{heroOrder.reason}</p>
                  <p className="order-reason-next">{heroOrder.next}</p>
                </div>
              </div>
            </div>
            <ol className="order-steps">
              {heroOrder.steps.map((step, index) => (
                <li
                  key={step}
                  data-state={
                    index < heroOrder.activeStep
                      ? "done"
                      : index === heroOrder.activeStep
                        ? "active"
                        : "todo"
                  }
                >
                  {step}
                </li>
              ))}
            </ol>
          </article>
          <p className="hero-sample">Sample data</p>
        </div>
      </div>
    </section>
  );
}
