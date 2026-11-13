import { Link } from "react-router-dom";

import { statusTone } from "../content";
import { pageLinks } from "../content";
import { everywhere, workflows } from "../workforce";
import { ArrowIcon, Chip, Reveal, SectionHeading } from "./primitives";

/** Home page: one coloured card per inner page. */
export function Explore() {
  return (
    <section className="section section-deep" id="explore">
      <div className="wrap">
        <Reveal>
          <SectionHeading eyebrow="Explore">
            One platform. <em>Four places to look.</em>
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

/** Every AI employee, grouped by the workflow it works in. */
export function Roster() {
  const groups = [
    ...workflows.map((workflow) => ({
      id: workflow.id,
      label: workflow.label,
      line: workflow.line,
      roles: workflow.steps,
    })),
    {
      id: "everywhere",
      label: "Alongside your staff",
      line: "These work in every workflow.",
      roles: everywhere,
    },
  ];

  return (
    <section className="section" id="ai-employees">
      <div className="wrap">
        <Reveal>
          <SectionHeading
            eyebrow="The full team"
            lede="Each AI employee does one job, says that it is an AI, and brings in a person when the work calls for one."
          >
            Every role, <em>by workflow</em>
          </SectionHeading>
        </Reveal>
        {groups.map((group) => (
          <div className="roster-group" key={group.id}>
            <header>
              <h3>{group.label}</h3>
              <p>{group.line}</p>
            </header>
            <ul className="roster">
              {group.roles.map((role) => (
                <li key={role.name}>
                  <strong>{role.name}</strong>
                  <span>{role.text}</span>
                  <Chip tone={statusTone[role.status]}>{role.status}</Chip>
                </li>
              ))}
            </ul>
          </div>
        ))}
        <p className="fine-print">
          In pilot means being tested with clients now. Next up and Roadmap are planned and not
          available yet.
        </p>
        <p className="roster-more">
          <Link className="text-link" to="/#ai-employees">
            Watch a workflow run <ArrowIcon />
          </Link>
        </p>
      </div>
    </section>
  );
}
