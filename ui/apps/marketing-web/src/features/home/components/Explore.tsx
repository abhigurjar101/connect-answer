import { Link } from "react-router";

import { pageLinks } from "../content";
import { ArrowIcon, Reveal, SectionHeading } from "./primitives";

/** Home page: one coloured card per inner page. */
export function Explore() {
  return (
    <section className="section section-deep" id="explore">
      <div className="wrap">
        <Reveal>
          <SectionHeading eyebrow="Explore">
            One platform. <em>Two places to look.</em>
          </SectionHeading>
        </Reveal>
        <ul className="explore">
          {pageLinks.map((page) => (
            <li key={page.href}>
              <Link to={page.href} data-tone={page.tone}>
                <span className="explore-label">{page.label}</span>
                <span className="explore-blurb">{page.blurb}</span>
                <span className="explore-go">
                  Open <ArrowIcon />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
