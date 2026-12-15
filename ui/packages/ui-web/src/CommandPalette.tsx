import { Dialog as Base } from "@base-ui/react/dialog";
import { Command as Cmdk } from "cmdk";
import { Search } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

import { fadeIn, popIn, Presence } from "./motion";

export interface Command {
  id: string;
  label: string;
  /** Heading the command is listed under ("Go to", "Create"). */
  group?: string;
  /** Other words that find it, e.g. ["home", "dashboard"]. */
  keywords?: string[];
  icon?: ReactNode;
  /** Shown on the right, e.g. "G D". Display only. */
  shortcut?: string;
  run: () => void;
}

/** Opens on Ctrl+K (⌘K on Mac) anywhere in the page, and toggles closed on the same keys. */
export function useCommandPaletteShortcut(setOpen: (update: (open: boolean) => boolean) => void) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        // Never stack the palette over another open dialog (a confirm, a form).
        const otherDialog = document.querySelector('[role="dialog"][data-open], [role="alertdialog"][data-open]');
        setOpen((open) => (open ? false : !otherDialog));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setOpen]);
}

/**
 * Search and run commands: navigation and actions (blueprint 12 §5). cmdk does the filtering
 * and keyboard list; the dialog is Base UI's (focus trap, Escape, focus return), so cmdk's own
 * Radix dialog is not used. The caller passes only the commands the person may run.
 */
export function CommandPalette({
  open,
  onOpenChange,
  commands,
  placeholder = "Type a command or search",
  empty = "No matching commands",
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  commands: Command[];
  placeholder?: string;
  empty?: string;
}) {
  const groups = [...new Set(commands.map((command) => command.group ?? ""))];
  const run = (command: Command) => {
    onOpenChange(false);
    command.run();
  };
  // Opened from a shortcut there is no trigger, so put focus back where it was on close.
  const returnTo = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!open) return;
    returnTo.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    return () => returnTo.current?.focus();
  }, [open]);
  return (
    <Base.Root open={open} onOpenChange={(next) => onOpenChange(next)}>
      <Presence open={open}>
        <Base.Portal keepMounted>
          <Base.Backdrop className="kit-backdrop" render={fadeIn} />
          <Base.Popup className="kit-dialog kit-palette" aria-label="Command palette" render={popIn}>
            <Cmdk label="Command palette" loop>
              <div className="kit-palette-search">
                <Search size={16} aria-hidden />
                <Cmdk.Input className="kit-palette-input" placeholder={placeholder} autoFocus />
              </div>
              <Cmdk.List className="kit-palette-list">
                <Cmdk.Empty className="kit-empty-line">{empty}</Cmdk.Empty>
                {groups.map((group) => (
                  <Cmdk.Group key={group} heading={group || undefined} className="kit-palette-section">
                    {commands
                      .filter((command) => (command.group ?? "") === group)
                      .map((command) => (
                        <Cmdk.Item
                          key={command.id}
                          value={command.id}
                          keywords={[command.label, ...(command.keywords ?? [])]}
                          onSelect={() => run(command)}
                          className="kit-menu-item"
                        >
                          {command.icon}
                          <span className="kit-palette-label">{command.label}</span>
                          {command.shortcut ? <kbd className="kit-kbd">{command.shortcut}</kbd> : null}
                        </Cmdk.Item>
                      ))}
                  </Cmdk.Group>
                ))}
              </Cmdk.List>
            </Cmdk>
          </Base.Popup>
        </Base.Portal>
      </Presence>
    </Base.Root>
  );
}
