import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider, useToast } from "./Toaster";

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

afterEach(() => vi.useRealTimers());

describe("Toaster", () => {
  it("announces a success politely and lets it go after a few seconds", () => {
    vi.useFakeTimers();
    render(
      <ToastProvider>
        <Buttons />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "good" }));
    expect(screen.getByRole("status").textContent).toContain("Main email saved.");
    act(() => {
      vi.advanceTimersByTime(5100);
    });
    expect(screen.queryByText("Main email saved.")).toBeNull();
  });

  it("lets a failure go too, after longer, and longer again when it offers to try again", () => {
    vi.useFakeTimers();
    const { unmount } = render(
      <ToastProvider>
        <Buttons />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "bad" }));
    act(() => {
      vi.advanceTimersByTime(5100);
    });
    expect(screen.getByRole("alert").textContent).toContain("was not saved");
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(screen.queryByText(/was not saved/)).toBeNull();
    unmount();

    render(
      <ToastProvider>
        <Buttons retry={vi.fn()} />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "bad" }));
    act(() => {
      vi.advanceTimersByTime(8100);
    });
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(screen.queryByText(/was not saved/)).toBeNull();
  });

  it("holds a toast while the pointer is on it", () => {
    vi.useFakeTimers();
    render(
      <ToastProvider>
        <Buttons />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "bad" }));
    const toast = screen.getByText(/was not saved/).closest(".toast") as HTMLElement;
    fireEvent.mouseEnter(toast);
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByText(/was not saved/)).toBeTruthy();
    fireEvent.mouseLeave(toast);
    act(() => {
      vi.advanceTimersByTime(8100);
    });
    expect(screen.queryByText(/was not saved/)).toBeNull();
  });

  it("shows the same notice once, however often it comes", () => {
    render(
      <ToastProvider>
        <Buttons />
      </ToastProvider>,
    );
    for (let count = 0; count < 3; count += 1) fireEvent.click(screen.getByRole("button", { name: "bad" }));
    expect(screen.getAllByText(/was not saved/)).toHaveLength(1);
  });

  it("offers to try again and can be dismissed", () => {
    const retry = vi.fn();
    render(
      <ToastProvider>
        <Buttons retry={retry} />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "bad" }));
    expect(screen.getByRole("alert").textContent).toContain("was not saved");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/was not saved/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "bad" }));
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/was not saved/)).toBeNull();
  });

  it("does nothing outside a provider, so a page still works", () => {
    render(<Buttons />);
    fireEvent.click(screen.getByRole("button", { name: "good" }));
    expect(screen.queryByText("Main email saved.")).toBeNull();
  });
});
