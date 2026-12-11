import { defineNotes } from "../records/kit";

/** "About this screen" for Sam's screen. Edit the words here, not in the screen. */
export const samNotes = defineNotes({
  area: "sam",
  notes: {
    sam: {
      title: "Sam",
      purpose: "This is where you set up and run Sam, who writes to your leads by email and tells you who is interested.",
      bullets: [
        "Get ready lists the steps to finish before sending. Each step opens the tab that does it.",
        "Add leads on Leads, write Sam's emails on Email, and connect the mailbox Sam sends from on Mailbox.",
        "Send emails from Send, or let Sam send by itself. With Test mode on, emails go to you, not to leads.",
        "Replies shows who wrote back. Hot leads are people ready to talk, for your team to take over.",
        "Brain holds what Sam knows, Reports shows how it is going, and Settings holds your business details and sending limits.",
      ],
    },
  },
});
