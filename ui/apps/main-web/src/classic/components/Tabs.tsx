import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

/**
 * Classic tabs: a white strip of labels, the open one underlined in blue on a grey wash.
 * Arrow keys move between tabs. Only the open tab's content is rendered.
 */
export interface TabItem {
  id: string;
  label: string;
  content: ReactNode;
  /** Hidden from people who may not see it. */
  hidden?: boolean;
}

export function Tabs({
  items,
  value,
  onChange,
  label,
}: {
  items: TabItem[];
  /** Controlled: the open tab's id. Uncontrolled starts on the first tab. */
  value?: string;
  onChange?: (id: string) => void;
  label: string;
}) {
  const shown = items.filter((item) => !item.hidden);
  const [own, setOwn] = useState(shown[0]?.id ?? "");
  const current = shown.find((item) => item.id === (value ?? own)) ?? shown[0];
  const base = useId();
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});

  const open = (id: string) => {
    if (value === undefined) setOwn(id);
    onChange?.(id);
  };

  const keys = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = shown[(index + step + shown.length) % shown.length]!;
    open(next.id);
    refs.current[next.id]?.focus();
  };

  if (!current) return null;
  return (
    <div>
      <div className="cc-tabs" role="tablist" aria-label={label}>
        {shown.map((item, index) => {
          const selected = item.id === current.id;
          return (
            <button
              key={item.id}
              ref={(node) => {
                refs.current[item.id] = node;
              }}
              type="button"
              role="tab"
              id={`${base}-tab-${item.id}`}
              aria-selected={selected}
              aria-controls={`${base}-panel-${item.id}`}
              tabIndex={selected ? 0 : -1}
              className="cc-tab"
              onClick={() => open(item.id)}
              onKeyDown={(event) => keys(event, index)}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      <div
        className="cc-tab-panel"
        role="tabpanel"
        id={`${base}-panel-${current.id}`}
        aria-labelledby={`${base}-tab-${current.id}`}
      >
        {current.content}
      </div>
    </div>
  );
}
