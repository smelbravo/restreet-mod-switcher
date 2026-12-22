"""Regression coverage for independent direct TLS and tunnel readiness."""
import asyncio
import json
from contextlib import ExitStack
from dataclasses import replace
from ipaddress import ip_address
from pathlib import Path
import socket
import ssl
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.request import build_opener, ProxyHandler

from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK, InvalidStatus
from websockets.frames import Close

import connection as net
import friend_test as tool
import world_tour as tour
from profiles import Profile, installed_profiles, profile_fingerprint, select_profile


class ConnectionTests(unittest.TestCase):
    def test_strict_invites(self):
        token = "1" * 32
        assert net.parse_invite(f"https://one-two-three-four.trycloudflare.com/#{token}").secret == token
        for address in ("api.trycloudflare.com", "trycloudflare.com",
                        "one-two.trycloudflare.com.example.org", "user@one-two.trycloudflare.com"):
            with self.assertRaises(ValueError):
                net.parse_invite(f"https://{address}/#{token}")
        with self.assertRaises(ValueError):
            net.direct_parameters("0.0.0.0", None, 29817)

    def test_local_split_port_translation(self):
        for player, expected_peer_port, incoming_dest_port in ((0, 1000, 2000), (1, 2000, 1000)):
            relay = tool.Relay(player, 1000)
            relay.transport = Mock()
            relay.local_ports[1000] = ("127.0.0.1", 12345)
            relay.game_targets[1000] = (relay.peer, expected_peer_port)
            packet = tool.PACKET.pack(b"FS", relay.peer, 1000, relay.own, incoming_dest_port) + b"data"
            relay.deliver(packet)
            delivered = tool.PACKET.pack(b"FS", relay.peer, expected_peer_port, relay.own, 1000) + b"data"
            relay.transport.sendto.assert_called_once_with(delivered, relay.local_ports[1000])

    def test_early_native_packet_waits_for_peer_address(self):
        relay = tool.Relay(1)
        relay.transport = Mock()
        endpoint = ("127.0.0.1", 12345)
        port = 1000
        registration = tool.PACKET.pack(b"FS", relay.own, port, bytes(4), 0)
        relay.datagram_received(registration, endpoint)
        packets = [tool.PACKET.pack(b"FS", relay.peer, port, relay.own, port) + payload
                   for payload in (b"first", b"second")]
        for packet in packets:
            relay.deliver(packet)
        relay.transport.sendto.assert_not_called()
        self.assertEqual(relay.received_count, 0)
        self.assertEqual(relay.early_count, 2)
        dest = socket.inet_aton("26.55.239.16")
        outgoing = tool.PACKET.pack(b"FS", relay.own, port, dest, port) + b"handshake"
        relay.datagram_received(outgoing, endpoint)
        delivered = [tool.PACKET.pack(b"FS", dest, port, relay.own, port) + payload
                     for payload in (b"first", b"second")]
        self.assertEqual([call.args for call in relay.transport.sendto.call_args_list],
                         [(packet, endpoint) for packet in delivered])
        self.assertEqual(relay.received_count, 2)
        self.assertFalse(relay.early_packets)
        self.assertEqual(relay.outgoing.get_nowait(),
                         tool.PACKET.pack(b"FS", relay.own, port, relay.peer, port) + b"handshake")
        relay.deliver(packets[0])
        relay.transport.sendto.assert_called_with(delivered[0], endpoint)

    def test_native_ping_round_trip(self):
        host, guest = (tool.Relay(player) for player in (0, 1))
        endpoints = (("127.0.0.1", 12345), ("127.0.0.1", 12346))
        port = tool.PING_PORT
        token = b"ping1234"
        for relay, address in zip((host, guest), endpoints):
            relay.transport = Mock()
            registration = tool.PACKET.pack(b"FP", relay.own, port, bytes(4), 0) + token
            relay.datagram_received(registration, address)
            self.assertEqual(relay.ping_address, address)
            self.assertTrue(relay.outgoing.empty())
            relay.transport.sendto.assert_not_called()
        dest = socket.inet_aton("26.55.239.16")
        request = tool.PACKET.pack(b"FP", host.own, port, dest, port) + token
        host.datagram_received(request, endpoints[0])
        forwarded = host.outgoing.get_nowait()
        self.assertEqual(forwarded, tool.PACKET.pack(b"FP", host.own, port, host.peer, port) + token)
        guest.deliver(forwarded)
        guest.transport.sendto.assert_called_once_with(forwarded, endpoints[1])
        response = tool.PACKET.pack(b"FQ", guest.own, port, guest.peer, port) + token
        guest.datagram_received(response, endpoints[1])
        host.deliver(guest.outgoing.get_nowait())
        host.transport.sendto.assert_called_once_with(response, endpoints[0])
        self.assertEqual(host.ping_replies, 1)
        self.assertEqual(host.received_count, 0)
        self.assertFalse(host.received)
        self.assertEqual(host.ping_pending, {})
        # Reject malformed and wrong-destination ping frames.
        host.deliver(response[:-1])
        host.deliver(tool.PACKET.pack(b"FQ", guest.own, port, guest.own, port) + token)
        host.transport.sendto.assert_called_once()

    def test_interface_selection(self):
        with patch.object(net, "available_interfaces", return_value=[("Radmin VPN", "26.55.239.16"),
                                                                    ("Ethernet", "192.168.1.75")]):
            bind, advertised = net.direct_parameters("192.168.1.75", "203.0.113.8", 29817)
            self.assertEqual(str(bind), "192.168.1.75")
            self.assertEqual(str(advertised), "203.0.113.8")
            with self.assertRaises(ValueError):
                net.direct_parameters("26.55.239.17", None, 29817)



class ProfileTests(unittest.TestCase):
    def test_find_managed_install(self):
        with tempfile.TemporaryDirectory() as directory:
            launcher = Path(directory)
            root = launcher / "recompdata"
            binaries = root / "base" / "Binaries"
            data = root / "base" / "Game"
            binaries.mkdir(parents=True)
            data.mkdir(parents=True)
            for name in ("fifastreet.exe", "rexruntime.dll"):
                (binaries / name).write_bytes(b"bin")
            (data / "default.xex").write_bytes(b"game")
            for selected in (launcher, root, root / "base"):
                self.assertEqual(tool.find_install(str(selected)), (root, binaries, data))

    def test_installed_profiles_and_fingerprints(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vanilla = root / "Game"
            street = root / "Mods" / "2026" / "Game"
            classic = root / "Mods" / "Classic" / "Game"
            for assets in (vanilla, street, classic):
                (assets / "data").mkdir(parents=True)
                (assets / "default.xex").write_bytes(b"game")
                (assets / "data0.big").write_bytes(b"database")
                (assets / "data" / "file.bin").write_bytes(b"asset")
            (root / "settings.json").write_text(json.dumps({"ThunderstoreProfiles": [
                {"Author": "INIBAGTEAM", "Name": "Mod_FIFA_Street_2026", "Version": "1.0.2",
                 "GamePath": str(street.relative_to(root))},
                {"Author": "ReStreetModSwitcher", "Name": "FIFA_Street_Classic", "Version": "0.1.0",
                 "GamePath": str(classic)},
                {"Author": "unknown", "Name": "other", "Version": "1.0.0", "GamePath": str(street)},
            ]}), encoding="utf-8")
            install = root, root / "Binaries", vanilla
            stock, mod, old = installed_profiles(install)
            self.assertEqual((stock.teams, mod.teams, old.teams), ((1354, 1370), (111144, 697), (1853, 70)))
            self.assertEqual(select_profile(install, mod.id).data, street)
            fingerprint = profile_fingerprint("base", mod)
            self.assertEqual(fingerprint, profile_fingerprint("base", replace(mod, data=classic)))
            (street / "data" / "loc").mkdir()
            (street / "data" / "loc" / "locale.big").write_bytes(b"Portuguese locale")
            (street / "data" / "loc" / "locale_ptpt.big.before-review").write_bytes(b"backup")
            (classic / "data" / "loc").mkdir()
            (classic / "data" / "loc" / "locale.big").write_bytes(b"English locale")
            reported = {}
            self.assertEqual(fingerprint, profile_fingerprint("base", mod, reported.__setitem__))
            self.assertEqual(fingerprint, profile_fingerprint("base", replace(mod, data=classic)))
            self.assertIn("data/file.bin", reported)
            self.assertNotIn("data/loc/locale.big", reported)
            for assets, content in ((street, b"custom"), (classic, b"original")):
                for name in ("data/movies/attract_video.vp6", "data/launcher/defaultfont.ttf",
                             "data/launcher/defaultscene_skin.xur"):
                    file = assets / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(content)
            reported.clear()
            self.assertEqual(fingerprint, profile_fingerprint("base", mod, reported.__setitem__))
            self.assertEqual(fingerprint, profile_fingerprint("base", replace(mod, data=classic)))
            self.assertNotIn("data/movies/attract_video.vp6", reported)
            self.assertNotIn("data/launcher/defaultscene_skin.xur", reported)
            # Keep checks for actual configuration and scene files, even in these directories.
            (street / "data" / "launcher" / "NetworkScene.xur").write_bytes(b"changed")
            self.assertNotEqual(fingerprint, profile_fingerprint("base", mod))
            (street / "data" / "launcher" / "NetworkScene.xur").unlink()
            self.assertNotEqual(fingerprint, profile_fingerprint("base", old))
            self.assertNotEqual(fingerprint, profile_fingerprint("base", replace(mod, teams=(697, 111144))))
            self.assertNotEqual(fingerprint, profile_fingerprint("base", replace(mod, version="1.0.3")))
            (street / "data" / "file.bin").write_bytes(b"changed")
            self.assertNotEqual(fingerprint, profile_fingerprint("base", mod))
            with self.assertRaises(ValueError):
                select_profile(install, "not-installed")


class WorldTourTests(unittest.TestCase):
    def test_select_and_copy_world_tour_without_changing_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installation = root / "recompdata"
            install = installation, installation / "base" / "Binaries", installation / "base" / "Game"
            profile = installed_profiles(install)[0]
            saves = tour.profile_saves_root(install, profile)
            title = saves / "B13EBABEBABEBABE" / tour.TITLE_ID
            name = "Settings 20261221132130A"
            source = title / tour.SAVE_TYPE / name / name
            header = title / "Headers" / tour.SAVE_TYPE / (name + ".header")
            source.parent.mkdir(parents=True)
            header.parent.mkdir(parents=True)
            source.write_bytes(b"my team")
            header.write_bytes(b"header")
            selected = tour.find_world_tour(install, profile)
            self.assertEqual(selected.file, source)
            copied = root / "session"
            selected.copy_to(copied)
            relative = source.relative_to(saves)
            self.assertEqual((copied / relative).read_bytes(), b"my team")
            self.assertEqual((copied / header.relative_to(saves)).read_bytes(), b"header")
            (copied / relative).write_bytes(b"changed by the game")
            self.assertEqual(source.read_bytes(), b"my team")
            self.assertEqual(tour.find_world_tour(install, profile, source), selected)
            header.unlink()
            with self.assertRaises(ValueError):
                tour.find_world_tour(install, profile)

    def test_profile_save_paths_are_distinct(self):
        root = Path("E:/test-recompdata")
        install = root, root / "base" / "Binaries", root / "base" / "Game"
        profile = installed_profiles(install)[0]
        mod = replace(profile, id="restreetmodswitcher/fifa_street_classic")
        self.assertEqual(tour.profile_saves_root(install, profile), root / "saves")
        self.assertIn("ModProfiles", tour.profile_saves_root(install, mod).parts)
        self.assertNotEqual(tour.profile_saves_root(install, profile), tour.profile_saves_root(install, mod))
class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_relay_send_race_on_close(self):
        class ClosingSocket:
            def __init__(self, error):
                self.error = error

            async def send(self, data):
                raise self.error

            async def __aiter__(self):
                await asyncio.Future()
                yield b""

        normal = Close(1000, "")
        relay = tool.Relay(0)
        relay.outgoing.put_nowait(b"queued packet")
        await asyncio.wait_for(relay.exchange(ClosingSocket(ConnectionClosedOK(normal, normal, True))), 2)
        relay.outgoing.put_nowait(b"queued packet")
        with self.assertRaises(ConnectionClosedError):
            await asyncio.wait_for(relay.exchange(ClosingSocket(ConnectionClosedError(None, None))), 2)

    async def direct_exchange(self, local_ip, world_tour=False, dynamic=False):
        bind = ip_address(local_ip)
        family = socket.AF_INET6 if bind.version == 6 else socket.AF_INET
        with socket.socket(family) as sock:
            sock.bind((local_ip, 0))
            port = sock.getsockname()[1]
        invitations = asyncio.Queue()
        registered = asyncio.Event()
        passed = set()
        players = set()
        build = "a" * 64
        addresses = ("10.10.10.115", "192.168.142.27")

        def event(kind, message):
            if kind == "invite":
                invitations.put_nowait(message)

        async def game(stack, install, run, player, relay, online, *args):
            if player:
                def check():
                    opener = build_opener(ProxyHandler({}))
                    with opener.open(f"http://{online}:29812/probe", timeout=5) as response:
                        payload = response.read()
                    if dynamic:
                        with opener.open(f"http://{online}:29812/v1/online", timeout=5) as response:
                            self.assertEqual([p["name"] for p in json.load(response)["players"]], ["HostNick", "GuestNick"])
                    return payload
                self.assertIn(b'"probe": true', await asyncio.to_thread(check))
                if dynamic:
                    self.assertEqual(args[-1], "GuestNick")
                reader, writer = await asyncio.open_connection(online, 29813)
                writer.write(tool.probe.TRANSPORT_PROBE)
                await writer.drain()
                self.assertEqual(await reader.readexactly(len(tool.probe.TRANSPORT_PROBE)),
                                 tool.probe.TRANSPORT_PROBE)
                writer.close()
                await writer.wait_closed()
                passed.add("TCP")
            own = socket.inet_aton(tool.PLAYERS[player])
            target = socket.inet_aton(addresses[player])
            endpoint = online, relay.port
            loop = asyncio.get_running_loop()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, \
                    socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ping_sock:
                sock.bind(("127.0.0.1", 0))
                sock.setblocking(False)
                ping_sock.bind(("127.0.0.1", 0))
                ping_sock.setblocking(False)
                ping_port = tool.PING_PORT
                timestamp = bytes([player]) * 8
                registration = tool.PACKET.pack(b"FP", own, ping_port, bytes(4), 0) + timestamp
                await loop.sock_sendto(ping_sock, registration, endpoint)
                await loop.sock_sendto(sock, tool.PACKET.pack(b"FS", own, 1000, bytes(4), 0), endpoint)
                players.add(player)
                if len(players) == 2:
                    registered.set()
                await asyncio.wait_for(registered.wait(), 10)
                ping = tool.PACKET.pack(b"FP", own, ping_port, target, ping_port) + timestamp
                await loop.sock_sendto(ping_sock, ping, endpoint)
                for _ in range(5):
                    reply, sender = await asyncio.wait_for(loop.sock_recvfrom(ping_sock, 64), 5)
                    kind, src, peer_port, dest, dest_port = tool.PACKET.unpack_from(reply)
                    self.assertEqual(sender, endpoint)
                    self.assertEqual((src, peer_port, dest, dest_port),
                                     (relay.peer, ping_port, own, ping_port))
                    if kind == b"FP":
                        pong = tool.PACKET.pack(b"FQ", own, ping_port, src, ping_port) + reply[tool.PACKET.size:]
                        await loop.sock_sendto(ping_sock, pong, endpoint)
                    elif kind == b"FQ":
                        self.assertEqual(reply[tool.PACKET.size:], timestamp)
                        self.assertGreaterEqual(relay.ping_replies, 1)
                        passed.add(f"ping-{player}")
                        break
                else:
                    self.fail("No native ping response from the peer")
                for _ in range(50):
                    packet = tool.PACKET.pack(b"FS", own, 1000, target, 1000) + bytes([player])
                    await loop.sock_sendto(sock, packet, endpoint)
                    try:
                        reply, sender = await asyncio.wait_for(loop.sock_recvfrom(sock, 16384), .15)
                    except TimeoutError:
                        continue
                    if tool.PACKET.unpack_from(reply)[1] != target:
                        continue
                    self.assertEqual(sender, endpoint)
                    self.assertEqual(reply[-1], 1-player)
                    passed.add(player)
                    await asyncio.sleep(.8)
                    return
            self.fail(f"No game packet passed for player {player}")

        token = tool.SESSION_EVENTS.set(event)
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(tool, "play", game), \
                    patch.object(tool.probe, "seed_test_room", wraps=tool.probe.seed_test_room) as seed:
                run = Path(directory)
                args = SimpleNamespace(local=False, method="direct", bind=local_ip,
                                       advertise="", port=port)
                if dynamic:
                    args.dynamic_match=True
                    args.player_name="HostNick"
                    args.team=0 if world_tour else 241
                    args.allowed_teams={0} if world_tour else {241,243}
                    args.mode="fives" if world_tour else "sixes"
                    args.stadium=1047 if world_tour else 1051
                if world_tour:
                    args.profile = Profile("vanilla", "", "Vanilla", run, (0, 0), "World Tour vs World Tour")
                host = asyncio.create_task(tool.run_match("host", args, (), run, build))
                try:
                    invite = await asyncio.wait_for(invitations.get(), 15)
                    parsed = net.parse_invite(invite)
                    self.assertTrue(parsed.direct)
                    # TLS verifies both the invitation certificate and server identity.
                    with self.assertRaises(ssl.SSLCertVerificationError):
                        async with tool.connect(parsed.endpoint + "/game", ssl=parsed.tls, proxy=None,
                                                server_hostname="wrong.invalid"):
                            pass
                    for secret, fingerprint, expected in (("bad", build, 401), (parsed.secret, "bad", 409)):
                        with self.assertRaises(InvalidStatus) as caught:
                            async with tool.connect(parsed.endpoint + "/game", ssl=parsed.tls, proxy=None,
                                                    additional_headers=tool.invite_headers(secret, fingerprint, tool.MATCH_PROTOCOL if dynamic else tool.PROTOCOL)):
                                pass
                        self.assertEqual(caught.exception.response.status_code, expected)
                    if dynamic:
                        bad_headers=tool.invite_headers(parsed.secret, build, tool.MATCH_PROTOCOL)
                        bad_headers["X-ReStreet-Team"]="999999"
                        with self.assertRaises(InvalidStatus) as invalid_team:
                            async with tool.connect(parsed.endpoint + "/game", ssl=parsed.tls, proxy=None,
                                                    additional_headers=bad_headers):
                                pass
                        self.assertEqual(invalid_team.exception.response.status_code, 422)
                        bad_headers["X-ReStreet-Team"]=str(0 if world_tour else 243)
                        bad_headers["X-ReStreet-Player"]="hostnick"
                        with self.assertRaises(InvalidStatus) as duplicate:
                            async with tool.connect(parsed.endpoint + "/game", ssl=parsed.tls, proxy=None,
                                                    additional_headers=bad_headers):
                                pass
                        self.assertEqual(duplicate.exception.response.status_code, 400)
                    guest = tool.run_match("guest", SimpleNamespace(local=False, invite=invite, dynamic_match=dynamic, team=0 if world_tour else 243, player_name="GuestNick"), (), run, build)
                    await asyncio.wait_for(asyncio.gather(host, guest), 25)
                    self.assertEqual(passed, {0, 1, "TCP", "ping-0", "ping-1"})
                    if dynamic:
                        self.assertEqual(seed.call_args.args[0], "fives" if world_tour else "sixes")
                        self.assertEqual(seed.call_args.kwargs, {"stadium":1047,"host_team":0,"guest_team":0} if world_tour else {"stadium":1051,"host_team":241,"guest_team":243})
                    if world_tour:
                        self.assertEqual(seed.call_args.kwargs["host_team"], 0)
                        self.assertEqual(seed.call_args.kwargs["guest_team"], 0)
                finally:
                    host.cancel()
                    await asyncio.gather(host, return_exceptions=True)
        finally:
            tool.SESSION_EVENTS.reset(token)

    async def test_real_direct_ipv4(self):
        await self.direct_exchange("127.0.0.1")

    async def test_world_tour_direct(self):
        await self.direct_exchange("127.0.0.1", world_tour=True)

    async def test_dynamic_match_selection(self):
        await self.direct_exchange("127.0.0.1", dynamic=True)

    async def test_dynamic_world_tour_selection(self):
        await self.direct_exchange("127.0.0.1", world_tour=True, dynamic=True)

    async def test_real_direct_ipv6(self):
        if not socket.has_ipv6:
            self.skipTest("IPv6 unavailable")
        await self.direct_exchange("::1")

    async def test_real_selected_network_interface(self):
        addresses = [ip for _, ip in net.available_interfaces() if ip_address(ip).version == 4]
        if not addresses:
            self.skipTest("No active IPv4 interface")
        await self.direct_exchange(addresses[0])

    async def test_active_radmin_interface(self):
        addresses = [ip for name, ip in net.available_interfaces()
                     if "radmin" in name.casefold() and ip_address(ip).version == 4]
        if not addresses:
            self.skipTest("No active Radmin interface")
        await self.direct_exchange(addresses[0])

    async def test_dns_retries_same_tunnel(self):
        calls = 0

        def lookup(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise socket.gaierror(11001, "NXDOMAIN")
            return []

        original_sleep = asyncio.sleep

        async def no_wait(_seconds):
            await original_sleep(0)

        with patch.object(tool.socket, "getaddrinfo", side_effect=lookup), \
                patch.object(tool, "health_request") as health, \
                patch.object(tool.asyncio, "sleep", no_wait):
            await tool.wait_for_edge("https://one-two-three-four.trycloudflare.com", "secret", "build", timeout=10)
        self.assertEqual(calls, 2)
        health.assert_called_once()

if __name__ == "__main__":
    unittest.main(verbosity=2)
