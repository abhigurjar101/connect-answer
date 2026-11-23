"""How a visitor reaches the team directly. Every fallback message is built from these."""

CONTACT_EMAIL = "sales@connectanswer.com"
CONTACT_PHONE = "(703) 629-7311"
CONTACT_TOLL_FREE = "888-928-1363"
CONTACT_FALLBACK = f"{CONTACT_EMAIL} or {CONTACT_PHONE}"

UNREADABLE_MESSAGE = "That message couldn't be read."
CHAT_RATE_LIMITED = (
    f"You've sent a lot of messages. Please wait a few minutes, or email {CONTACT_EMAIL}."
)
CHAT_UNAVAILABLE = (
    f"I'm having trouble answering right now. You can reach the team at {CONTACT_FALLBACK}."
)
CHAT_BUSY = (
    "I'm getting a lot of questions right now. Please try again in a minute, "
    f"or reach the team at {CONTACT_FALLBACK}."
)
CHAT_DECLINED = f"I can't help with that here, but the team can: {CONTACT_FALLBACK}."
SUBMISSIONS_RATE_LIMITED = f"Too many submissions. Please email {CONTACT_EMAIL}."
LEAD_DELIVERY_UNAVAILABLE = (
    f"We couldn't send your details right now. Please email {CONTACT_EMAIL} "
    f"or call {CONTACT_PHONE}."
)

VOICE_RATE_LIMITED = (
    f"You've asked for a few calls already. Please wait a few minutes, or call {CONTACT_PHONE}."
)
VOICE_NUMBER_RECENT = (
    "We've already called that number recently. To talk to the team, "
    f"call {CONTACT_PHONE} or email {CONTACT_EMAIL}."
)
VOICE_BUSY = (
    "The assistant isn't taking more calls right now. You can reach the team at "
    f"{CONTACT_FALLBACK}."
)
VOICE_UNAVAILABLE = (
    f"We couldn't place the call right now. You can reach the team at {CONTACT_FALLBACK}."
)
