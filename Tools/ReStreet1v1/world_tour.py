"""Locate a local World Tour save and copy it to a disposable playtest profile."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil


TITLE_ID = "4541097B"
SAVE_TYPE = "00000001"
SAVE_NAME = re.compile(r"Settings [0-9]{14}[A-Za-z]?", re.IGNORECASE)
PROFILE_ID = re.compile(r"[0-9a-f]{16}", re.IGNORECASE)


def documents_directory():
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, "Personal")
                return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / "Documents"


def profile_saves_root(install, profile):
    root, binaries, _ = install
    if binaries.is_relative_to(root / "base"):
        saves = root / "saves"
    else:
        override = os.environ.get("RESTREET_SAVES_ROOT")
        saves = Path(override) if override else documents_directory() / "fifastreet"
    if profile.id == "vanilla":
        return saves
    key = hashlib.sha256(f"thunderstore:{profile.id}".lower().encode("utf-8")).hexdigest().upper()
    return saves / "ModProfiles" / "Thunderstore" / key


@dataclass(frozen=True)
class WorldTourSave:
    file: Path
    header: Path
    profile_directory: str

    @classmethod
    def from_file(cls, path):
        file = Path(path).resolve()
        folder = file.parent
        title = folder.parent.parent
        if (not SAVE_NAME.fullmatch(file.name) or folder.name != file.name or
                folder.parent.name != SAVE_TYPE or title.name.upper() != TITLE_ID or
                not PROFILE_ID.fullmatch(title.parent.name)):
            raise ValueError("Seleciona o ficheiro Settings dentro da pasta de saves do World Tour.")
        header = title / "Headers" / SAVE_TYPE / (file.name + ".header")
        if not file.is_file() or file.stat().st_size == 0 or not header.is_file() or header.stat().st_size == 0:
            raise ValueError("O save World Tour está incompleto. Abre o jogo e guarda a equipa primeiro.")
        return cls(file, header, title.parent.name)

    def copy_to(self, destination):
        title = destination / self.profile_directory / TITLE_ID
        save = title / SAVE_TYPE / self.file.name
        headers = title / "Headers" / SAVE_TYPE
        save.mkdir(parents=True, exist_ok=True)
        headers.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.file, save / self.file.name)
        shutil.copy2(self.header, headers / self.header.name)


def find_world_tour(install, profile, explicit=None):
    if explicit:
        return WorldTourSave.from_file(explicit)
    root = profile_saves_root(install, profile)
    found = []
    if root.is_dir():
        for profile_dir in root.iterdir():
            if not profile_dir.is_dir() or not PROFILE_ID.fullmatch(profile_dir.name):
                continue
            current = profile_dir / TITLE_ID / SAVE_TYPE
            if not current.is_dir():
                continue
            candidates = sorted(current.iterdir(), key=lambda path: path.name, reverse=True)
            for candidate in candidates:
                if not candidate.is_dir() or not SAVE_NAME.fullmatch(candidate.name):
                    continue
                try:
                    found.append(WorldTourSave.from_file(candidate / candidate.name))
                except ValueError:
                    continue
                break
    if len(found) == 1:
        return found[0]
    if found:
        raise ValueError("Há vários perfis de save. Escolhe o ficheiro Settings do teu World Tour.")
    raise ValueError("Não encontrei um save neste perfil. Cria ou escolhe uma equipa World Tour no jogo primeiro.")
