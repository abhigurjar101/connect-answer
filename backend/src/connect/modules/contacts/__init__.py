"""Contacts: the people a client serves.

A contact is a person with names, a birth date, addresses, phones, an email, a preferred
language, consent per channel and do-not-contact. It holds no medical fields. For a client
that serves patients, a sealed patient profile sits on top of the contact as its medical
part, reached through its own service, so a client that is not medical never touches it.
A responsible party, an emergency contact or a guardian is a contact linked to another.
Duplicates can be merged, with history; a merged contact is read as the one it was merged
into. Screens may still say "Patient".

Names, the birth date and the contact details are sealed; they are found again by keyed
fingerprints of the names and the birth date, never by reading rows. Any module or AI
employee reaches contacts through a port its host wires to `ContactService` and
`PatientProfileService`.

Contact permission (`ConsentService`): consent events per contact, channel and purpose
(source, wording and version, evidence, organization, revocation), the organization's
"outbound to people who did not ask" and the one answer `may_contact(tenant_id,
contact_id, channel, purpose)`, which messaging's send gate and any module (acquisition)
ask through a port its host wires (`composition/messaging/wiring.py`, `consent_service`).
"""
