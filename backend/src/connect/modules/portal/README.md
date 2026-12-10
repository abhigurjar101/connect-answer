# portal

Two parts: the shared **secure-link service**, and the **patient portal**. The doctor
portal is not here (an owner decision on doctors who work with several clients is open).

## Secure links

A secure link is a signed, expiring, single-purpose link to one contact's task: the
patient's invitation to the portal today, and the service any later module uses for a
link it sends to a contact.

- `SecureLinkService.issue(tenant, by, purpose, contact, record_type, record_id, days)`
  returns the token once. The `secure_links` table keeps only its SHA-256 hash.
- The purpose is `module.task` (for example `portal.invite`); a token opened for another
  purpose is answered as not found.
- A link works for 1 to 90 days (7 by default), counts its opens, is **used** once by the
  task it opens, and can be **withdrawn** by staff. It never starts again; send a new one.
- `POST /public/links/{tenant}/check` tells a page whether a link still works before the
  page asks anything, and the plain sentence to show when it does not.
- The token goes in the address after `#` (`/invite#t=...`) so it never reaches a server
  log; the page sends it in a request body.

Intake's patient link (a stateless signature over the case and purpose) and billing's
pay links (the payment provider's hosted pages) are **left as they are**. Intake's links
are already in patients' hands and carry several routes; moving them is not small or
safe. Billing's links belong to the payment provider. New work uses this service.

## Patient sign-in

Patients and caregivers are **not staff**. They have no `app_user`, no membership, no
role and no permission, and they never pass through Hydra. Decision, following the
platform blueprint (database per tenant, D30 "no table spans tenant databases"):

- A patient account lives **in the organization's own tenant database**
  (`portal_accounts`). It is keyed by a fingerprint of the phone number or email (a blind
  index made with the tenant's field key), never the address itself. One person who is a
  patient of two organizations has two accounts, one in each.
- The patients an account may act for are worked out **at every sign-in** from
  `contacts`: the contact whose own mobile, phone or email matches, and every patient the
  contact is linked to as responsible party or guardian. Nothing is copied.
- The date of birth must be the patient's (or, for a caregiver, one of their patients').

Sign-in:

1. The patient gives text or email, the address and the date of birth, and passes the
   CAPTCHA. The answer is the same whether or not anything matched; a code is sent only
   on a match, through `messaging` (transactional, so it needs no marketing consent).
2. The 6-digit code works for 10 minutes and 5 tries; a new code after 60 seconds.
3. The right code opens a session: 30 minutes idle, 12 hours at most. The API hands the
   token back in a header; the BFF keeps it in its own HttpOnly cookie
   (`__Host-connect-portal`) and sends it on as `x-portal-session`. Page code never sees
   it.

Limits: 5 codes an hour to one address; 5 failures in 30 minutes lock it for 30
minutes, 15 in a day lock it for a day; per caller address, 20 sends and 30 failures an
hour. Every attempt is an event in `portal_sign_in_events` (fingerprints only).

Who may sign in: off by default. The organization's setting "Every patient may sign in"
turns it on for all; a person can switch it on or off for one patient (that wins), and
sending an invitation switches it on.

### CAPTCHA (needs a vendor account)

`connect.integrations.ports.Captcha` with `FakeCaptcha` locally (its widget is a tick
box) and `connect.integrations.captcha.turnstile.TurnstileCaptcha`, Cloudflare Turnstile
(free tier), written against its published siteverify API. It is used when
`CONNECT_TURNSTILE_SITE_KEY` and `CONNECT_TURNSTILE_SECRET_NAME` (the name of the secret
in the secret store) are both set; otherwise environments other than `local` run without
a CAPTCHA and rely on the limits above. It is never called in tests.
**Needs the owner's account**: a Cloudflare Turnstile widget (site key and secret).

## The portal

Routes under `/public/portal/{tenant}` (patient) and `/tenants/{tenant}/portal` (staff,
permissions `portal.see`, `portal.change`, `portal.settings.change`).

- **Home**: open orders, forms to sign, documents, balance, open requests.
- **My orders**: status, items (codes), delivery and tracking.
- **My documents**: the document kinds the organization chose (none by default) and
  signed forms, to download; forms printed for a signature can be read and signed with
  the typed name and an "I agree" box. The form is signed through `orders`.
- **My bills**: balance, statements, the pay links staff sent, and "Pay my balance",
  which reuses a waiting pay request of the same amount or asks the provider for one.
- **My details / Insurance**: a change is a request, never a direct change. It raises a
  "Needs you" item; a person approves (details are saved through `contacts`) or declines
  with a reason the patient sees. Insurance is never entered from a request: the person
  who approves enters the policy on the contact's coverage. Request values are sealed.
- **Caregivers** choose which patient, and can switch at any time.

## The provider portal (doctors, facilities and labs)

Each organization runs its own provider portal at `/p/pro/{tenant}` (routes under
`/public/pro/{tenant}`; staff routes under `/tenants/{tenant}/portal/pros`, with the
portal permissions). Staff add **members**: a doctor from the directory's people (the NPI
is copied from the directory) or a person at a facility or lab from the directory's
places, with an email, a mobile phone or both. Addresses are sealed with keyed
fingerprints (t_0083).

- **Sign-in** is the patient pattern without a date of birth: CAPTCHA, a 6-digit code to
  the address the office has, the same limits, sessions of 30 minutes idle and 12 hours
  at most, held by the BFF in its own HttpOnly cookie (`connect-pro`). Staff can send a
  one-use invitation link (`pro.invite`).
- **Signing PIN**: 6 digits (not one digit repeated, not a run), stored as a salted
  scrypt hash, five wrong tries lock signing for 30 minutes, changed with a code sent to
  the doctor; staff can clear it.
- **Doctors**: papers to sign (next and previous, or several ticked and signed together
  with the PIN and an "I agree" box), decline with a reason, orders where they are the
  prescriber (open, closed, all) with product names, patients of those orders, a patient's
  orders, papers and compliance, a compliance list, documents of the chosen kinds plus the
  copies they signed, and their details, where a change is a request a person approves.
- **Signing** files a signed copy (the paper with a signature page) on the order as the
  draft's document kind (Other when the draft had none), and records the paper received
  and signed through `orders`. Staff send a paper to sign from an order's papers; one
  waiting request per paper; staff can withdraw it.
- **Facilities and labs** see only orders staff shared with their place, the document
  kinds chosen in settings (none by default), download one file or all as a zip, and send
  a result back (PDF or image, 20 MB) when settings name the kind to file it as (off by
  default). A result raises a "Needs you" item.
- **My organizations** (off by default, platform setting `CONNECT_PRO_ORGANIZATIONS`): when
  on, a doctor's sign-in notes a key in the control-plane `professional_directory` table
  (cp_0010): a sha256 of the NPI and the address they proved, with the tenant id, and
  nothing else. The doctor sees the other organizations that noted the same key. Opening
  one asks that organization for its own code; no session crosses organizations.

Every action of a member is written to `pro_activity`, which staff see per member.

## Patient portal and pay portal additions

- **Product names on orders**: each item shows its name from the organization's product
  list (HCPCS code list when there is none), its code and quantity, in the patient and
  provider portals.
- **Insurance card photos**: on a waiting insurance request the patient adds a photo or
  PDF of the card's front and back (JPEG, PNG or PDF, up to 10 MB). Each is filed through
  `documents` on the contact (kind IC when the organization has it, else OT) and the person
  deciding the request opens it from the request.
- **Drawn signature**: forms are signed by drawing with a finger or mouse (kept as a PNG
  with the signed form) as well as the typed name and "I agree".
- **Nearest office**: "Offices" lists the organization's branches nearest a ZIP code (the
  patient's own by default), through the Geocoder port with the ZIP only, never the
  patient's street. Without a geocoder (not set up) the list falls back to ZIP order.
- **Pay**: the patient may choose an amount between the organization's least amount
  (default $1) and the balance. An online fee is off by default; an organization may set a
  fixed part (up to $25) and a share (up to 5%), shown to the patient before paying, taken
  with the payment, recorded as the payment's `fee_cents` and never put on the account.
  The settings screen reminds the person to check their processor's and state's rules.
- **Same-day void** (billing, `billing.payments.refund`): a payment taken today (UTC) and
  not refunded yet can be voided whole, fee included, with a reason, through the
  provider's void-or-refund.

## Video visits

`connect.integrations.ports.VideoRooms` (open a room, a join pass, close a room) with a
local fake (`integrations/video/fake.py`) and a Twilio Video adapter
(`integrations/video/twilio_video.py`: rooms by REST, join passes as Twilio access tokens).

A person with `portal.video` starts a visit from a patient's record (the Video visits tab)
or from an appointment (`portal_video_visits`). One visit is open per patient at a time. The
patient gets a secure link (purpose `portal.video`, one day, many uses until the visit
ends) by text, by email, or handed over by the staff member, to `/p/video/{tenant}#t=...`.
Staff join, make a new link (the old one stops) and end the visit (closes the room; asks
first). Joining gives a two-hour pass; at most four people per room. The screen loads
Twilio's own browser SDK at run time; no npm package is added. Routes:
`/api/v1/tenants/{id}/portal/video-visits` and `/api/v1/public/video/{tenant}/join`.

It is **off until Twilio Video is set up**: `CONNECT_TWILIO_VIDEO` on and the API key in
the secret store. On a developer's machine the local fake gives a test room (no camera, no
sound) and the screen says so. **Needs the owner's account**: a Twilio account with
Video, an API key SID and its secret in the secret store.

Not done yet in the patient portal: nothing from the original list; see the parity notes.
