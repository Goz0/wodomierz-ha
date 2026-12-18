"""Ścieżki programu. Zmienna OW_DATA_ROOT przenosi wszystko do jednego katalogu (testy).
OW_APP_NAME: nazwa folderu danych - edycja podstawowa ustawia "WodomierzPodstawowy", więc jej baza, ustawienia
i logi są oddzielone od Wodomierz 1.0 (wersja podstawowa nie ma logowania i nie może sięgać do danych 1.0)."""
import os
import sys
from pathlib import Path

from . import APP_NAME


def app_name() -> str:
    return os.environ.get("OW_APP_NAME") or APP_NAME


def _root_override():
    r = os.environ.get("OW_DATA_ROOT")
    return Path(r) if r else None


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def config_dir() -> Path:
    r = _root_override()
    if r:
        return r / "appdata" / app_name()
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / app_name()


def log_dir() -> Path:
    r = _root_override()
    if r:
        return r / "logs" / ("" if app_name() == APP_NAME else app_name())
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / app_name() / "logs"


def shared_log_dir() -> Path:
    """Folder logów Wodomierz 1.0 - wspólny dla wszystkich edycji (blokada odbiornika RTL-SDR: 1.0 i wersja
    podstawowa na jednym komputerze nie mogą używać odbiornika jednocześnie)."""
    r = _root_override()
    if r:
        return r / "logs"
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME / "logs"


def documents_dir() -> Path:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:  # CSIDL_PERSONAL
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def history_folder_name() -> str:
    """Wodomierz 1.0: Odczyty_Wodomierza; inna edycja (OW_APP_NAME) - własny folder, np. Odczyty_WodomierzPodstawowy,
    żeby dwie wersje na jednym komputerze nie pisały do tego samego pliku Excel."""
    return "Odczyty_Wodomierza" if app_name() == APP_NAME else f"Odczyty_{app_name()}"


def history_dir() -> Path:
    r = _root_override()
    if r:
        return r / "Dokumenty" / history_folder_name()
    return documents_dir() / history_folder_name()


def config_file() -> Path:
    return config_dir() / "config.json"
