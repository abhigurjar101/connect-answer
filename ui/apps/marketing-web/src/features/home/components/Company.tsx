import { Link } from "react-router";

import {
  contact,
  contactHref,
  leaders,
  navLinks,
  platformModules,
  rolloutSteps,
  safeguards,
  testimonials,
} from "../content";
import { env } from "../../../lib/env";
import { FooterMedia, hasFooterMedia } from "./HeroMedia";
import { ArrowIcon, BrandLogo, Reveal, SectionHeading } from "./primitives";

export function Rollout() {
  return (
    <section className="section section-ochre" id="rollout">
      <div className="wrap">
        <Reveal>
          <SectionHeading
            eyebrow="How it works"
            lede="You do not have to replace everything at once. A phased rollout starts with one workflow and grows from there."
          >
            Start with one workflow. <em>Expand when it works.</em>
          </SectionHeading>
        </Reveal>
        <ol className="rollout">
          {rolloutSteps.map((step, index) => (
            <li key={step.title}>
              <span className="rollout-index">{index + 1}</span>
              <h3>{step.title}</h3>
              <p>{step.body}</p>
            </li>
          ))}
          <li className="rollout-note">
            <h3>Keep your current system running</h3>
            <p>
              Where it is technically feasible, Connect Answer can exchange data with the system you
              use today while you move over. We confirm that with a technical review first.
            </p>
          </li>
        </ol>
      </div>
    </section>
  );
}

function QuoteCard({
  item,
  featured = false,
}: {
  item: (typeof testimonials)[number];
  featured?: boolean;
}) {
  return (
    <figure className={featured ? "quote quote-featured" : "quote"}>
      <blockquote>{item.quote}</blockquote>
      <figcaption>
        <span className="quote-avatar" aria-hidden="true">
          {item.name.charAt(0)}
        </span>
        <span className="quote-person">
          <strong>{item.name}</strong>
          {item.company}
        </span>
        {item.logo ? (
          <img className="quote-logo" src={item.logo} alt={`${item.company} logo`} loading="lazy" />
        ) : null}
      </figcaption>
    </figure>
  );
}

export function Testimonials() {
  const [featured, ...rest] = testimonials;
  if (!featured) {
    return null;
  }
  return (
    <section className="section" id="customers">
      <div className="wrap">
        <Reveal>
          <SectionHeading eyebrow="Customers">
            Trusted by the teams <em>doing the work</em>
          </SectionHeading>
        </Reveal>
        <ul className="client-names" aria-label="Customers quoted on this page">
          {testimonials.map((item) => (
            <li key={item.company}>{item.company}</li>
          ))}
        </ul>
        <Reveal>
          <QuoteCard item={featured} featured />
        </Reveal>
        <div className="quotes">
          {rest.map((item, index) => (
            <Reveal key={item.company} delay={(index % 2) * 90}>
              <QuoteCard item={item} />
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}

export function Trust() {
  return (
    <section className="section section-night" id="security">
      <div className="wrap">
        <div className="trust">
          <Reveal>
            <SectionHeading
              eyebrow="Security"
              lede="Healthcare data deserves care at every layer. We are glad to walk your security and compliance team through the details."
            >
              Built with <em>HIPAA safeguards</em> in mind
            </SectionHeading>
          </Reveal>
          <ul className="safeguards">
            {safeguards.map((item) => (
              <li key={item.title}>
                <h3>{item.title}</h3>
                <p>{item.body}</p>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

export function Leadership() {
  return (
    <section className="section" id="company">
      <div className="wrap">
        <Reveal>
          <SectionHeading
            eyebrow="Company"
            lede="Connect Answer is led by people who have spent their careers in DME operations and the software behind them."
          >
            DME people, building <em>for DME</em>
          </SectionHeading>
        </Reveal>
        <ul className="leaders">
          {leaders.map((leader) => (
            <li key={leader.name}>
              <img
                className="leader-photo"
                src={leader.photo}
                alt={`Portrait of ${leader.name}`}
                width="160"
                height="200"
                loading="lazy"
              />
              <div className="leader-body">
                <h3>{leader.name}</h3>
                <p className="leader-title">{leader.title}</p>
                <p className="leader-topics">Talk to {leader.name.split(" ")[0]} about</p>
                <p>{leader.topics}</p>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function Closing() {
  return (
    <section className="closing" id="contact">
      <div className="wrap closing-grid">
        <div>
          <h2>
            Built to connect. <em>Start with a conversation.</em>
          </h2>
          <p>
            A brief introductory call to learn about your current systems, understand where the
            friction is, and explore whether Connect Answer is a good fit.
          </p>
          <a className="button button-night button-lg" href={contactHref}>
            Book an intro call <ArrowIcon />
          </a>
          <p className="closing-contact">
            <a href={`mailto:${contact.email}`}>{contact.email}</a>
            {contact.phones.map((phone) => (
              <a key={phone} href={`tel:${phone.replace(/[^\d]/g, "")}`}>
                {phone}
              </a>
            ))}
          </p>
        </div>
      </div>
    </section>
  );
}

export function SiteFooter() {
  return (
    <footer className="site-footer" data-media={hasFooterMedia}>
      <FooterMedia />
      <div className="wrap site-footer-grid">
        <div className="site-footer-brand">
          <p className="site-brand">
            <BrandLogo />
          </p>
          <p>Connected, customizable software and AI employees for durable medical equipment providers, medical practices and other businesses.</p>
          <address>{contact.address}</address>
        </div>
        <nav aria-label="Platform">
          <h2>Platform</h2>
          {platformModules.map((module) => (
            <Link key={module.id} to="/platform#platform">
              {module.name}
            </Link>
          ))}
        </nav>
        <nav aria-label="Explore">
          <h2>Explore</h2>
          {navLinks.map((link) => (
            <Link key={link.href} to={link.href}>
              {link.label}
            </Link>
          ))}
        </nav>
        <nav aria-label="Workspaces">
          <h2>Workspaces</h2>
          <a href={`${env.mainUrl}/app`}>Client workspace</a>
          <a href={`${env.adminUrl}/admin`}>Staff admin</a>
        </nav>
      </div>
      <div className="wrap site-footer-base">
        <p>© {new Date().getFullYear()} Connect Answer. All rights reserved.</p>
        <p>Product previews on this page use sample data.</p>
      </div>
    </footer>
  );
}
