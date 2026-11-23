import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return {
    ...actual,
    streamChat: vi.fn(async (_history: unknown, onEvent: (event: unknown) => void) => {
      onEvent({ event: "delta", text: "Hello from the guide." });
      onEvent({ event: "done" });
    }),
  };
});

import { chat } from "./store";

afterEach(() => {
  chat.reset();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

describe("website chat store", () => {
  it("keeps the conversation in memory only (decision D4)", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    expect(chat.getSnapshot().messages).toEqual([]);

    chat.send("What does Sam do?");
    await vi.waitFor(() => expect(chat.getSnapshot().busy).toBe(false));

    const messages = chat.getSnapshot().messages;
    expect(messages.map((message) => message.role)).toEqual(["user", "assistant"]);
    expect(messages[1]?.content).toBe("Hello from the guide.");
    expect(setItem).not.toHaveBeenCalled();
    expect(window.sessionStorage.length).toBe(0);
    expect(window.localStorage.length).toBe(0);
  });

  it("starts empty again after a reset", () => {
    chat.send("Hi");
    chat.reset();
    expect(chat.getSnapshot().messages).toEqual([]);
  });
});
