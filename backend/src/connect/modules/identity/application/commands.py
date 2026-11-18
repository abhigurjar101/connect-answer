"""Inputs to the account use cases."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SignInCommand:
    email: str
    password: str
    client_key: str
    user_agent: str = ""


@dataclass(frozen=True, slots=True)
class RegisterCommand:
    """The six fields of the sign-up form, plus the accepted terms."""

    organization_name: str
    organization_type: str
    full_name: str
    email: str
    phone: str
    password: str
    accept_terms: bool
    terms_version: str
    client_key: str
    # Set when the person follows an invitation from staff to register.
    invitation_token: str = ""
