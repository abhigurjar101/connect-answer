import { defineNotes } from "../records/kit";

/** "About this screen" for the billing screens. Edit the words here, not in the screens. */
export const billingNotes = defineNotes({
  area: "billing",
  notes: {
    pricing: {
      title: "Pricing",
      purpose: "Set what is charged, see what an order costs and why, and estimate a share of an allowed amount.",
      bullets: [
        "Fee schedules lists one schedule for each payer, and a default used for self pay and for a payer with no schedule of its own.",
        "Add fee schedule makes a schedule for a payer or the default, narrowed to one branch or one region when needed.",
        "Price an order finds an order by its number and shows each item's price, the schedule and version that gave it, and why. Nothing is charged here.",
        "Share estimates lists what the patient may owe of an allowed amount, with each step. An estimate is never changed.",
        "Make an estimate works from a contact's order, or from an allowed amount you type.",
      ],
      next: "Fee schedule",
    },
    schedule: {
      title: "Fee schedule",
      purpose: "See one fee schedule's versions and prices, and add a new version.",
      bullets: [
        "Lines shows the prices of the version chosen. Each line prices one code and price type.",
        "Versions lists every version. The version in force on a day is the highest number that applies by then.",
        "Add a version starts from the lines shown. A version is never changed: add another to change a price.",
        "Change renames the schedule or makes it inactive. An inactive schedule no longer prices new orders.",
      ],
    },
    contracts: {
      title: "Contracts and readiness",
      purpose: "Keep the contract with each payer, and see what still keeps a payer's claims from going out cleanly.",
      bullets: [
        "Contracts lists one row per contract with its newest version. Versions shows the earlier ones; a new version never changes them.",
        "A restricted contract's terms and document show only to people who may see contract rates (billing.contracts.rates).",
        "Readiness lists, by payer, a missing or ended contract, a contract ending soon, a code an open order uses that no schedule prices, and a payer with no eligibility or claim route. It changes nothing.",
      ],
    },
    routing: {
      title: "Claim routing",
      purpose: "Set which way each ready claim goes: clearinghouse, payer portal, paper form, specialized invoice or manual review.",
      bullets: [
        "Matrix shows the version in force and every version. Routing is off until a version is approved under Rules.",
        "Import reads a spreadsheet saved as CSV, previews what it adds, changes and takes out, and saves a draft.",
        "Once on, a claim with no route, an ended route or routes that disagree is held for a route review and a task is raised.",
        "Legacy labels keeps the existing product's claim labels; a label gives a route only once a person confirms it.",
        "Check a route shows the route a claim would take, without routing any.",
      ],
    },
    narratives: {
      title: "Narratives and modifiers",
      purpose: "Propose each claim line's narrative and modifiers from the order's recorded facts and your approved rules.",
      bullets: [
        "Off by default: nothing is proposed or checked and every claim is sent as before.",
        "Suggest lists proposals on each claim; a person accepts or sets each one aside. Apply automatically adds complete proposals to draft claims when they are made or made ready. Preview shows how many draft claims that would change before you save.",
        "Templates and modifier rules are rule sets approved under Rules by your organization's rule approver. The starter versions are drafts that need your review.",
        "A template fills in only facts a person recorded on the order. A missing fact proposes nothing and raises a task to find it; no date is ever guessed.",
        "Built in are only RR on a rental line, and NU or UE on a purchase once new or used is recorded. KX, GA, GZ and payer modifiers come from your rules.",
      ],
    },
    claims: {
      title: "Claims",
      purpose: "See the charges made from orders, the rentals charged month by month, and the claims made from charges.",
      bullets: [
        "Claims lists each claim to one payer, with its status, total and when it was sent. Open one to work on it.",
        "Charges lists what each order item costs for one service period. Charges are made when an order is delivered, and an open one can be voided with a reason.",
        "Rentals lists rental items charged month by month. End stops a rental from a day you choose.",
        "Settings sets the rental cap and how each scrub check counts: an error blocks a claim, a warning does not.",
        "Opened from an order or a contact, the lists show only that record's. Show all clears it.",
      ],
      next: "Claim",
    },
    claim: {
      title: "Claim",
      purpose: "Work on one claim: check it, make it ready, send it and record what happens to it.",
      bullets: [
        "Scrub checks the claim. An error blocks Make ready and Send; a warning does not.",
        "While the claim is a draft, Change on a line sets its modifiers, diagnosis pointers and authorization number.",
        "Send releases an electronic claim for the next batch, or marks a claim sent on paper or through a portal as sent.",
        "Move status records the payer's answer to a claim sent on paper or through a portal. Correct, Void, Write off and Secondary claim show only when the claim allows them.",
        "Diagnoses load only when you ask. Status history and Ledger show every move and every movement of money on the claim.",
      ],
    },
    remittances: {
      title: "Payer payments",
      purpose: "See what payers paid and why, post payments typed from paper, and group what reached the bank.",
      bullets: [
        "Remittances lists what each payer paid, with its status. Open one to match and post its lines.",
        "Post a paper payment types a payer's payment from a check or a paper remittance against that payer's sent claims.",
        "Denials lists the claims with the status denied.",
        "Deposits lists what reached the bank together. Add deposit starts one.",
        "Sent batches lists the batches of released claims, one batch per payer. Electronic sending needs a clearinghouse.",
      ],
      next: "Remittance",
    },
    remittance: {
      title: "Remittance",
      purpose: "Match one remittance's lines to claim lines and post it.",
      bullets: [
        "Lines shows each line with its claim, code, service dates, what was billed and paid, and the adjustments with their reason codes.",
        "Match a line that is not matched by choosing the claim and the claim line it pays.",
        "Post posts the matched lines. Each line is posted once; lines not matched stay to post later.",
        "The side panel shows the payer, the trace number, where the remittance came from and its deposit.",
      ],
    },
    deposit: {
      title: "Deposit",
      purpose: "See the remittances in one deposit and their total, add posted remittances, and close it.",
      bullets: [
        "Remittances in the deposit lists each one with its payer, the day it was paid and its total.",
        "While the deposit is open, Add a remittance puts in a posted remittance that is not in a deposit yet.",
        "Close deposit closes it. A closed deposit does not change.",
      ],
    },
    accounts: {
      title: "Patient accounts",
      purpose: "Find a contact's account, and see every invoice, payment request, payment and payment plan.",
      bullets: [
        "Find an account opens one contact's account, with the balance, the ledger and what can be done.",
        "Invoices and statements lists what was issued, its status and whether it was sent by email. Send or Void an open one.",
        "Payment requests lists the links to pay at the payment provider, with their status.",
        "Payments lists the payments received, and Refunds opens a payment's refunds. Payment plans lists plans paid in monthly instalments.",
        "Issuing, asking for a payment, recording cash or a check and making a plan are done in one contact's account.",
      ],
      next: "Account",
    },
    account: {
      title: "Account",
      purpose: "See what one contact owes and has paid, and act on the account.",
      bullets: [
        "Account shows the open charges, oldest first, the ledger and the balance. A payment is applied to the oldest charge first.",
        "Issue invoice or statement covers the open charges you choose, or all of them. Send emails it when the person agreed to email.",
        "Ask for a payment makes a link to the payment provider's own page. Card details are never typed here.",
        "Record cash or check adds a payment by hand. Refunds refunds a payment, never more than what is left of it.",
        "Make a payment plan splits an amount into monthly instalments. Card on file shows a card the patient saved on the provider's page (never its number), its plan or monthly rental and every charge, with Charge now, Stop and Remove card. A plan or rental the patient stopped on the link says Stopped by the patient.",
      ],
    },
  },
});
