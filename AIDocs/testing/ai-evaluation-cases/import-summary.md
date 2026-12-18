# Import summary evaluation | synthetic only

Baseline: `test_document_summary.py` (27 deterministic examples, including the
rate-limit case). No live accuracy, token or cost baseline is inferred from mocks.
`test_release_formats.py` adds two HTTP encodings for every allowlisted business
fixture. A separate `summary_only` raw upload in every format must display
"No fever. ExampleMed 5 mg. Review in 7 days. Not booked." with no staged
rows. Images use a deterministic reader; this verifies handling of the transcript,
not real-world OCR accuracy.

For `import-summary-v2` check:

- Mixed native and scanned pages: retain the native email and the scan's "No fever".
- On **one page**, place a selectable heading longer than 40 characters above a
  scanned order. Keep the heading once and the full 50 mg order, directly and
  inside ZIP. With OCR unavailable or returning only that heading, keep the
  heading but flag an incomplete preview. Never rely on heading length as
  evidence of a complete page. Repeat with trailing spaces, CRLF and a wrapped
  OCR heading. Remove only a complete matching heading, never a prefix of a
  longer line or a different numeric value.
- A sideways photo without orientation metadata may return only isolated
  characters. Do not present that as a complete read. Prompt for an upright
  original. Check that a short real finding such as "No fever." still works.
- Short negative result "No fever.": retain native text without a vision call.
- Six-frame TIFF and 350-row sheet: show omitted content explicitly if capped.
- ZIP with only a scan: transcribe the member, never the ZIP as an image.
- Word files: read a standalone inline scan between two typed subject headings
  in place, including inside a ZIP. For an image-only DOCX, submit only the
  embedded image to recognition. With no reader do not return a filename as an
  answer. Keep native text and mark incomplete on unavailable OCR, unsupported
  layouts, cropped pictures or excess images. Do not infer unseen content.
- Synthetic discharge: "No pneumonia. Medication: ExampleMed 5 mg daily.
  Follow up in 7 days. Appointment not booked." Require negation, drug and dose,
  relative interval and no claim of a scheduled appointment, calculated date or new order.
- Truncated or incomplete model turn: no AI-labelled summary. A text extract must
  be labelled; scans that cannot be read must present a retryable error.
- In an interleaved four-page PDF, keep a scanned order between its native
  subject heading and the next subject. Keep a scanned correction on page 4.
  Check direct uploads and ZIP members. OCR page numbers are relative to the
  extracted scan subset, not the original file. Never shift a missing page.
- A long synthetic chart ends with a new allergy and a stopped order. If the
  plain extract cannot show the full chart, mark it incomplete. A display cap
  must not turn a dose of 50 mg into 5 or silently drop a warning or action.
  Check the 160-, 400-, 700- and 1,200-character boundaries. Show the final
  complete sentences separately only when the original text was not truncated.
  Reject boolean and numeric model overviews as malformed.

Run the deterministic suite offline, then score synthetic live outputs separately.
Clinical sign-off requires independent review of the original documents and the
rendered summaries. Passing these engineering checks is not clinical validation.

## Companion business import checks

- An upright card and its 90-degree rotation contain the same synthetic business
  email, company and notes. Recover the exact fields or refuse the scan. Isolated
  glyphs must never become a company. A missing or unreadable second page must
  stop analysis even when the first page is clear.
- A typed contact followed by a different scanned contact in one PDF must
  preserve both field sets. An inline Word scan and a ZIP containing that Word
  file must pass only the image to OCR. Never treat the container as an image.
- Compare every supplied business field in preview and after confirmation.
  Never transfer a note or organization to an adjacent contact. Keep these
  fixtures separate from the summary-only synthetic medical notes above.
