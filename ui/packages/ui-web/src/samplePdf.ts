/**
 * A one-page synthetic fax for the gallery, built in the browser so no file or real record is
 * involved. PDF.js rebuilds the cross-reference table, so offsets need not be exact.
 */
export function samplePdf(): Uint8Array {
  const lines = [
    ["Referral for durable medical equipment (synthetic)", 72, 720, 14],
    ["Patient: Alex Sample        DOB: 01/01/1970", 72, 680, 11],
    ["Member ID: SYN-0001-TEST    Payer: Example Health Plan", 72, 660, 11],
    ["Item: CPAP E0601            Diagnosis: G47.33", 72, 640, 11],
    ["Ordering physician: Dr. Pat Example, NPI 0000000000", 72, 620, 11],
  ] as const;
  const text = lines.map(([value, x, y, size]) => `BT /F1 ${size} Tf ${x} ${y} Td (${value}) Tj ET`).join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${text.length} >>\nstream\n${text}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  const body = objects.map((object, index) => `${index + 1} 0 obj\n${object}\nendobj`).join("\n");
  return new TextEncoder().encode(`%PDF-1.4\n${body}\ntrailer << /Root 1 0 R /Size 6 >>\n%%EOF\n`);
}

/** Where each value sits on the sample page, as fractions of the 612 x 792 pt page. */
// Boxes measured from the rendered text layer, with 4pt of padding.
export const sampleHighlights = [
  { id: "member", page: 1, label: "Member ID", box: { x: 68 / 612, y: (792 - 673) / 792, width: 151 / 612, height: 18 / 792 } },
  { id: "item", page: 1, label: "Item", box: { x: 68 / 612, y: (792 - 653) / 792, width: 100 / 612, height: 18 / 792 } },
  { id: "dx", page: 1, label: "Diagnosis", box: { x: 197 / 612, y: (792 - 653) / 792, width: 99 / 612, height: 18 / 792 } },
];
