import { Fragment, useEffect, useId, useRef, useState, type DragEvent, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";

import type { Loaded, Page, Paged } from "./hooks";

/**
 * The shared pieces of the module screens, in the Azure DevOps look `azure.css` gives the
 * workspace: a page head, underlined tabs, a command bar with search and filters, a dense
 * data table with paging, a facts list, plain fields and a reason dialog. They reuse the
 * classes the workspace and the staff kit already have (`.ad-*`, `.dt`, `.ws-*`); there is
 * no second style.
 */

/* ---------- page frame ---------- */

/** "About this screen", under the page title. The words live in each area's notes file. */
export { ScreenNote, defineNotes, type NoteBook, type ScreenNoteText } from "./ScreenNote";

export function PageHead({
  title,
  sub,
  back,
  actions,
  chips,
}: {
  title: string;
  sub?: ReactNode;
  back?: { to: string; label: string };
  actions?: ReactNode;
  chips?: ReactNode;
}) {
  useEffect(() => {
    document.title = `${title} | Connect Answer`;
  }, [title]);
  return (
    <>
      {back ? (
        <p className="ws-back">
          <Link to={back.to}>← {back.label}</Link>
        </p>
      ) : null}
      <div className="ad-head">
        <div>
          <h1>
            {title} {chips}
          </h1>
          {sub ? <p className="ad-sub">{sub}</p> : null}
        </div>
        {actions ? <div className="ws-actions">{actions}</div> : null}
      </div>
    </>
  );
}

export interface TabDef<K extends string> {
  key: K;
  label: string;
}

/** Underlined tabs. The open one is pressed. */
export function Tabs<K extends string>({
  tabs,
  value,
  onChange,
  label,
}: {
  tabs: readonly TabDef<K>[];
  value: K;
  onChange: (key: K) => void;
  label: string;
}) {
  return (
    <div className="sam-tabs" role="group" aria-label={label}>
      {tabs.map((tab) => (
        <button key={tab.key} type="button" aria-pressed={value === tab.key} onClick={() => onChange(tab.key)}>
          {tab.label}
        </button>
      ))}
    </div>
  );
}

/** A card with a heading, a short description and its own commands. */
export function Section({
  title,
  description,
  actions,
  children,
  pad = true,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  pad?: boolean;
}) {
  const id = useId();
  return (
    <section className="ad-card" aria-labelledby={id}>
      <div className="ad-card-head">
        <div>
          <h2 id={id}>{title}</h2>
          {description ? <p className="ad-muted">{description}</p> : null}
        </div>
        {actions ? <div className="ws-actions">{actions}</div> : null}
      </div>
      {pad ? <div className="ad-card-pad">{children}</div> : children}
    </section>
  );
}

/** Label and value pairs. Empty values read "Not given". */
export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="ad-facts">
      {items.map(([label, value]) => (
        <Fragment key={label}>
          <dt>{label}</dt>
          <dd>{value === "" || value === null || value === undefined ? <span className="ws-muted">Not given</span> : value}</dd>
        </Fragment>
      ))}
    </dl>
  );
}

export type Tone = "good" | "accent" | "quiet" | undefined;

export function Chip({ tone, children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span className="ws-chip" data-tone={tone}>
      {children}
    </span>
  );
}

/* ---------- states ---------- */

export function NoAccess({ text }: { text: string }) {
  return (
    <p className="ad-card-pad ws-notice" role="status">
      {text}
    </p>
  );
}

/** "Loading...", why something did not load with a way to try again, or the notice that
 *  names a missing permission. Renders `children` once the data is there. */
export function States<T>({
  state,
  what,
  children,
}: {
  state: Pick<Loaded<T>, "data" | "error" | "noAccess" | "refresh">;
  what: string;
  children: (data: T) => ReactNode;
}) {
  if (state.noAccess) return <NoAccess text={state.noAccess} />;
  if (state.data === null) {
    if (!state.error) {
      return (
        <p className="ad-card-pad" role="status">
          Loading...
        </p>
      );
    }
    return (
      <div className="ad-card-pad ws-stack">
        <p className="error" role="alert">
          {what} didn&apos;t load. {state.error}
        </p>
        <div>
          <button type="button" className="button button-secondary" onClick={state.refresh}>
            Try again
          </button>
        </div>
      </div>
    );
  }
  return <>{children(state.data)}</>;
}

/* ---------- command bar ---------- */

/** The bar above a list: a search box, filters and the list's commands. */
export function CommandBar({
  search,
  children,
}: {
  search?: { label: string; placeholder?: string; onFind: (text: string) => void; initial?: string };
  children?: ReactNode;
}) {
  const [text, setText] = useState(search?.initial ?? "");
  return (
    <div className="ad-toolbar" role="toolbar" aria-label="Commands">
      {search ? (
        <form
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            search.onFind(text);
          }}
        >
          <input
            type="search"
            className="ws-select"
            aria-label={search.label}
            placeholder={search.placeholder}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <button type="submit" className="button button-secondary">
            Search
          </button>
        </form>
      ) : null}
      {children ? <div className="ws-actions">{children}</div> : null}
    </div>
  );
}

export interface Option {
  value: string;
  label: string;
}

/** A filter in the command bar: a select whose label is read out, not shown. */
export function FilterSelect({
  label,
  value,
  options,
  onChange,
  any = "Any",
}: {
  label: string;
  value: string;
  options: Option[];
  onChange: (value: string) => void;
  any?: string | null;
}) {
  return (
    <select className="ws-select" aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
      {any === null ? null : <option value="">{any}</option>}
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

/** A date filter in the command bar, with its short label shown beside it. */
export function FilterDate({ label, value, onChange, min, max }: { label: string; value: string; onChange: (value: string) => void; min?: string; max?: string }) {
  return (
    <label className="ad-tick">
      {label}
      <input type="date" className="ws-select" value={value} min={min} max={max} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

export function FilterCheck({ label, checked, onChange }: { label: string; checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <label className="ad-tick">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      {label}
    </label>
  );
}

/* ---------- table ---------- */

export interface Column<T> {
  key: string;
  label: string;
  cell: (row: T) => ReactNode;
  /** Present when the column sorts. Sorting is of the rows on the page shown. */
  sort?: (row: T) => string | number;
  /** The route's own sort key for this column (`name`, sent as `name` or `-name`). Used
   *  instead of `sort` when the table is given `serverSort`. */
  sortKey?: string;
  align?: "end";
  /** The column that names the row (a row header). */
  head?: boolean;
}

type Sort = { key: string; up: boolean } | null;

/** A sort the route does: its value is the route's key, `name` or `-name`. */
export interface ServerSort {
  value: string;
  onChange: (value: string) => void;
}

/** The heading's next server sort: up, then down, then the route's own order. */
function nextServerSort(current: string, key: string): string {
  if (current === key) return `-${key}`;
  if (current === `-${key}`) return "";
  return key;
}

/** A dense table. A sortable heading sorts the rows on this page only: most routes sort
 *  nothing, so the foot says so while a sort is on. With `serverSort`, the headings that
 *  have a `sortKey` ask the route to sort every row instead. */
/**
 * Rows a person orders by dragging one onto another with the mouse. The keyboard way is
 * the Move up and Move down buttons each screen keeps in the row's actions.
 */
export interface Reorder<T> {
  /** Whether the row can be picked up, and dropped on. */
  canMove: (row: T) => boolean;
  /** The row `from` dropped where `to` is. */
  onMove: (fromKey: string, toKey: string) => void;
  /** What a row is called, for the drag handle's label. */
  name: (row: T) => string;
  disabled?: boolean;
}

export function DataTable<T>({
  caption,
  columns,
  rows,
  rowKey,
  empty = "Nothing found.",
  actions,
  serverSort,
  reorder,
}: {
  caption: string;
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  empty?: string;
  actions?: (row: T) => ReactNode;
  serverSort?: ServerSort;
  reorder?: Reorder<T>;
}) {
  const [local, setSort] = useState<Sort>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const sort = serverSort || reorder ? null : local;
  const movable = (row: T) => Boolean(reorder && !reorder.disabled && reorder.canMove(row));
  const dragProps = (row: T) => {
    if (!reorder) return {};
    const key = rowKey(row);
    return {
      draggable: movable(row),
      "data-dragging": dragging === key ? "" : undefined,
      "data-drop-target": over === key && dragging !== key ? "" : undefined,
      onDragStart: (event: DragEvent<HTMLTableRowElement>) => {
        if (!movable(row)) return;
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", key);
        setDragging(key);
      },
      onDragOver: (event: DragEvent<HTMLTableRowElement>) => {
        if (dragging === null || !movable(row)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        if (over !== key) setOver(key);
      },
      onDragLeave: () => setOver((current) => (current === key ? null : current)),
      onDrop: (event: DragEvent<HTMLTableRowElement>) => {
        event.preventDefault();
        const from = dragging ?? event.dataTransfer.getData("text/plain");
        setDragging(null);
        setOver(null);
        if (from && from !== key && movable(row)) reorder.onMove(from, key);
      },
      onDragEnd: () => {
        setDragging(null);
        setOver(null);
      },
    };
  };
  const column = sort ? columns.find((item) => item.key === sort.key) : undefined;
  const serverState = (item: Column<T>): "ascending" | "descending" | undefined => {
    if (!serverSort || !item.sortKey) return undefined;
    if (serverSort.value === item.sortKey) return "ascending";
    if (serverSort.value === `-${item.sortKey}`) return "descending";
    return undefined;
  };
  const shown =
    column?.sort && sort
      ? [...rows].sort((a, b) => {
          const left = column.sort!(a);
          const right = column.sort!(b);
          const order = typeof left === "number" && typeof right === "number" ? left - right : String(left).localeCompare(String(right));
          return sort.up ? order : -order;
        })
      : rows;
  const toggle = (key: string) => setSort((current) => (current?.key === key ? (current.up ? { key, up: false } : null) : { key, up: true }));

  return (
    <div className="dt">
      <div className="dt-scroll">
        <table>
          <caption className="visually-hidden">{caption}</caption>
          <thead>
            <tr>
              {reorder ? (
                <th scope="col" className="dt-grip-head">
                  <span className="visually-hidden">Drag to order</span>
                </th>
              ) : null}
              {columns.map((item) => (
                <th
                  key={item.key}
                  scope="col"
                  data-align={item.align}
                  aria-sort={serverSort ? serverState(item) : sort?.key === item.key ? (sort.up ? "ascending" : "descending") : undefined}
                >
                  {serverSort ? (
                    item.sortKey ? (
                      <button type="button" className="dt-sort" onClick={() => serverSort.onChange(nextServerSort(serverSort.value, item.sortKey!))}>
                        {item.label}
                        {serverState(item) ? <span aria-hidden="true">{serverState(item) === "ascending" ? " ▲" : " ▼"}</span> : null}
                      </button>
                    ) : (
                      item.label
                    )
                  ) : item.sort ? (
                    <button type="button" className="dt-sort" onClick={() => toggle(item.key)}>
                      {item.label}
                      {sort?.key === item.key ? <span aria-hidden="true">{sort.up ? " ▲" : " ▼"}</span> : null}
                    </button>
                  ) : (
                    item.label
                  )}
                </th>
              ))}
              {actions ? (
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              ) : null}
            </tr>
          </thead>
          <tbody>
            {shown.length === 0 ? (
              <tr>
                <td className="dt-note" colSpan={columns.length + (actions ? 1 : 0) + (reorder ? 1 : 0)}>
                  {empty}
                </td>
              </tr>
            ) : (
              shown.map((row) => (
                <tr key={rowKey(row)} {...dragProps(row)}>
                  {reorder ? (
                    <td className="dt-grip">
                      {movable(row) ? (
                        <span aria-hidden="true" title={`Drag ${reorder.name(row)} to a new place`}>
                          ⋮⋮
                        </span>
                      ) : null}
                    </td>
                  ) : null}
                  {columns.map((item) =>
                    item.head ? (
                      <th key={item.key} scope="row" data-align={item.align}>
                        {item.cell(row)}
                      </th>
                    ) : (
                      <td key={item.key} data-align={item.align}>
                        {item.cell(row)}
                      </td>
                    ),
                  )}
                  {actions ? (
                    <td>
                      <span className="ws-actions">{actions(row)}</span>
                    </td>
                  ) : null}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
      {sort ? <p className="dt-foot">Sorted within the rows on this page.</p> : null}
    </div>
  );
}

/** "1 to 50 of 120" with Previous and Next. Shown only when there is more than a page. */
export function Pager({ offset, total, count, limit, onMove }: { offset: number; total: number; count: number; limit: number; onMove: (offset: number) => void }) {
  if (total <= limit && offset === 0) return null;
  return (
    <div className="dt-foot">
      <p>{count === 0 ? `None of ${total}` : `${offset + 1} to ${offset + count} of ${total}`}</p>
      <nav className="dt-pager" aria-label="Pages">
        <button type="button" disabled={offset === 0} onClick={() => onMove(Math.max(0, offset - limit))}>
          Previous
        </button>
        <button type="button" disabled={offset + count >= total} onClick={() => onMove(offset + limit)}>
          Next
        </button>
      </nav>
    </div>
  );
}

/** A whole list card: heading, command bar, states, table and pager. */
export function ListCard<T, F>({
  title,
  description,
  what,
  paged,
  columns,
  rowKey,
  search,
  filters,
  commands,
  actions,
  empty,
  serverSort,
}: {
  title: string;
  description?: ReactNode;
  /** "The contacts": said when the list did not load. */
  what: string;
  paged: Paged<T, F>;
  columns: Column<T>[];
  rowKey: (row: T) => string;
  search?: { label: string; placeholder?: string };
  filters?: ReactNode;
  commands?: ReactNode;
  actions?: (row: T) => ReactNode;
  empty?: string;
  /** The route sorts: the headings with a `sortKey` ask it to. */
  serverSort?: ServerSort;
}) {
  return (
    <Section title={title} description={description} pad={false}>
      {paged.noAccess ? null : (
        <CommandBar search={search ? { ...search, onFind: paged.find, initial: paged.q } : undefined}>
          {filters}
          {commands}
        </CommandBar>
      )}
      <States state={paged} what={what}>
        {(page: Page<T>) => (
          <>
            <DataTable caption={title} columns={columns} rows={page.rows} rowKey={rowKey} empty={empty} actions={actions} serverSort={serverSort} />
            <Pager offset={paged.offset} total={page.total} count={page.rows.length} limit={paged.limit} onMove={paged.move} />
          </>
        )}
      </States>
    </Section>
  );
}

/** A plain table card for a list the API gives whole (history, versions, links). */
export function TableCard<D, T>({
  title,
  description,
  what,
  state,
  columns,
  rowKey,
  rows,
  commands,
  actions,
  empty,
}: {
  title: string;
  description?: ReactNode;
  what: string;
  state: Pick<Loaded<D>, "data" | "error" | "noAccess" | "refresh">;
  columns: Column<T>[];
  rowKey: (row: T) => string;
  rows: (data: D) => T[];
  commands?: ReactNode;
  actions?: (row: T) => ReactNode;
  empty?: string;
}) {
  return (
    <Section title={title} description={description} actions={state.noAccess ? null : commands} pad={false}>
      <States state={state} what={what}>
        {(data) => <DataTable caption={title} columns={columns} rows={rows(data)} rowKey={rowKey} empty={empty} actions={actions} />}
      </States>
    </Section>
  );
}

/* ---------- fields ---------- */

export function TextBox({
  label,
  value,
  onChange,
  type = "text",
  required,
  hint,
  placeholder,
  disabled,
  min,
  max,
  step,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: "text" | "date" | "datetime-local" | "time" | "email" | "tel" | "number" | "url" | "password";
  required?: boolean;
  hint?: string;
  placeholder?: string;
  disabled?: boolean;
  min?: string;
  max?: string;
  step?: string;
}) {
  const id = useId();
  return (
    <div className="ws-field">
      <label htmlFor={id}>
        {label}
        {required ? <span aria-hidden="true"> *</span> : null}
      </label>
      <input
        id={id}
        className="ws-select"
        type={type}
        value={value}
        required={required}
        placeholder={placeholder}
        disabled={disabled}
        min={min}
        max={max}
        step={step}
        aria-describedby={hint ? `${id}-hint` : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      {hint ? (
        <small id={`${id}-hint`} className="ws-hint">
          {hint}
        </small>
      ) : null}
    </div>
  );
}

export function NumberBox({
  label,
  value,
  onChange,
  required,
  hint,
  step,
}: {
  label: string;
  value: number | null;
  onChange: (value: number | null) => void;
  required?: boolean;
  hint?: string;
  step?: string;
}) {
  return (
    <TextBox
      label={label}
      type="number"
      value={value === null || Number.isNaN(value) ? "" : String(value)}
      required={required}
      hint={hint}
      step={step}
      onChange={(text) => onChange(text === "" ? null : Number(text))}
    />
  );
}

export function SelectBox({
  label,
  value,
  onChange,
  options,
  blank = "Choose",
  required,
  hint,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Option[];
  blank?: string | null;
  required?: boolean;
  hint?: string;
}) {
  const id = useId();
  const known = options.some((option) => option.value === value);
  return (
    <div className="ws-field">
      <label htmlFor={id}>
        {label}
        {required ? <span aria-hidden="true"> *</span> : null}
      </label>
      <select id={id} className="ws-select" value={value} required={required} onChange={(event) => onChange(event.target.value)}>
        {blank === null ? null : <option value="">{blank}</option>}
        {/* A saved value no longer offered is kept, so saving does not drop it. */}
        {value && !known ? <option value={value}>{value}</option> : null}
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {hint ? <small className="ws-hint">{hint}</small> : null}
    </div>
  );
}

export function TextArea({ label, value, onChange, rows = 3, required, hint }: { label: string; value: string; onChange: (value: string) => void; rows?: number; required?: boolean; hint?: string }) {
  const id = useId();
  return (
    <div className="ws-field">
      <label htmlFor={id}>
        {label}
        {required ? <span aria-hidden="true"> *</span> : null}
      </label>
      <textarea id={id} rows={rows} value={value} required={required} onChange={(event) => onChange(event.target.value)} />
      {hint ? <small className="ws-hint">{hint}</small> : null}
    </div>
  );
}

export function CheckBox({ label, checked, onChange, hint, disabled }: { label: string; checked: boolean; onChange: (value: boolean) => void; hint?: string; disabled?: boolean }) {
  return (
    <div className="ws-field">
      <label className="ad-tick">
        <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
        {label}
      </label>
      {hint ? <small className="ws-hint">{hint}</small> : null}
    </div>
  );
}

/** A row of fields that wraps. */
export function Fields({ children }: { children: ReactNode }) {
  return <div className="ws-row">{children}</div>;
}

/** A form in a card: a heading, its fields, Save and Cancel. Focus goes to the heading. */
export function FormCard({
  title,
  busy,
  onSubmit,
  onCancel,
  submitLabel = "Save",
  children,
}: {
  title: string;
  busy: boolean;
  onSubmit: () => void;
  onCancel?: () => void;
  submitLabel?: string;
  children: ReactNode;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSubmit();
  };
  return (
    <form className="ad-card ad-card-pad ws-stack" aria-label={title} onSubmit={submit}>
      <h2 ref={heading} tabIndex={-1}>
        {title}
      </h2>
      {children}
      <div className="ws-actions">
        <button type="submit" className="button" disabled={busy}>
          {submitLabel}
        </button>
        {onCancel ? (
          <button type="button" className="button button-secondary" onClick={onCancel}>
            Cancel
          </button>
        ) : null}
      </div>
    </form>
  );
}

/** A dialog that asks for a reason (or other short text) before an action. */
export function ReasonDialog({
  title,
  label = "Reason",
  submitLabel,
  required = true,
  intro,
  onSubmit,
  onCancel,
}: {
  title: string;
  label?: string;
  submitLabel: string;
  required?: boolean;
  intro?: ReactNode;
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState("");
  const id = useId();
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (typeof element.showModal === "function") {
      try {
        element.showModal();
      } catch {
        element.setAttribute("open", "");
      }
    } else {
      element.setAttribute("open", "");
    }
  }, []);
  return (
    <dialog ref={dialog} className="ad-dialog" aria-labelledby={`${id}-title`} onCancel={onCancel}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (required && !reason.trim()) return;
          onSubmit(reason.trim());
        }}
      >
        <h2 id={`${id}-title`}>{title}</h2>
        {intro ? <p className="ws-muted">{intro}</p> : null}
        <label htmlFor={id}>{label}</label>
        <textarea id={id} rows={3} required={required} autoFocus value={reason} onChange={(event) => setReason(event.target.value)} />
        <div className="ad-dialog-actions">
          <button type="button" className="button button-secondary" onClick={onCancel}>
            Cancel
          </button>
          <button type="submit" className="button">
            {submitLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
}

/** A plain link-looking button for a row's commands. */
export function RowButton({ label, onClick, disabled, children }: { label?: string; onClick: () => void; disabled?: boolean; children: ReactNode }) {
  return (
    <button type="button" className="ad-link" aria-label={label} disabled={disabled} onClick={onClick}>
      {children}
    </button>
  );
}
