"""The patient portal and the shared secure links.

Two parts, in the organization's own database:

- Secure links (`SecureLinkService`): a signed, expiring, single-purpose link to one
  contact's task, for any module. The link carries a random token; only its SHA-256 is
  kept, with the purpose, the contact, the record it is for, when it stops working, and
  whether it was used or withdrawn. Other modules reach it through a port the host wires.
- The patient portal: a patient, or a caregiver for one or more patients, signs in with a
  one-time code sent by text or email through `messaging`, after a date-of-birth check, a
  CAPTCHA (the `Captcha` port) and rate limits with lockout; then sees their orders,
  documents (and signs the forms waiting for them), bills (paying through billing's
  payment link) and asks for a change to their details or insurance, which a person
  approves through the work queue.

Patients are not staff: a portal account is not an `app_user`, has no membership, role or
permission, and its session is not a platform token. It imports no other module.
"""
