import { act, fireEvent, render, screen } from "@testing-library/react";
import { toast as sonner } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ACTION_MS, ERROR_MS, SUCCESS_MS, ToastProvider, useToast } from "./Toaster";

function Buttons({ retry }: { retry?: () => void }) {
  const toast = useToast();
  return (
    <>
      <button type="button" onClick={() => toast.success("Main email saved.")}>
        good
      </button>
      <button
        type="button"
        onClick={() =>
          toast.error("Main email was not saved. The server is busy.", retry ? { label: "Try again", run: retry } : undefined)
        }
      >
        bad
      </button>
    </>
  );
}

/** Sonner adds toasts on the next tick and removes a closed one after a 200 ms exit. */
const EXIT_MS = 250;
const wait = (ms: number) =>
  act(() => {
    vi.advanceTimersByTime(ms);
  });
const press = (name: string) => {
  fireEvent.click(screen.getByRole("button", { name }));
  wait(1);
};

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  // Sonner keeps one list for the page: clear it so tests do not see each other's toasts.
  act(() => {
    sonner.dismiss();
    vi.runOnlyPendingTimers();
  });
  vi.useRealTimers();
});

function show(retry?: () => void) {
  return render(
    <ToastProvider>
      <Buttons retry={retry} />
    </ToastProvider>,
  );
}

describe("Toaster", () => {
  it("announces a success politely and lets it go after a few seconds", () => {
    show();
    press("good");
    expect(screen.getByRole("status").textContent).toContain("Main email saved.");
    wait(SUCCESS_MS + EXIT_MS);
    expect(screen.queryByText("Main email saved.")).toBeNull();
  });

  it("lets a failure go too, after longer, and longer again when it offers to try again", () => {
    const { unmount } = show();
    press("bad");
    wait(SUCCESS_MS + 100);
    expect(screen.getByRole("alert").textContent).toContain("was not saved");
    wait(ERROR_MS - SUCCESS_MS + EXIT_MS);
    expect(screen.queryByText(/was not saved/)).toBeNull();
    unmount();

    show(vi.fn());
    press("bad");
    wait(ERROR_MS + 100);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    wait(ACTION_MS - ERROR_MS + EXIT_MS);
    expect(screen.queryByText(/was not saved/)).toBeNull();
  });

  it("holds the toasts while the pointer is on them", () => {
    show();
    press("bad");
    const list = screen.getByText(/was not saved/).closest("[data-sonner-toaster]") as HTMLElement;
    fireEvent.mouseEnter(list);
    wait(60_000);
    expect(screen.getByText(/was not saved/)).toBeTruthy();
    fireEvent.mouseLeave(list);
    wait(ERROR_MS + EXIT_MS);
    expect(screen.queryByText(/was not saved/)).toBeNull();
  });

  it("shows the same notice once, however often it comes", () => {
    show();
    for (let count = 0; count < 3; count += 1) press("bad");
    expect(screen.getAllByText(/was not saved/)).toHaveLength(1);
  });

  it("gives a repeated notice its full time again", () => {
    show();
    press("good");
    wait(SUCCESS_MS - 1000);
    press("good");
    wait(SUCCESS_MS - 500);
    expect(screen.queryByText("Main email saved.")).not.toBeNull();
  });

  it("offers to try again and can be dismissed", () => {
    const retry = vi.fn();
    show(retry);
    press("bad");
    expect(screen.getByRole("alert").textContent).toContain("was not saved");
    press("Try again");
    wait(EXIT_MS);
    expect(retry).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/was not saved/)).toBeNull();

    press("bad");
    press("Close toast");
    wait(EXIT_MS);
    expect(screen.queryByText(/was not saved/)).toBeNull();
  });

  it("does nothing outside a provider, so a page still works", () => {
    render(<Buttons />);
    press("good");
    expect(screen.queryByText("Main email saved.")).toBeNull();
  });
});
