"""Run a local ReStreet transport probe with disposable player names and saves."""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field
import hashlib
import http.client
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import BaseRequestHandler, StreamRequestHandler, ThreadingTCPServer
from urllib.parse import urlsplit
import uuid

from mute_test_audio import keep_muted


SERVER_IP = "127.0.0.2"
CLIENT_PROXY_IP = "127.0.0.1"
PLAYERS = ("VpnProbeA", "VpnProbeB")
BUILD = "fifa-street-2012-v0.4.0"
# The installed client's local adapter sends this fixed probe. The response
# completes only the probe, even when the native gameplay service is absent.
BLAZE_PROBE_REQUEST = bytes.fromhex(
    "0015000900010000000000018e6a6401106c6f63616c5f70726f746f7479706500"
)
BLAZE_PROBE_REPLY = bytes.fromhex("0007000900010000100000018efba605010100")
TRANSPORT_PROBE = b"restreet-loopback-probe"
BLAZE_HEADER = struct.Struct(">6H")


def event(message):
    print(message, flush=True)


def tdf_tag(name, field_type):
    packed = 0
    for char in name.ljust(4):
        packed = (packed << 6) | (ord(char) - ord(" "))
    return packed.to_bytes(3, "big") + bytes([field_type])


def tdf_uint(value):
    first = value & 0x3F
    value >>= 6
    encoded = bytearray([first | (0x80 if value else 0)])
    while value:
        digit = value & 0x7F
        value >>= 7
        encoded.append(digit | (0x80 if value else 0))
    return bytes(encoded)


def read_tdf_uint(data, start):
    if start >= len(data) or data[start] & 0x40:
        raise ValueError("invalid unsigned TDF integer")
    cursor = start + 1
    value = data[start] & 0x3F
    more = data[start] & 0x80
    shift = 6
    while more:
        if cursor >= len(data) or shift >= 64:
            raise ValueError("truncated or oversized TDF integer")
        digit = data[cursor]
        value |= (digit & 0x7F) << shift
        more = digit & 0x80
        cursor += 1
        shift += 7
    if value >= (1 << 64):
        raise ValueError("TDF integer overflow")
    return value, cursor


def xbox_request(data):
    expected = {tdf_tag("GTAG", 1): "name", tdf_tag("MAIL", 1): "email",
                tdf_tag("XUID", 0): "xuid"}
    fields = {}
    cursor = 0
    while cursor < len(data):
        name = expected.get(data[cursor:cursor + 4])
        if name is None or name in fields:
            raise ValueError("unexpected xboxLogin field")
        value, cursor = read_tdf_uint(data, cursor + 4)
        if name == "xuid":
            fields[name] = value
        else:
            end = cursor + value
            if not 1 <= value <= 128 or end > len(data) or data[end - 1] != 0:
                raise ValueError("invalid xboxLogin string")
            fields[name] = data[cursor:end - 1]
            cursor = end
    return fields


def tdf_int(name, value):
    return tdf_tag(name, 0) + tdf_uint(value)


def tdf_string(name, value):
    text = value.encode("ascii") + b"\0"
    return tdf_tag(name, 1) + tdf_uint(len(text)) + text


def tdf_group(name, *members):
    return tdf_tag(name, 3) + b"".join(members) + b"\0"


def tdf_list(name, item_type, items):
    return tdf_tag(name, 4) + bytes([item_type]) + tdf_uint(len(items)) + b"".join(items)


def tdf_blob(name, data):
    return tdf_tag(name, 2) + tdf_uint(len(data)) + data


def tdf_name(header):
    key = int.from_bytes(header[:3], "big")
    return "".join(chr(((key >> shift) & 63) + 32) for shift in (18, 12, 6, 0)).rstrip()


def tdf_fields(data, cursor=0, depth=0):
    fields = {}
    while cursor < len(data):
        if depth and data[cursor] == 0:
            return fields, cursor + 1
        if cursor + 4 > len(data):
            raise ValueError(f"truncated TDF field at {cursor}")
        tag = data[cursor:cursor + 4]
        name = tdf_name(tag)
        start = cursor + 4
        try:
            cursor = tdf_value_end(data, start, tag[3], depth, name)
        except ValueError as error:
            raise ValueError(f"{name} type={tag[3]} at {start}: {error}") from error
        fields[name] = (tag[3], data[start:cursor])
    if depth:
        raise ValueError("unterminated TDF group")
    return fields, cursor


def tdf_value_end(data, cursor, field_type, depth, name=""):
    if depth >= 8 or cursor >= len(data):
        raise ValueError("excessive nesting or missing value")
    if field_type == 0:
        if data[cursor] & 0x40:
            # Signed integers have the same length encoding as unsigned ones.
            return read_tdf_uint(bytes([data[cursor] & ~0x40]) + data[cursor + 1:cursor + 10], 0)[1] + cursor
        return read_tdf_uint(data, cursor)[1]
    if field_type in (1, 2):
        size, start = read_tdf_uint(data, cursor)
        end = start + size
        if end > len(data) or (field_type == 1 and (size == 0 or data[end - 1] != 0)):
            raise ValueError("invalid string or blob length")
        return end
    if field_type == 3:
        return tdf_fields(data, cursor, depth + 1)[1]
    if field_type in (4, 5):
        types_end = cursor + (1 if field_type == 4 else 2)
        item_types = data[cursor:types_end]
        count, cursor = read_tdf_uint(data, types_end)
        if count > 128:
            raise ValueError("fixture collection exceeds 128 entries")
        for _ in range(count):
            for item_type in item_types:
                # HNET uses the legacy group-list representation of address unions.
                if name == "HNET" and item_type == 3:
                    cursor += 1
                cursor = tdf_value_end(data, cursor, item_type, depth + 1)
        return cursor
    if field_type == 6:
        if data[cursor] == 0x7F:
            return cursor + 1
        if data[cursor + 1:cursor + 5] != tdf_tag("VALU", 3):
            raise ValueError("expected a network address union")
        return tdf_value_end(data, cursor + 5, 3, depth + 1)
    if field_type in (8, 9):
        for _ in range(field_type - 6):
            cursor = read_tdf_uint(data, cursor)[1]
        return cursor
    raise ValueError("unsupported fixture field")


def tdf_copy(fields, source, target=None):
    if source not in fields:
        return b""
    kind, value = fields[source]
    return tdf_tag(target or source, kind) + value


def empty_config():
    return tdf_tag("CONF", 5) + bytes([1, 1, 0])


def blaze_reply(request, payload):
    return BLAZE_HEADER.pack(len(payload), request[1], request[2], 0, 0x1000, request[5]) + payload


def blaze_notification(component, command, payload):
    return BLAZE_HEADER.pack(len(payload), component, command, 0, 0x2000, 0) + payload


def redirector_reply(request, port, server_ip=CLIENT_PROXY_IP):
    # ServerInstanceInfo: ADDR is a union with an IPv4 VALU group.
    address = tdf_tag("ADDR", 6) + b"\0" + tdf_group(
        "VALU", tdf_int("IP", int(IPv4Address(server_ip))),
        tdf_int("PORT", port),
    )
    return blaze_reply(request, address + tdf_int("SECU", 0) + tdf_int("XDNS", 0))


def preauth_reply(request):
    """Local configuration experiment. Account and session RPCs are unimplemented."""
    config = tdf_group("CONF", empty_config())
    qos = tdf_group(
        "QOSS",
        tdf_group("BWPS", tdf_string("PSA", CLIENT_PROXY_IP), tdf_int("PSP", 29812),
                  tdf_string("SNA", "local")),
        tdf_int("LNP", 0), tdf_tag("LTPS", 5) + bytes([1, 3, 0]),
        tdf_int("SVID", 0x4541097B),
    )
    components = tdf_tag("CIDS", 4) + bytes([0, 2, 1, 9])
    payload = b"".join((
        tdf_int("ANON", 0), tdf_string("ASRC", "0"), components,
        tdf_string("CNGN", ""), config, tdf_string("INST", "restreet-local"),
        tdf_int("MINR", 0), tdf_string("NASP", "xbox"), tdf_string("PILD", ""),
        tdf_string("PLAT", "xbox360"), tdf_string("PTAG", ""), qos,
        tdf_string("RSRC", "0"), tdf_string("SVER", "ReStreet loopback diagnostics"),
    ))
    return blaze_reply(request, payload)


def xbox_login_reply(request, player, xuid, session_key):
    """Issue a session on this test listener for a provisioned probe identity."""
    player_id = PLAYERS.index(player) + 1
    now = int(time.time())
    persona = tdf_group(
        "PDTL",
        tdf_string("DSNM", player), tdf_int("LAST", now), tdf_int("PID", player_id),
        tdf_int("STAS", 2), tdf_int("XREF", xuid), tdf_int("XTYP", 1),
    )
    session = tdf_group(
        "SESS",
        tdf_int("BUID", player_id), tdf_int("FRST", 0), tdf_string("KEY", session_key),
        tdf_int("LLOG", now), tdf_string("MAIL", ""), persona, tdf_int("UID", player_id),
    )
    payload = b"".join((
        tdf_int("AGUP", 0), tdf_string("LDHT", ""), tdf_int("NTOS", 0),
        tdf_string("PRIV", ""), session, tdf_int("SPAM", 0),
        tdf_string("THST", ""), tdf_string("TSUI", ""), tdf_string("TURI", ""),
    ))
    return blaze_reply(request, payload)


def telemetry_config():
    return b"".join((
        tdf_string("ADRS", CLIENT_PROXY_IP), tdf_int("ANON", 0),
        tdf_string("DISA", ""), tdf_string("FILT", ""),
        tdf_int("LOC", int.from_bytes(b"enUS", "big")), tdf_string("NOOK", ""),
        tdf_int("PORT", 0), tdf_int("SDLY", 0), tdf_string("SESS", ""),
        tdf_string("SKEY", ""), tdf_int("SPCT", 0), tdf_string("STIM", ""),
    ))


def account_reply(request, player):
    player_id = PLAYERS.index(player) + 1
    payload = b"".join((
        tdf_int("AMU", 0), tdf_string("ASRC", "0"), tdf_string("CO", "PT"),
        tdf_string("DOB", ""), tdf_string("DTCR", ""), tdf_int("GOPT", 0),
        tdf_string("LATH", ""), tdf_string("LN", "en"),
        tdf_string("MAIL", ""), tdf_string("PML", ""),
        tdf_int("RC", 1), tdf_int("STAS", 1), tdf_int("STAT", 3),
        tdf_string("TOSV", ""), tdf_int("TPOT", 0), tdf_int("UDU", 0),
        tdf_int("UID", player_id),
    ))
    return blaze_reply(request, payload)


@dataclass
class RoomGame:
    request: dict
    host_connection: object
    host_xuid: int
    finalized: dict | None = None
    guest_connection: object | None = None
    connection_reports: dict = field(default_factory=dict)
    guest_join_completed: bool = False
    state: int = 1


def host_network_address(source):
    kind, addresses = source.get("HNET", (None, b""))
    if kind != 4 or not addresses:
        return b""
    count, start = read_tdf_uint(addresses, 1)
    if not count or start >= len(addresses) or addresses[start] == 0x7F:
        return b""
    if addresses[0] == 6:
        end = tdf_value_end(addresses, start, 6, 1)
        return tdf_tag("PNET", 6) + addresses[start:end]
    if addresses[0] == 3:
        end = tdf_value_end(addresses, start + 1, 3, 1)
        return tdf_tag("PNET", 6) + addresses[start:start + 1] + tdf_tag("VALU", 3) + addresses[start + 1:end]
    return b""


def roster_player(player, xuid, source, guest=False):
    player_id = PLAYERS.index(player) + 1
    network = (tdf_copy(source, "PNET") if guest else host_network_address(source))
    network = network or tdf_tag("PNET", 6) + b"\x7f"
    return b"".join((
        tdf_blob("BLOB", b""), tdf_int("EXID", xuid), tdf_int("GID", 1),
        tdf_int("LOC", int.from_bytes(b"enUS", "big")), tdf_string("NAME", player),
        tdf_copy(source, "ATTR" if guest else "PATT", "PATT"), tdf_int("PID", player_id),
        network, tdf_int("SID", int(guest)), tdf_copy(source, "SLOT"),
        tdf_int("STAT", 2 if guest else 4), tdf_copy(source, "TIDX"),
        tdf_int("TIME", int(time.time())), tdf_int("UID", player_id), b"\0",
    ))


def friend_game_setup(room_game, guest_roster=None):
    game = room_game.request
    game_id = 1
    host_id = 1
    host_info = (tdf_int("HPID", host_id), tdf_int("HSLT", 0))
    local_host = tdf_group("THST", *host_info)
    version = game.get("VSTR", (1, b""))[1]
    version_start = read_tdf_uint(version, 0)[1] if version else 0
    version_hash = 2166136261
    for byte in version[version_start:-1]:
        version_hash = ((version_hash * 16777619) ^ byte) & 0xFFFFFFFFFFFFFFFF
    game_data = tdf_group(
        "GAME", tdf_list("ADMN", 0, [tdf_uint(host_id)]), tdf_copy(game, "ATTR"),
        tdf_copy(game, "PCAP", "CAP"), tdf_copy(game, "CRIT"), tdf_int("GID", game_id),
        tdf_copy(game, "GNAM"), tdf_int("GPVH", version_hash), tdf_copy(game, "GSET"),
        tdf_int("GSID", game_id), tdf_int("GSTA", 130 if guest_roster else 1), tdf_copy(game, "GTYP"),
        tdf_copy(game, "GURL"), tdf_copy(game, "HNET"), tdf_int("HSES", host_id),
        tdf_copy(game, "IGNO"), tdf_copy(game, "MATR"), tdf_copy(game, "PMAX", "MCAP"),
        tdf_copy(game, "NRES"), tdf_copy(game, "NTOP"), tdf_copy(game, "PGID"),
        tdf_copy(game, "PGSC", "PGSR"), tdf_group("PHST", *host_info), tdf_copy(game, "PRES"),
        tdf_copy(game, "GCTR", "PSAS"), tdf_copy(game, "QCAP"), tdf_int("SEED", 1),
        tdf_copy(game, "TCAP"), local_host, tdf_copy(game, "TIDS"),
        tdf_string("UUID", "75fb7e99-06d2-4c92-aa6a-02e2e0fe9821"),
        tdf_copy(game, "VOIP"), tdf_copy(game, "VSTR"),
        tdf_copy(room_game.finalized or {}, "XNNC") or tdf_blob("XNNC", b""),
        tdf_copy(room_game.finalized or {}, "XSES") or tdf_blob("XSES", b""),
    )
    roster = [roster_player(PLAYERS[0], room_game.host_xuid, game)]
    if guest_roster:
        roster.append(guest_roster)
    reason = tdf_tag("REAS", 6) + b"\0" + tdf_group("VALU", tdf_int("DCTX", int(bool(guest_roster))))
    return game_data + tdf_list("PROS", 3, roster) + tdf_list("QUEU", 3, []) + reason


def postauth_reply(request, player):
    # Point optional services at loopback and leave them disabled in this fixture.
    player_id = PLAYERS.index(player) + 1
    payload = b"".join((
        tdf_group("PSS", tdf_string("ADRS", CLIENT_PROXY_IP), tdf_tag("CSIG", 2) + b"\0",
                  tdf_string("PJID", "0"), tdf_int("PORT", 0), tdf_int("RPRT", 0), tdf_int("TIID", 0)),
        tdf_group("TELE", telemetry_config()),
        tdf_group("TICK", tdf_string("ADRS", CLIENT_PROXY_IP), tdf_int("PORT", 0),
                  tdf_string("SKEY", "")),
        tdf_group("UROP", tdf_int("TMOP", 0), tdf_int("UID", player_id)),
    ))
    return blaze_reply(request, payload)


def user_session_notifications(player, xuid):
    player_id = PLAYERS.index(player) + 1
    identity = tdf_group(
        "USER", tdf_int("AID", player_id), tdf_int("ALOC", int.from_bytes(b"enUS", "big")),
        tdf_tag("EXBB", 2) + b"\0", tdf_int("EXID", xuid), tdf_int("ID", player_id),
        tdf_string("NAME", player),
    )
    data = tdf_group(
        "DATA", tdf_tag("ADDR", 6) + b"\x7f", tdf_string("BPS", "local"),
        tdf_tag("CMAP", 5) + b"\0\0\0", tdf_string("CTY", ""),
        tdf_tag("DMAP", 5) + b"\0\0\0", tdf_int("HWFG", 0),
        tdf_tag("PSLM", 4) + b"\0\0",
        tdf_group("QDAT", tdf_int("DBPS", 0), tdf_int("NATT", 0), tdf_int("UBPS", 0)),
        tdf_int("UATT", 0),
    )
    notifications = (
        (2, data + identity),
        (5, tdf_int("FLGS", 3) + tdf_int("ID", player_id)),
        (1, data + tdf_int("USID", player_id)),
    )
    return b"".join(
        BLAZE_HEADER.pack(len(payload), 0x7802, command, 0, 0x2000, 0) + payload
        for command, payload in notifications
    )


def online_menu_replies():
    empty_group_list = b"\x03\x00"
    clubs_settings = b"".join((
        tdf_tag("AWST", 4) + empty_group_list, tdf_int("CLDS", 0),
        tdf_tag("DMNS", 4) + empty_group_list, tdf_int("MXEV", 0),
        tdf_int("MXRV", 0), tdf_int("PUHR", 0), tdf_tag("REST", 4) + empty_group_list,
        tdf_int("SOVR", 0), tdf_int("STRT", 0),
    ))
    ticker_setting = tdf_string("ID", "O_TKfilter") + b"\0"
    ticker_group = (tdf_string("ID", "O_SG_TCKR") + tdf_tag("LSET", 4)
                    + b"\x01\x01\x0bO_TKfilter\0" + b"\0")
    return {
        (7, 3): ("Stats.getStatGroupList", tdf_tag("GRPS", 4) + empty_group_list),
        (7, 15): ("Stats.getKeyScopesMap", tdf_tag("KSIT", 5) + b"\x01\x03\x00"),
        (9, 12): ("Util.userSettingsLoadAll", tdf_tag("SMAP", 5) + b"\x01\x01\x00"),
        (10, 1): ("CensusData.subscribeToCensusData", b""),
        (10, 2): ("CensusData.unsubscribeFromCensusData", b""),
        (11, 1200): ("Clubs.getClubs", tdf_tag("CLST", 4) + empty_group_list + tdf_int("CTCT", 0)),
        (11, 2600): ("Clubs.getClubsComponentSettings", clubs_settings),
        (11, 2700): ("Clubs.getClubMembershipForUsers", tdf_tag("MMAP", 5) + b"\x00\x03\x00"),
        (13, 4): ("League.getLeaguesByUser", b""),
        (15, 2): ("Messaging.fetchMessages", tdf_int("MCNT", 0)),
        (21, 10): ("Rooms.selectViewUpdates", b""),
        (21, 11): ("Rooms.selectCategoryUpdates", b""),
        (21, 150): ("Rooms.toggleJoinedRoomNotifications", b""),
        (2249, 1): ("OSDKSettings.fetchSettings",
                    tdf_tag("LSIN", 4) + empty_group_list + tdf_tag("LSST", 4) + b"\x03\x01" + ticker_setting),
        (2249, 2): ("OSDKSettings.fetchSettingsGroups", tdf_tag("LGRP", 4) + b"\x03\x01" + ticker_group),
        (2268, 3): ("component 2268, command 3 (empty response experiment)", b""),
    }


class HttpProbe(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = urlsplit(self.path).path
        event(f"29812 GET {path}")
        if path == "/v1/online":
            self.send_json(200, {"online": len(PLAYERS), "players": [
                {"name": player, "state": "online"} for player in PLAYERS
            ]})
        elif path == "/probe":
            self.send_json(200, {"probe": True})
        else:
            self.send_json(501, {"error": "unimplemented"})

    def do_POST(self):
        path = urlsplit(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= 64 * 1024:
            self.send_error(413)
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except ValueError:
            payload = {}
        action = payload.get("action") if isinstance(payload, dict) else None
        player = payload.get("me") if isinstance(payload, dict) else None
        label = player if player in PLAYERS else "unknown"
        origin = "fixture" if self.headers.get("X-Probe-Caller") == "fixture" else "client"
        if self.server.players_by_ip:
            expected = self.server.players_by_ip.get(self.client_address[0])
            local_fixture = origin == "fixture" and expected == PLAYERS[0] and path == "/v1/rooms"
            if not local_fixture and player != expected:
                self.send_json(403, {"error": "test player does not match VPN address"})
                return
        request = (origin, path, label, repr(action))
        with self.server.room_lock:
            if request not in self.server.seen_requests:
                self.server.seen_requests.add(request)
                event(f"29812 {origin} POST {path} player={label} action={action!r}")
        if path == "/v1/friends" and (self.server.invite_test or action == "list"):
            with self.server.room_lock:
                status, result = self.friend_response(label, action, payload)
            self.send_json(status, result)
            return
        if path == "/v1/rooms" and self.server.fixture:
            with self.server.room_lock:
                status, result = self.room_response(player, action, payload)
            self.send_json(status, result)
            return
        self.send_json(501, {"error": "unimplemented"})

    def friend_response(self, player, action, payload):
        empty = {"ok": True, "text": "M|ok", "friends": [], "requests": [], "pending": [], "invites": []}
        if not self.server.invite_test:
            return 200, empty
        if player not in PLAYERS:
            return 403, {"error": "unknown test player"}
        xuid = payload.get("xuid")
        other = PLAYERS[1 - PLAYERS.index(player)]
        friend_xuid = self.server.friend_xuids.get(other)
        invite = self.server.game_invite
        if action == "list":
            records = ["M|ok"]
            # The guest's client caches the host identity before it accepts an invite.
            if friend_xuid and (player == PLAYERS[1] or self.server.host_pre_game):
                empty["friends"].append({"name": other, "online": True, "xuid": friend_xuid})
                records.append(f"F|{other}|1|{friend_xuid}")
            if invite and player == PLAYERS[1] and player in self.server.online_clients:
                empty["invites"].append(invite)
                records.append(f"I|{invite['name']}|{invite['xuid']}|{invite['xsinfo']}")
            empty["text"] = "\n".join(records)
            return 200, empty
        if (action == "invite" and player == PLAYERS[0] and payload.get("other") == other
                and self.server.host_pre_game):
            session_info = payload.get("xsinfo")
            if (not isinstance(session_info, str) or not 1 <= len(session_info) <= 2048
                    or not session_info.isascii() or not session_info.isprintable()):
                event("29812 friend invite arrived without the host session information")
                return 422, {"error": "missing test session"}
            self.server.game_invite = {
                "from": player, "name": player, "xuid": self.server.friend_xuids[player],
                "xsinfo": session_info,
            }
            event(f"29812 native invite from {player} to {other} stored ({len(session_info)} characters)")
            return 200, {"ok": True, "text": "M|ok\nX|ok"}
        if action == "accept" and invite and player == PLAYERS[1] and payload.get("other") == other:
            self.server.game_invite = None
            self.server.invite_accepted = True
            event(f"29812 native invite accepted by {player}")
            return 200, {"ok": True, "text": "M|ok\nX|ok", "invite": invite}
        if action == "whois" and isinstance(xuid, str) and friend_xuid and xuid.casefold() == friend_xuid.casefold():
            return 200, {"ok": True, "text": f"M|ok\nX|{other}", "name": other}
        return 501, {"error": "unimplemented test friend action"}

    def room_response(self, player, action, payload):
        room = self.server.room
        if action == "create" and player == PLAYERS[0] and not room:
            room = {
                "id": 1, "host": player, "players": [player], "seats": 2,
                "name": "Loopback fixture", "mode": payload["mode"],
                "stadium": payload.get("stadium", 1047), "stadium_name": "Loopback",
                "teams": {player: payload.get("team", 0)},
                "private": True, "joined": False,
            }
            self.server.room = room
        elif action == "join" and player == PLAYERS[1] and room and payload.get("room") == room["id"]:
            if player not in room["players"]:
                room["players"].append(player)
                room["teams"][player] = payload.get("team", 0)
        elif action == "joined" and room and player in room["players"]:
            self.server.joined_clients.add(player)
        elif action == "invites":
            return 200, {"invites": []}
        elif action == "list":
            return 200, {"rooms": [room] if room else []}
        elif action != "current":
            return 501, {"error": "unimplemented"}
        if room and player in room["players"]:
            return 200, {"room": {**room, "players": list(room["players"]), "teams": dict(room["teams"]),
                                  "joined": player in self.server.joined_clients}}
        return 200, {"room": None}

    def send_json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class BlazeProbe(BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        event("29813 TCP accepted")
        try:
            data = self.request.recv(4096)
            while data and (len(data) < BLAZE_HEADER.size or any(
                expected.startswith(data) and len(data) < len(expected)
                for expected in (TRANSPORT_PROBE, BLAZE_PROBE_REQUEST)
            )):
                chunk = self.request.recv(4096)
                if not chunk:
                    break
                data += chunk
            if self.server.game_port and len(data) >= BLAZE_HEADER.size:
                length, component, command, error, flags, sequence = BLAZE_HEADER.unpack_from(data)
                if (component, command, error, flags) == (5, 1, 0, 0) and length <= 4096:
                    while len(data) < BLAZE_HEADER.size + length:
                        chunk = self.request.recv(BLAZE_HEADER.size + length - len(data))
                        if not chunk:
                            break
                        data += chunk
                    if len(data) == BLAZE_HEADER.size + length:
                        header = (length, component, command, error, flags, sequence)
                        game_ip, game_port = self.server.game_ip, self.server.game_port
                        if self.server.guest_endpoint and self.client_address[0] == self.server.guest_endpoint[0]:
                            _, game_ip, game_port = self.server.guest_endpoint
                        self.request.sendall(redirector_reply(header, game_port, game_ip))
                        event(f"29813 getServerInstance answered: {game_ip}:{game_port}")
                        return
        except TimeoutError:
            event("29813 no client bytes within 3 s")
            return
        if data == TRANSPORT_PROBE:
            self.request.sendall(data)
            event("29813 synthetic echo")
        elif data == BLAZE_PROBE_REQUEST:
            self.request.sendall(BLAZE_PROBE_REPLY)
            event("29813 native diagnostic probe answered; no gameplay session")
        elif not data:
            event("29813 client closed without data")
        else:
            fingerprint = hashlib.sha256(data).hexdigest()
            tls_record = len(data) >= 5 and data[0] == 22 and data[1] == 3
            ssl2_hello = (len(data) >= 11 and data[0] & 0x80 and data[2] == 1
                          and (int.from_bytes(data[:2], "big") & 0x7FFF) == len(data) - 2)
            event(f"29813 native connection: {len(data)} bytes, prefix={data[:12].hex()}, "
                  f"TLS record={tls_record}, SSLv2-style hello={bool(ssl2_hello)}, SHA256={fingerprint}")


class TestPeerAccess:
    players_by_ip = None

    def verify_request(self, request, client_address):
        return not self.players_by_ip or client_address[0] in self.players_by_ip


class TcpProbeServer(TestPeerAccess, ThreadingTCPServer):
    daemon_threads = True


class HttpProbeServer(TestPeerAccess, ThreadingHTTPServer):
    pass


class SessionProbe(StreamRequestHandler):
    def setup(self):
        super().setup()
        self.write_lock = threading.Lock()

    def send_frame(self, *frames):
        with self.write_lock:
            self.wfile.write(b"".join(frames))

    def join_game(self, header, payload, xuid):
        fields, _ = tdf_fields(payload)
        event(f"Blaze session listener: JoinGame fields={sorted(fields)}")
        http = self.server.http
        with http.room_lock:
            game = http.room_game
            if not game or not game.finalized or not http.invite_accepted:
                raise ValueError("test invitation has not been accepted")
            if fields.get("GID") != (0, tdf_uint(1)):
                user_type, user_data = fields.get("USER", (None, b""))
                target = tdf_fields(user_data, depth=1)[0] if user_type == 3 else {}
                if target.get("EXID") != (0, tdf_uint(game.host_xuid)) and target.get("ID") != (0, tdf_uint(1)):
                    raise ValueError(f"JoinGame did not identify the test game or its host (USER fields={sorted(target)})")
            guest = roster_player(PLAYERS[1], xuid, fields, guest=True)
            setup = friend_game_setup(game, guest)
            game.guest_connection = self
        self.send_frame(blaze_reply(header, tdf_int("GID", 1) + tdf_int("JGS", 0)),
                        blaze_notification(4, 20, setup))
        joining = tdf_int("GID", 1) + tdf_tag("PDAT", 3) + guest
        game.host_connection.send_frame(blaze_notification(4, 21, joining))
        event("Blaze session listener: accepted guest into the host's game; connection still unverified")

    def mesh_update(self, header, payload, player):
        fields, _ = tdf_fields(payload)
        target_kind, target_data = fields.get("TARG", (None, b""))
        if fields.get("GID") != (0, tdf_uint(1)) or target_kind != 4 or not target_data.startswith(b"\3"):
            raise ValueError("expected a target list for the test game")
        count, cursor = read_tdf_uint(target_data, 1)
        reports = {}
        for _ in range(count):
            target, cursor = tdf_fields(target_data, cursor, depth=1)
            if any(target.get(tag, (None,))[0] != 0 for tag in ("PID", "STAT")):
                raise ValueError("target is missing PID or STAT")
            pid = read_tdf_uint(target["PID"][1], 0)[0]
            status = read_tdf_uint(target["STAT"][1], 0)[0]
            reports[pid] = status
        reporter = PLAYERS.index(player) + 1
        http = self.server.http
        complete = False
        with http.room_lock:
            game = http.room_game
            if not game or self not in (game.host_connection, game.guest_connection):
                raise ValueError("sender is outside the test game")
            game.connection_reports.update({(reporter, pid): status for pid, status in reports.items()})
            if game.guest_connection and not game.guest_join_completed and all(
                game.connection_reports.get(pair) == 2 for pair in ((1, 2), (2, 1))
            ):
                game.guest_join_completed = complete = True
                http.joined_clients.add(PLAYERS[0])
        event(f"Blaze session listener: UpdateMeshConnection from {player}, target statuses={reports}")
        self.send_frame(blaze_reply(header, b""))
        if complete:
            joined = blaze_notification(4, 30, tdf_int("GID", 1) + tdf_int("PID", 2))
            game.host_connection.send_frame(joined)
            game.guest_connection.send_frame(joined)
            http.peer_connection_confirmed.set()
            if http.ready_file:
                http.ready_file.touch()
            event("Blaze session listener: both clients confirmed the peer connection; join completed")

    def set_match_attributes(self, header, payload, player):
        fields, _ = tdf_fields(payload)
        command = header[2]
        attr_type, attributes = fields.get("ATTR", (None, b""))
        player_id = PLAYERS.index(player) + 1
        if fields.get("GID") != (0, tdf_uint(1)) or attr_type != 5 or not attributes.startswith(b"\1\1"):
            raise ValueError("expected string attributes for the test game")
        if command == 7 and player_id != 1:
            raise ValueError("only the host can change game attributes")
        if command == 8 and fields.get("PID") != (0, tdf_uint(player_id)):
            raise ValueError("player attributes must target the local player")
        http = self.server.http
        with http.room_lock:
            game = http.room_game
            if not game or self not in (game.host_connection, game.guest_connection):
                raise ValueError("sender is outside the test game")
            players = (game.host_connection, game.guest_connection)
        note_data = tdf_copy(fields, "ATTR") + tdf_int("GID", 1)
        if command == 8:
            note_data += tdf_int("PID", player_id)
        notification = blaze_notification(4, 80 if command == 7 else 90, note_data)
        self.send_frame(blaze_reply(header, b""), notification)
        for connection in players:
            if connection and connection is not self:
                connection.send_frame(notification)
        event(f"Blaze session listener: relayed {'game' if command == 7 else 'player'} attributes from {player}")

    def advance_game(self, header, payload):
        fields, _ = tdf_fields(payload)
        state_type, state_bytes = fields.get("GSTA", (None, b""))
        if fields.get("GID") != (0, tdf_uint(1)) or state_type != 0:
            raise ValueError("expected the next state for the test game")
        state = read_tdf_uint(state_bytes, 0)[0]
        http = self.server.http
        with http.room_lock:
            game = http.room_game
            if not game or self is not game.host_connection:
                raise ValueError("only the host can advance the test game")
            if state != game.state and (not game.guest_join_completed or (game.state, state) not in ((130, 131), (131, 4))):
                raise ValueError(f"unsupported transition {game.state} to {state}")
            changed = state != game.state
            game.state = state
            guest = game.guest_connection
        notification = blaze_notification(4, 100, tdf_int("GID", 1) + tdf_int("GSTA", state)) if changed else b""
        self.send_frame(blaze_reply(header, b""), notification)
        if changed and guest:
            guest.send_frame(notification)
        event(f"Blaze session listener: host requested state {state}")

    def remove_player(self, header, payload, player):
        fields, _ = tdf_fields(payload)
        id_type, id_bytes = fields.get("PID", (None, b""))
        reason_type, reason_bytes = fields.get("REAS", (None, b""))
        if fields.get("GID") != (0, tdf_uint(1)) or id_type != 0 or reason_type != 0:
            raise ValueError("expected a player and removal reason for the test game")
        target = read_tdf_uint(id_bytes, 0)[0]
        reason = read_tdf_uint(reason_bytes, 0)[0]
        if target not in (1, 2) or (target == 1 and player != PLAYERS[0]):
            raise ValueError("the sender cannot remove that player")
        http = self.server.http
        with http.room_lock:
            game = http.room_game
            if not game or self not in (game.host_connection, game.guest_connection):
                raise ValueError("sender is outside the test game")
            players = (game.host_connection, game.guest_connection)
            http.game_invite = None
            http.invite_accepted = False
            if target == 1:
                http.room_game = None
                http.host_pre_game = False
                http.joined_clients.clear()
            else:
                game.guest_connection = None
                game.guest_join_completed = False
                game.connection_reports.clear()
                http.joined_clients.discard(PLAYERS[1])
        note_data = tdf_copy(fields, "CNTX") + tdf_int("GID", 1) + tdf_int("PID", target) + tdf_int("REAS", reason)
        notification = blaze_notification(4, 40, note_data)
        self.send_frame(blaze_reply(header, b""), notification)
        for connection in players:
            if connection and connection is not self:
                connection.send_frame(notification)
        event(f"Blaze session listener: {player} removed player {target}, reason={reason}")

    def handle(self):
        self.request.settimeout(60)
        player = None
        xuid = None
        hosted_game = False
        menu_replies = online_menu_replies()
        event("Blaze session listener: client connected")
        try:
            while len(data := self.rfile.read(BLAZE_HEADER.size)) == BLAZE_HEADER.size:
                header = BLAZE_HEADER.unpack(data)
                length, component, command, error, flags, _ = header
                payload = self.rfile.read(length) if length <= 16 * 1024 else b""
                if len(payload) != length:
                    event("Blaze session listener: invalid or incomplete frame")
                    return
                event(f"Blaze session listener: payload={length}, component={component}, "
                      f"command={command}, flags={flags:#06x}")
                if self.server.preauth and (component, command, error, flags) == (9, 7, 0, 0):
                    self.send_frame(preauth_reply(header))
                    event("Blaze session listener: experimental preAuth configuration sent")
                elif self.server.preauth and (component, command, error, flags) == (9, 2, 0, 0):
                    self.send_frame(blaze_reply(header, tdf_int("STIM", int(time.time()))))
                    event("Blaze session listener: ping answered")
                elif self.server.preauth and (component, command, error, flags) == (9, 1, 0, 0):
                    config_id = payload[5:-1]
                    if (not payload.startswith(tdf_tag("CFID", 1)) or len(payload) < 6
                            or not payload.endswith(b"\0") or payload[4] != len(config_id) + 1
                            or not config_id.replace(b"_", b"").replace(b"-", b"").isalnum()):
                        event("Blaze session listener: unrecognized config request")
                        return
                    self.send_frame(blaze_reply(header, empty_config()))
                    event(f"Blaze session listener: empty map sent for config {config_id.decode('ascii')}")
                elif self.server.preauth and (component, command, error, flags) == (0x7802, 0x14, 0, 0):
                    self.send_frame(blaze_reply(header, b""))
                    event("Blaze session listener: UpdateNetworkInfo acknowledged in the test session")
                elif (component, command, error, flags) == (1, 0xAA, 0, 0):
                    try:
                        fields = xbox_request(payload)
                    except ValueError as error:
                        event(f"Blaze session listener: {error}")
                        return
                    label = next((player for player in PLAYERS if fields.get("name") == player.encode()), None)
                    event(f"Blaze session listener: xboxLogin from {label or 'unrecognized profile'}, "
                          f"fields={sorted(fields)}, email empty={not fields.get('email')}, "
                          f"XUID present={bool(fields.get('xuid'))}")
                    if (not self.server.xbox_login or label is None or set(fields) != {"name", "email", "xuid"}
                            or fields["email"] or not fields["xuid"]):
                        return
                    if self.server.players_by_ip and self.server.players_by_ip.get(self.client_address[0]) != label:
                        event("Blaze session listener: test identity does not match VPN address")
                        return
                    self.send_frame(xbox_login_reply(header, label, fields["xuid"], secrets.token_hex(16)))
                    event(f"Blaze session listener: issued local test session for {label}")
                    player = label
                    xuid = fields["xuid"]
                    if self.server.http.invite_test:
                        with self.server.http.room_lock:
                            identities = self.server.http.friend_xuids
                            identities[player] = f"{xuid:016X}"
                            if len(identities) == 2:
                                event(f"Blaze session listener: distinct console identities={len(set(identities.values())) == 2}")
                elif player and (component, command, error, flags) == (9, 8, 0, 0):
                    self.send_frame(postauth_reply(header, player))
                    event(f"Blaze session listener: postAuth configuration sent to {player}")
                    if self.server.notify_users:
                        self.send_frame(user_session_notifications(player, xuid))
                        event(f"Blaze session listener: local UserSessions notifications sent to {player}")
                elif player and (component, command, error, flags) == (9, 5, 0, 0):
                    self.send_frame(blaze_reply(header, telemetry_config()))
                    event("Blaze session listener: local telemetry configuration sent")
                elif player and (component, command, error, flags) == (2250, 2, 0, 0) and not payload:
                    config = b"".join((
                        tdf_int("CDRD", 100), tdf_int("CERD", 100),
                        tdf_int("CMDI", 10), tdf_int("CMMC", 10),
                    ))
                    self.send_frame(blaze_reply(header, config))
                    event("Blaze session listener: OSDK dynamic messaging configuration sent")
                elif player and (component, command, error, flags) == (2250, 1, 0, 0):
                    self.send_frame(blaze_reply(
                        header, tdf_int("ENUM", 1) + tdf_tag("MSGS", 4) + b"\3\0",
                    ))
                    event("Blaze session listener: OSDK dynamic messaging returned no messages")
                elif player and (component, command, error, flags) == (0x7802, 8, 0, 0):
                    if not payload.startswith(tdf_tag("HWFG", 0)):
                        return
                    self.send_frame(blaze_reply(header, b""))
                    event("Blaze session listener: UpdateHardwareFlags acknowledged")
                elif player and (component, command, error, flags) == (1, 30, 0, 0) and not payload:
                    self.send_frame(account_reply(header, player))
                    event(f"Blaze session listener: GetAccount returned the local test account for {player}")
                elif self.server.create_game and player == PLAYERS[0] and (component, command, error, flags) == (4, 1, 0, 0):
                    try:
                        game, _ = tdf_fields(payload)
                        event(f"Blaze session listener: CreateGame fields={sorted(game)}")
                        room_game = RoomGame(game, self, xuid)
                        game_setup = friend_game_setup(room_game)
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported CreateGame request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                        continue
                    with self.server.http.room_lock:
                        self.server.http.room_game = room_game
                    self.send_frame(blaze_reply(header, tdf_int("GID", 1)), blaze_notification(4, 20, game_setup))
                    hosted_game = True
                    event("Blaze session listener: CreateGame and NotifyGameSetup sent to the test host")
                elif hosted_game and (component, command, error, flags) == (4, 15, 0, 0):
                    try:
                        fields, _ = tdf_fields(payload)
                        if fields.get("GID") != (0, tdf_uint(1)):
                            raise ValueError("wrong game ID")
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported FinalizeGameCreation request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                        continue
                    self.send_frame(blaze_reply(header, b""),
                                    blaze_notification(4, 100, tdf_int("GID", 1) + tdf_int("GSTA", 130)))
                    with self.server.http.room_lock:
                        room_game = self.server.http.room_game
                        room_game.finalized = fields
                        room_game.state = 130
                        self.server.http.host_pre_game = True
                    event(f"Blaze session listener: FinalizeGameCreation fields={sorted(fields)} advanced to PRE_GAME")
                elif hosted_game and (component, command, error, flags) == (4, 3, 0, 0):
                    try:
                        self.advance_game(header, payload)
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported AdvanceGameState request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                elif self.server.http.invite_test and player == PLAYERS[1] and (component, command, error, flags) == (4, 9, 0, 0):
                    try:
                        self.join_game(header, payload, xuid)
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported JoinGame request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                elif self.server.http.invite_test and player and (component, command, error, flags) == (4, 29, 0, 0):
                    try:
                        self.mesh_update(header, payload, player)
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported UpdateMeshConnection request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                elif self.server.http.invite_test and player and component == 4 and command in (7, 8) and error == flags == 0:
                    try:
                        self.set_match_attributes(header, payload, player)
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported SetAttributes request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                elif self.server.http.invite_test and player and (component, command, error, flags) == (4, 11, 0, 0):
                    try:
                        self.remove_player(header, payload, player)
                    except ValueError as error:
                        event(f"Blaze session listener: unsupported RemovePlayer request: {error}")
                        self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                elif player and (component, command, error, flags) == (1, 70, 0, 0) and not payload:
                    self.send_frame(blaze_reply(header, b""))
                    event(f"Blaze session listener: logged out {player}")
                    player = xuid = None
                elif player and error == flags == 0 and (reply := menu_replies.get((component, command))):
                    name, payload = reply
                    self.send_frame(blaze_reply(header, payload))
                    if (component, command) == (2268, 3):
                        with self.server.http.room_lock:
                            self.server.http.online_clients.add(player)
                    event(f"Blaze session listener: local default response to {name}")
                elif player and error == flags == 0:
                    self.send_frame(BLAZE_HEADER.pack(0, component, command, 0x4003, 0x3000, header[5]))
                    event(f"Blaze session listener: ERR_COMMAND_NOT_FOUND for {component:#06x}/{command:#06x}")
                else:
                    return
        except TimeoutError:
            event("Blaze session listener: timed out waiting for another frame")
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            event("Blaze session listener: connection closed by client")


class GuestProbe(HttpProbe):
    """Disposable identity endpoints for the client's local prototype adapter."""

    def do_POST(self):
        path = urlsplit(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= 64 * 1024:
            self.send_error(413)
            return
        try:
            body = json.loads(self.rfile.read(length)) if length else {}
        except ValueError:
            self.send_error(400)
            return
        fields = sorted(body) if isinstance(body, dict) else []
        event(f"adapter {self.server.player} POST {path} fields={fields!r}")
        if path == "/v1/guests":
            self.send_json(200, {
                "player_id": self.server.player_id,
                "access_token": self.server.token,
                "expires_in": 3600,
            })
        elif path == "/v1/blaze/packet" and self.authorized():
            if not isinstance(body, dict) or body.get("payload") != BLAZE_PROBE_REQUEST.hex():
                self.send_json(501, {"error": "only the local diagnostic probe is implemented"})
                return
            self.send_json(200, {
                "account_scope": "local_prototype",
                "game_protocol_ready": False,
                "payload": BLAZE_PROBE_REPLY.hex(),
            })
        else:
            self.send_json(501, {"error": "unimplemented"})

    def authorized(self):
        header = self.headers.get("Authorization", "")
        return header.isascii() and secrets.compare_digest(header, f"Bearer {self.server.token}")

    def do_GET(self):
        path = urlsplit(self.path).path
        event(f"adapter {self.server.player} GET {path}")
        if path == "/v1/match":
            if not self.authorized():
                self.send_json(401, {"error": "unknown guest"})
                return
            self.send_json(200, {"state": "idle"})
        elif path == "/v1/title-services":
            self.send_json(200, {
                "protocol": 1,
                "build": BUILD,
                "game_protocol_ready": False,
                "services": [],
            })
        else:
            self.send_json(501, {"error": "unimplemented"})


def guest_server(stack, player):
    server = stack.enter_context(ThreadingHTTPServer((CLIENT_PROXY_IP, 0), GuestProbe))
    server.player = player
    server.player_id = uuid.uuid4().hex
    server.token = secrets.token_urlsafe(24)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stack.callback(server.shutdown)
    return server.server_port


def launch(install, game_data, binaries, run, label, guest_offset, offline, local_port, session_fixture, invite_test,
           server_ip=SERVER_IP, vpn_local=None, *, keyboard=False, source_bin=None, udp_relay=None, world_tour_save=None,
           player_name=None):
    player_name = player_name or PLAYERS["AB".index(label)]
    client = run / label
    binary = binaries / label / "bin"
    (client / "saves").mkdir(parents=True)
    if world_tour_save is not None:
        world_tour_save.copy_to(client / "saves")
        event(f"{label}: World Tour save copied into the disposable session.")
    (client / "online-state").mkdir()
    (client / "local-app-data").mkdir()
    offset = guest_offset if label == "B" else 0
    if session_fixture:
        # An unverified handoff shape for the runtime's local diagnostic adapter.
        # Both players belong to the disposable loopback fixture.
        session = {
            "protocol": 1,
            "session_id": "f57d829d05d942a2a33a9825df467ead",
            "room_code": "PROBE1",
            "role": "host" if label == "A" else "peer",
            "player_name": player_name,
        }
        (client / "online-state" / "online-session.json").write_text(
            json.dumps(session), encoding="utf-8"
        )
    # The game reads these assets from the install; binaries, cache and saves are disposable.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("FIFASTREET_", "REX_"))}
    source_bin = source_bin or install / "Binaries"
    deck_options = source_bin / "ajustes-del-port.txt"
    if deck_options.is_file():
        for line in deck_options.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.startswith("REX_"):
                env[key.strip()] = value.strip()
    env.update({
        "LOCALAPPDATA": str(client / "local-app-data"),
        "REX_AUDIO_MUTE": "true",
        "REX_GPU_BACKEND": "d3d12",
        "REX_CACHE_ROOT": str(client / "saves" / "cache"),
        "REX_GAME_DATA_ROOT": str(game_data),
        "REX_LOG_FILE": str(client / "game.log"),
        "REX_LOG_LEVEL": "info",
        "REX_LOG_FLUSH_INTERVAL": "1",
        "REX_FULLSCREEN": "false",
        "REX_WINDOW_WIDTH": "960",
        "REX_WINDOW_HEIGHT": "540",
        "REX_VIDEO_MODE_WIDTH": "1280",
        "REX_VIDEO_MODE_HEIGHT": "720",
        "REX_VIDEO_MODE_REFRESH_RATE": "60",
        "REX_TRUE_VSYNC": "1",
        "REX_GUEST_VBLANK_UNLOCKED": "true",
        "REX_READBACK_RESOLVE": "some",
        "FIFASTREET_ONLINE_STATE_DIR": str(client / "online-state"),
    })
    if not offline:
        env.update({
            "FIFASTREET_SERVER": server_ip,
            "FIFASTREET_PLAYER_NAME": player_name,
            "FIFASTREET_PLAYER_KEY": hashlib.sha256(f"local-test-{label}".encode()).hexdigest()[:32],
            "FIFASTREET_ONLINE_EXPERIMENT": "1",
            "FIFASTREET_ONLINE_ENDPOINT_PROBE": "1",
            "FIFASTREET_ONLINE_TRACE": "1",
        })
        if offset:
            env["FIFASTREET_NET_PORT_OFFSET"] = str(offset)
        if label == "A" and guest_offset:
            env["FIFASTREET_NET_PEER_PORT_OFFSET"] = str(guest_offset)
        if vpn_local or guest_offset:
            env["FIFASTREET_NET_LOCAL_IP"] = vpn_local or CLIENT_PROXY_IP
        if udp_relay:
            env.update({
                "FIFASTREET_UDP_RELAY": udp_relay,
                "FIFASTREET_UDP_RELAY_FORCE": "1",
                "REX_AUDIO_MUTE": "false",
            })
        if keyboard:
            env.update({
                "REX_MNK_MODE": "true",
                "REX_MNK_MOUSE": "false",
                "REX_KEYBIND_A": "J,Return",
                "REX_KEYBIND_B": "K,Backspace",
                "REX_KEYBIND_START": "Escape",
                "REX_KEYBIND_LSTICK_UP": "W",
                "REX_KEYBIND_LSTICK_DOWN": "S",
                "REX_KEYBIND_LSTICK_LEFT": "A",
                "REX_KEYBIND_LSTICK_RIGHT": "D",
            })
        if invite_test:
            if not keyboard:
                env["REX_KEYBIND_A"] = "Space,Return,LMB"
            if label == "A":
                env["FIFASTREET_FRIENDS_AUTOINVITE"] = PLAYERS[1]
                env["FIFASTREET_FRIENDS_AUTOINVITE_AFTER"] = "0"
            else:
                env["FIFASTREET_FRIENDS_AUTOACCEPT"] = "1"
        if local_port:
            env["FIFASTREET_LOCAL_PORT"] = str(local_port)
            env["FIFASTREET_LOCAL_TCP_PORT"] = "29813"
    with (client / "console.log").open("wb") as console:
        process = subprocess.Popen(
            [str(binary / "fifastreet.exe"), f"--user_data_root={client / 'saves'}",
             f"--game_data_root={game_data}"],
            cwd=binary,
            env=env,
            stdout=console,
            stderr=subprocess.STDOUT,
        )
    event(f"{label} PID {process.pid}, port offset {offset}")
    if not udp_relay:
        threading.Thread(target=keep_muted, args=(process, event), daemon=True).start()
    return process


def prepare_binaries(install, binaries, labels, source_bin=None):
    source_bin = source_bin or install / "Binaries"
    for label in labels:
        binary = binaries / label / "bin"
        binary.mkdir(parents=True, exist_ok=True)
        for source in source_bin.iterdir():
            if source.is_file() and source.suffix.lower() in {".exe", ".dll"}:
                target = binary / source.name
                if not target.exists() or (target.stat().st_size, target.stat().st_mtime_ns) != (
                    source.stat().st_size, source.stat().st_mtime_ns
                ):
                    shutil.copy2(source, target)
        for name in ("D3D12", "sombreadores_traducidos", "shader-seed"):
            source = source_bin / name
            if source.is_dir() and not (binary / name).exists():
                shutil.copytree(source, binary / name)
        (binary / "fifastreet.toml").write_text(
            'gpu_backend = "d3d12"\nfullscreen = false\nwindow_width = 960\nwindow_height = 540\n'
            'resolucion_interna = "1"\nsincronia_vertical = true\nritmo_contra_pantalla_hz = 60.000000\n',
            encoding="utf-8",
        )


def check_forwarders():
    try:
        connection = http.client.HTTPConnection(CLIENT_PROXY_IP, 29812, timeout=2)
        try:
            connection.request("GET", "/probe")
            response = connection.getresponse()
            event(f"29812 caller: HTTP {response.status}, body={response.read(512)!r}")
        finally:
            connection.close()
    except OSError as error:
        event(f"29812 caller: {error}")
    try:
        with socket.create_connection((CLIENT_PROXY_IP, 29813), timeout=2) as connection:
            connection.sendall(TRANSPORT_PROBE)
            event(f"29813 caller: {connection.recv(512)!r}")
    except OSError as error:
        event(f"29813 caller: {error}")


def seed_test_room(mode, server_ip=SERVER_IP, *, stadium=1047, host_team=0, guest_team=0):
    def request(player, action, **fields):
        connection = http.client.HTTPConnection(server_ip, 29812, timeout=2)
        try:
            payload = json.dumps({"me": player, "action": action, **fields})
            connection.request("POST", "/v1/rooms", payload, {
                "Content-Type": "application/json", "X-Probe-Caller": "fixture",
            })
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"fixture returned HTTP {response.status} for {action}")
            return json.load(response)["room"]
        finally:
            connection.close()

    room = request(PLAYERS[0], "create", mode=mode, stadium=stadium, team=host_team)
    request(PLAYERS[1], "join", room=room["id"], team=guest_team)
    teams = dict(zip(PLAYERS, (host_team, guest_team)))
    for player in PLAYERS:
        current = request(player, "current")
        if (current["id"] != room["id"] or tuple(current["players"]) != PLAYERS
                or current["stadium"] != stadium or current["teams"] != teams):
            raise RuntimeError("the fixture did not return the same room and settings to both clients")
    event(f"HTTP room fixture: room {room['id']} ({mode}), stadium {stadium}, teams {teams}")


def start_room_servers(stack, server_ip, *, players_by_ip, fixture, invite_test, ready_file=None,
                       redirector_test=True, game_ip=None, guest_endpoint=None, session_port=29814,
                       preauth=True, xbox_login=True, notify_users=True, create_game=True):
    http = stack.enter_context(HttpProbeServer((server_ip, 29812), HttpProbe))
    http.players_by_ip = players_by_ip
    http.fixture = fixture
    http.room_lock = threading.Lock()
    http.room = None
    http.seen_requests = set()
    http.invite_test = invite_test
    http.friend_xuids = {}
    http.online_clients = set()
    http.joined_clients = set()
    http.peer_connection_confirmed = threading.Event()
    http.ready_file = ready_file
    http.game_invite = None
    http.host_pre_game = False
    http.room_game = None
    http.invite_accepted = False
    blaze = stack.enter_context(TcpProbeServer((server_ip, 29813), BlazeProbe))
    blaze.players_by_ip = players_by_ip
    blaze.game_port = None
    blaze.guest_endpoint = guest_endpoint
    servers = [http, blaze]
    if redirector_test:
        blaze.game_ip = game_ip
        session = stack.enter_context(TcpProbeServer((blaze.game_ip, session_port), SessionProbe))
        session.players_by_ip = players_by_ip
        session.preauth = preauth
        session.xbox_login = xbox_login
        session.notify_users = notify_users
        session.create_game = create_game
        session.http = http
        blaze.game_port = session.server_address[1]
        servers.append(session)
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
    return http


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("install", type=Path)
    parser.add_argument("--game-data", type=Path, help="use this game data folder for both test clients")
    parser.add_argument("--clients", type=int, choices=(1, 2), default=2)
    parser.add_argument("--seconds", type=int,
                        help="time limit after both clients launch (loopback 1v1 has no limit by default)")
    parser.add_argument("--binaries", default="isolated-binaries")
    parser.add_argument("--room-fixture", choices=("fives", "sixes", "futsal"))
    parser.add_argument("--stadium", type=int, default=1047, help="stadium ID for the test room")
    parser.add_argument("--host-team", type=int, default=0, help="host team ID (0 for World Tour)")
    parser.add_argument("--guest-team", type=int, default=0, help="guest team ID (0 for World Tour)")
    parser.add_argument("--stop-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--local-service", action="store_true",
                        help="direct the runtime's local adapter probes to the test listeners")
    parser.add_argument("--guest-service", action="store_true",
                        help="respond to local guest identity requests for the disposable users")
    parser.add_argument("--session-fixture", action="store_true",
                        help="write a candidate local session handoff to the test state directory")
    parser.add_argument("--redirector-test", action="store_true",
                        help="return a loopback address for the native Blaze redirector request")
    parser.add_argument("--preauth-test", action="store_true",
                        help="respond to preAuth with experimental local configuration")
    parser.add_argument("--xbox-login-test", action="store_true",
                        help="issue local test sessions to the two disposable probe identities")
    parser.add_argument("--notify-users-test", action="store_true",
                        help="announce the local player session after postAuth")
    parser.add_argument("--create-game-test", action="store_true",
                        help="send game creation and setup to the disposable room host")
    parser.add_argument("--invite-test", action="store_true",
                        help="deliver a native invite between the two disposable players")
    temporary = parser.add_mutually_exclusive_group()
    temporary.add_argument("--temp-run", action="store_true",
                           help="put disposable saves and runtime logs in the Windows temporary folder")
    temporary.add_argument("--scratch-dir", type=Path,
                           help="put all copied binaries, disposable saves and logs in this directory")
    parser.add_argument("--guest-port-offset", type=int, default=0)
    parser.add_argument("--launch-gap", type=int, default=4)
    network = parser.add_mutually_exclusive_group()
    network.add_argument("--loopback-1v1", action="store_true",
                         help="run a private invitation between two game instances on this PC")
    network.add_argument("--vpn-role", choices=("host", "guest"), help="run one test player on this PC")
    parser.add_argument("--vpn-local", type=IPv4Address, help="IPv4 address assigned to this PC by the VPN")
    parser.add_argument("--vpn-peer", type=IPv4Address, help="IPv4 address of the other test PC on the VPN")
    args = parser.parse_args()
    if not 0 < args.stadium <= 2_147_483_647 or any(
        not 0 <= team <= 2_147_483_647 for team in (args.host_team, args.guest_team)
    ):
        parser.error("invalid stadium or team ID")
    if args.seconds is None and not args.loopback_1v1:
        args.seconds = 45
    if args.loopback_1v1:
        if args.offline or args.local_service or args.clients != 2:
            parser.error("loopback 1v1 requires native networking and two clients")
        args.guest_port_offset = args.guest_port_offset or 1000
    if args.vpn_role:
        if not args.vpn_local or not args.vpn_peer or args.vpn_local == args.vpn_peer:
            parser.error("a VPN test requires distinct --vpn-local and --vpn-peer addresses")
        for address in (args.vpn_local, args.vpn_peer):
            if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_reserved:
                parser.error("provide the actual IPv4 addresses assigned by the VPN")
        if args.offline or args.local_service or args.guest_port_offset:
            parser.error("VPN testing requires native networking and one client per PC")
    elif args.vpn_local or args.vpn_peer:
        parser.error("--vpn-local and --vpn-peer require --vpn-role")
    if args.loopback_1v1 or args.vpn_role:
        args.room_fixture = args.room_fixture or "fives"
        args.guest_service = args.session_fixture = args.redirector_test = True
        args.preauth_test = args.xbox_login_test = args.notify_users_test = True
        args.create_game_test = args.invite_test = True
    if args.offline and (args.room_fixture or args.local_service or args.guest_service
                         or args.session_fixture or args.redirector_test):
        parser.error("--offline cannot be combined with online fixtures")
    if args.local_service and args.guest_service:
        parser.error("choose either --local-service or --guest-service")
    if args.preauth_test and not args.redirector_test:
        parser.error("--preauth-test requires --redirector-test")
    if args.xbox_login_test and not (args.preauth_test and args.guest_service and args.session_fixture):
        parser.error("--xbox-login-test requires --preauth-test, --guest-service and --session-fixture")
    if args.notify_users_test and not args.xbox_login_test:
        parser.error("--notify-users-test requires --xbox-login-test")
    if args.create_game_test and not (args.notify_users_test and args.room_fixture):
        parser.error("--create-game-test requires --notify-users-test and --room-fixture")
    if args.invite_test and not (args.create_game_test and (args.clients == 2 or args.vpn_role)):
        parser.error("--invite-test requires --create-game-test and two clients")
    install = args.install.resolve()
    game_data = args.game_data.resolve() if args.game_data else install / "Game"
    if not (game_data / "default.xex").is_file():
        parser.error("the game data folder must contain default.xex")
    workspace = args.scratch_dir.resolve() if args.scratch_dir else Path(__file__).resolve().parent
    if Path(args.binaries).name != args.binaries or args.binaries in {"", ".", ".."}:
        parser.error("--binaries takes a directory name, not a path")
    binaries = workspace / args.binaries
    labels = {"host": "A", "guest": "B"}.get(args.vpn_role, "AB"[:args.clients])
    prepare_binaries(install, binaries, labels)
    if args.stop_file and args.stop_file.exists():
        return
    event(f"Game data for all test clients: {game_data}")
    run_root = workspace
    if args.temp_run:
        local_temp = Path(os.environ["LOCALAPPDATA"]) / "Temp"
        run_root = local_temp if local_temp.is_dir() else Path(tempfile.gettempdir())
    run = Path(tempfile.mkdtemp(prefix="restreet-vpn-" if args.vpn_role else "restreet-loopback-", dir=run_root))
    event(f"Logs and disposable saves: {run}")
    processes = []
    with ExitStack() as stack:
        serves_room = not args.offline and args.vpn_role != "guest"
        vpn_local = str(args.vpn_local) if args.vpn_local else None
        server_ip = (vpn_local if args.vpn_role == "host" else str(args.vpn_peer)) if args.vpn_role else SERVER_IP
        adapter_ports = [29812 if args.local_service else None] * len(labels)
        if serves_room:
            players_by_ip = {server_ip: PLAYERS[0], str(args.vpn_peer): PLAYERS[1]} if args.vpn_role else None
            http = start_room_servers(
                stack, server_ip, players_by_ip=players_by_ip, fixture=args.room_fixture,
                invite_test=args.invite_test, ready_file=args.ready_file,
                redirector_test=args.redirector_test, game_ip=server_ip if args.vpn_role else CLIENT_PROXY_IP,
                session_port=29814 if args.vpn_role else 0, preauth=args.preauth_test,
                xbox_login=args.xbox_login_test, notify_users=args.notify_users_test,
                create_game=args.create_game_test,
            )
        if args.guest_service:
            adapter_ports = [guest_server(stack, f"VpnProbe{label}") for label in labels]
        try:
            if args.room_fixture and serves_room:
                seed_test_room(args.room_fixture, server_ip, stadium=args.stadium,
                               host_team=args.host_team, guest_team=args.guest_team)
            processes.append(launch(install, game_data, binaries, run, labels[0], args.guest_port_offset, args.offline,
                                    adapter_ports[0], args.session_fixture, args.invite_test, server_ip, vpn_local,
                                    keyboard=args.loopback_1v1))
            time.sleep(4)
            if not args.offline:
                check_forwarders()
            if len(labels) == 2:
                time.sleep(max(0, args.launch_gap - 4))
                if not args.stop_file or not args.stop_file.exists():
                    processes.append(launch(install, game_data, binaries, run, "B", args.guest_port_offset,
                                            args.offline, adapter_ports[1], args.session_fixture, args.invite_test,
                                            keyboard=args.loopback_1v1))
            deadline = time.monotonic() + args.seconds if args.seconds is not None else None
            while all(process.poll() is None for process in processes):
                if args.stop_file and args.stop_file.exists():
                    event("Local test stopped from the launcher room")
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    event(f"Test reached its {args.seconds} s time limit")
                    break
                time.sleep(0.5)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                    event(f"PID {process.pid} closed by test")
                else:
                    event(f"PID {process.pid} exited: {process.returncode:#010x}")
    if args.loopback_1v1:
        if not http.peer_connection_confirmed.is_set():
            parser.exit(1, "Loopback 1v1 ended without both clients confirming the peer connection.\n")
        event("Loopback 1v1: both clients confirmed the peer connection. Gameplay requires a separate check.")


if __name__ == "__main__":
    main()
