"""Install-time resources and per-user state never share a directory."""
import os
import sys
from pathlib import Path


def directory(key: str, fallback: Path) -> Path:
    value = os.getenv(key)
    return Path(value).expanduser().resolve() if value else fallback


HOME = directory('CIV6PLUS_HOME', Path.home()/'.civ6-plus')
ARCHIVE = directory('CIV6PLUS_ARCHIVE', Path.home()/'.civ6-mcp')
USER = directory('CIV6PLUS_USER_DIR', Path.home()/"Documents/My Games/Sid Meier's Civilization VI")
LOCAL = directory('CIV6PLUS_LOCAL_DIR', Path(os.getenv('LOCALAPPDATA') or Path.home()/'AppData/Local')/"Firaxis Games/Sid Meier's Civilization VI")


def game_root():
    if os.getenv('CIV6PLUS_GAME_DIR'):
        return directory('CIV6PLUS_GAME_DIR', HOME)
    if sys.platform == 'win32':
        from .game_launcher import _find_game_exe_win32
        exe = _find_game_exe_win32()
        if exe:
            return Path(exe).resolve().parents[3]
    return HOME/'game-not-configured'
