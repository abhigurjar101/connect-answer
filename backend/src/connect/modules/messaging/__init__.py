"""Messaging: the wording of what a client sends, the record of every message, and the one
way a text or email leaves.

New in wave 2, step 1. Each module registers its own templates (its keys, the merge fields
each may use, the built-in wording); a client may change the wording and go back to the
built-in one. Every message, out or in, is kept with its channel, the contact and address,
the record it is about, the template and version, its status and the history of its
attempts. `MessagingService.send` is the only way a message leaves: it asks the contact's
consent first, stores a refusal as `blocked` with its reason, and holds care and marketing
texts during the client's quiet hours. An inbound STOP or START changes the contact's text
consent. Intake's templates and messages are kept here; any module reaches messaging
through a port its host wires to `MessagingService`.

Contact permission (master prompt v4, workstream 4): when the host wires `ConsentRule`
(contacts' consent events, the outbound setting and call terms), the gate asks it, and every
message it lets through keeps why (`allowed_why`). A sender may ask for a consent purpose
(`acquisition`), an AI voice or a recorded call; without contact permission such a message
does not go.
"""
