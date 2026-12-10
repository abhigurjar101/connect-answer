"""Video rooms: the local fake, and Twilio Video against a stand-in transport (no call
leaves the machine)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from connect.integrations.ports import OutsideSystemError
from connect.integrations.video.fake import FakeVideoRooms
from connect.integrations.video.twilio_video import TwilioVideoRooms, access_token


def test_the_fake_opens_one_room_per_name() -> None:
    rooms = FakeVideoRooms()
    first = rooms.open_room(name="visit-1", max_people=2)
    assert rooms.open_room(name="visit-1", max_people=2) == first
    assert "visit-1" in rooms.join_pass(room="visit-1", identity="staff", minutes=5)
    with pytest.raises(OutsideSystemError):
        rooms.join_pass(room="nope", identity="x", minutes=5)


def test_an_access_token_names_the_room_and_expires() -> None:
    token = access_token(
        account_sid="AC1",
        key_sid="SK1",
        key_secret="s",
        identity="p",
        room="r",
        minutes=10,
        now=100,
    )
    head, body, _ = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    assert claims["grants"]["video"] == {"room": "r"} and claims["exp"] == 700
    assert json.loads(base64.urlsafe_b64decode(head + "=="))["cty"] == "twilio-fpa;v=1"


def test_a_room_that_exists_is_read_back() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(400, json={"code": 53113})
        return httpx.Response(200, json={"sid": "RM1", "unique_name": "visit-1"})

    rooms = TwilioVideoRooms(
        account_sid="AC1",
        api_key_sid="SK1",
        api_key_secret=lambda: "s",
        client=httpx.Client(transport=httpx.MockTransport(answer)),
    )
    assert rooms.open_room(name="visit-1", max_people=2).id == "RM1"
    with pytest.raises(OutsideSystemError):
        TwilioVideoRooms(account_sid="AC1", api_key_sid="SK1", api_key_secret=lambda: "").open_room(
            name="x", max_people=2
        )
