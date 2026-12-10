import { ChevronDown, ChevronRight, ChevronsDown, ChevronsUp, CircleHelp, Search, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router";

import { useClassicHeader } from "../../components";
import { NoData } from "./common";
import { TOURS, type Tour } from "./tours";
import "./chatPortals.css";

/** The old Product Tour: a searchable tree of guides on the left, the chosen guide's steps on the right. */
export function ProductTourPage() {
  useClassicHeader(useMemo(() => ({ title: "Product Tour" }), []));
  const [text, setText] = useState("");
  const [expanded, setExpanded] = useState<string[]>([]);
  const [active, setActive] = useState<Tour | null>(null);

  const search = text.trim().toLowerCase();
  const groups = TOURS.map((group) => ({
    ...group,
    tours: search && !group.name.toLowerCase().includes(search) ? group.tours.filter((tour) => tour.name.toLowerCase().includes(search)) : group.tours,
  })).filter((group) => group.tours.length);
  const allExpanded = search !== "" || (groups.length > 0 && groups.every((group) => expanded.includes(group.key)));
  const isOpen = (key: string) => search !== "" || expanded.includes(key);

  return (
    <div className="cp-tour">
      <nav className="cp-tour-tree" aria-label="Tours">
        <div style={{ padding: 8 }}>
          <label className="cp-search-box">
            <input aria-label="Search" placeholder="Search" value={text} onChange={(event) => setText(event.target.value)} />
            <Search size={16} aria-hidden />
          </label>
        </div>
        <button
          type="button"
          className="cp-tree-item cp-expand-all"
          onClick={() => setExpanded(allExpanded ? [] : TOURS.map((group) => group.key))}
        >
          {allExpanded ? <ChevronsUp size={16} aria-hidden /> : <ChevronsDown size={16} aria-hidden />}
          <span>{allExpanded ? "Collapse All" : "Expand All"}</span>
        </button>
        <ul>
          {groups.map((group) => (
            <li key={group.key}>
              <button
                type="button"
                className="cp-tree-item"
                aria-expanded={isOpen(group.key)}
                onClick={() => setExpanded(expanded.includes(group.key) ? expanded.filter((key) => key !== group.key) : [...expanded, group.key])}
              >
                {isOpen(group.key) ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
                <span>{group.name}</span>
              </button>
              {isOpen(group.key) ? (
                <ul>
                  {group.tours.map((tour) => (
                    <li key={tour.key}>
                      <button
                        type="button"
                        className={`cp-tree-item${active?.key === tour.key ? " cp-active" : ""}`}
                        style={{ paddingLeft: 32 }}
                        aria-current={active?.key === tour.key ? "true" : undefined}
                        onClick={() => setActive(tour)}
                      >
                        <CircleHelp size={16} aria-hidden />
                        <span>{tour.name}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ul>
      </nav>
      <section className="cp-tour-body" aria-label="Tour">
        {active ? (
          <>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <h2 style={{ margin: 0, fontSize: 18 }}>{active.name}</h2>
              <button type="button" className="cp-icon-btn" aria-label="Close the tour" onClick={() => setActive(null)}>
                <X size={18} aria-hidden />
              </button>
            </div>
            <ol className="cp-tour-steps">
              {active.steps.map((step) => (
                <li key={step.title}>
                  <strong>{step.title}</strong>
                  <div>{step.text}</div>
                  {step.to ? <Link to={step.to}>Go there</Link> : null}
                </li>
              ))}
            </ol>
          </>
        ) : (
          <NoData text="Please select a product tour from the list to view its steps." />
        )}
      </section>
    </div>
  );
}
