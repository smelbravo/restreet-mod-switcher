import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.request


def write(path, text="", executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def wait_for(check, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for the launcher")


def run_browser(launcher, env, url_file, scenario, *args):
    url_file.unlink(missing_ok=True)
    with subprocess.Popen([launcher, *args], env=env) as process:
        try:
            address = wait_for(lambda: url_file.read_text().strip() if url_file.is_file() else None)
            scenario(address.rsplit("/", 1)[0])
        finally:
            process.terminate()
            process.wait(timeout=10)


def send(base, **message):
    with urllib.request.urlopen(base + "/msg", data=json.dumps(message).encode(), timeout=10) as response:
        assert response.status == 204


def state(base, accept):
    def load():
        with urllib.request.urlopen(base + "/events", timeout=22) as response:
            return next((value for value in json.load(response) if accept(value)), None)

    return wait_for(load)


def wine_path(path):
    return "Z:" + str(path).replace("/", "\\")


def smoke(launcher, temp):
    home = temp / "home"
    xdg = home / "xdg"
    # Leave an earlier Steam root present with no Proton in it.
    (xdg / "Steam/steamapps/common").mkdir(parents=True)
    flatpak = home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"
    library = temp / "SD Card"
    write(flatpak / "steamapps/libraryfolders.vdf", '"libraryfolders" { "1" { "path" "' + str(library) + '" } }')
    proton = library / "steamapps/common/Proton Experimental/proton"
    write(proton, """#!/bin/sh
printf '%s\\n' "$@" > "$SWITCHER_ARGS"
printf '%s\\n' "${FIFASTREET_SERVER:-}" "$STEAM_COMPAT_CLIENT_INSTALL_PATH" "${RESTREET_ACHIEVEMENTS_CASUAL:-}" > "$SWITCHER_ENV"
""", executable=True)
    url_file = temp / "url"
    write(temp / "bin/xdg-open", '#!/bin/sh\nprintf "%s\\n" "$1" > "$SWITCHER_URL"\n', executable=True)
    captures = temp / "args"
    environment = temp / "env"
    env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(xdg), RESTREET_BROWSER_UI="1",
               RESTREET_NO_UMU="1", SWITCHER_ARGS=str(captures), SWITCHER_ENV=str(environment),
               SWITCHER_URL=str(url_file), FIFASTREET_SERVER="inherited.example")
    env["PATH"] = str(temp / "bin") + ":" + env["PATH"]
    env.pop("RESTREET_PROTON_PATH", None)
    iso = temp / "FIFA Street.iso"
    write(iso)

    with tempfile.TemporaryDirectory(dir="/dev/shm", prefix="switcher-space-") as directory:
        destination = Path(directory) / "new install"

        def verify_space_check(base):
            send(base, cmd="set", iso=str(iso), target=str(destination), name="LinuxTest")
            setup = state(base, lambda value: value.get("iso") == str(iso))
            assert setup["protonOk"], setup["proton"]
            send(base, cmd="install")
            failed = state(base, lambda value: bool(value.get("error")))
            assert "selected filesystem" in failed["error"], failed["error"]
            assert not destination.exists()

        run_browser(launcher, env, url_file, verify_space_check)

    root = temp / "Game Install"
    mod = root / "Mods/Classic/Game"
    for path in (root / "Binaries/fifastreet.exe", root / "Binaries/Backends/D3D12/rexruntime.dll",
                 root / "Binaries/Backends/D3D12/rexgpu-xenos.dll", root / "Game/default.xex",
                 root / "Game/data0.big", mod / "default.xex", mod / "data0.big"):
        write(path)

    def select_classic(base):
        send(base, cmd="state")
        initial = state(base, lambda value: "modProfiles" in value)
        assert initial["modProfiles"]["selected"] == "vanilla"
        assert [profile["id"] for profile in initial["modProfiles"]["installed"]] == ["classic"]
        send(base, cmd="selectModProfile", value="classic")
        state(base, lambda value: value.get("modProfiles", {}).get("selected") == "classic")

    run_browser(launcher, env, url_file, select_classic, "--root", root)
    subprocess.run([launcher, "--root", root, "--play"], env=env, check=True, timeout=30)
    args = captures.read_text().splitlines()
    saves = root / "saves/ModProfiles/FifaStreetClassic"
    assert f"--game_data_root={wine_path(mod)}" in args, args
    assert f"--user_data_root={wine_path(saves)}" in args and saves.is_dir(), args
    assert environment.read_text().splitlines() == ["", str(flatpak), "1"]
    assert json.loads((root / "linux-settings.json").read_text())["AchievementsCasual"] is True
    write(saves / "fixture")

    def select_vanilla(base):
        send(base, cmd="selectModProfile", value="vanilla")
        state(base, lambda value: value.get("modProfiles", {}).get("selected") == "vanilla")

    run_browser(launcher, env, url_file, select_vanilla, "--root", root)
    subprocess.run([launcher, "--root", root, "--play"], env=env, check=True, timeout=30)
    args = captures.read_text().splitlines()
    assert f"--game_data_root={wine_path(root / 'Game')}" in args, args
    assert not any(arg.startswith("--user_data_root=") for arg in args), args
    assert (saves / "fixture").is_file()
    assert environment.read_text().splitlines() == ["", str(flatpak), ""]
    assert json.loads((root / "linux-settings.json").read_text())["AchievementsCasual"] is False

    data = temp / "managed library/recompdata"
    base = data / "base"
    for path in (base / "Binaries/fifastreet.exe", base / "Binaries/Backends/Vulkan/rexruntime.dll",
                 base / "Binaries/Backends/Vulkan/rexgpu-xenos.dll", base / "Game/default.xex", base / "Game/data0.big"):
        write(path)
    write(data / "settings.json", json.dumps({"GraphicsApi": 1, "OnlineMode": False, "preserve": "value"}))
    write(base / "prepared.json", json.dumps({
        "SetupHash": "51A69D52DCDFB4207B15292A67DB8E155D8BA4EA5A35AC0BEDD157CB2EE37DEE",
        "Source": {"Path": "fixture.iso", "Size": 0, "Modified": 0},
        "Copy": "4c286ecc-2b64-4a56-9cee-0aa116ac2b68",
    }))
    managed = dict(env, RECOMPLAUNCHER="1", RECOMPLAUNCHER_DATA=str(data))
    prepared = subprocess.run([launcher, "--prepare"], env=managed, check=True, timeout=30, capture_output=True, text=True)
    assert "progress 1 Already built" in prepared.stdout
    subprocess.run([launcher, "--play"], env=managed, check=True, timeout=30)
    args = captures.read_text().splitlines()
    assert f"--game_data_root={wine_path(base / 'Game')}" in args, args
    assert f"--user_data_root={wine_path(data / 'saves')}" in args, args
    assert (data / "cache/proton").is_dir()
    assert json.loads((data / "settings.json").read_text())["preserve"] == "value"
    assert json.loads((data / "settings.json").read_text())["AchievementsCasual"] is False
    assert environment.read_text().splitlines() == ["", str(flatpak), ""]

    managed_mod = data / "Mods/Classic/Game"
    for path in (managed_mod / "default.xex", managed_mod / "data0.big"):
        write(path)
    # Exercise the actual RecompLauncher Play arguments from the shipped profile.
    manifest = json.loads((Path(__file__).resolve().parents[1] / "recomplauncher.json").read_text())
    captures.unlink()
    run_browser(launcher, managed, url_file, select_classic, *manifest["start"]["args"])
    assert not captures.exists(), "RecompLauncher Play started the game before the player selected Play in the Switcher"
    # RecompLauncher reads this configuration before the game process starts.
    assert json.loads((data / "settings.json").read_text())["AchievementsCasual"] is True
    subprocess.run([launcher, "--play"], env=managed, check=True, timeout=30)
    args = captures.read_text().splitlines()
    assert f"--game_data_root={wine_path(managed_mod)}" in args, args
    assert f"--user_data_root={wine_path(data / 'saves/ModProfiles/FifaStreetClassic')}" in args, args
    assert environment.read_text().splitlines() == ["", str(flatpak), "1"]


with tempfile.TemporaryDirectory(prefix="switcher-linux-") as work:
    smoke(Path(sys.argv[1]).resolve(), Path(work))
print("Linux launcher smoke checks passed")
