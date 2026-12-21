"""Configuration: defaults, load/save, and migration from older layouts."""

import ctypes
import json
import shutil
import threading
from typing import Any

from .logging_setup import get_logger
from .paths import config_path, legacy_config_path

log = get_logger("config")

SCHEMA_VERSION = 4


def _cmd(command: str, aliases: list[str], type_: str, value: str, enabled: bool = True) -> dict:
    return {
        "command": command,
        "aliases": aliases,
        "type": type_,
        "value": value,
        "delay": 0,
        "enabled": enabled,
    }


# {} marks free text: a song name, a program, a search term, a duration.
DEFAULT_COMMANDS: dict[str, list[dict]] = {
    "de": [
        _cmd("wie spaet ist es", ["wie viel uhr ist es", "uhrzeit"], "info", "time"),
        _cmd("welcher tag ist heute", ["welches datum ist heute", "datum"], "info", "date"),
        _cmd("timer {}", ["stell einen timer auf {}", "stelle einen timer fuer {}", "wecker in {}"], "timer", "start"),
        _cmd("timer stoppen", ["timer abbrechen", "timer aus"], "timer", "cancel"),
        _cmd("oeffne {}", ["starte {}", "mach {} auf"], "app", "{}"),
        _cmd("google {}", ["suche nach {}", "such nach {}"], "url", "https://www.google.com/search?q={}"),
        _cmd("youtube {}", ["suche auf youtube nach {}"], "url", "https://www.youtube.com/results?search_query={}"),
        _cmd("schreib {}", ["diktiere {}", "tippe {}"], "text", "{}"),
        _cmd("lauter", ["mach lauter", "lautstaerke hoch"], "media", "volume_up"),
        _cmd("leiser", ["mach leiser", "lautstaerke runter"], "media", "volume_down"),
        _cmd("lautstaerke {}", ["lautstaerke auf {}", "stell die lautstaerke auf {}"], "system", "volume_set"),
        _cmd("stummschalten", ["ton aus", "ton an"], "media", "mute"),
        _cmd("bildschirm sperren", ["pc sperren", "computer sperren"], "system", "lock"),
        _cmd("screenshot", ["bildschirmfoto"], "system", "screenshot"),
        _cmd("bildschirmausschnitt", ["ausschnitt aufnehmen"], "system", "snip"),
        _cmd("desktop anzeigen", ["zeig den desktop"], "system", "show_desktop"),
        _cmd("fenster minimieren", ["minimieren"], "system", "minimize"),
        _cmd("fenster maximieren", ["maximieren"], "system", "maximize"),
        _cmd("fenster wechseln", ["anderes fenster"], "system", "switch_window"),
        _cmd("fenster nach links", [], "system", "snap_left"),
        _cmd("fenster nach rechts", [], "system", "snap_right"),
        _cmd("fenster schliessen", [], "system", "close_window", enabled=False),
        _cmd("task manager", ["taskmanager oeffnen"], "system", "task_manager"),
        _cmd("pc herunterfahren", ["computer herunterfahren"], "system", "shutdown", enabled=False),
        _cmd("herunterfahren abbrechen", ["neustart abbrechen"], "system", "cancel_shutdown"),
        _cmd("video speichern", [], "hotkey", "f8"),
        _cmd("spiel {}", ["spiele {}", "mach {} an"], "spotify", "play"),
        _cmd("stell {} in die warteschlange", ["{} in die warteschlange"], "spotify", "queue"),
        _cmd("wie heisst der song", ["was laeuft gerade", "was fuer ein song ist das", "welcher song ist das"], "spotify", "current"),
        _cmd("song merken", ["zu lieblingssongs hinzufuegen", "song liken", "das gefaellt mir"], "spotify", "like"),
        _cmd("shuffle an", ["zufallswiedergabe an"], "spotify", "shuffle_on"),
        _cmd("shuffle aus", ["zufallswiedergabe aus"], "spotify", "shuffle_off"),
        _cmd("wiederholen an", ["wiederholung an"], "spotify", "repeat_all"),
        _cmd("wiederholen aus", ["wiederholung aus"], "spotify", "repeat_off"),
        # Not "weiter": it appears inside ordinary sentences and means resume.
        _cmd("musik pause", ["stopp die musik", "pausiere die musik", "musik weiter"], "media", "play_pause"),
        _cmd("naechster song", ["nachster song", "skip", "naechstes lied"], "media", "next"),
        _cmd("letzter song", ["vorheriger song", "lied zurueck"], "media", "previous"),
    ],
    "en": [
        _cmd("what time is it", ["whats the time", "time"], "info", "time"),
        _cmd("what day is it", ["whats the date", "date"], "info", "date"),
        _cmd("timer {}", ["set a timer for {}", "start a timer for {}"], "timer", "start"),
        _cmd("stop timer", ["cancel timer", "cancel the timer"], "timer", "cancel"),
        _cmd("open {}", ["start {}", "launch {}"], "app", "{}"),
        _cmd("google {}", ["search for {}", "search {}"], "url", "https://www.google.com/search?q={}"),
        _cmd("youtube {}", ["search youtube for {}"], "url", "https://www.youtube.com/results?search_query={}"),
        _cmd("type {}", ["write {}", "dictate {}"], "text", "{}"),
        _cmd("louder", ["volume up", "turn it up"], "media", "volume_up"),
        _cmd("quieter", ["volume down", "turn it down"], "media", "volume_down"),
        _cmd("volume {}", ["set volume to {}", "volume to {}"], "system", "volume_set"),
        _cmd("mute", ["unmute", "sound off"], "media", "mute"),
        _cmd("lock screen", ["lock the computer", "lock pc"], "system", "lock"),
        _cmd("screenshot", ["take a screenshot"], "system", "screenshot"),
        _cmd("snip", ["screen snip"], "system", "snip"),
        _cmd("show desktop", ["show me the desktop"], "system", "show_desktop"),
        _cmd("minimize window", ["minimize"], "system", "minimize"),
        _cmd("maximize window", ["maximize"], "system", "maximize"),
        _cmd("switch window", ["next window"], "system", "switch_window"),
        _cmd("snap left", ["window left"], "system", "snap_left"),
        _cmd("snap right", ["window right"], "system", "snap_right"),
        _cmd("close window", [], "system", "close_window", enabled=False),
        _cmd("task manager", ["open task manager"], "system", "task_manager"),
        _cmd("shut down the computer", ["shutdown pc"], "system", "shutdown", enabled=False),
        _cmd("cancel shutdown", ["abort shutdown"], "system", "cancel_shutdown"),
        _cmd("save video", ["clip that"], "hotkey", "f8"),
        _cmd("play {}", ["put on {}"], "spotify", "play"),
        _cmd("queue {}", ["add {} to the queue"], "spotify", "queue"),
        _cmd("what song is this", ["whats playing", "what is this song"], "spotify", "current"),
        _cmd("like this song", ["save this song", "i like this"], "spotify", "like"),
        _cmd("shuffle on", [], "spotify", "shuffle_on"),
        _cmd("shuffle off", [], "spotify", "shuffle_off"),
        _cmd("repeat on", [], "spotify", "repeat_all"),
        _cmd("repeat off", [], "spotify", "repeat_off"),
        _cmd("pause music", ["stop the music", "resume music"], "media", "play_pause"),
        _cmd("next song", ["skip", "next track"], "media", "next"),
        _cmd("previous song", ["last song", "go back"], "media", "previous"),
    ],
}


DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "ui_language": "de",
    "sound_enabled": True,
    "notifications_enabled": True,
    # off | answers (time, date, timers) | all
    "voice_reply": "answers",
    "wake_enabled": True,
    "command_timeout": 8.0,
    "match_threshold": 0.72,
    "cooldown": 1.5,
    "input_device": None,
    "stt": {
        "language": "de",
        "whisper_model": "base",
        "compute_type": "int8",
    },
    "push_to_talk": {
        "enabled": True,
        "hotkey": "ctrl+alt+g",
    },
    "overlay": {
        "enabled": True,
        "position": "bottom-center",
        "custom": False,
        "x": None,
        "y": None,
        "scale": 1.0,
        "hide_after": 3.0,
        "show_cover": True,
    },
    "spotify": {
        # The user registers their own app; PKCE means there is no secret to store.
        "client_id": "",
    },
    "voice_commands": DEFAULT_COMMANDS["de"],
}

_lock = threading.Lock()
_config: dict[str, Any] = {}


def system_language() -> str:
    try:
        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except Exception:
        return "de"
    # Primary language id 0x07 is German.
    return "de" if (lang_id & 0x3FF) == 0x07 else "en"


def default_commands(language: str) -> list[dict]:
    return json.loads(json.dumps(DEFAULT_COMMANDS.get(language, DEFAULT_COMMANDS["en"])))


def _deep_merge(defaults: dict, loaded: dict) -> dict:
    """Fill in keys a user's config predates, without clobbering their values."""
    result = dict(defaults)
    for key, value in loaded.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _migrate(raw: dict) -> dict:
    version = raw.get("schema_version", 1)
    if version >= SCHEMA_VERSION:
        return raw

    log.info("Migrating config from schema v%s to v%s", version, SCHEMA_VERSION)
    commands = raw.setdefault("voice_commands", [])
    for cmd in commands:
        cmd.setdefault("aliases", [])
        cmd.setdefault("delay", 0)
        cmd.setdefault("enabled", True)

    if version < 4:
        # v3 shipped a handful of commands; bring in the new ones without
        # touching anything the user already has.
        language = (raw.get("stt") or {}).get("language", "de")
        known = {(c.get("command") or "").strip().lower() for c in commands}
        added = [c for c in default_commands(language) if c["command"] not in known]
        commands.extend(added)
        raw.pop("theme", None)
        if raw.get("cooldown", 2.0) == 2.0:
            raw["cooldown"] = 1.5
        if raw.get("command_timeout", 6.0) == 6.0:
            raw["command_timeout"] = 8.0
        log.info("Added %d new default commands", len(added))

    raw["schema_version"] = SCHEMA_VERSION
    return raw


def _setup_language() -> str | None:
    """The language picked in the setup, handed over once through first-run.json."""
    path = config_path().parent / "first-run.json"
    if not path.is_file():
        return None
    try:
        language = json.loads(path.read_text(encoding="utf-8")).get("language")
    except (OSError, ValueError, AttributeError):
        language = None
    path.unlink(missing_ok=True)
    return language if language in DEFAULT_COMMANDS else None


def _fresh_config() -> dict[str, Any]:
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    language = _setup_language() or system_language()
    config["ui_language"] = language
    config["stt"]["language"] = language
    config["voice_commands"] = default_commands(language)
    return config


def load_config() -> dict[str, Any]:
    global _config
    path = config_path()

    if not path.exists():
        legacy = legacy_config_path()
        if legacy.exists() and legacy != path:
            try:
                shutil.copy2(legacy, path)
                log.info("Migrated config from %s", legacy)
            except OSError as exc:
                log.warning("Could not migrate legacy config: %s", exc)

    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("config root is not an object")
            with _lock:
                _config = _deep_merge(DEFAULT_CONFIG, _migrate(raw))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            log.warning("Config unreadable (%s) -- starting from defaults", exc)
            backup = path.with_suffix(".json.broken")
            try:
                shutil.copy2(path, backup)
                log.info("Broken config kept at %s", backup)
            except OSError:
                pass
            with _lock:
                _config = _fresh_config()
    else:
        with _lock:
            _config = _fresh_config()
        log.info("Created new config at %s", path)

    save_config()
    return get_config()


def get_config() -> dict[str, Any]:
    with _lock:
        return json.loads(json.dumps(_config))


def set_config(new_config: dict[str, Any]) -> dict[str, Any]:
    global _config
    with _lock:
        _config = _deep_merge(DEFAULT_CONFIG, new_config)
    save_config()
    return get_config()


def use_in_memory(config: dict[str, Any]) -> None:
    """Load a config without touching the file (scripts and tests)."""
    global _config
    with _lock:
        _config = _deep_merge(DEFAULT_CONFIG, config)


def get(key: str, default: Any = None) -> Any:
    """Read a dotted path, e.g. get("push_to_talk.hotkey")."""
    node: Any = _config
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def save_config() -> None:
    path = config_path()
    tmp = path.with_suffix(".json.tmp")
    with _lock:
        payload = json.dumps(_config, indent=4, ensure_ascii=False)
    try:
        # Write-then-replace: a crash mid-save must not leave a truncated config.
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        log.error("Could not save config: %s", exc)
