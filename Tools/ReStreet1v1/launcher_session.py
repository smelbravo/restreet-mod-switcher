"""Private launcher transport worker. Requests and events use UTF-8 JSON lines."""
import asyncio
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import friend_test as session
from profiles import select_profile


# The launcher translates English source strings using its selected UI language.
# Keep the standalone tester and diagnostic logs in Portuguese.
STATUS = {
    "A iniciar servidor local…": "Starting local server…",
    "A verificar servidor local…": "Checking local server…",
    "Servidor local disponível.": "Local server ready.",
    "Convite criado. A aguardar jogador…": "Invite ready. Waiting for the other player.",
    "Jogador ligado. A iniciar o jogo…": "Player connected. Starting game…",
    "A ligar por IP direto…": "Connecting to player…",
    "Ligação autenticada. A iniciar o jogo…": "Player connected. Starting game…",
    "Quando aparecer MATCH SETUP, confirma KICK-OFF com J, Enter ou A no comando.": "Confirm Kick-Off in Match Setup.",
    "Recebido tráfego de jogo do outro jogador.": "Game connection established.",
    "Os dois jogos confirmaram a ligação. Podem jogar até ao apito final.": "Game connection established.",
    "A ligação do convidado fechou. Cria outro convite para repetir.": "Session ended.",
}
ERRORS = {
    "Invalid P2P player name.": "Choose a valid, distinct P2P player name.",
    "A ligação ao relay fechou. Cria ou pede um novo convite.": "Connection lost. Create or request a new invite.",
    "Convite inválido.": "Invalid invite. Request a new invite.",
    "O convite está incompleto ou é inválido. Pede um convite novo ao anfitrião.": "Invalid invite. Request a new invite.",
    "Os dados de jogo são diferentes. Enviem os dois teste.log para comparar.": "Game data differs. Compare both teste.log files.",
    "Os dois PCs precisam da mesma versão da ferramenta.": "Both players need the same launcher version.",
    "Peçam um convite criado com a mesma versão do ZIP de teste.": "Both players need the same launcher version.",
    "Seleciona uma equipa válida no mesmo perfil do anfitrião.": "Select a team in the active profile.",
    "Select a valid team in the active profile.": "Select a team in the active profile.",
    "O convite expirou após 10 minutos. Abre um novo teste.": "Invite expired. Create a new invite.",
    "Não foi possível ligar. Pede um convite novo ao anfitrião.": "Could not connect. Request a new invite.",
    "Não encontrei um save neste perfil. Cria ou escolhe uma equipa World Tour no jogo primeiro.": "Create or select a World Tour team in this profile first.",
    "O save World Tour está incompleto. Abre o jogo e guarda a equipa primeiro.": "Create or select a World Tour team in this profile first.",
}


def launcher_event(kind, message):
    if kind == "status":
        if message.startswith("A verificar os ficheiros de "):
            message = "Checking game files…"
        elif message.startswith("Ligação direta disponível em "):
            message = "Local server ready."
        else:
            message = STATUS.get(message)
        if message is None:
            return  # The selected profile is already displayed in the launcher.
    emit(kind, message)


def emit(kind, message):
    sys.stdout.buffer.write((json.dumps({"kind": kind, "message": message}, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


async def run(request, stopped):
    role = request["role"]
    if role not in ("host", "guest"):
        raise ValueError("Invalid session role.")
    root = Path(request["root"]).resolve()
    binaries = Path(request["binaries"]).resolve()
    vanilla = Path(request["vanilla"]).resolve()
    install = root, binaries, vanilla
    profile = select_profile(install, request["profileId"])
    if profile.version != request["version"] or profile.data.resolve() != Path(request["data"]).resolve():
        raise ValueError("The selected profile changed. Select it again in Mods.")
    if not (binaries / "fifastreet.exe").is_file() or not (vanilla / "default.xex").is_file():
        raise ValueError("ReStreet installation is incomplete.")
    if request.get("savesRoot"):
        os.environ["RESTREET_SAVES_ROOT"] = str(Path(request["savesRoot"]).resolve())
    scratch = Path(request["scratch"]).resolve()
    temp = scratch / "Temp"
    temp.mkdir(parents=True, exist_ok=True)
    os.environ.update(TEMP=str(temp), TMP=str(temp))
    team = request["team"]
    allowed = frozenset(request["allowedTeams"])
    if type(team) is not int or team not in allowed:
        raise ValueError("Select a valid team in the active profile.")
    args = SimpleNamespace(dynamic_match=True, team=team, allowed_teams=allowed, player_name=request.get("playerName", ""),
                           mode=request.get("mode", "fives"), stadium=request.get("stadium", 1047),
                           local=False, invite=request.get("invite"), cloudflared=None,
                           scratch_dir=scratch, method="direct", bind=request.get("bind", ""),
                           advertise=request.get("advertise") or None, port=request.get("port", 29817),
                           tunnel_timeout=75, public_timeout=180, profile_id=profile.id,
                           world_tour=bool(request.get("worldTour")), save_file=None)
    if role == "host":
        session.direct_parameters(args.bind, args.advertise, args.port)
    else:
        session.parse_invite(args.invite or "", False)
    fingerprint = await asyncio.to_thread(session.build_id, binaries, vanilla)
    token = session.SESSION_EVENTS.set(launcher_event)
    try:
        task = asyncio.create_task(session.start_session(role, args, scratch, install, fingerprint))
        while not task.done():
            if stopped.is_set():
                task.cancel()
                break
            await asyncio.wait((task,), timeout=.1)
        await task
    finally:
        session.SESSION_EVENTS.reset(token)


def main():
    stopped = threading.Event()
    def monitor_parent():
        # EOF also cancels the game if the launcher exits unexpectedly.
        os.read(sys.stdin.fileno(), 1)
        stopped.set()
    try:
        request = json.loads(sys.stdin.buffer.readline())
        threading.Thread(target=monitor_parent, daemon=True).start()
        asyncio.run(run(request, stopped))
    except asyncio.CancelledError:
        pass
    except Exception as error:
        detail = session.error_message(error)
        print(detail, file=sys.stderr, flush=True)
        if isinstance(error, TimeoutError):
            message = "Could not connect. Request a new invite."
        elif detail.startswith("O jogo fechou com o código "):
            message = "Game closed unexpectedly. Check game.log."
        else:
            message = ERRORS.get(detail, "Private match failed. Check the session logs.")
        emit("error", message)
        return 1
    finally:
        emit("done", "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
