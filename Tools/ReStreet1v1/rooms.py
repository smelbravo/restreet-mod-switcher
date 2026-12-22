"""Independent room catalogue for the ReStreet P2P launcher tab."""

import argparse
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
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
class PlaytestRun:
    process: subprocess.Popen
    stop_file: Path
    ready_file: Path

    @property
    def status(self):
        code = self.process.poll()
        if code is None:
            if self.stop_file.exists():
                return "stopping"
            return "running" if self.ready_file.exists() else "starting"
        return "closed" if code == 0 or self.stop_file.exists() else "failed"

    def stop(self):
        if self.process.poll() is None:
            self.stop_file.touch(exist_ok=True)


class LocalPlaytest:
    def __init__(self, install, scratch):
        self.install = install
        self.scratch = scratch
        self.active = None

    def game_data(self, profile):
        if (profile.id, profile.version) == ("vanilla", "base"):
            game = self.install / "Game"
        else:
            try:
                settings = json.loads((self.install / "settings.json").read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                raise RoomError("Could not read the local installation's mod profiles.") from None
            entries = settings.get("ThunderstoreProfiles") if isinstance(settings, dict) else None
            for mod in entries if isinstance(entries, list) else ():
                if not isinstance(mod, dict):
                    continue
                profile_id = f"thunderstore:{mod.get('Author')}/{mod.get('Name')}".casefold()
                game_path = mod.get("GamePath")
                if (profile_id, mod.get("Version")) == (profile.id, profile.version) and isinstance(game_path, str) and game_path:
                    game = (self.install / game_path).resolve()
                    break
            else:
                raise RoomError("This profile and version are not installed on the test PC.")
        if not (game / "default.xex").is_file() or not (game / "data0.big").is_file():
            raise RoomError("The test PC is missing the selected profile's game files.")
        return game

    def start(self, room):
        if self.active and self.active.process.poll() is None:
            if self.active is room.playtest:
                return self.active
            raise RoomError("Another local test is already running.")
        game = self.game_data(room.profile)
        host = room.players[room.host]
        guest = next(player for token, player in room.players.items() if token != room.host)
        try:
            self.scratch.mkdir(parents=True, exist_ok=True)
            run = Path(tempfile.mkdtemp(prefix="room-", dir=self.scratch))
            stop = run / "stop"
            ready = run / "ready"
            probe = Path(__file__).with_name("probe.py")
            with (run / "probe.log").open("wb") as log:
                process = subprocess.Popen(
                    [sys.executable, "-B", str(probe), str(self.install), "--loopback-1v1",
                     "--game-data", str(game), "--scratch-dir", str(self.scratch),
                     "--launch-gap", "10", "--room-fixture", room.mode,
                     "--stadium", str(room.stadium), "--host-team", str(host.team),
                     "--guest-team", str(guest.team), "--stop-file", str(stop), "--ready-file", str(ready)],
                    env=dict(os.environ, TEMP=str(self.scratch), TMP=str(self.scratch)),
                    stdout=log, stderr=subprocess.STDOUT,
                )
        except OSError:
            raise RoomError("Could not start the local test.") from None
        self.active = PlaytestRun(process, stop, ready)
        print(f"Room {room.id} started a local test. Log: {run / 'probe.log'}", flush=True)
        return self.active

    def close(self):
        if self.active:
            self.active.stop()
            self.active.process.wait(timeout=45)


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
    playtest: PlaytestRun | None = None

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
    def __init__(self, clock=monotonic, playtest=None):
        self.rooms = {}
        self.lock = Lock()
        self.clock = clock
        self.playtest = playtest

    def remove_player(self, room, token):
        if room.playtest:
            room.playtest.stop()
        if room.host == token:
            del self.rooms[room.id]
        else:
            del room.players[token]

    def expire(self, now):
        for room in list(self.rooms.values()):
            if now - room.players[room.host].seen >= ROOM_TTL:
                self.remove_player(room, room.host)
                continue
            for token, player in list(room.players.items()):
                if token != room.host and now - player.seen >= ROOM_TTL:
                    self.remove_player(room, token)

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
        if action not in {"create", "check", "join", "leave", "list", "start"}:
            raise RoomError("Unknown room action.")
        password = read_text(data, "password", 32, required=False)
        with self.lock:
            now = self.clock()
            self.expire(now)
            mine = next((room for room in self.rooms.values() if token in room.players), None)
            if mine and (action == "leave" or mine.profile != profile
                         or mine.players[token].name != player):
                self.remove_player(mine, token)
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
                stadium = read_id(data, "stadium")
                if not stadium:
                    raise RoomError("Pick a stadium first.")
                mine = Room(room_id, token, profile, title, mode, stadium,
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

            elif action == "start":
                if self.playtest is None:
                    raise RoomError("Local game testing is disabled on this room service.")
                if not mine or mine.id != read_id(data, "room") or mine.host != token:
                    raise RoomError("Only the host can start the local game.")
                if len(mine.players) != 2:
                    raise RoomError("Wait for a second player.")
                mine.playtest = self.playtest.start(mine)

            my_room = mine.view() if mine else None
            if mine and self.playtest:
                status = mine.playtest.status if mine.playtest else "idle"
                my_room["localGame"] = {
                    "status": status, "canStart": mine.host == token and len(mine.players) == 2
                    and status in {"idle", "closed", "failed"},
                }
            return {"rooms": [room.view() for room in self.rooms.values()
                              if room.profile == profile and room is not mine],
                    "myRoom": my_room}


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
        if self.headers.get_content_type() != "application/json":
            self.reply(415, {"error": "Room requests must use JSON."})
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
    parser.add_argument("--playtest-install", type=Path, help="enable two-client local game tests with this installation")
    parser.add_argument("--scratch-dir", type=Path, help="directory for disposable game binaries, saves and logs")
    args = parser.parse_args()
    playtest = None
    if args.playtest_install:
        try:
            address = ipaddress.IPv4Address(args.bind)
        except ipaddress.AddressValueError:
            parser.error("--playtest-install requires a numeric IPv4 loopback bind")
        if not address.is_loopback or args.scratch_dir is None:
            parser.error("--playtest-install requires a loopback bind and --scratch-dir")
        install = args.playtest_install.resolve()
        if not (install / "Binaries" / "fifastreet.exe").is_file():
            parser.error("the test installation must contain Binaries/fifastreet.exe")
        playtest = LocalPlaytest(install, args.scratch_dir.resolve())
    elif args.scratch_dir:
        parser.error("--scratch-dir requires --playtest-install")
    with ThreadingHTTPServer((args.bind, args.port), RoomHandler) as server:
        server.catalogue = RoomCatalogue(playtest=playtest)
        print(f"P2P room catalogue listening on {args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if playtest:
                playtest.close()


if __name__ == "__main__":
    main()
