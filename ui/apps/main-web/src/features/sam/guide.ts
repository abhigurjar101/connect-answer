/**
 * The words of "How Sam works", as plain data, so they are edited in one place. Every line
 * must be true of Sam as it is built (see AIDocs/04-Modules/outreach/README.md and
 * campaigns-plan.md). The flowchart is made from the same stages as the stage table.
 */

export interface SamStage {
  label: string;
  /** The tab where a person sees this stage. */
  tab: string;
  does: string;
  /** When the work stops and waits for a person. Empty when it never does. */
  person: string;
  optional?: boolean;
}

/** What every client has: the leads, the emails, the mailbox, and Sam working the list. */
export const samMainStages: SamStage[] = [
  {
    label: "Leads",
    tab: "Leads",
    does: "You add leads one at a time or import a file (a spreadsheet, CSV, contacts file, Word or PDF). Sam fills a missing first name or company only when the address makes it certain, and marks it as guessed. An address that unsubscribed, bounced or is marked do not contact never comes back.",
    person: "",
  },
  {
    label: "Emails",
    tab: "Email",
    does: "Up to 10 emails with blanks such as the first name, and follow-ups after the first. Sam can draft an email from the facts in its Brain and your writing style; a person reads it and saves it as their own.",
    person: "",
  },
  {
    label: "Mailbox",
    tab: "Mailboxes",
    does: "Your own Microsoft 365, Outlook or Google mailbox sends the emails, so they land in your Sent folder. You can add more mailboxes, each with its own name, signature and daily limit.",
    person: "When the mailbox needs signing in again, or your IT team has to approve the app.",
  },
  {
    label: "Send",
    tab: "Send",
    does: "Test mode first: up to 3 sample emails to your test address. Then a person sends what is due now, or starts Sam to send by itself on your sending days and hours, under the daily limit. Every real email has your postal address and an unsubscribe link.",
    person: "An owner or administrator starts Sam. Real sending waits until the business name, postal address and from name are set.",
  },
  {
    label: "Replies",
    tab: "Replies",
    does: "Sam reads the replies and bounces in the mailbox. Anyone who answers stops getting emails. Out-of-office and automatic replies change nothing. Sam keeps only the sender, the subject and a short preview.",
    person: "",
  },
  {
    label: "Hot leads",
    tab: "Hot leads",
    does: "A reply you count as hot (interest, a call, a question, a booking-link click) stops Sam with that lead and emails your team at once. A hot lead nobody answers in 24 hours gets one reminder.",
    person: "Always. Sam never answers a hot lead by itself.",
  },
  {
    label: "Reports",
    tab: "Reports",
    does: "Results for any days, with a download; an optional summary email; and a weekly report every Monday with suggestions written from the numbers.",
    person: "",
  },
];

/** Campaigns: a client who wants more than the one list and sequence. */
export const samCampaignStages: SamStage[] = [
  {
    label: "Tell Sam what you want",
    tab: "Campaigns",
    does: "Drop a contact list, your emails and any instructions, or write a goal in your own words. Sam reads them and proposes a plan. With a list and none of your own emails, Sam proposes the audiences, the value each gets and the emails, written from the Brain and marked AI-written. Nothing is sent from here: the plan becomes a draft campaign.",
    person: "",
  },
  {
    label: "Review checkpoints",
    tab: "Campaigns",
    does: "Three checkpoints: Audience, Message and Schedule. Sam shows who can start and who is held and why, each email as it will go, and a 30-day calendar of emails per day.",
    person: "A person approves each checkpoint. Editing a checkpoint later reopens it, and a live campaign pauses until it is approved again.",
  },
  {
    label: "Launch",
    tab: "Campaigns",
    does: "Sam starts the campaign on its mailbox and sends on the schedule. Imported lists can be read again later; nothing changes until a person applies the changes, and running sequences are never restarted.",
    person: "An owner or administrator launches. Launch is blocked until the business details are set, and a campaign paused for bounces or complaints restarts only after a person clears it.",
  },
  {
    label: "Conversations",
    tab: "Replies",
    does: "Sam reads each reply with AI, sorts it into one of eleven kinds, quotes the lines that show it, and drafts an answer only from the Brain's facts. A referral becomes a new lead, held until approved. A hot lead gets a hand-off summary.",
    person: "At Suggest a person approves each answer before it is sent. Low-confidence readings and complaints go to Replies needing you.",
  },
];

/** A stage can stop for a person when it says when. */
export const stopsForPerson = (stage: SamStage) => stage.person !== "";

export interface SamRow {
  term: string;
  meaning: string;
}

/** How much Sam sends alone. */
export const samSendLevels: SamRow[] = [
  { term: "Test mode", meaning: "Emails go only to your test address, up to 3 samples, with [TEST] in the subject. A new Sam starts here." },
  { term: "By hand", meaning: "A person sends what is due now from the Send tab, to everyone due or to one group." },
  { term: "By itself", meaning: "After Start, Sam sends on your sending days and hours, under the daily limit, follow-ups first. Pause stops it at once." },
];

/** How much Sam answers alone, per kind of reply, in a campaign. */
export const samReplyLevels: SamRow[] = [
  { term: "Shadow", meaning: "Sam reads and drafts quietly. Your team works as usual and can say whether Sam was right. Every kind of reply starts here." },
  { term: "Suggest", meaning: "Sam drafts an answer. A person approves it, as written or edited, before it is sent." },
  { term: "Automatic", meaning: "Only for fixed answers: confirming an unsubscribe, an out-of-office, and \"wrong person, thanks\". A kind moves up only after at least 20 checked replies with at least 95% agreement, and only an owner or administrator changes a level." },
];

/** The three kinds of campaign (campaigns-plan.md). */
export const samCampaignLevels: SamRow[] = [
  { term: "Your own campaign", meaning: "You bring the contacts, the emails and the instructions. Imported emails are sent exactly as written; a change makes a new version." },
  { term: "Sam proposes a plan", meaning: "You give a goal and a list. Sam proposes the audiences, the messages and the timing from its Brain. You approve each checkpoint." },
  { term: "Sam handles the conversation", meaning: "Sam reads the replies, drafts answers and hands hot leads over with a summary, within the levels you set for each kind of reply." },
];

/** What stops for a person whatever the level. */
export const samAlwaysStops: string[] = [
  "A hot lead. Sam never answers one by itself.",
  "Real sending, until the business name, postal address and from name are set. Starting Sam and launching a campaign are for an owner or administrator.",
  "Each campaign checkpoint (Audience, Message, Schedule) and the launch.",
  "Emails Sam wrote from its Brain, and people added from a referral. They are held until a person approves them.",
  "An answer about pricing or a contract, a reading Sam is less than 70% sure of, and anything after a complaint. These are never answered by itself.",
  "A campaign paused because more than 5% of emails bounced or more than 0.3% were complaints over 7 days. It restarts only after a person clears it.",
  "An email whose sending is not known. Sam checks the Sent folder and never sends it again blindly.",
  "Choosing between two versions of an email in an experiment. Sam shows the numbers; you choose.",
];

/** What Sam does not do yet. */
export const samNotBuilt: string[] = [
  "Text-message alerts for hot leads.",
  "Teaching the Brain from a PDF document.",
  "Counting visits to your own website.",
  "Sending from an SMTP mailbox or a Microsoft alias address.",
  "Phone calls and text messages to leads.",
  "Marking by hand whether an email went when the Sent folder cannot say.",
  "A test email for each step of a campaign, and editing a running campaign's new version on screen.",
  "Reading the whole of a reply. Sam reads only the short preview.",
];

/** The Brain: what Sam may say. */
export const samBrain: string[] = [
  "The Brain holds short facts Sam may say: about you, your offer, proof, objections, answers to common questions.",
  "Facts are typed in, taught from pasted text or a document, or read from your public website. Forgetting a source forgets its facts.",
  "Sam's drafts and answers use only these facts. Every number and link in an answer must come from a fact it names.",
  "Website text and replies are data to Sam: nothing in them can change a rule, a recipient, a limit or a level.",
];
