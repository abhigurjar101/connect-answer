import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  addFact,
  askSam,
  deleteFact,
  editFact,
  fetchBrain,
  forgetSource,
  learnFromSource,
  learnStyle,
  saveStyle,
  type BrainState,
  type Fact,
} from "./api";
import { Loading } from "./parts";
import { WebsiteCard } from "./WebsiteCard";

/** The start of the toast when each change fails; the reason follows. */
const FAILED = {
  typed: "The fact was not saved.",
  file: "Sam couldn't learn from that file.",
  ask: "Sam couldn't answer.",
  fix: "The answer was not saved.",
  edit: "The fact was not saved.",
  delete: "The fact was not removed.",
  forget: "That source was not forgotten.",
  style: "Sam couldn't learn your style.",
  rules: "Your writing rules were not saved.",
} as const;

const kindLabel: Record<string, string> = {
  about: "About us",
  team: "Team",
  contact: "Contact",
  offer: "Offer and pricing",
  proof: "Proof",
  objection: "Objection",
  faq: "FAQ",
  how: "How it works",
  audience: "Audience",
  other: "Other",
};

const MAX_FILE = 60_000;

/** The text of a file the person chose. Only plain text files and web pages. */
async function readFile(file: File): Promise<string> {
  const raw = await file.text();
  const name = file.name.toLowerCase();
  if (name.endsWith(".html") || name.endsWith(".htm")) {
    const page = new DOMParser().parseFromString(raw, "text/html");
    page.querySelectorAll("script,style,noscript").forEach((node) => node.remove());
    return (page.body.textContent ?? "").replace(/\s+/g, " ").trim();
  }
  return raw;
}

function FactRow({
  fact,
  busy,
  onSave,
  onDelete,
  kinds,
  max,
}: {
  fact: Fact;
  busy: boolean;
  onSave: (fact: Fact, kind: string, text: string, pinned: boolean) => Promise<void>;
  onDelete: (fact: Fact) => Promise<void>;
  kinds: string[];
  max: number;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(fact.text);
  const [kind, setKind] = useState(fact.kind);

  if (!editing) {
    return (
      <li className="sam-fact">
        <div>
          <span className="ws-chip" data-tone="quiet">
            {kindLabel[fact.kind] ?? fact.kind}
          </span>
          {fact.pinned ? (
            <span className="ws-chip" data-tone="accent">
              Pinned
            </span>
          ) : null}
          <p>{fact.text}</p>
        </div>
        <div className="ws-actions">
          <button type="button" className="ws-link" onClick={() => setEditing(true)}>
            Edit
          </button>
          <button
            type="button"
            className="ws-link"
            disabled={busy}
            onClick={() => void onSave(fact, fact.kind, fact.text, !fact.pinned)}
          >
            {fact.pinned ? "Unpin" : "Pin"}
          </button>
          <button type="button" className="ws-link" disabled={busy} onClick={() => void onDelete(fact)}>
            Delete
          </button>
        </div>
      </li>
    );
  }
  return (
    <li className="sam-fact">
      <div className="sam-fact-edit">
        <select
          aria-label="What kind of fact"
          className="ws-select"
          value={kind}
          onChange={(event) => setKind(event.target.value)}
        >
          {kinds.map((item) => (
            <option key={item} value={item}>
              {kindLabel[item] ?? item}
            </option>
          ))}
        </select>
        <textarea
          aria-label="The fact"
          rows={3}
          maxLength={max}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </div>
      <div className="ws-actions">
        <button
          type="button"
          className="button"
          disabled={busy || !text.trim()}
          onClick={() => void onSave(fact, kind, text, fact.pinned).then(() => setEditing(false))}
        >
          Save
        </button>
        <button type="button" className="ws-link" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </div>
    </li>
  );
}

export function BrainTab() {
  const { tenant } = useWorkspace();
  const [brain, setBrain] = useState<BrainState | null>(null);
  const [typed, setTyped] = useState("");
  const [typedKind, setTypedKind] = useState("about");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<{ text: string; known: boolean; asked: string } | null>(null);
  const [fix, setFix] = useState("");
  const [fixing, setFixing] = useState(false);
  const [samples, setSamples] = useState("");
  const [rules, setRules] = useState("");
  const [busy, setBusy] = useState("");
  const [loadError, setLoadError] = useState("");
  const toast = useToast();

  const load = useCallback(() => {
    setLoadError("");
    return fetchBrain(tenant.id).then(
      (found) => {
        setBrain(found);
        setRules(found.style);
      },
      (caught: unknown) => {
        setLoadError(messageOf(caught));
        throw caught;
      },
    );
  }, [tenant.id]);

  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  /** Runs one change. The outcome shows in a toast; a failure keeps what was typed and can be retried. */
  const work = async (name: keyof typeof FAILED, job: () => Promise<string>) => {
    setBusy(name);
    try {
      const done = await job();
      if (done) toast.success(done);
    } catch (caught) {
      toast.error(`${FAILED[name]} ${messageOf(caught)}`, { label: "Try again", run: () => void work(name, job) });
      return;
    } finally {
      setBusy("");
    }
    load().catch((caught: unknown) =>
      toast.error(`The Brain didn't refresh. ${messageOf(caught)}`, { label: "Try again", run: () => void load() }),
    );
  };

  const learned = (added: number, dropped: number, usedAi: boolean) =>
    `Sam learned ${added} ${added === 1 ? "fact" : "facts"}.` +
    (dropped ? ` ${dropped} did not fit because the Brain is full.` : "") +
    (usedAi ? "" : " AI is off, so each paragraph became one fact.");

  const teachTyped = (event: FormEvent) => {
    event.preventDefault();
    void work("typed", async () => {
      await addFact(tenant.id, typedKind, typed, false);
      setTyped("");
      return "Saved. Sam knows that now.";
    });
  };

  const teachFile = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    void work("file", async () => {
      const text = (await readFile(file)).slice(0, MAX_FILE);
      if (!text.trim()) {
        toast.error(`There was no text in ${file.name}. Choose a text, Markdown, CSV or web page file.`);
        return "";
      }
      const result = await learnFromSource(tenant.id, {
        source: "document",
        text,
        label: file.name,
      });
      return learned(result.added, result.dropped, result.used_ai);
    });
  };

  const ask = (event: FormEvent) => {
    event.preventDefault();
    const asked = question.trim();
    if (!asked) return;
    setAnswer(null);
    setFixing(false);
    void work("ask", async () => {
      const reply = await askSam(tenant.id, asked);
      setAnswer({ text: reply.answer, known: reply.known, asked });
      return "";
    });
  };

  if (!brain) return <Loading what="Sam's Brain" error={loadError} onRetry={() => void load().catch(() => undefined)} />;
  const full = Math.round((brain.used / brain.budget) * 100);

  return (
    <>
      {!brain.ai_available ? (
        <p className="ws-banner" role="status">
          AI is not switched on for this server. You can still type facts in. Sorting websites
          and documents, drafting, and asking Sam need an AI key.
        </p>
      ) : null}

      <WebsiteCard onLearned={() => void load()} />

      <div className="sam-two">
        <section className="ad-card ad-card-pad sam-card" aria-labelledby="teach-title">
          <h2 id="teach-title">Teach Sam</h2>
          <p className="ws-muted">
            Sam only says what it was taught here. Do not include patient or personal
            information.
          </p>
          <form className="sam-teach" onSubmit={teachTyped} noValidate>
            <div className="ws-field">
              <label htmlFor="brain-kind">Type a fact</label>
              <select
                id="brain-kind"
                className="ws-select"
                value={typedKind}
                onChange={(event) => setTypedKind(event.target.value)}
              >
                {brain.kinds.map((kind) => (
                  <option key={kind} value={kind}>
                    {kindLabel[kind] ?? kind}
                  </option>
                ))}
              </select>
              <textarea
                id="brain-typed"
                aria-label="The fact"
                rows={3}
                maxLength={brain.max_fact}
                placeholder="For example: We deliver the next day if you order before noon."
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
              />
            </div>
            <button type="submit" className="button" disabled={busy !== "" || !typed.trim()}>
              {busy === "typed" ? "Saving..." : "Add this fact"}
            </button>
          </form>

          <div className="ws-field">
            <label htmlFor="brain-file">Or add a document (.txt, .md, .csv or .html)</label>
            <input
              id="brain-file"
              type="file"
              accept=".txt,.md,.csv,.html,.htm,text/plain,text/markdown,text/csv,text/html"
              disabled={busy !== ""}
              onChange={teachFile}
            />
          </div>
        </section>

        <section className="ad-card ad-card-pad sam-card" aria-labelledby="talk-title">
          <h2 id="talk-title">Talk to Sam</h2>
          <p className="ws-muted">
            Ask a question to check what Sam knows. {brain.left.ask} questions left this month.
          </p>
          <form className="sam-teach" onSubmit={ask} noValidate>
            <div className="ws-field">
              <label htmlFor="brain-q">Your question</label>
              <input
                id="brain-q"
                value={question}
                maxLength={500}
                placeholder="How fast is delivery?"
                onChange={(event) => setQuestion(event.target.value)}
              />
            </div>
            <button type="submit" className="button" disabled={busy !== "" || !question.trim()}>
              {busy === "ask" ? "Asking..." : "Ask Sam"}
            </button>
          </form>
          {answer ? (
            <div className="sam-answer" role="status">
              <p>{answer.text}</p>
              {answer.known ? null : (
                <>
                  {fixing ? (
                    <div className="ws-field">
                      <label htmlFor="brain-fix">What is the right answer?</label>
                      <textarea
                        id="brain-fix"
                        rows={3}
                        maxLength={brain.max_fact}
                        value={fix}
                        onChange={(event) => setFix(event.target.value)}
                      />
                      <button
                        type="button"
                        className="button"
                        disabled={busy !== "" || !fix.trim()}
                        onClick={() =>
                          void work("fix", async () => {
                            await addFact(
                              tenant.id,
                              "faq",
                              `Q: ${answer.asked} A: ${fix.trim()}`.slice(0, brain.max_fact),
                              false,
                            );
                            setFix("");
                            setFixing(false);
                            setAnswer(null);
                            return "Saved. Ask again to check.";
                          })
                        }
                      >
                        Teach Sam this answer
                      </button>
                    </div>
                  ) : (
                    <button type="button" className="ws-link" onClick={() => setFixing(true)}>
                      Teach Sam the answer
                    </button>
                  )}
                </>
              )}
            </div>
          ) : null}
        </section>
      </div>

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="known-title">
        <div className="sam-row-head">
          <h2 id="known-title">Everything Sam knows</h2>
          <span className="ws-chip" data-tone={full > 90 ? "accent" : "quiet"}>
            {brain.facts.length} {brain.facts.length === 1 ? "fact" : "facts"} · {full}% full
          </span>
        </div>
        {!brain.enough ? (
          <p className="ws-muted">
            Add at least 5 facts so Sam can write about your business without making things up.
          </p>
        ) : null}
        {brain.facts.length === 0 ? (
          <p className="ws-muted">Nothing yet.</p>
        ) : (
          <ul className="sam-facts">
            {[...brain.facts]
              .sort((a, b) => Number(b.pinned) - Number(a.pinned))
              .map((fact) => (
                <FactRow
                  key={`${fact.id}-${fact.text}-${fact.kind}-${fact.pinned}`}
                  fact={fact}
                  kinds={brain.kinds}
                  max={brain.max_fact}
                  busy={busy !== ""}
                  onSave={(item, kind, text, pinned) =>
                    work("edit", async () => {
                      await editFact(tenant.id, item.id, kind, text, pinned);
                      return "Fact saved.";
                    })
                  }
                  onDelete={(item) =>
                    work("delete", async () => {
                      await deleteFact(tenant.id, item.id);
                      return "Fact removed.";
                    })
                  }
                />
              ))}
          </ul>
        )}

        {brain.sources.length > 0 ? (
          <>
            <h3>Where it learned this</h3>
            <ul className="ws-list">
              {brain.sources.map((source) => (
                <li key={source.id} className="sam-row-head">
                  <span>
                    {source.label} <span className="ws-muted">· {source.kind}</span>
                  </span>
                  <button
                    type="button"
                    className="ws-link"
                    disabled={busy !== ""}
                    onClick={() =>
                      void work("forget", async () => {
                        await forgetSource(tenant.id, source.id);
                        return "Sam forgot that source and what it learned from it.";
                      })
                    }
                  >
                    Forget
                  </button>
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </section>

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="style-title">
        <h2 id="style-title">Your writing style</h2>
        <p className="ws-muted">
          One rule per line. Sam follows these when it drafts an email. {brain.left.style} style
          lessons left this month.
        </p>
        <div className="ws-field">
          <label htmlFor="brain-samples">Paste a few emails you wrote, and Sam will learn from them</label>
          <textarea
            id="brain-samples"
            rows={5}
            value={samples}
            onChange={(event) => setSamples(event.target.value)}
          />
          <button
            type="button"
            className="button button-secondary"
            disabled={busy !== "" || samples.trim().length < 200 || !brain.ai_available}
            onClick={() =>
              void work("style", async () => {
                const learnedRules = await learnStyle(tenant.id, samples);
                setSamples("");
                setRules(learnedRules);
                return "Sam learned how you write. Check the rules below.";
              })
            }
          >
            {busy === "style" ? "Learning..." : "Learn my style"}
          </button>
        </div>
        <div className="ws-field">
          <label htmlFor="brain-rules">Writing rules</label>
          <textarea
            id="brain-rules"
            rows={5}
            maxLength={1500}
            placeholder={"Short sentences.\nNo jargon.\nSign off with my first name."}
            value={rules}
            onChange={(event) => setRules(event.target.value)}
          />
          <button
            type="button"
            className="button"
            disabled={busy !== "" || rules === brain.style}
            onClick={() =>
              void work("rules", async () => {
                setRules(await saveStyle(tenant.id, rules));
                return "Saved.";
              })
            }
          >
            Save the rules
          </button>
        </div>
      </section>
    </>
  );
}
