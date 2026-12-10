import { describe, expect, it } from "vitest";

import { NO_EXTRAS, profileInput, ssnError, ssnText } from "./extras";
import { hasExtras } from "./PatientAddPage";
import { EMPTY_FILTERS, lookupsOf } from "./PatientSearchPage";
import { archiveCutoff, auditRows, changeText } from "./tabs/AuditTab";
import { payorOf, therapyFacts } from "./tabs/ComplianceTab";
import { followUps } from "./tabs/DocumentsTab";
import { serialOf } from "./tabs/EquipmentsTab";
import { isPdf, isPicture, jpegToPdf, renamed } from "./tabs/fileConvert";
import { priceText, registeredProfile, NO_REGISTRATION } from "../registration/PatientRegistrationPage";

describe("patient details beside the contact", () => {
  it("shows and checks an SSN as typed", () => {
    expect(ssnText("123456789")).toBe("123-45-6789");
    expect(ssnText("1234")).toBe("123-4");
    expect(ssnError("12345")).toBe("SSN must be 9 digits.");
    expect(ssnError("")).toBe("");
    expect(ssnError("123-45-6789")).toBe("");
  });

  it("keeps the profile's extras and knows when any was filled in", () => {
    expect(profileInput(null).extra).toEqual(NO_EXTRAS);
    expect(hasExtras(NO_EXTRAS)).toBe(false);
    expect(hasExtras({ ...NO_EXTRAS, screening: { q1: "Yes" } })).toBe(false);
    expect(hasExtras({ ...NO_EXTRAS, legacy_ref: "A-1" })).toBe(true);
  });

  it("sends the legacy ids and the tracking number to the server", () => {
    expect(lookupsOf(EMPTY_FILTERS)).toEqual({});
    expect(lookupsOf({ ...EMPTY_FILTERS, legacyId: " P-7 ", orderLegacyId: "O-9", trackingNo: "1Z999" })).toEqual({ legacy_ref: "P-7", order_external_id: "O-9", tracking: "1Z999" });
  });
});

describe("audit", () => {
  const contact = { id: "c1", created_at: "2026-01-01T10:00:00Z", updated_at: "2026-02-01T10:00:00Z", created_by: null, updated_by: null, source: "person", consent: null } as never;
  it("lists each field change instead of a bare 'changed'", () => {
    const entry = { id: "e1", part: "contact", what: "Patient changed", at: "2026-02-01T10:00:00Z", by: "u1", changes: [{ name: "email", label: "Email", before: "", after: "new@example.test" }] };
    expect(changeText(entry)).toBe("Patient changed (Email: (blank) → new@example.test)");
    const rows = auditRows(contact, [], (id) => (id === "u1" ? "Avery Example" : ""), [entry]);
    expect(rows.map((row) => row.action)).toEqual(["Changed", "Added"]);
    expect(rows[0]!.by).toBe("Avery Example");
  });

  it("keeps the last 12 months unless the archive is shown", () => {
    expect(archiveCutoff(new Date("2026-12-05T12:00:00Z"))).toBe("2025-12-05");
  });
});

describe("compliance", () => {
  it("names the order's primary payer", () => {
    expect(payorOf(undefined)).toBe("--");
    expect(payorOf({ self_pay: true, policies: [], options: [], completions: [] } as never)).toBe("Self Pay");
    const policies = [
      { rank: 2, payer_id: "SEC", payer_name: "Second Health", plan_name: "" },
      { rank: 1, payer_id: "PRI", payer_name: "Example Health", plan_name: "Gold" },
    ];
    expect(payorOf({ self_pay: false, policies, options: [], completions: [] } as never)).toBe("Example Health - Gold");
  });

  it("shows the latest therapy day with the device's settings", () => {
    const days = [
      { day: "2026-11-01", minutes: 300, ahi: 3.1, leak_median: 10, leak_95: 20, pressure_median: 9, pressure_95: 11, pressure_max: 12, hourly: [], settings: {}, received_at: "" },
      { day: "2026-11-02", minutes: 320, ahi: 2.4, leak_median: null, leak_95: null, pressure_median: 8, pressure_95: null, pressure_max: null, hourly: [], settings: { epr_level: "2" }, received_at: "" },
    ];
    const facts = therapyFacts(days as never);
    expect(facts.find((fact) => fact.label === "AHI")?.value).toBe("2.4");
    expect(facts.find((fact) => fact.label === "Pressure (median)")?.value).toBe("8 cmH2O");
    expect(facts.find((fact) => fact.label === "Epr Level")?.value).toBe("2");
    expect(therapyFacts([])).toEqual([]);
  });
});

describe("documents", () => {
  it("receives the CMN only with an order and links the rest", () => {
    const targets = { orderId: "o1", cmnId: "p1", parId: "a1", doctorId: "d1", technicianId: "u1" };
    expect(followUps("doc1", targets).map((step) => step.owner_type ?? step.what)).toEqual(["cmn", "authorization", "doctor", "user"]);
    expect(followUps("doc1", { ...targets, orderId: "" }).some((step) => step.what === "cmn")).toBe(false);
    expect(followUps("", targets)).toEqual([]);
  });

  it("wraps a JPEG in a one-page PDF", () => {
    const pdf = new TextDecoder("latin1").decode(jpegToPdf(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]), 20, 10));
    expect(pdf.startsWith("%PDF-1.4")).toBe(true);
    expect(pdf).toContain("/MediaBox [0 0 20 10]");
    expect(pdf).toContain("/Filter /DCTDecode /Length 4");
    expect(pdf.trimEnd().endsWith("%%EOF")).toBe(true);
    const start = Number(/startxref\n(\d+)/.exec(pdf)![1]);
    expect(pdf.slice(start, start + 4)).toBe("xref");
    expect(renamed("scan.png", "pdf")).toBe("scan.pdf");
    expect(isPicture({ type: "image/png", name: "a.png" })).toBe(true);
    expect(isPicture({ type: "application/pdf", name: "a.pdf" })).toBe(false);
    expect(isPdf({ type: "", name: "a.PDF" })).toBe(true);
  });
});

describe("equipment", () => {
  it("shows the serials delivered for an order's item", () => {
    const lines = [
      { order_id: "o1", code: "E0601", serial: "SN1" },
      { order_id: "o1", code: "E0601", serial: "SN2" },
      { order_id: "o2", code: "E0601", serial: "SN3" },
      { order_id: "o1", code: "A7030", serial: "" },
    ];
    expect(serialOf(lines as never, "o1", "E0601")).toBe("SN1, SN2");
    expect(serialOf(lines as never, "o1", "A7030")).toBe("");
  });
});

describe("registration", () => {
  it("puts what was typed over the profile on file", () => {
    const onFile = { weight_lbs: 150, height_ft: 5, height_in: 6, death_date: "", race: "", ethnicity: "", notes: "", extra: { ...NO_EXTRAS, ssn: "123456789", screening: { old: "Yes" } } } as never;
    const saved = registeredProfile(onFile, { ...NO_REGISTRATION, memberId: " M1 ", weight: "160", edd: "2027-03-01", screening: { claustro: "No", blank: "" } });
    expect(saved.member_id).toBe("M1");
    expect(saved.weight_lbs).toBe(160);
    expect(saved.height_ft).toBe(5);
    expect(saved.extra.ssn).toBe("123456789");
    expect(saved.extra.expected_due_date).toBe("2027-03-01");
    expect(saved.extra.screening).toEqual({ old: "Yes", claustro: "No" });
  });

  it("shows a location's price or none", () => {
    expect(priceText(null)).toBe("--");
    expect(priceText(12500)).toContain("125.00");
  });
});
