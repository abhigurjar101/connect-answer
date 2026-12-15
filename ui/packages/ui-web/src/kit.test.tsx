import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import axe from "axe-core";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Button } from "./Button";
import { CommandPalette, useCommandPaletteShortcut } from "./CommandPalette";
import { ConfirmDialog } from "./Dialog";
import { Checkbox, ComboboxField, SelectField, Switch, type Option } from "./FormControls";
import { Accordion, EmptyState, PageHeader, Tabs } from "./Layout";
import { applyTheme, ThemeProvider } from "./theme";
import { ThemeToggle } from "./ThemeToggle";

afterEach(cleanup);

/** axe on what jsdom can judge; colour contrast needs a real browser (checked in Playwright). */
async function violations(container: Element) {
  const result = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
  return result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

const options: Option[] = [
  { value: "a", label: "Example Health Plan" },
  { value: "b", label: "Sample Medicare" },
];

function Form() {
  const [one, setOne] = useState<string | null>(null);
  const [pick, setPick] = useState<Option | null>(null);
  const [many, setMany] = useState<Option[]>([]);
  const [checked, setChecked] = useState(false);
  return (
    <main>
      <PageHeader title="Patient" subtitle="Synthetic" actions={<Button>Save</Button>} />
      <SelectField label="Payer" options={options} value={one} onValueChange={setOne} hint="Pick one" />
      <ComboboxField label="Physician" options={options} value={pick} onValueChange={setPick} />
      <ComboboxField multiple label="Codes" options={options} value={many} onValueChange={setMany} error="Pick at least one" />
      <Checkbox label="Prescription received" checked={checked} onCheckedChange={setChecked} />
      <Switch label="Notify me" checked={checked} onCheckedChange={setChecked} />
      <Tabs items={[{ value: "p", label: "Patient", content: "P" }, { value: "o", label: "Order", content: "O" }]} />
      <h2>Documents</h2>
      <Accordion items={[{ value: "rx", title: "Prescription", content: "Rx" }]} />
      <EmptyState title="No faxes waiting" />
    </main>
  );
}

describe("kit accessibility", () => {
  it("has no axe violations in the form controls and page pieces", async () => {
    const { container } = render(<Form />);
    expect(await violations(container)).toEqual([]);
  });

  it("names every control from its label", () => {
    render(<Form />);
    expect(screen.getByRole("combobox", { name: "Physician" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Prescription received" })).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Notify me" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Order" })).toBeTruthy();
  });
});

describe("Button", () => {
  it("cannot be pressed twice while pending", () => {
    const onClick = vi.fn();
    render(
      <Button pending onClick={onClick}>
        Save
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Save" });
    expect(button.hasAttribute("disabled")).toBe(true);
    expect(button.getAttribute("aria-busy")).toBe("true");
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe("ConfirmDialog", () => {
  function Harness({ onConfirm }: { onConfirm: () => Promise<void> }) {
    const [open, setOpen] = useState(true);
    return (
      <>
        <p data-testid="state">{open ? "open" : "closed"}</p>
        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="Delete this fax?"
          message="This cannot be undone."
          confirmLabel="Delete"
          tone="danger"
          onConfirm={onConfirm}
        />
      </>
    );
  }

  it("is a labelled modal dialog that Escape closes", async () => {
    render(<Harness onConfirm={() => Promise.resolve()} />);
    const dialog = await screen.findByRole("dialog", { name: "Delete this fax?" });
    expect(await violations(dialog)).toEqual([]);
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.getByTestId("state").textContent).toBe("closed"));
  });

  it("closes only after the action succeeds", async () => {
    render(<Harness onConfirm={() => Promise.resolve()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.getByTestId("state").textContent).toBe("closed"));
  });

  it("stays open when the action fails, so the person can try again", async () => {
    const failing = vi.fn(() => Promise.reject(new Error("busy")));
    render(<Harness onConfirm={failing} />);
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    });
    await waitFor(() => expect(failing).toHaveBeenCalled());
    expect(screen.getByTestId("state").textContent).toBe("open");
    expect(screen.getByRole("alert").textContent).toContain("Try again");
    expect(screen.getByRole("button", { name: "Delete" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("theme", () => {
  function setSystemDark(dark: boolean) {
    const listeners = new Set<() => void>();
    const media = { matches: dark, addEventListener: (_: string, fn: () => void) => listeners.add(fn), removeEventListener: (_: string, fn: () => void) => listeners.delete(fn) };
    globalThis.matchMedia = (() => media) as unknown as typeof globalThis.matchMedia;
    return (next: boolean) => {
      media.matches = next;
      for (const fn of listeners) fn();
    };
  }

  afterEach(() => {
    localStorage.clear();
    delete (globalThis as { matchMedia?: unknown }).matchMedia;
  });

  it("follows the system until a person chooses, live as the system changes", () => {
    const change = setSystemDark(true);
    render(<ThemeProvider><ThemeToggle /></ThemeProvider>);
    expect(document.documentElement.dataset.theme).toBe("dark");
    act(() => change(false));
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("keeps the choice and cycles system, light, dark from the header button", () => {
    setSystemDark(true);
    const { unmount } = render(<ThemeProvider><ThemeToggle /></ThemeProvider>);
    fireEvent.click(screen.getByRole("button", { name: /Theme: Follow the system/ }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem("connect.theme")).toBe("light");
    unmount();
    expect(document.documentElement.dataset.theme).toBeUndefined();
    render(<ThemeProvider><ThemeToggle /></ThemeProvider>);
    expect(document.documentElement.dataset.theme).toBe("light");
    fireEvent.click(screen.getByRole("button", { name: /Theme: Light/ }));
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("applies a theme directly", () => {
    expect(applyTheme("dark")).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
  });
});

describe("CommandPalette", () => {
  function Harness({ go }: { go: () => void }) {
    const [open, setOpen] = useState(false);
    useCommandPaletteShortcut(setOpen);
    return (
      <>
        <p data-testid="palette">{open ? "open" : "closed"}</p>
        <CommandPalette
          open={open}
          onOpenChange={setOpen}
          commands={[
            { id: "home", label: "Go to overview", group: "Go to", run: () => undefined },
            { id: "new", label: "New intake case", group: "Create", keywords: ["fax"], run: go },
          ]}
        />
      </>
    );
  }

  it("opens on Ctrl+K, finds a command by a keyword and runs it with Enter", async () => {
    // jsdom has no scrollIntoView or ResizeObserver; cmdk uses both to keep the list in view.
    globalThis.ResizeObserver ??= class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
    Element.prototype.scrollIntoView ??= () => undefined;
    const go = vi.fn();
    render(<Harness go={go} />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const input = await screen.findByRole("combobox", { name: "Command palette" });
    fireEvent.change(input, { target: { value: "fax" } });
    await waitFor(() => expect(screen.queryByText("Go to overview")).toBeNull());
    expect(screen.getByText("New intake case")).toBeTruthy();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(go).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByTestId("palette").textContent).toBe("closed"));
  });

  it("does not open over another open dialog", () => {
    render(
      <>
        <div role="alertdialog" data-open="" aria-label="Delete this?" />
        <Harness go={vi.fn()} />
      </>,
    );
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.getByTestId("palette").textContent).toBe("closed");
  });
});
