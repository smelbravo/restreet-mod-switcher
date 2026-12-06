"""Independent room catalogue for the ReStreet P2P launcher tab."""

import argparse
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
from threading import Lock
from time import monotonic

MAX_BODY = 4096
MAX_ROOMS = 100
ROOM_TTL = 120
MODES = {"fives", "sixes", "futsal"}


class RoomError(ValueError):
    pass


def read_text(data, key, limit, required=True):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 for char in value):
        raise RoomError("Invalid " + key + ".")
    value = value.strip()
    if required and not value:
        raise RoomError("Missing " + key + ".")
    return value


def read_id(data, key):
    value = data.get(key)
    if type(value) is not int or not 0 <= value <= 2_147_483_647:
        raise RoomError("Invalid " + key + ".")
    return value


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)


@dataclass(frozen=True)
class Profile:
    id: str
    version: str
    name: str = field(compare=False)

    @classmethod
    def read(cls, data):
        if not isinstance(data, dict):
            raise RoomError("Select an installed game profile.")
        return cls(read_text(data, "id", 100).casefold(),
                   read_text(data, "version", 64),
                   read_text(data, "name", 64))

    def view(self):
        return {"id": self.id, "version": self.version, "name": self.name}


@dataclass
class Player:
    name: str
    team: int
    team_name: str
    seen: float


@dataclass
class Room:
    id: int
    host: str
    profile: Profile
    title: str
    mode: str
    stadium: int
    players: dict[str, Player]
    salt: bytes | None
    password: bytes | None

    def check_password(self, password):
        if self.salt is not None and not secrets.compare_digest(
            self.password, password_hash(password, self.salt)
        ):
            raise RoomError("Wrong password.")

    def view(self):
        return {
            "id": self.id, "host": self.players[self.host].name, "name": self.title,
            "profile": self.profile.view(), "mode": self.mode, "stadium": self.stadium,
            "players": [player.name for player in self.players.values()], "seats": 2,
            "teamNames": {player.name: player.team_name for player in self.players.values()},
            "teams": {player.name: player.team for player in self.players.values()},
            "private": self.salt is not None,
        }


class RoomCatalogue:
    def __init__(self, clock=monotonic):
        self.rooms = {}
        self.lock = Lock()
        self.clock = clock

    def expire(self, now):
        for room_id, room in list(self.rooms.items()):
            if now - room.players[room.host].seen >= ROOM_TTL:
                del self.rooms[room_id]
                continue
            for token, player in list(room.players.items()):
                if token != room.host and now - player.seen >= ROOM_TTL:
                    del room.players[token]

    def request(self, data):
        if not isinstance(data, dict):
            raise RoomError("Invalid room request.")
        token = read_text(data, "token", 64)
        if not re.fullmatch(r"[a-fA-F0-9]{64}", token):
            raise RoomError("Invalid session.")
        token = token.lower()
        player = read_text(data, "player", 32)
        profile = Profile.read(data.get("profile"))
        action = read_text(data, "action", 10)
        if action not in {"create", "check", "join", "leave", "list"}:
            raise RoomError("Unknown room action.")
        password = read_text(data, "password", 32, required=False)
        with self.lock:
            now = self.clock()
            self.expire(now)
            mine = next((room for room in self.rooms.values() if token in room.players), None)
            if mine and (action == "leave" or mine.profile != profile
                         or mine.players[token].name != player):
                if mine.host == token:
                    del self.rooms[mine.id]
                else:
                    del mine.players[token]
                mine = None
            if mine:
                mine.players[token].seen = now
            if action == "create":
                if mine:
                    raise RoomError("Leave your current room first.")
                if len(self.rooms) >= MAX_ROOMS:
                    raise RoomError("The room list is full. Try again shortly.")
                mode = read_text(data, "mode", 10)
                if mode not in MODES:
                    raise RoomError("Invalid match mode.")
                room_id = secrets.randbelow(2_147_483_647) + 1
                while room_id in self.rooms:
                    room_id = secrets.randbelow(2_147_483_647) + 1
                title = read_text(data, "title", 32, required=False) or player + "'s match"
                host = Player(player, read_id(data, "team"), read_text(data, "teamName", 64), now)
                salt = secrets.token_bytes(16) if password else None
                mine = Room(room_id, token, profile, title, mode, read_id(data, "stadium"),
                            {token: host}, salt, password_hash(password, salt) if salt else None)
                self.rooms[mine.id] = mine
            elif action in {"check", "join"}:
                room = self.rooms.get(read_id(data, "room"))
                if not room:
                    raise RoomError("That room has closed.")
                if room.profile != profile:
                    raise RoomError("Select the same game profile and mod version as the host.")
                if mine and mine is not room:
                    raise RoomError("Leave your current room first.")
                if token not in room.players:
                    if len(room.players) >= 2:
                        raise RoomError("That room is full.")
                    if any(member.name.casefold() == player.casefold()
                           for member in room.players.values()):
                        raise RoomError("Choose a player name different from the host.")
                    room.check_password(password)
                    if action == "join":
                        room.players[token] = Player(player, read_id(data, "team"),
                                                     read_text(data, "teamName", 64), now)
                        mine = room

            return {"rooms": [room.view() for room in self.rooms.values()
                              if room.profile == profile and room is not mine],
                    "myRoom": mine.view() if mine else None}


class RoomHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # The URL, request fields and player sessions belong to the launcher only.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def do_POST(self):
        if self.path != "/v1/p2p/rooms":
            self.reply(404, {"error": "Unknown endpoint."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                self.reply(413, {"error": "Invalid room request size."})
                return
            data = json.loads(self.rfile.read(length))
            self.reply(200, self.server.catalogue.request(data))
        except RoomError as error:
            self.reply(400, {"error": str(error)})
        except (ValueError, UnicodeError):
            self.reply(400, {"error": "Invalid room request."})

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=29815)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.bind, args.port), RoomHandler) as server:
        server.catalogue = RoomCatalogue()
        print(f"P2P room catalogue listening on {args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
