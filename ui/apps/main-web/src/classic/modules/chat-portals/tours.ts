/**
 * The Product Tour's guides: one group per menu area, each with short walk-throughs of the
 * classic screens. Written for this build (the old product read its tours from settings).
 */

export interface TourStep {
  title: string;
  text: string;
  /** Where the step happens, when it has a page. */
  to?: string;
}

export interface Tour {
  key: string;
  name: string;
  steps: TourStep[];
}

export interface TourGroup {
  key: string;
  name: string;
  tours: Tour[];
}

export const TOURS: TourGroup[] = [
  {
    key: "dashboard",
    name: "Dashboard",
    tours: [
      {
        key: "buckets",
        name: "Work from the buckets",
        steps: [
          { title: "Open the dashboard", text: "Choose Dashboard > User in the menu. Each card counts the orders or tasks in one bucket.", to: "/classic/dashboard/user" },
          { title: "Open a bucket", text: "Click a card to list what is in it. The grid can be filtered, sorted and exported." },
          { title: "Work your tasks", text: "My Tasks lists the open tasks given to you, grouped by what they are about. Click a row to open its record." },
        ],
      },
    ],
  },
  {
    key: "patientDashboard",
    name: "Patient Dashboard",
    tours: [
      {
        key: "chat",
        name: "Text a patient",
        steps: [
          { title: "Open the Patient Dashboard", text: "Choose Patient Dashboard in the menu. The left list shows each patient's latest text.", to: "/classic/chatDashboard" },
          { title: "Pick a conversation", text: "Click a patient. Their texts show in the middle; their details, orders and documents on the right." },
          { title: "Write and send", text: "Type in Enter Text and press Send. The + button attaches a file or fills in a text template." },
          { title: "Find who is waiting", text: "The ! button lists the patients whose last text has not been answered, oldest or newest first." },
        ],
      },
      {
        key: "notes",
        name: "Keep notes on a patient",
        steps: [
          { title: "Open the Notes tab", text: "With a patient open, choose Notes above the conversation." },
          { title: "Add a note", text: "Click Add Note, write it and save. Pin the notes everyone should see first." },
        ],
      },
      {
        key: "broadcast",
        name: "Send a broadcast",
        steps: [
          { title: "Open Chat Broadcast", text: "Click the megaphone next to the search box in the Patient Dashboard." },
          { title: "Find the patients", text: "Choose the filters on the left and click Search, then tick the patients to text." },
          { title: "Write the message", text: "Click Next, pick a template or type the message, and say how to stop (for example Reply STOP to opt out)." },
          { title: "Have it approved", text: "Send saves the batch. Another person approves it from Batches before the texts go out.", to: "/classic/chatDashboard/broadcastHistory" },
        ],
      },
    ],
  },
  {
    key: "facilityPortal",
    name: "Facility Portal",
    tours: [
      {
        key: "download",
        name: "Download an order's documents",
        steps: [
          { title: "Open the Facility Portal", text: "Choose Facility Portal in the menu. Click a bucket or use the 20 most recent open orders.", to: "/classic/labPortal/labPortalBucketList" },
          { title: "Open an order", text: "Click the arrow at the start of a row to list the order's documents." },
          { title: "Pick and download", text: "Tick the documents and click Download." },
        ],
      },
    ],
  },
  {
    key: "careNavigator",
    name: "Care Navigator",
    tours: [
      {
        key: "register",
        name: "Register a patient",
        steps: [
          { title: "Open Care Navigator", text: "Choose Care Navigator in the menu.", to: "/classic/nurseNavigator/navigatorDashboard" },
          { title: "Skip or search", text: "Search for a location and price, or click the link to skip straight to registering the patient." },
          { title: "Find or add the patient", text: "Enter the patient's mobile and click Search to find them, or fill in the patient's details." },
          { title: "Upload documents", text: "Add the order and insurance card if you have them, then click Complete." },
        ],
      },
    ],
  },
  {
    key: "lookSwitch",
    name: "New look",
    tours: [
      {
        key: "switch",
        name: "Switch between the looks",
        steps: [
          { title: "Find the switch", text: "New look in the header moves between this look and the new one." },
          { title: "Stay on the same record", text: "Where a screen has a twin in the other look, the switch opens that twin on the same record." },
        ],
      },
    ],
  },
];
