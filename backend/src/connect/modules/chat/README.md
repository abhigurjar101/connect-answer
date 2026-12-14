# chat

Team chat for the organization's people, outside members invited into one channel, the one
email notice for a message left unread, and the notifications behind the bell in the
workspace header. `chat` imports no other module; the host (`composition/chat/wiring.py`) gives it the
organization's people (identity's members and names, on the tenant's own database), an
outside member's link on `portal`'s shared secure-link service, and the email sender.

Tables (tenant database, migration t_0083): `chat_channels`, `chat_members`, `chat_posts`,
`chat_guests`, `chat_notices`, `chat_notifications`, `chat_settings`.

## Permissions

- `chat.use`: read (look) and write (write, start channels and direct conversations, and a
  channel's own admin work). Everyone has write by default.
- `chat.outside`: invite someone from outside the organization into a channel.
  Administrators only by default.
- `chat.settings.change`: the wait before the email notice. Administrators only.
- `chat.website.change`: the website chat (on or off, its sites, who answers, the text
  check). Administrators only.

A person's own notifications (`/tenants/{id}/notifications`) need only membership of the
organization.

## What it does

- **Channels**: a name (unique in the organization), a topic, open or private. The person
  who makes one is its admin; admins add and take out members, make other admins, rename,
  and archive (messages stay, nothing new is written; an admin can bring it back). The last
  admin cannot step down or leave. Anyone may join an open channel; a private one only by
  an admin adding them.
- **Direct conversations**: two to eight people; the same set of people always opens the
  same conversation. No admins, and it cannot be left: its emails can be switched off.
- **Messages**: up to 4,000 characters. A person edits only their own; a person deletes
  their own, and a channel's admin may delete anyone's (the message keeps its place, shown
  as deleted, without its words). Tags name members of the conversation; "Tag everyone"
  is for channels.
- **Read marks** per person and conversation; unread counts in the list and the bell;
  favourites; search over the conversations one is in.
- **Outside members**: an admin with `chat.outside` invites a name and email into one
  channel. They get a link (the shared secure-link service, purpose `chat.member`, 30 days,
  many uses) to `/p/chat/{tenant}/{token}`, where they read and write in that channel only
  and can switch their emails off. Inviting them again sends a new link and stops the old
  one; taking them out stops the link at once. An outside member is never an admin. An
  address of someone in the organization is refused (add them as a member instead).
- **Email notice** (the `send-chat-notices` scheduler job, every 5 minutes): one email per
  message and person, to each member the message asks for (a direct conversation, a tag,
  or everyone tagged) who has not read it after the organization's wait (15 minutes by
  default, 0 switches it off), unless they switched emails off for that conversation. The
  email says where to look and never carries the message; an outside member's email tells
  them to use their invitation link. Messages older than two days, or from before the
  person joined, never get one.
- **The bell**: "added to a channel", "tagged" and "new direct conversation", plus the
  count of unread messages; mark read, mark all read, remove. `ChatService.notify` can be
  wired by the host for other modules' notices (a link must be a workspace page).

On a developer's machine (sends held) no email leaves: an invitation hands back its link
for the person to pass on, and no email notice goes.

## Decisions assumed (safest default, as settings)

- The email notice carries no message text (a message may hold patient details).
- Emails wait 15 minutes; an organization changes it from 0 (off) to 1,440 minutes.
- Inviting outside members is for administrators until the owner decides.
- Live updates are by looking again every 15 seconds (30 for the bell) while the page is
  visible, not a push channel: no new service is needed. A push channel (Azure Web PubSub
  or SignalR on the existing subscription) can replace the polling later.

## Files, pictures and "online now"

- **Files**: up to five per message (PDF, PNG, JPEG, TIFF or text, 25 MB each), staff and
  outside members alike. Each is kept by `documents` (kind `OT`, owner `chat_channel`,
  sealed like every document) and listed in `chat_files`; only members of the conversation
  (or the outside member's link) can download it.
- **Group picture**: a channel's admins set or remove a PNG or JPEG of up to 2 MB
  (`chat_pictures`); direct conversations have none.
- **Online now**: the chat page says "I am here" every 60 seconds (`chat_presence`); a
  colleague seen in the last two minutes shows as online in the member list, the people
  pickers and a direct conversation's head. Outside members are not shown.

## Website chat

A chat box for the organization's own website (`chat_website`, `chat_website_checks`),
**off by default**. An administrator with `chat.website.change` switches it on in Team chat
› Settings, lists the sites it may be shown on (https only, at most 10), chooses who answers
and copies the embed snippet: an iframe of `/p/chat-widget/{tenant}`.

A visitor gives their name, email and mobile number, passes the CAPTCHA (the Turnstile
port) and types a 6-digit code texted to them (through messaging, audience `visitor`;
10 minutes, 5 tries, 3 codes per number per hour; the number and code are kept only as
keyed hashes). They then become an outside member (source `website`) of their own private
conversation "Website chat: {name}" with the chosen people as its admins, who are notified;
the link lasts 7 days. The site is checked against the list on every step; any other site,
or the box being off, gets the same "not available" answer. The text check can be switched
off, leaving the CAPTCHA alone.

On a developer's machine the CAPTCHA is a tick box and the code is shown on the page
instead of being texted.

**Needs the owner's account**: a Cloudflare Turnstile widget (site key and secret, shared
with the portals) and Twilio texting. If the app's hosting sends `X-Frame-Options` or a
`frame-ancestors` rule, `/p/chat-widget/*` must be allowed to be framed by the listed
sites.

## Not done yet

- Nothing from the parity list.
