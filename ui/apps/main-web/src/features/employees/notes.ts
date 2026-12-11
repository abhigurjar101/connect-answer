import { defineNotes } from "../records/kit";

/** "About this screen" for the AI employees screens. Edit the words here, not in the screens. */
export const employeesNotes = defineNotes({
  area: "employees",
  notes: {
    employees: {
      title: "AI employees",
      purpose: "This screen lists the AI employees your organization can hire and the ones it already has.",
      bullets: [
        "Each card says what the AI employee does and what it costs.",
        "Hiring opens once your organization's setup steps are done. Finish setup takes you to the checklist.",
        "Only an owner or admin can hire or cancel an AI employee.",
        "Open takes you to the page of an AI employee you have hired.",
        "Cancel stops an AI employee right away, and nothing is refunded.",
      ],
    },
    hire: {
      title: "Hire an AI employee",
      purpose: "This screen shows the price before you hire an AI employee, and hires it.",
      bullets: [
        "Order summary shows the monthly price, any free trial and what is due today.",
        "Payment shows the saved card. Without one, enter a card in the secure card form first.",
        "When there is a price, the card is charged each month until you cancel. A month already paid is not refunded.",
        "After hiring you go to the AI employee's own page.",
      ],
    },
  },
});
