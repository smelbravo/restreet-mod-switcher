"""Temporary private Vanilla playtest for two Windows PCs."""

import argparse
import asyncio
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, suppress
import hashlib
from http import HTTPStatus
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidHandshake

import probe

HOST = "127.0.0.2"
GUEST = "127.0.0.3"
SESSION = "127.0.0.1"
GUEST_PORT = 29816
PLAYERS = ("192.0.2.1", "192.0.2.2")
PORTS = {"rooms": 29812, "redirector": 29813, "session": 29814}
PACKET = struct.Struct("!2s4sH4sH")
MAX_DATAGRAM = 8192
CLOUDFLARED_SHA = "d0e5ea55d46d0d28e5b55029f5a960b08751594634eb75e43652aeeb0082bcba"


def find_install(raw_path):
    root = Path(raw_path.strip().strip('"')).resolve()
    for binaries in (root / "Binaries", root / "Game", root):
        for assets in (root / "GameData", root / "Game", root):
            if (binaries / "fifastreet.exe").is_file() and (binaries / "rexruntime.dll").is_file() \
                    and (assets / "default.xex").is_file():
                return root, binaries, assets
    raise ValueError("Seleciona a pasta da instalação do ReStreet onde consegues jogar offline.")


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").digest()


def build_id(binaries, assets):
    files = (binaries / "fifastreet.exe", binaries / "rexruntime.dll", assets / "default.xex")
    return hashlib.sha256(b"".join(digest(path) for path in files)).hexdigest()


class Relay(asyncio.DatagramProtocol):
    def __init__(self, player):
        self.own = socket.inet_aton(PLAYERS[player])
        self.peer = socket.inet_aton(PLAYERS[1 - player])
        self.local_ports = {}
        self.outgoing = asyncio.Queue(96)
        self.received = False

    def connection_made(self, transport):
        self.transport = transport
        self.port = transport.get_extra_info("sockname")[1]

    def datagram_received(self, data, address):
        if not PACKET.size <= len(data) <= MAX_DATAGRAM:
            return
        kind, src, port, dest, dest_port = PACKET.unpack_from(data)
        if kind != b"FS" or src != self.own or not port:
            return
        self.local_ports[port] = address
        if dest == self.peer and dest_port and len(data) > PACKET.size:
            with suppress(asyncio.QueueFull):
                self.outgoing.put_nowait(data)

    def deliver(self, data):
        if not isinstance(data, bytes) or not PACKET.size < len(data) <= MAX_DATAGRAM:
            return
        kind, src, src_port, dest, dest_port = PACKET.unpack_from(data)
        if kind != b"FS" or src != self.peer or not src_port or dest != self.own:
            return
        if address := self.local_ports.get(dest_port):
            self.transport.sendto(data, address)
            if not self.received:
                self.received = True
                probe.event("Recebido tráfego de jogo do outro jogador.")

    async def exchange(self, websocket):
        async def send():
            while True:
                await websocket.send(await self.outgoing.get())

        async def receive():
            async for data in websocket:
                self.deliver(data)

        await run_until_one_ends(send(), receive())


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


def parse_invite(raw, allow_local):
    address = urlsplit(raw)
    remote = address.scheme == "https" and re.fullmatch(r"[a-z0-9-]+\.trycloudflare\.com", address.netloc)
    local = allow_local and address.scheme == "http" and re.fullmatch(r"127\.0\.0\.1:\d{1,5}", address.netloc)
    if not (remote or local) or address.path not in ("", "/") or address.query \
            or not re.fullmatch(r"[0-9a-f]{32}", address.fragment):
        raise ValueError("O convite está incompleto. Pede um convite novo ao anfitrião.")
    return ("wss" if remote else "ws") + "://" + address.netloc, address.fragment


def stop_process(process):
    with suppress(ProcessLookupError, OSError):
        code = process.poll() if isinstance(process, subprocess.Popen) else process.returncode
        if code is None:
            process.terminate()


@asynccontextmanager
async def tunnel(port, connector):
    if digest(connector).hex() != CLOUDFLARED_SHA:
        raise ValueError("O cloudflared.exe não corresponde à versão oficial indicada nas instruções.")
    process = await asyncio.create_subprocess_exec(
        str(connector), "tunnel", "--no-autoupdate", "--protocol", "http2", "--edge-ip-version", "4",
        "--url", f"http://127.0.0.1:{port}",
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    probe.event("A abrir o relay temporário.")

    async def announced():
        url = None
        registered = False
        while line := await process.stdout.readline():
            if match := re.search(rb"https://[a-z0-9-]+\.trycloudflare\.com", line):
                url = match.group().decode("ascii")
            registered = registered or b"Registered tunnel connection" in line
            if url and registered:
                return url
        raise OSError("O Cloudflare terminou antes de o relay entrar em linha.")

    async def drain():
        while await process.stdout.readline():
            pass

    drain_task = None
    try:
        try:
            url = await asyncio.wait_for(announced(), 55)
        except TimeoutError:
            raise OSError("O relay Cloudflare não entrou em linha. Nenhum convite foi criado.") from None
        drain_task = asyncio.create_task(drain())
        yield url
    finally:
        stop_process(process)
        if drain_task is None:
            await process.communicate()
        else:
            await drain_task
            await process.wait()


async def wait_for_edge(url, secret, fingerprint):
    request = Request(url + "/health", headers={
        "Authorization": f"Bearer {secret}", "X-ReStreet-Build": fingerprint,
    })

    def check():
        try:
            with urlopen(request, timeout=5) as response:
                return response.read(64).strip() == b"ReStreet playtest ready"
        except (OSError, TimeoutError):
            return False

    for attempt in range(6):
        if await asyncio.to_thread(check):
            return
        if attempt != 5:
            await asyncio.sleep(2)
    raise OSError("O endereço público do relay ainda não responde. Tenta criar um novo convite.")


async def open_relay(player, address, stack):
    transport, relay = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: Relay(player), local_addr=(address, 0))
    stack.callback(transport.close)
    return relay


async def play(stack, install, run, player, relay, online, offset=0, ready=None, disconnected=None):
    root, binaries, data = install
    label = "AB"[player]
    process = probe.launch(root, data, run / "Binaries", run, label, offset, False,
                           probe.guest_server(stack, probe.PLAYERS[player]), True, True,
                           online, PLAYERS[player], keyboard=True, source_bin=binaries,
                           udp_relay=f"{online}:{relay.port}")
    probe.event("Quando aparecer MATCH SETUP, confirma KICK-OFF com J, Enter ou A no comando.")
    while process.poll() is None and not (disconnected and disconnected.is_set()):
        if ready and ready.is_set():
            probe.event("Os dois jogos confirmaram a ligação. Podem jogar até ao apito final.")
            ready = None
        await asyncio.sleep(.25)
    if disconnected and disconnected.is_set():
        probe.event("A ligação do convidado fechou. Cria outro convite para repetir.")
    if process.poll() not in (0, None):
        raise OSError(f"O jogo fechou com o código 0x{process.returncode:08x}. Consulta o game.log.")


async def host(args, stack, install, run, fingerprint):
    secret = secrets.token_hex(16)
    connected = asyncio.Event()
    disconnected = asyncio.Event()
    connections = asyncio.Semaphore(12)

    def authenticate(connection, request):
        auth = request.headers.get_all("Authorization")
        if len(auth) != 1 or not auth[0].isascii() or not secrets.compare_digest(auth[0], f"Bearer {secret}"):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Convite inválido.")
        if request.headers.get_all("X-ReStreet-Build") != [fingerprint]:
            return connection.respond(HTTPStatus.CONFLICT, "Os dois PCs precisam da mesma versão Vanilla.")
        name = request.path[1:]
        if name == "health":
            return connection.respond(HTTPStatus.OK, "ReStreet playtest ready")
        if name != "game" and name not in PORTS:
            return connection.respond(HTTPStatus.NOT_FOUND, "Caminho inválido.")
        if name != "game" and (not connected.is_set() or disconnected.is_set()):
            return connection.respond(HTTPStatus.FORBIDDEN, "Liga primeiro o convidado.")

    async def route(websocket):
        name = websocket.request.path[1:]
        if name == "game":
            if connected.is_set():
                await websocket.close(1008, "A sala já tem convidado")
                return
            connected.set()
            try:
                await websocket.send("ready")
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

    room = probe.start_room_servers(stack, HOST,
        players_by_ip={HOST: probe.PLAYERS[0], SESSION: probe.PLAYERS[0], GUEST: probe.PLAYERS[1]},
        fixture="fives", invite_test=True, game_ip=SESSION, guest_endpoint=(GUEST, SESSION, GUEST_PORT))
    probe.seed_test_room("fives", HOST, host_team=1354, guest_team=1370)
    relay = await open_relay(0, HOST, stack)
    async with serve(route, "127.0.0.1", 0, process_request=authenticate, origins=[None],
                     compression=None, max_size=16384, close_timeout=2, server_header=None
                     ) as server, AsyncExitStack() as connector_stack:
        port = server.sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        if not args.local:
            url = await connector_stack.enter_async_context(tunnel(port, args.cloudflared))
            await wait_for_edge(url, secret, fingerprint)
        probe.event(f"Convite privado, envia apenas ao teu amigo:\n{url}#{secret}")
        try:
            await asyncio.wait_for(connected.wait(), 600)
        except TimeoutError:
            raise OSError("O convite expirou após 10 minutos. Abre um novo teste.") from None
        await play(stack, install, run, 0, relay, HOST, 1000 if args.local else 0,
                   room.peer_connection_confirmed, disconnected)


async def guest(args, stack, install, run, fingerprint):
    endpoint, secret = parse_invite(args.invite or input("Cola o convite privado: ").strip(), args.local)
    headers = {"Authorization": f"Bearer {secret}", "X-ReStreet-Build": fingerprint}

    def dial(name):
        return connect(f"{endpoint}/{name}", additional_headers=headers, compression=None,
                       max_size=16384, open_timeout=15, ping_interval=10, ping_timeout=12, close_timeout=2)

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

    relay = await open_relay(1, GUEST, stack)
    async with dial("game") as websocket:
        if await asyncio.wait_for(websocket.recv(), 10) != "ready":
            raise ValueError("A sala já tem um convidado.")
        for name, port in PORTS.items():
            address, port = (SESSION, GUEST_PORT) if name == "session" else (GUEST, port)
            listener = await asyncio.start_server(proxy(name), address, port)
            stack.callback(listener.close)
        await asyncio.sleep(4)
        await run_until_one_ends(relay.exchange(websocket),
            play(stack, install, run, 1, relay, GUEST, 1000 if args.local else 0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", nargs="?", choices=("host", "guest", "check"))
    parser.add_argument("--install")
    parser.add_argument("--invite")
    parser.add_argument("--scratch-dir", type=Path)
    parser.add_argument("--cloudflared", type=Path)
    parser.add_argument("--local", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    role = args.role or {"1": "host", "2": "guest", "3": "check"}.get(
        input("ReStreet 1v1 Vanilla\n1. Criar partida  2. Aceitar convite  3. Verificar instalação\n> ").strip())
    if not role:
        raise ValueError("Seleciona 1, 2 ou 3.")
    install = find_install(args.install or input("Cola a pasta do ReStreet: "))
    fingerprint = build_id(*install[1:])
    probe.event(f"Instalação encontrada. Versão de jogo {fingerprint[:12]}.")
    if role == "check":
        return
    folder = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    if role == "host" and not args.local:
        args.cloudflared = (args.cloudflared or folder / "cloudflared.exe").resolve()
        if not args.cloudflared.is_file():
            raise ValueError("Para criar partidas, coloca cloudflared.exe ao lado desta ferramenta.")
    root = (args.scratch_dir or folder / "Testes").resolve()
    root.mkdir(exist_ok=True, parents=True)
    run = Path(tempfile.mkdtemp(prefix="friend-match-", dir=root))
    probe.event(f"Registos e ficheiros temporários da partida: {run}")
    with ExitStack() as stack:
        probe.prepare_binaries(install[0], run / "Binaries", "A" if role == "host" else "B",
                               source_bin=install[1])
        asyncio.run((host if role == "host" else guest)(args, stack, install, run, fingerprint))


if __name__ == "__main__":
    try:
        main()
    except InvalidHandshake as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        reason = {401: "Convite inválido.", 409: "Instalem a mesma versão do ReStreet Vanilla."}
        sys.exit(reason.get(status, "Não foi possível ligar. Pede um convite novo ao anfitrião."))
    except (OSError, ValueError, TimeoutError, ConnectionClosed) as error:
        sys.exit(str(error))
    except (KeyboardInterrupt, EOFError):
        sys.exit("Teste cancelado.")
