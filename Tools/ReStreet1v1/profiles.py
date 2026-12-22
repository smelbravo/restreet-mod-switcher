"""Installed Mod Switcher profiles and match compatibility for the private playtest."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path


@dataclass(frozen=True)
class Profile:
    id: str
    version: str
    title: str
    data: Path
    teams: tuple[int, int]
    matchup: str

    @property
    def label(self):
        return f"{self.title} · {self.version}" if self.version else self.title


# Pairings verified against the installed versions using the launcher's team catalog.
MODS = {
    ("inibagteam/mod_fifa_street_2026", "1.0.2"): (
        "FIFA Street 2026", (111144, 697), "FC Barcelona 26 vs Real Madrid 26"),
    ("restreetmodswitcher/fifa_street_classic", "0.1.0"): (
        "FIFA Street Classic", (1853, 70), "FC Porto vs Sporting CP"),
}
VANILLA_TEAMS = (1354, 1370)


def installed_profiles(install):
    root, _, vanilla = install
    profiles = [Profile("vanilla", "", "Vanilla", vanilla, VANILLA_TEAMS, "Portugal vs Brasil")]
    try:
        settings = json.loads((root / "settings.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return profiles
    if not isinstance(settings, dict):
        return profiles
    entries = settings.get("ThunderstoreProfiles") or []
    if not isinstance(entries, list):
        return profiles
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        package = f"{entry.get('Author', '')}/{entry.get('Name', '')}".casefold()
        version = str(entry.get("Version", ""))
        config = MODS.get((package, version))
        path = entry.get("GamePath")
        if not config or not isinstance(path, str) or not path.strip():
            continue
        data = Path(path)
        if not data.is_absolute():
            data = (root / data).resolve()
            if not data.is_relative_to((root / "Mods").resolve()):
                continue
        if data.resolve() == vanilla.resolve():
            continue
        if not all((data / file).is_file() for file in ("default.xex", "data0.big")):
            continue
        title, teams, matchup = config
        profile = Profile(package, version, title, data, teams, matchup)
        if not any(item.id == profile.id for item in profiles):
            profiles.append(profile)
    return profiles


def select_profile(install, profile_id="vanilla"):
    for profile in installed_profiles(install):
        if profile.id == profile_id:
            return profile
    raise ValueError("O perfil selecionado já não está instalado. Instala a mesma versão no Mod Switcher.")


def is_presentation_file(name):
    return (name.startswith("data/loc/") or
            name.startswith("data/movies/") and name.endswith(".vp6") or
            name in {"data/launcher/defaultfont.ttf", "data/launcher/defaultscene_skin.xur"})


def profile_fingerprint(base_fingerprint, profile, report=None):
    """Hash the gameplay data, independently of presentation assets and install paths."""
    result = hashlib.sha256()
    result.update(f"{base_fingerprint}\0{profile.id}\0{profile.version}\0{profile.teams[0]}\0{profile.teams[1]}\0".encode("utf-8"))
    files = [file for file in profile.data.iterdir()
             if file.is_file() and file.suffix.lower() in {".big", ".bh", ".xex", ".dll"}]
    for folder in ("data", "dlc"):
        files.extend(file for file in (profile.data / folder).rglob("*") if file.is_file())
    for file in sorted(files, key=lambda p: p.relative_to(profile.data).as_posix().casefold()):
        name = file.relative_to(profile.data).as_posix().casefold()
        # Translations, VP6 videos and the two launcher styling assets can differ between clients.
        # The gameplay database, configuration, executable modules and other assets remain checked.
        if is_presentation_file(name):
            continue
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").digest()
        result.update(name.encode("utf-8") + b"\0" + digest)
        if report:
            report(name, digest.hex())
    return result.hexdigest()
