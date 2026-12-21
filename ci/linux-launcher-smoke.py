import json
import os
from pathlib import Path
import struct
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


def locale_fixture(path):
    # One synthetic English-slot row with an identity Huffman tree, using no game assets.
    key, text = b"TestTranslation", b"elenco"
    tree = bytearray()
    for node in range(255):
        for branch in (1, 2):
            child = node * 2 + branch
            tree.extend((child, 0) if child < 255 else (0, child - 255))
    pool = tree + bytes([len(key)]) + key + struct.pack(">H", len(text)) + text
    table, records = 36, 120
    database = bytearray(records + 16) + pool
    database[:2] = b"DB"
    struct.pack_into(">I", database, 16, 1)
    struct.pack_into(">I", database, table + 4, 16)
    struct.pack_into(">IHH", database, table + 12, len(pool), 1, 1)
    database[table + 24] = 3
    struct.pack_into(">III", database, records, len(tree), len(tree) + 1 + len(key), 0)
    archive = bytearray(64)
    archive[:4] = b"BIG4"
    struct.pack_into("<I", archive, 4, len(archive) + len(database))
    struct.pack_into(">IIII", archive, 8, 1, 64, 64, len(database))
    entry = b"data/loc/eng_us.db\x00"
    archive[24:24 + len(entry)] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(archive + database)
    return path.read_bytes()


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
if [ -n "${SWITCHER_LOCALE:-}" ]; then cp "$SWITCHER_LOCALE" "$SWITCHER_LOCALE_CAPTURE"; fi
if [ -n "${SWITCHER_SETTINGS_CAPTURE:-}" ]; then
  printf '%s\\n' "$REX_USER_LANGUAGE" "$REX_MNK_MODE" "$REX_MNK_MOUSE" "$REX_MNK_SENSITIVITY" "$REX_KEYBIND_A" > "$SWITCHER_SETTINGS_CAPTURE"
fi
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

    # The first PT-PT launch of a fresh mod profile generates its own translation,
    # exposes it to the game, and restores the original Brazilian archive afterwards.
    brazilian = managed_mod / "data/loc/locale_ptbr.big"
    original = locale_fixture(brazilian)
    captured_locale = temp / "locale-at-launch.big"
    managed["SWITCHER_LOCALE"] = str(brazilian)
    managed["SWITCHER_LOCALE_CAPTURE"] = str(captured_locale)

    def select_portugal(address):
        send(address, cmd="selectPortuguesePortugal")
        state(address, lambda value: value.get("fields", {}).get("language", {}).get("index") == 6)

    run_browser(launcher, managed, url_file, select_portugal)
    subprocess.run([launcher, "--play"], env=managed, check=True, timeout=30)
    portugal = brazilian.with_name("locale_ptpt.big")
    assert b"plantel" in portugal.read_bytes()
    assert captured_locale.read_bytes() == portugal.read_bytes()
    assert brazilian.read_bytes() == original

    # Model settings written by RecompLauncher to the three configuration files.
    # The Switcher must display and launch with these values, not overwrite them with older settings.
    write(base / "Binaries/ajustes-del-port.txt")
    settings_path = data / "settings.json"
    settings = json.loads(settings_path.read_text())
    settings.update(GraphicsApi=1, GameLanguage=6, Monitor=0, LauncherLanguage="pt-PT", LogFrameStats=True)
    write(settings_path, json.dumps(settings))
    write(base / "Binaries/fifastreet.toml", '\n'.join([
        'fullscreen = false', 'resolucion_interna = "2"', 'sincronia_vertical = true',
        'window_width = 2560', 'window_height = 1440', 'present_effect = "fsr"', 'modo_fsr = "calidad"',
        'proporcion_de_la_pantalla = false', 'ritmo_contra_pantalla_hz = 90.000000', 'anisotropic_override = 3',
        'swap_post_effect = "fxaa_extreme"', 'multimuestreo_del_juego = true', 'modo_oclusion = "ssao"',
    ]))
    write(data / "controls.json", json.dumps({"Keyboard": True, "MouseTricks": False, "MouseSensitivity": 1.7, "Keys": {"a": "J,Return"}}))

    def verify_external_settings(address):
        send(address, cmd="state")
        snapshot = state(address, lambda value: "fields" in value)
        fields = snapshot["fields"]
        expected = {"language": 4, "monitor": 0, "api": 1, "displayMode": 1, "internal": 1, "scaling": 2,
                    "aspect": 1, "fpsLimit": 4, "aniso": 4, "occlusion": 1, "post": 2}
        assert all(fields[key]["index"] == index for key, index in expected.items()), fields
        assert fields["resolution"]["items"][fields["resolution"]["index"]] == "2560x1440"
        assert snapshot["toggles"]["msaa"]["on"] and snapshot["toggles"]["vsync"]["on"] and snapshot["toggles"]["frameStats"]["on"]
        assert snapshot["uiLanguage"] == "pt-PT"
        assert snapshot["controls"]["keyboard"] and snapshot["controls"]["keys"]["a"] == "J,Return"

    run_browser(launcher, managed, url_file, verify_external_settings)
    managed["SWITCHER_SETTINGS_CAPTURE"] = str(temp / "external-settings")
    subprocess.run([launcher, "--play"], env=managed, check=True, timeout=30)
    assert (temp / "external-settings").read_text().splitlines() == ["6", "true", "false", "1.7", "J,Return"]


with tempfile.TemporaryDirectory(prefix="switcher-linux-") as work:
    smoke(Path(sys.argv[1]).resolve(), Path(work))
print("Linux launcher smoke checks passed")
