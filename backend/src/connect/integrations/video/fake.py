"""Video rooms on a developer's machine: rooms are kept in memory and a pass is a readable
string. Nothing leaves the machine."""

from __future__ import annotations

import hashlib
from threading import Lock

from connect.integrations.ports import OutsideSystemError, VideoRoom


class FakeVideoRooms:
    def __init__(self) -> None:
        self._lock = Lock()
        self.rooms: dict[str, VideoRoom] = {}
        self.closed: set[str] = set()

    def open_room(self, *, name: str, max_people: int) -> VideoRoom:
        if not name or max_people < 2:
            raise OutsideSystemError("a room needs a name and room for two")
        with self._lock:
            found = self.rooms.get(name)
            if found is None or found.id in self.closed:
                found = VideoRoom(
                    id=f"RM{hashlib.sha256(name.encode()).hexdigest()[:30]}", name=name
                )
                self.rooms[name] = found
                self.closed.discard(found.id)
            return found

    def join_pass(self, *, room: str, identity: str, minutes: int) -> str:
        if room not in self.rooms:
            raise OutsideSystemError("no such room")
        return f"fake-video-pass:{room}:{identity}:{minutes}"

    def close_room(self, room_id: str) -> None:
        with self._lock:
            self.closed.add(room_id)
