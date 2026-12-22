"""Temporary private multiplayer playtest for two Windows PCs."""

import argparse
import asyncio
from collections import deque
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import replace
import hashlib
from ipaddress import IPv4Address
import logging
import os
from http import HTTPStatus
from pathlib import Path
import re
import secrets
import socket
import struct
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler, ProxyHandler

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK, InvalidHandshake

import probe
from profiles import select_profile, profile_fingerprint, VANILLA_TEAMS
from world_tour import find_world_tour
from connection import (parse_invite, quick_hostname, direct_parameters, authority,
                        new_tls_identity, trusted_certificate)

HOST = "127.0.0.2"
GUEST = "127.0.0.3"
SESSION = "127.0.0.1"
GUEST_PORT = 29816
PLAYERS = ("192.0.2.1", "192.0.2.2")
PORTS = {"rooms": 29812, "redirector": 29813, "session": 29814}
PACKET = struct.Struct("!2s4sH4sH")
MAX_DATAGRAM = 8192
PING_PORT = 65520
PING_KINDS = (b"FP", b"FQ")
PING_SIZE = PACKET.size + 8
PROTOCOL = "8"
MATCH_PROTOCOL = "10"
MATCH_MODES = ("fives", "sixes", "futsal")
MATCH_STADIUMS = {1047, 1000, 1001, 1005, 1046, 1048, 1049, 1051, 1054, 1055, 1040, 1034, 1022, 1028, 1010, 1016, 1068}
READY = "ready/" + PROTOCOL
MAX_TUNNEL_ATTEMPTS = 3
DIAGNOSTICS = logging.getLogger("restreet.playtest")
SESSION_EVENTS = ContextVar("session_events", default=None)
CLOUDFLARED_SHA = "d0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba"


def user_event(message, kind="status"):
    callback = SESSION_EVENTS.get()
    if callback:
        callback(kind, message)
        return
    labels = {"invite": "Convite privado, envia apenas ao teu amigo:\n",
              "logs": "Registos e ficheiros temporários da partida: "}
    print(labels.get(kind, "") + message, flush=True)


def find_install(raw_path):
    if not raw_path.strip().strip('"'):
        raise ValueError("Indica a pasta da instalação do ReStreet.")
    root = Path(raw_path.strip().strip('"')).resolve()
    for base in (root, root / "base", root / "recompdata" / "base"):
        for binaries in (base / "Binaries", base / "Game", base):
            for assets in (base / "GameData", base / "Game", base):
                if (binaries / "fifastreet.exe").is_file() and (binaries / "rexruntime.dll").is_file() \
                        and (assets / "default.xex").is_file():
                    managed = base.name.casefold() == "base" and (
                        base != root or base.parent.name.casefold() == "recompdata" or
                        (base.parent / "settings.json").is_file())
                    return base.parent if managed else base, binaries, assets
    raise ValueError("Seleciona a pasta da instalação do ReStreet onde consegues jogar offline.")


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").digest()


def build_id(binaries, assets):
    files = (binaries / "fifastreet.exe", binaries / "rexruntime.dll", assets / "default.xex")
    return hashlib.sha256(b"".join(digest(path) for path in files)).hexdigest()


class Relay(asyncio.DatagramProtocol):
    def __init__(self, player, split_offset=0):
        self.split_offset = split_offset
        self.own = socket.inet_aton(PLAYERS[player])
        self.peer = socket.inet_aton(PLAYERS[1 - player])
        self.local_ports = {}
        self.game_targets = {}
        self.early_packets = deque(maxlen=96)
        self.early_count = 0
        self.early_dropped = 0
        self.outgoing = asyncio.Queue(96)
        self.received = False
        self.sent_count = 0
        self.received_count = 0
        self.unregistered_count = 0
        self.queue_full_count = 0
        self.ping_address = None
        self.ping_pending = {}
        self.ping_sent = 0
        self.ping_delivered = 0
        self.ping_replies = 0
        self.last_ping_log = 0.0

    def connection_made(self, transport):
        self.transport = transport
        self.port = transport.get_extra_info("sockname")[1]

    def connection_lost(self, _error):
        DIAGNOSTICS.info("UDP: enviados=%s entregues=%s sem_porta=%s fila_cheia=%s",
                         self.sent_count, self.received_count,
                         self.unregistered_count, self.queue_full_count)
        DIAGNOSTICS.info("UDP inicial: aguardaram_destino=%s descartados=%s pendentes=%s",
                         self.early_count, self.early_dropped, len(self.early_packets))
        DIAGNOSTICS.info("Ping: enviados=%s entregues=%s respostas=%s",
                         self.ping_sent, self.ping_delivered, self.ping_replies)

    def datagram_received(self, data, address):
        if not PACKET.size <= len(data) <= MAX_DATAGRAM:
            return
        kind, src, port, dest, dest_port = PACKET.unpack_from(data)
        if src != self.own or not port:
            return
        if kind in PING_KINDS:
            self.send_ping(data, address, kind, src, port, dest, dest_port)
            return
        if kind != b"FS":
            return
        if self.local_ports.get(port) != address:
            self.local_ports[port] = address
            DIAGNOSTICS.info("Porta UDP registada pelo jogo: %s", port)
        if not dest_port or len(data) == PACKET.size:
            return
        address_v4 = IPv4Address(dest)
        if address_v4.is_unspecified or address_v4.is_multicast or address_v4.is_reserved:
            return

        # XNet can advertise an address for the opponent that differs from the
        # address we assign to its relay. The tunnel only has one possible peer.
        if self.game_targets.get(port) != (dest, dest_port):
            self.game_targets[port] = (dest, dest_port)
            DIAGNOSTICS.info("Destino escolhido pelo jogo na porta %s: %s:%s",
                             port, address_v4, dest_port)
        packet = PACKET.pack(kind, src, port, self.peer, dest_port) + data[PACKET.size:]
        try:
            self.outgoing.put_nowait(packet)
        except asyncio.QueueFull:
            self.queue_full_count += 1
        else:
            self.sent_count += 1

        # The first outgoing FS packet identifies the native address used for
        # the peer. Deliver any earlier packets only after learning that address.
        for _ in range(len(self.early_packets)):
            pending_port, pending_packet = self.early_packets.popleft()
            if pending_port == port:
                self.deliver(pending_packet)
            else:
                self.early_packets.append((pending_port, pending_packet))

    def send_ping(self, data, address, kind, src, port, dest, dest_port):
        if len(data) != PING_SIZE or port != PING_PORT:
            return
        # FP with a zero destination registers the native runtime's separate ping socket.
        # Its server probe stays local; the HUD's opponent RTT must travel to the actual peer.
        registration = kind == b"FP" and dest == bytes(4) and dest_port == 0
        target = IPv4Address(dest)
        if not registration and (dest_port != PING_PORT or target.is_unspecified or
                                 target.is_multicast or target.is_reserved):
            return
        if self.ping_address != address:
            self.ping_address = address
            DIAGNOSTICS.info("Socket de ping nativo registado (porta %s)", PING_PORT)
        if registration:
            return
        payload = data[PACKET.size:]
        packet = PACKET.pack(kind, src, PING_PORT, self.peer, PING_PORT) + payload
        try:
            self.outgoing.put_nowait(packet)
        except asyncio.QueueFull:
            return
        self.ping_sent += 1
        if kind == b"FP":
            # The originating runtime sets the eight-byte timestamp. Preserve it byte-for-byte.
            if len(self.ping_pending) >= 8:
                self.ping_pending.pop(next(iter(self.ping_pending)))
            self.ping_pending[payload] = time.monotonic()

    def deliver_ping(self, data, kind, src_port, dest_port):
        if (len(data) != PING_SIZE or src_port != PING_PORT or dest_port != PING_PORT or
                self.ping_address is None):
            return
        self.transport.sendto(data, self.ping_address)
        self.ping_delivered += 1
        if kind == b"FQ":
            sent = self.ping_pending.pop(data[PACKET.size:], None)
            if sent is not None:
                now = time.monotonic()
                if now - sent <= 5:
                    self.ping_replies += 1
                    if not self.last_ping_log or now - self.last_ping_log >= 15:
                        self.last_ping_log = now
                        DIAGNOSTICS.info("Ping P2P nativo: %.1f ms", (now - sent) * 1000)

    def deliver(self, data):
        if not isinstance(data, bytes) or not PACKET.size < len(data) <= MAX_DATAGRAM:
            return
        kind, src, src_port, dest, dest_port = PACKET.unpack_from(data)
        if src != self.peer or not src_port or dest != self.own:
            return
        if kind in PING_KINDS:
            self.deliver_ping(data, kind, src_port, dest_port)
            return
        if kind != b"FS":
            return
        local_port = dest_port
        address = self.local_ports.get(local_port)
        if not address and self.split_offset:
            local_port = dest_port - self.split_offset
            address = self.local_ports.get(local_port)
        if not address:
            self.unregistered_count += 1
            return
        # Present the sender as the peer address that this game socket expects.
        target = self.game_targets.get(local_port)
        if target is None:
            # Socket registration may precede the first native send. An incoming
            # packet with the relay alias can poison XNet's initial handshake.
            if len(self.early_packets) == self.early_packets.maxlen:
                self.early_dropped += 1
            self.early_packets.append((local_port, data))
            self.early_count += 1
            if self.early_count == 1:
                DIAGNOSTICS.info("Pacote UDP inicial a aguardar destino na porta %s", local_port)
            return
        game_source, expected_port = target
        if self.split_offset and expected_port == src_port + self.split_offset:
            src_port = expected_port
        packet = PACKET.pack(kind, game_source, src_port, dest, local_port) + data[PACKET.size:]
        self.transport.sendto(packet, address)
        self.received_count += 1
        if not self.received:
            self.received = True
            user_event("Recebido tráfego de jogo do outro jogador.")
            DIAGNOSTICS.info("Primeiro pacote UDP do adversário entregue na porta %s", local_port)

    async def exchange(self, websocket):
        async def send():
            while True:
                await websocket.send(await self.outgoing.get())

        async def receive():
            async for data in websocket:
                self.deliver(data)

        # A normal WebSocket close can race with a queued UDP send when the
        # host exits. Both receive and send must treat it as normal shutdown.
        try:
            await run_until_one_ends(send(), receive())
        except ConnectionClosedOK:
            DIAGNOSTICS.info("Relay encerrado normalmente pelo outro jogador.")


async def run_until_one_ends(*operations):
    tasks = [asyncio.create_task(operation) for operation in operations]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def bridge(websocket, reader, writer):
    async def upload():
        while data := await reader.read(16384):
            await websocket.send(data)

    async def download():
        async for data in websocket:
            if not isinstance(data, bytes):
                return
            writer.write(data)
            await writer.drain()

    try:
        await run_until_one_ends(upload(), download())
    except (OSError, ConnectionClosed):
        pass
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()



def stop_process(process):
    with suppress(ProcessLookupError, OSError):
        code = process.poll() if isinstance(process, subprocess.Popen) else process.returncode
        if code is None:
            process.terminate()


@asynccontextmanager
async def tunnel(port, connector, timeout=75):
    if digest(connector).hex() != CLOUDFLARED_SHA:
        raise ValueError("O cloudflared.exe não corresponde à versão oficial indicada nas instruções.")
    process = await asyncio.create_subprocess_exec(
        str(connector), "tunnel", "--no-autoupdate", "--protocol", "http2", "--edge-ip-version", "4",
        "--url", f"http://127.0.0.1:{port}",
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    def record(line):
        DIAGNOSTICS.info("Cloudflare: %s", line.decode("utf-8", errors="replace").strip())

    async def announced():
        url = None
        registered = False
        api_error = None
        while line := await process.stdout.readline():
            record(line)
            if b"failed to request quick Tunnel" in line:
                if b"deadline exceeded" in line.lower() or b"timeout" in line.lower():
                    api_error = "Timeout da API do Cloudflare ao criar o túnel."
                else:
                    api_error = "A API do Cloudflare recusou a criação do túnel."
            for match in re.finditer(rb"https://([a-z0-9-]+\.trycloudflare\.com)(?![a-z0-9.-])", line):
                name = match.group(1).decode("ascii")
                if quick_hostname(name) and not url:
                    url = f"https://{name}"
                    user_event("Túnel criado. A estabelecer ligação ao Cloudflare…")
            if b"Registered tunnel connection" in line and not registered:
                registered = True
                user_event("Túnel ligado.")
            if url and registered:
                return url
        code = await process.wait()
        if api_error:
            raise OSError(api_error)
        raise OSError(f"O Cloudflare terminou antes de o relay entrar em linha (código {code}).")

    async def drain():
        while line := await process.stdout.readline():
            record(line)

    drain_task = None
    try:
        try:
            url = await asyncio.wait_for(announced(), timeout)
        except TimeoutError:
            raise OSError("O relay Cloudflare não entrou em linha. Nenhum convite foi criado.") from None
        drain_task = asyncio.create_task(drain())
        yield url, process
    finally:
        stop_process(process)
        if drain_task is None:
            await process.communicate()
        else:
            await drain_task
            await process.wait()



class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def health_request(url, secret, fingerprint, tls=None, direct=False, protocol=PROTOCOL):
    handlers = [NoRedirect()]
    if tls is not None:
        handlers.append(HTTPSHandler(context=tls))
    if direct:
        handlers.append(ProxyHandler({}))
    opener = build_opener(*handlers)
    request = Request(url + "/health", headers=invite_headers(secret, fingerprint, protocol))
    with opener.open(request, timeout=5) as response:
        if response.status != 200 or response.read(64).strip() != b"ReStreet playtest ready":
            raise OSError("Resposta de saúde inválida.")


def health_error(error):
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(reason, socket.gaierror):
        return f"DNS: {reason}"
    if isinstance(reason, ssl.SSLError):
        return f"TLS: {reason}"
    if isinstance(reason, TimeoutError):
        return f"Timeout: {reason}"
    return f"Ligação: {reason}"


async def wait_for_edge(url, secret, fingerprint, timeout=180, process=None):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    name = urlsplit(url).hostname
    last_error = "DNS ainda indisponível"
    while loop.time() < deadline:
        if process is not None and process.returncode is not None:
            raise OSError(f"Cloudflared terminou durante a validação (código {process.returncode}).")
        user_event("A aguardar resolução DNS do túnel…")
        try:
            await asyncio.wait_for(asyncio.to_thread(socket.getaddrinfo, name, 443,
                                                      type=socket.SOCK_STREAM), 5)
            user_event("DNS disponível. A verificar relay público…")
            await asyncio.to_thread(health_request, url, secret, fingerprint)
            user_event("Relay público disponível.")
            return
        except (OSError, TimeoutError) as error:
            last_error = health_error(error)
            DIAGNOSTICS.info("Verificação pública: %s", last_error)
        remaining = deadline - loop.time()
        if remaining > 0:
            await asyncio.sleep(min(5, remaining))
    raise OSError(f"Relay indisponível após {timeout} s: {last_error}.")


async def verify_local(url, secret, fingerprint, tls=None, protocol=PROTOCOL):
    user_event("A verificar servidor local…")
    try:
        await asyncio.to_thread(health_request, url, secret, fingerprint, tls, True, protocol)
    except OSError as error:
        raise OSError(f"O servidor local não respondeu: {health_error(error)}") from None
    user_event("Servidor local disponível.")


def invite_headers(secret, fingerprint, protocol=PROTOCOL):
    return {"Authorization": f"Bearer {secret}", "X-ReStreet-Build": fingerprint,
            "X-ReStreet-Protocol": protocol}


@asynccontextmanager
async def public_relay(port, connector, secret, fingerprint, tunnel_timeout=75, public_timeout=180):
    for attempt in range(1, MAX_TUNNEL_ATTEMPTS + 1):
        user_event(f"A abrir o relay temporário ({attempt}/{MAX_TUNNEL_ATTEMPTS}).")
        async with AsyncExitStack() as stack:
            try:
                url, process = await stack.enter_async_context(tunnel(port, connector, tunnel_timeout))
                await wait_for_edge(url, secret, fingerprint, public_timeout, process)
            except OSError as error:
                DIAGNOSTICS.warning("Tentativa %s: %s", attempt, error)
                if attempt == MAX_TUNNEL_ATTEMPTS:
                    raise OSError(f"{error} Consulta o teste.log desta partida.") from None
                user_event("O relay falhou antes do convite. A tentar novamente.")
            else:
                yield url, process
                return
        await asyncio.sleep(2 ** attempt)


async def open_relay(player, address, stack, split_offset=0):
    transport, relay = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: Relay(player, split_offset), local_addr=(address, 0))
    stack.callback(transport.close)
    return relay


def match_player_name(value, fallback):
    name = value.strip() if isinstance(value, str) else ""
    if not name:
        return fallback
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,31}", name):
        raise ValueError("Invalid P2P player name.")
    return name


async def play(stack, install, run, player, relay, online, offset=0, ready=None, disconnected=None, world_tour_save=None, player_name=None):
    root, binaries, data = install
    label = "AB"[player]
    player_name = player_name or probe.PLAYERS[player]
    process = probe.launch(root, data, run / "Binaries", run, label, offset, False,
                           probe.guest_server(stack, player_name), True, True,
                           online, PLAYERS[player], keyboard=True, source_bin=binaries,
                           udp_relay=f"{online}:{relay.port}", world_tour_save=world_tour_save, player_name=player_name)
    try:
        user_event("Quando aparecer MATCH SETUP, confirma KICK-OFF com J, Enter ou A no comando.")
        while process.poll() is None and not (disconnected and disconnected.is_set()):
            if ready and ready.is_set():
                user_event("Os dois jogos confirmaram a ligação. Podem jogar até ao apito final.")
                ready = None
            await asyncio.sleep(.25)
        if disconnected and disconnected.is_set():
            user_event("A ligação do convidado fechou. Cria outro convite para repetir.")
        if process.poll() not in (0, None):
            raise OSError(f"O jogo fechou com o código 0x{process.returncode:08x}. Consulta o game.log.")
    finally:
        stop_process(process)
        with suppress(subprocess.TimeoutExpired):
            await asyncio.to_thread(process.wait, 5)


async def host(args, stack, install, run, fingerprint):
    secret = secrets.token_hex(16)
    connected = asyncio.Event()
    disconnected = asyncio.Event()
    connections = asyncio.Semaphore(12)
    dynamic = getattr(args, "dynamic_match", False)
    protocol = MATCH_PROTOCOL if dynamic else PROTOCOL
    host_name = match_player_name(getattr(args, "player_name", ""), "Player 1") if dynamic else probe.PLAYERS[0]
    room = None
    if dynamic:
        if args.mode not in MATCH_MODES or args.stadium not in MATCH_STADIUMS:
            raise ValueError("Invalid match mode or stadium.")
        if args.team not in args.allowed_teams:
            raise ValueError("Your selected team is unavailable in this profile.")

    def authenticate(connection, request):
        auth = request.headers.get_all("Authorization")
        if len(auth) != 1 or not auth[0].isascii() or not secrets.compare_digest(auth[0], f"Bearer {secret}"):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Convite inválido.")
        if request.headers.get_all("X-ReStreet-Protocol") != [protocol]:
            return connection.respond(HTTPStatus.UPGRADE_REQUIRED, "Usem o mesmo ZIP de teste.")
        peer_build = request.headers.get_all("X-ReStreet-Build")
        if peer_build != [fingerprint]:
            peer_hash = peer_build[0][:12] if len(peer_build) == 1 and re.fullmatch(r"[0-9a-f]{64}", peer_build[0]) else "inválido"
            DIAGNOSTICS.warning("Dados incompatíveis: local=%s convidado=%s", fingerprint[:12], peer_hash)
            return connection.respond(HTTPStatus.CONFLICT, "Os dois PCs precisam do mesmo perfil, versão e dados de jogo.")
        name = request.path[1:]
        if name == "health":
            return connection.respond(HTTPStatus.OK, "ReStreet playtest ready")
        if dynamic and name == "game":
            selected = request.headers.get_all("X-ReStreet-Team")
            if (len(selected) != 1 or not re.fullmatch(r"[0-9]{1,10}", selected[0]) or
                    int(selected[0]) not in args.allowed_teams):
                return connection.respond(HTTPStatus.UNPROCESSABLE_ENTITY, "Select a valid team in the same profile.")
            names = request.headers.get_all("X-ReStreet-Player")
            try:
                guest_name = match_player_name(names[0], "Player 2") if len(names) == 1 else ""
            except ValueError:
                guest_name = ""
            if not guest_name or guest_name.casefold() == host_name.casefold():
                return connection.respond(HTTPStatus.BAD_REQUEST, "Choose a valid, distinct P2P player name.")
        if name != "game" and name not in PORTS:
            return connection.respond(HTTPStatus.NOT_FOUND, "Caminho inválido.")
        if name != "game" and (not connected.is_set() or disconnected.is_set()):
            return connection.respond(HTTPStatus.FORBIDDEN, "Liga primeiro o convidado.")

    async def route(websocket):
        nonlocal room
        name = websocket.request.path[1:]
        if name == "game":
            if connected.is_set():
                await websocket.close(1008, "A sala já tem convidado")
                return
            if dynamic:
                guest_team = int(websocket.request.headers["X-ReStreet-Team"])
                guest_name = match_player_name(websocket.request.headers["X-ReStreet-Player"], "Player 2")
                probe.PLAYERS = (host_name, guest_name)
                room = start_room()
                probe.seed_test_room(args.mode, HOST, stadium=args.stadium,
                                     host_team=args.team, guest_team=guest_team)
                DIAGNOSTICS.info("Private match: mode=%s stadium=%s host_team=%s guest_team=%s",
                                 args.mode, args.stadium, args.team, guest_team)
            connected.set()
            try:
                await websocket.send("ready/" + protocol)
                await relay.exchange(websocket)
            except ConnectionClosed:
                pass
            finally:
                disconnected.set()
            return
        if connections.locked():
            await websocket.close(1013, "Tenta novamente")
            return
        async with connections:
            try:
                address = SESSION if name == "session" else HOST
                reader, writer = await asyncio.open_connection(address, PORTS[name], local_addr=(GUEST, 0))
            except OSError:
                await websocket.close(1011, "O anfitrião está indisponível")
                return
            await bridge(websocket, reader, writer)

    user_event("A iniciar servidor local…")
    def start_room():
        return probe.start_room_servers(stack, HOST,
            players_by_ip={HOST: probe.PLAYERS[0], SESSION: probe.PLAYERS[0], GUEST: probe.PLAYERS[1]},
            fixture=args.mode if dynamic else "fives", invite_test=True, game_ip=SESSION, guest_endpoint=(GUEST, SESSION, GUEST_PORT))
    teams = args.profile.teams if getattr(args, "profile", None) else VANILLA_TEAMS
    if not dynamic:
        room = start_room()
        probe.seed_test_room("fives", HOST, host_team=teams[0], guest_team=teams[1])
    relay = await open_relay(0, HOST, stack, 1000 if args.local else 0)
    direct = not args.local and getattr(args, "method", "cloudflare") == "direct"
    bind, listen_port, tls, certificate = "127.0.0.1", 0, None, None
    if direct:
        local_ip, advertised = direct_parameters(args.bind, args.advertise, args.port)
        bind, listen_port = str(local_ip), args.port
        tls, certificate = new_tls_identity(local_ip, advertised, run)
    async with serve(route, bind, listen_port, ssl=tls, process_request=authenticate, origins=[None],
                     compression=None, max_size=16384, close_timeout=2, server_header=None
                     ) as server, AsyncExitStack() as connector_stack:
        port = server.sockets[0].getsockname()[1]
        connector_process = None
        if direct:
            local_url = f"https://{authority(local_ip, port)}"
            await verify_local(local_url, secret, fingerprint, trusted_certificate(certificate), protocol)
            url = f"restreet://{authority(advertised, port)}"
            fragment = f"{secret}.{certificate}"
            user_event(f"Ligação direta disponível em {authority(advertised, port)}.")
        else:
            url = f"http://127.0.0.1:{port}"
            await verify_local(url, secret, fingerprint)
            if not args.local:
                url, connector_process = await connector_stack.enter_async_context(
                    public_relay(port, args.cloudflared, secret, fingerprint,
                                 getattr(args, "tunnel_timeout", 75),
                                 getattr(args, "public_timeout", 180)))
            fragment = secret
        user_event(f"{url}#{fragment}", kind="invite")
        user_event("Convite criado. A aguardar jogador…")
        async def game_session():
            try:
                await asyncio.wait_for(connected.wait(), 600)
            except TimeoutError:
                raise OSError("O convite expirou após 10 minutos. Abre um novo teste.") from None
            user_event("Jogador ligado. A iniciar o jogo…")
            await play(stack, install, run, 0, relay, HOST, 1000 if args.local else 0,
                       room.peer_connection_confirmed, disconnected, getattr(args, "world_tour_save", None))

        async def watch_connector():
            code = await connector_process.wait()
            raise OSError(f"Cloudflared encerrou durante a sessão (código {code}).")

        if connector_process is not None:
            await run_until_one_ends(game_session(), watch_connector())
        else:
            await game_session()



async def guest(args, stack, install, run, fingerprint):
    invitation = parse_invite(args.invite or input("Cola o convite privado: ").strip(), args.local)
    protocol = MATCH_PROTOCOL if getattr(args, "dynamic_match", False) else PROTOCOL
    headers = invite_headers(invitation.secret, fingerprint, protocol)
    if protocol == MATCH_PROTOCOL:
        headers["X-ReStreet-Team"] = str(args.team)
        headers["X-ReStreet-Player"] = match_player_name(getattr(args, "player_name", ""), "Player 2")
    user_event("A ligar por IP direto…" if invitation.direct else "A ligar ao relay…")

    def dial(name):
        options = {"ssl": invitation.tls, "proxy": None} if invitation.direct else {}
        return connect(f"{invitation.endpoint}/{name}", additional_headers=headers, compression=None,
                       max_size=16384, open_timeout=15, ping_interval=10, ping_timeout=12, close_timeout=2,
                       **options)

    def proxy(name):
        async def forward(reader, writer):
            try:
                async with dial(name) as websocket:
                    await bridge(websocket, reader, writer)
            except (OSError, InvalidHandshake, ConnectionClosed):
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
        return forward

    relay = await open_relay(1, GUEST, stack, 1000 if args.local else 0)
    async with dial("game") as websocket, AsyncExitStack() as listeners:
        if await asyncio.wait_for(websocket.recv(), 10) != "ready/" + protocol:
            raise ValueError("Peçam um convite criado com a mesma versão do ZIP de teste.")
        for name, port in PORTS.items():
            address, port = (SESSION, GUEST_PORT) if name == "session" else (GUEST, port)
            listener = await asyncio.start_server(proxy(name), address, port)
            await listeners.enter_async_context(listener)
        user_event("Ligação autenticada. A iniciar o jogo…")
        await asyncio.sleep(4)
        await run_until_one_ends(relay.exchange(websocket),
            play(stack, install, run, 1, relay, GUEST, 1000 if args.local else 0, None, None,
                 getattr(args, "world_tour_save", None), headers.get("X-ReStreet-Player")))


def saved_install(settings):
    try:
        return settings.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def selected_install(settings, path=None):
    if path is None:
        saved = saved_install(settings)
        if saved:
            user_event(f"Pasta guardada: {saved}")
        path = input("Cola a pasta do ReStreet" + (" ou prime Enter" if saved else "") + ": ").strip() or saved
    install = find_install(path)
    fingerprint = build_id(*install[1:])
    temporary = settings.with_name(settings.name + f".{os.getpid()}.tmp")
    try:
        temporary.write_text(str(install[0]) + "\n", encoding="utf-8")
        temporary.replace(settings)
    finally:
        temporary.unlink(missing_ok=True)
    user_event(f"Instalação encontrada. Versão de jogo {fingerprint[:12]}.")
    user_event("Pasta guardada para a próxima vez.")
    return install, fingerprint


async def run_match(role, args, install, run, fingerprint):
    # On Windows, Proactor transports have to close while their loop is running.
    original_players = probe.PLAYERS
    try:
        with ExitStack() as stack:
            await (host if role == "host" else guest)(args, stack, install, run, fingerprint)
    finally:
        if role == "host":
            probe.PLAYERS = original_players
    await asyncio.sleep(0)


def execute(role, args, folder, settings):
    install, fingerprint = selected_install(settings, args.install)
    if role != "check":
        asyncio.run(start_session(role, args, folder, install, fingerprint))


async def start_session(role, args, folder, install, fingerprint):
    if role == "host" and not args.local and getattr(args, "method", "cloudflare") == "cloudflare":
        args.cloudflared = (args.cloudflared or folder / "cloudflared.exe").resolve()
        if not args.cloudflared.is_file():
            raise ValueError("Para criar partidas, coloca cloudflared.exe ao lado desta ferramenta.")
    root = (args.scratch_dir or folder / "Testes").resolve()
    root.mkdir(exist_ok=True, parents=True)
    run = Path(tempfile.mkdtemp(prefix="friend-match-", dir=root))
    user_event(str(run), kind="logs")
    handler = logging.FileHandler(run / "teste.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    DIAGNOSTICS.setLevel(logging.INFO)
    DIAGNOSTICS.addHandler(handler)
    native_event = probe.event
    probe.event = DIAGNOSTICS.info
    try:
        profile = select_profile(install, getattr(args, "profile_id", "vanilla"))
        args.world_tour_save = None
        if getattr(args, "world_tour", False):
            args.world_tour_save = find_world_tour(install, profile, getattr(args, "save_file", None))
            profile = replace(profile, teams=(0, 0), matchup="World Tour vs World Tour")
            DIAGNOSTICS.info("World Tour: save local selecionado (%s); será usada uma cópia.",
                             args.world_tour_save.file.name)
        if getattr(args, "dynamic_match", False) and not getattr(args, "world_tour", False):
            # The match configuration is negotiated after authentication. A team's
            # selection is independent of the installed gameplay fingerprint.
            profile = replace(profile, teams=(-1, -1), matchup="Selected teams")
        args.profile = profile
        user_event(f"A verificar os ficheiros de {profile.label}…")
        DIAGNOSTICS.info("Versão base: %s", fingerprint[:12])
        def report_file(name, checksum):
            DIAGNOSTICS.info("Dados SHA256 %s %s", checksum, name)
        fingerprint = await asyncio.to_thread(profile_fingerprint, fingerprint, profile, report_file)
        install = (install[0], install[1], profile.data)
        DIAGNOSTICS.info("Perfil: %s (%s); partida: %s; dados=%s",
                         profile.label, profile.id, profile.matchup, fingerprint[:12])
        user_event(f"{profile.label} · {profile.matchup}")
        DIAGNOSTICS.info("Ferramenta para 1v1, protocolo %s, papel=%s, jogo=%s",
                         MATCH_PROTOCOL if getattr(args, "dynamic_match", False) else PROTOCOL, role, fingerprint[:12])
        await asyncio.to_thread(probe.prepare_binaries, install[0], run / "Binaries",
                                "A" if role == "host" else "B", source_bin=install[1])
        await run_match(role, args, install, run, fingerprint)
    except (OSError, ValueError, TimeoutError, ConnectionClosed, InvalidHandshake) as error:
        DIAGNOSTICS.warning("Fim por erro: %s", error_message(error))
        raise
    finally:
        probe.event = native_event
        DIAGNOSTICS.removeHandler(handler)
        handler.close()


def error_message(error):
    if isinstance(error, InvalidHandshake):
        status = getattr(getattr(error, "response", None), "status_code", None)
        reason = {400: "Invalid P2P player name.", 401: "Convite inválido.", 409: "Os dados de jogo são diferentes. Enviem os dois teste.log para comparar.",
                  426: "Os dois PCs precisam da mesma versão da ferramenta.",
                  422: "Seleciona uma equipa válida no mesmo perfil do anfitrião."}
        return reason.get(status, "Não foi possível ligar. Pede um convite novo ao anfitrião.")
    if isinstance(error, ConnectionClosed):
        return "A ligação ao relay fechou. Cria ou pede um novo convite."
    return str(error) or "A ligação ao relay não respondeu a tempo."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", nargs="?", choices=("host", "guest", "check"))
    parser.add_argument("--install")
    parser.add_argument("--profile-id", default="vanilla", help="Perfil instalado do Mod Switcher")
    parser.add_argument("--world-tour", action="store_true", help="Usa uma cópia do teu save World Tour")
    parser.add_argument("--save-file", type=Path, help="Ficheiro Settings do perfil World Tour")
    parser.add_argument("--invite")
    parser.add_argument("--scratch-dir", type=Path)
    parser.add_argument("--cloudflared", type=Path)
    parser.add_argument("--method", choices=("direct", "cloudflare"), default="direct")
    parser.add_argument("--bind", default="", help="Endereço IP da interface do anfitrião")
    parser.add_argument("--advertise", help="IP público ou IP acessível ao convidado, se diferente do local")
    parser.add_argument("--port", type=int, default=29817)
    parser.add_argument("--tunnel-timeout", type=int, default=75)
    parser.add_argument("--public-timeout", type=int, default=180)
    parser.add_argument("--local", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.tunnel_timeout < 1 or args.public_timeout < 1:
        parser.error("Os timeouts precisam de ser positivos.")
    folder = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    settings = folder / "instalacao.txt"
    if args.role:
        execute(args.role, args, folder, settings)
        return
    roles = {"1": "host", "2": "guest", "3": "check"}
    while True:
        user_event("\nReStreet 1v1")
        choice = input("1. Criar partida  2. Aceitar convite  3. Verificar instalação  0. Sair\n> ").strip()
        if choice == "0":
            return
        if choice not in roles:
            user_event("Seleciona 1, 2, 3 ou 0.")
            continue
        try:
            execute(roles[choice], args, folder, settings)
        except (OSError, ValueError, TimeoutError, ConnectionClosed, InvalidHandshake) as error:
            user_event(error_message(error))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TimeoutError, ConnectionClosed, InvalidHandshake) as error:
        sys.exit(error_message(error))
    except (KeyboardInterrupt, EOFError):
        sys.exit("Teste cancelado.")
