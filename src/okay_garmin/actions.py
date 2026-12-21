"""Executing what a matched command asks for.

Every action returns a result dict: {"ok": bool, "title": str, "subtitle": str}.
The title and subtitle are what the HUD shows (and what is read aloud when
voice replies are on), so an action that has nothing to say leaves them empty.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import os
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

from pynput import keyboard

from .logging_setup import get_logger
from .stt.matching import SLOT, extract_number, normalize, similarity

log = get_logger("actions")

MODIFIERS = {
    "ctrl": keyboard.Key.ctrl,
    "control": keyboard.Key.ctrl,
    "alt": keyboard.Key.alt,
    "shift": keyboard.Key.shift,
    "win": keyboard.Key.cmd,
    "windows": keyboard.Key.cmd,
    "cmd": keyboard.Key.cmd,
}

NAMED_KEYS = {
    "enter": keyboard.Key.enter,
    "return": keyboard.Key.enter,
    "space": keyboard.Key.space,
    "tab": keyboard.Key.tab,
    "esc": keyboard.Key.esc,
    "escape": keyboard.Key.esc,
    "backspace": keyboard.Key.backspace,
    "delete": keyboard.Key.delete,
    "insert": keyboard.Key.insert,
    "home": keyboard.Key.home,
    "end": keyboard.Key.end,
    "pageup": keyboard.Key.page_up,
    "pagedown": keyboard.Key.page_down,
    "up": keyboard.Key.up,
    "down": keyboard.Key.down,
    "left": keyboard.Key.left,
    "right": keyboard.Key.right,
    "printscreen": keyboard.Key.print_screen,
    "capslock": keyboard.Key.caps_lock,
    "mediaplay": keyboard.Key.media_play_pause,
    "medianext": keyboard.Key.media_next,
    "mediaprev": keyboard.Key.media_previous,
    "volumeup": keyboard.Key.media_volume_up,
    "volumedown": keyboard.Key.media_volume_down,
    "mute": keyboard.Key.media_volume_mute,
}

# Set while we synthesise key presses, so push-to-talk ignores our own input.
synthetic_input = threading.Event()

_controller = keyboard.Controller()


def result(ok: bool = True, title: str = "", subtitle: str = "") -> dict:
    return {"ok": ok, "title": title, "subtitle": subtitle}


def parse_key(token: str):
    token = token.strip().lower()
    if token in NAMED_KEYS:
        return NAMED_KEYS[token]
    if len(token) > 1 and token[0] == "f" and token[1:].isdigit():
        number = int(token[1:])
        if 1 <= number <= 20:
            return getattr(keyboard.Key, f"f{number}")
    if len(token) == 1:
        return token
    return None


def parse_hotkey(combo: str) -> tuple[list, object | None]:
    modifiers = []
    main = None
    for token in combo.lower().split("+"):
        token = token.strip()
        if not token:
            continue
        if token in MODIFIERS:
            key = MODIFIERS[token]
            if key not in modifiers:
                modifiers.append(key)
        elif main is None:
            main = parse_key(token)
    return modifiers, main


def _release_synthetic_soon() -> None:
    threading.Timer(0.3, synthetic_input.clear).start()


def press_hotkey(combo: str, times: int = 1) -> bool:
    modifiers, main = parse_hotkey(combo)
    if main is None and not modifiers:
        log.warning("Hotkey %r could not be parsed", combo)
        return False

    synthetic_input.set()
    try:
        for _ in range(max(1, times)):
            for modifier in modifiers:
                _controller.press(modifier)
            if main is not None:
                _controller.press(main)
                _controller.release(main)
            for modifier in reversed(modifiers):
                _controller.release(modifier)
            if times > 1:
                time.sleep(0.01)
        return True
    except Exception as exc:
        log.error("Could not send hotkey %r: %s", combo, exc)
        # A modifier left down wedges the whole desktop.
        for modifier in reversed(modifiers):
            try:
                _controller.release(modifier)
            except Exception:
                pass
        return False
    finally:
        _release_synthetic_soon()


def type_text(text: str) -> bool:
    if not text:
        return False
    synthetic_input.set()
    try:
        _controller.type(text)
        return True
    except Exception as exc:
        log.error("Could not type text: %s", exc)
        return False
    finally:
        _release_synthetic_soon()


# Windows moves the volume 2 % per media key press.
VOLUME_STEP = 2
MEDIA_ACTIONS = {
    "play_pause": ("mediaplay", 1),
    "next": ("medianext", 1),
    "previous": ("mediaprev", 1),
    "volume_up": ("volumeup", 5),
    "volume_down": ("volumedown", 5),
    "mute": ("mute", 1),
}


def press_media(action: str) -> bool:
    entry = MEDIA_ACTIONS.get(action)
    if entry is None:
        log.warning("Unknown media action %r", action)
        return False
    key, times = entry
    return press_hotkey(key, times)


def set_volume(percent: float) -> bool:
    percent = max(0, min(100, percent))
    if not press_hotkey("volumedown", 100 // VOLUME_STEP):
        return False
    steps = round(percent / VOLUME_STEP)
    return steps == 0 or press_hotkey("volumeup", steps)


def open_path(path_value: str) -> bool:
    path = Path(os.path.expandvars(path_value))
    if not path.exists():
        log.warning("Path does not exist: %s", path_value)
        return False
    try:
        if path.suffix.lower() in {".bat", ".cmd"}:
            subprocess.Popen(["cmd", "/c", str(path)], shell=False)
        else:
            os.startfile(str(path))
        return True
    except OSError as exc:
        log.error("Could not open %s: %s", path_value, exc)
        return False


def open_url(url: str) -> bool:
    if not url.startswith(("http://", "https://", "ms-settings:", "mailto:", "spotify:")):
        url = "https://" + url
    try:
        if url.startswith("http"):
            webbrowser.open(url)
        else:
            os.startfile(url)
        return True
    except OSError as exc:
        log.error("Could not open %s: %s", url, exc)
        return False


def run_shell(command_line: str) -> bool:
    try:
        subprocess.Popen(
            command_line,
            shell=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return True
    except OSError as exc:
        log.error("Could not run %r: %s", command_line, exc)
        return False


BUILTIN_APPS = {
    "rechner": "calc.exe",
    "taschenrechner": "calc.exe",
    "calculator": "calc.exe",
    "editor": "notepad.exe",
    "notepad": "notepad.exe",
    "explorer": "explorer.exe",
    "datei explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "einstellungen": "ms-settings:",
    "settings": "ms-settings:",
    "paint": "mspaint.exe",
    "task manager": "taskmgr.exe",
    "taskmanager": "taskmgr.exe",
    "eingabeaufforderung": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
}

_app_index: dict[str, str] = {}
_app_index_at = 0.0


def _start_menu_dirs() -> list[Path]:
    dirs = []
    for env in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return dirs


def app_index() -> dict[str, str]:
    """Normalised program name -> shortcut path, from both Start menus."""
    global _app_index, _app_index_at
    if _app_index and time.monotonic() - _app_index_at < 600:
        return _app_index

    index: dict[str, str] = {}
    for root in _start_menu_dirs():
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.suffix.lower() not in {".lnk", ".url", ".appref-ms"}:
                continue
            name = normalize(path.stem)
            if not name or "uninstall" in name or "deinstall" in name:
                continue
            index.setdefault(name, str(path))
    for name, app_id in _store_apps().items():
        index.setdefault(name, f"shell:AppsFolder\\{app_id}")
    _app_index, _app_index_at = index, time.monotonic()
    return index


def _store_apps() -> dict[str, str]:
    """Store apps have no shortcut file; Get-StartApps lists them with their AppID."""
    try:
        output = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
             "Get-StartApps | ForEach-Object { $_.Name + [char]9 + $_.AppID }"],
            capture_output=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Get-StartApps failed: %s", exc)
        return {}
    apps = {}
    for line in output.splitlines():
        name, _, app_id = line.partition("\t")
        name = normalize(name)
        if name and app_id and "uninstall" not in name:
            apps[name] = app_id.strip()
    return apps


def warm_app_index() -> None:
    threading.Thread(target=app_index, name="app-index", daemon=True).start()


def find_app(spoken: str) -> tuple[str | None, str]:
    """Best program for a spoken name. Returns (target, display name)."""
    wanted = normalize(spoken)
    if not wanted:
        return None, ""
    for name, target in BUILTIN_APPS.items():
        if similarity(wanted, normalize(name)) >= 0.85:
            return target, name

    best, best_name, best_score = None, "", 0.0
    for name, target in app_index().items():
        score = similarity(wanted, name)
        # "spotify" should find "Spotify Premium Launcher" too.
        if name.startswith(wanted) or wanted in name.split():
            score = max(score, 0.9)
        if score > best_score:
            best, best_name, best_score = target, name, score
    if best_score >= 0.62:
        return best, best_name
    return None, ""


def open_app(spoken: str) -> dict:
    target, name = find_app(spoken)
    if target is None:
        return result(False, spoken, "not-found")
    try:
        if target.startswith("shell:"):
            subprocess.Popen(["explorer.exe", target])
        else:
            os.startfile(target)
        return result(True, name.title(), "")
    except OSError as exc:
        log.error("Could not start %s: %s", target, exc)
        return result(False, name.title(), "failed")


_user32 = ctypes.windll.user32
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010


def _foreground() -> int:
    return _user32.GetForegroundWindow()


def system_action(action: str, argument: str = "") -> dict:
    if action == "lock":
        return result(bool(_user32.LockWorkStation()))
    if action == "sleep":
        # Give the HUD a moment before the screen goes dark.
        threading.Timer(1.5, lambda: ctypes.windll.powrprof.SetSuspendState(False, False, False)).start()
        return result()
    if action == "shutdown":
        return result(run_shell("shutdown /s /t 60"), "", "60 s")
    if action == "restart":
        return result(run_shell("shutdown /r /t 60"), "", "60 s")
    if action == "cancel_shutdown":
        return result(run_shell("shutdown /a"))
    if action == "logoff":
        return result(run_shell("shutdown /l"))
    if action == "screenshot":
        return result(press_hotkey("win+printscreen"))
    if action == "snip":
        return result(press_hotkey("win+shift+s"))
    if action == "show_desktop":
        return result(press_hotkey("win+d"))
    if action == "task_manager":
        return result(press_hotkey("ctrl+shift+esc"))
    if action == "switch_window":
        return result(press_hotkey("alt+tab"))
    if action == "minimize":
        return result(bool(_user32.ShowWindow(_foreground(), SW_MINIMIZE)))
    if action == "maximize":
        return result(bool(_user32.ShowWindow(_foreground(), SW_MAXIMIZE)))
    if action == "close_window":
        return result(bool(_user32.PostMessageW(_foreground(), WM_CLOSE, 0, 0)))
    if action == "snap_left":
        return result(press_hotkey("win+left"))
    if action == "snap_right":
        return result(press_hotkey("win+right"))
    if action == "volume_set":
        number = extract_number(argument)
        if number is None:
            return result(False, "", "no-number")
        return result(set_volume(number), "", f"{int(number)} %")
    if action == "empty_recycle_bin":
        # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        code = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
        return result(code in (0, -2147418113))
    log.warning("Unknown system action %r", action)
    return result(False)


WEEKDAYS = {
    "de": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}
MONTHS = {
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
           "September", "Oktober", "November", "Dezember"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"],
}


def info_action(action: str, language: str) -> dict:
    lang = "de" if language == "de" else "en"
    now = dt.datetime.now()
    if action == "time":
        if lang == "de":
            return result(True, now.strftime("%H:%M"), f"Es ist {now.hour} Uhr {now.minute}")
        return result(True, now.strftime("%H:%M"), f"It is {now.strftime('%I:%M %p').lstrip('0')}")
    if action == "date":
        weekday = WEEKDAYS[lang][now.weekday()]
        month = MONTHS[lang][now.month - 1]
        if lang == "de":
            return result(True, f"{weekday}, {now.day}. {month}", f"Heute ist {weekday}, der {now.day}. {month}")
        return result(True, f"{weekday}, {month} {now.day}", f"Today is {weekday}, {month} {now.day}")
    return result(False)


def fill_slot(value: str, argument: str, quote_url: bool = False) -> str:
    if SLOT not in value:
        return value
    filler = urllib.parse.quote_plus(argument) if quote_url else argument
    return value.replace(SLOT, filler)


def execute(command: dict, argument: str = "", language: str = "de") -> dict:
    """Run a configured command (everything except Spotify and timers)."""
    delay = float(command.get("delay") or 0)
    if delay > 0:
        time.sleep(delay)

    kind = command.get("type", "hotkey")
    value = (command.get("value") or "").strip()
    if not value and kind not in {"app", "text"}:
        log.warning("Command %r has no value", command.get("command"))
        return result(False)

    if kind == "hotkey":
        return result(press_hotkey(value))
    if kind == "media":
        return result(press_media(value))
    if kind in {"file", "folder", "run"}:
        return result(open_path(value))
    if kind == "url":
        url = fill_slot(value, argument, quote_url=True)
        return result(open_url(url), argument or "", "")
    if kind == "app":
        return open_app(fill_slot(value or SLOT, argument))
    if kind == "text":
        text = fill_slot(value or SLOT, argument)
        return result(type_text(text), text, "")
    if kind == "shell":
        safe = "".join(ch for ch in argument if ch not in '"&|<>^%')
        return result(run_shell(fill_slot(value, safe)))
    if kind == "system":
        return system_action(value, argument)
    if kind == "info":
        return info_action(value, language)
    if kind == "speak":
        text = fill_slot(value, argument)
        return result(True, text, text)

    log.warning("Unknown command type %r", kind)
    return result(False)
