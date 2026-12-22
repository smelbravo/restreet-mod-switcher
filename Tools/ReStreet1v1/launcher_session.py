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
    args = SimpleNamespace(dynamic_match=True, team=team, allowed_teams=allowed,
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
    token = session.SESSION_EVENTS.set(emit)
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
        emit("error", session.error_message(error))
        return 1
    finally:
        emit("done", "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
