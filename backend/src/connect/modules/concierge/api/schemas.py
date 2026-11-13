"""HTTP schemas for the concierge module.

Fields are loose on purpose. The domain applies the rules, so a visitor gets the
standard error body with a message that can be shown as it is.
"""

from pydantic import BaseModel


class ChatMessageRequest(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessageRequest]


class LeadRequest(BaseModel):
    name: str = ""
    email: str = ""
    company: str = ""
    message: str = ""
    website: str = ""


class LeadAcceptedResponse(BaseModel):
    ok: bool
