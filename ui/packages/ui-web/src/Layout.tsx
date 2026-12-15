import { Accordion as BaseAccordion } from "@base-ui/react/accordion";
import { Tabs as BaseTabs } from "@base-ui/react/tabs";
import { ChevronDown, Inbox } from "lucide-react";
import type { CSSProperties, ReactNode } from "react";

import { cn } from "./cn";

/** Page title row: title, optional subtitle and the page's actions on the right. */
export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="kit-page-header">
      <div>
        <h1 className="kit-page-title">{title}</h1>
        {subtitle ? <p className="kit-page-subtitle">{subtitle}</p> : null}
      </div>
      {actions ? <div className="kit-page-actions">{actions}</div> : null}
    </header>
  );
}

/** A grey placeholder in the shape of content that is still loading. */
export function Skeleton({ width = "100%", height = 16, className }: { width?: CSSProperties["width"]; height?: CSSProperties["height"]; className?: string }) {
  return <span className={cn("kit-skeleton", className)} style={{ width, height }} aria-hidden />;
}

/** What a list or panel shows when there is nothing in it, and what to do next. */
export function EmptyState({ title, message, action, icon }: { title: string; message?: ReactNode; action?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="kit-empty" role="status">
      <span className="kit-empty-icon" aria-hidden>
        {icon ?? <Inbox size={28} />}
      </span>
      <p className="kit-empty-title">{title}</p>
      {message ? <p className="kit-empty-text">{message}</p> : null}
      {action}
    </div>
  );
}

export interface TabItem {
  value: string;
  label: string;
  content: ReactNode;
}

/** Peer views of one record. Arrow keys, Home and End move between tabs. */
export function Tabs({ items, value, onValueChange, defaultValue }: { items: TabItem[]; value?: string; onValueChange?: (value: string) => void; defaultValue?: string }) {
  return (
    <BaseTabs.Root
      className="kit-tabs"
      value={value}
      defaultValue={defaultValue ?? items[0]?.value}
      onValueChange={onValueChange ? (next) => onValueChange(String(next)) : undefined}
    >
      <BaseTabs.List className="kit-tab-list">
        {items.map((item) => (
          <BaseTabs.Tab key={item.value} value={item.value} className="kit-tab">
            {item.label}
          </BaseTabs.Tab>
        ))}
        <BaseTabs.Indicator className="kit-tab-indicator" />
      </BaseTabs.List>
      {items.map((item) => (
        <BaseTabs.Panel key={item.value} value={item.value} className="kit-tab-panel">
          {item.content}
        </BaseTabs.Panel>
      ))}
    </BaseTabs.Root>
  );
}

export interface AccordionItem {
  value: string;
  title: string;
  content: ReactNode;
}

/** Sections that open and close (form groups, rule details). Several may be open at once. */
export function Accordion({ items, defaultOpen }: { items: AccordionItem[]; defaultOpen?: string[] }) {
  return (
    <BaseAccordion.Root className="kit-accordion" defaultValue={defaultOpen} multiple>
      {items.map((item) => (
        <BaseAccordion.Item key={item.value} value={item.value} className="kit-accordion-item">
          <BaseAccordion.Header className="kit-accordion-header">
            <BaseAccordion.Trigger className="kit-accordion-trigger">
              {item.title}
              <ChevronDown size={16} aria-hidden className="kit-accordion-chevron" />
            </BaseAccordion.Trigger>
          </BaseAccordion.Header>
          <BaseAccordion.Panel className="kit-accordion-panel">{item.content}</BaseAccordion.Panel>
        </BaseAccordion.Item>
      ))}
    </BaseAccordion.Root>
  );
}
