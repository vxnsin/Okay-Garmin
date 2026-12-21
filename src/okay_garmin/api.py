"""The object exposed to the settings window as window.pywebview.api."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import webbrowser
from pathlib import Path
from typing import Any

from . import autostart
from . import config as config_module
from . import models
from .logging_setup import get_logger
from .paths import app_dir, is_frozen, log_dir, web_dir
from .spotify import SpotifyError
from .stt.audio import list_input_devices
from .stt import matching
from .stt.matching import SLOT
from .updater.core import UpdateError, check_for_update, download_verified_setup
from .version import GITHUB_URL, WAKE_WORD, __version__

log = get_logger("api")


class Api:
    def __init__(self, app) -> None:
        self._app = app

    # ------------------------------------------------------------------ config

    def get_config(self) -> dict[str, Any]:
        return config_module.get_config()

    def save_config(self, new_config: dict) -> dict[str, Any]:
        previous = config_module.get_config()
        saved = config_module.set_config(new_config)

        # Only these need the engine to restart; everything else is read live.
        restart_keys = [
            ("input_device",),
            ("stt", "language"),
            ("stt", "whisper_model"),
            ("stt", "compute_type"),
        ]
        needs_reload = any(
            _dig(previous, path) != _dig(saved, path) for path in restart_keys
        )
        if needs_reload:
            log.info("Voice settings changed -- reloading engine")
            self._app.engine.request_reload()

        self._app.ptt.configure(
            saved["push_to_talk"]["enabled"], saved["push_to_talk"]["hotkey"]
        )
        geometry_keys = [
            ("overlay", "position"),
            ("overlay", "scale"),
            ("overlay", "custom"),
        ]
        if any(_dig(previous, path) != _dig(saved, path) for path in geometry_keys):
            self._app.overlay.reposition()
        if previous.get("ui_language") != saved.get("ui_language"):
            self._app.overlay.send_labels()
            self._app.tray.refresh()

        return {"status": "ok"}

    def log_error(self, message: str) -> None:
        log.error("UI: %s", str(message)[:2000])

    def get_translations(self) -> dict[str, Any]:
        """Bundled UI strings.

        The page is loaded from file://, where fetch() is blocked, so the
        translations come across the bridge instead of being fetched by JS.
        """
        result: dict[str, Any] = {}
        i18n_dir = web_dir() / "i18n"
        if i18n_dir.is_dir():
            for path in i18n_dir.glob("*.json"):
                try:
                    result[path.stem] = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    log.warning("Could not read %s: %s", path.name, exc)
        return result

    # ------------------------------------------------------------------ system

    def get_autostart(self) -> bool:
        return autostart.is_enabled()

    def set_autostart(self, enable: bool) -> dict[str, Any]:
        actual = autostart.set_enabled(bool(enable))
        return {
            "status": "ok",
            "enabled": actual,
            # From source there is no sensible executable to register.
            "supported": is_frozen(),
        }

    def pick_path(self, type_: str) -> str | None:
        """Native file/folder picker, run on the UI window."""
        window = self._app.window
        if window is None:
            return None

        import webview

        try:
            if type_ == "folder":
                result = window.create_file_dialog(webview.FOLDER_DIALOG)
            elif type_ == "run":
                result = window.create_file_dialog(
                    webview.OPEN_DIALOG,
                    file_types=("Programs (*.exe;*.bat;*.cmd;*.lnk)", "All files (*.*)"),
                )
            else:
                result = window.create_file_dialog(webview.OPEN_DIALOG)
        except Exception as exc:
            log.error("File dialog failed: %s", exc)
            return None

        if not result:
            return None
        return result[0] if isinstance(result, (list, tuple)) else result

    def get_devices(self) -> list[dict[str, Any]]:
        return list_input_devices()

    def open_external(self, url: str) -> dict[str, Any]:
        # target="_blank" does nothing inside the embedded browser.
        if not url.startswith(("http://", "https://")):
            return {"status": "error", "reason": "unsupported-scheme"}
        webbrowser.open(url)
        return {"status": "ok"}

    def open_logs(self) -> dict[str, Any]:
        os.startfile(str(log_dir()))
        return {"status": "ok"}

    def open_config_folder(self) -> dict[str, Any]:
        os.startfile(str(config_module.config_path().parent))
        return {"status": "ok"}

    # ------------------------------------------------------------------ engine

    def get_status(self) -> dict[str, Any]:
        return self._app.engine.status()

    def set_paused(self, paused: bool) -> dict[str, Any]:
        self._app.engine.set_paused(bool(paused))
        return {"status": "ok", "paused": self._app.engine.paused}

    def test_command(self, index: int, argument: str = "") -> dict[str, Any]:
        """Run a configured command from the UI, without speaking."""
        commands = config_module.get("voice_commands", [])
        if not 0 <= index < len(commands):
            return {"status": "error", "reason": "out-of-range"}

        command = commands[index]
        argument = (argument or "").strip()
        if SLOT in (command.get("command") or "") and not argument:
            return {"status": "needs-argument"}

        self._app.engine.run_command(command, argument)
        return {"status": "ok"}

    def simulate(self, text: str) -> dict[str, Any]:
        """Match typed text the way a spoken command would be matched, without running it."""
        cfg = config_module.get_config()
        _, remainder, _ = matching.split_wake(text)
        command, score, argument = matching.best_command(
            remainder or text,
            cfg.get("voice_commands", []),
            float(cfg.get("match_threshold", 0.72)),
        )
        return {
            "matched": command.get("command") if command else None,
            "type": command.get("type") if command else None,
            "argument": argument,
            "score": round(score, 2),
        }

    def add_default_commands(self) -> dict[str, Any]:
        cfg = config_module.get_config()
        existing = {c.get("command", "").strip().lower() for c in cfg.get("voice_commands", [])}
        language = cfg.get("stt", {}).get("language", "de")
        added = [
            c for c in config_module.default_commands(language)
            if c["command"].strip().lower() not in existing
        ]
        if added:
            cfg["voice_commands"] = cfg.get("voice_commands", []) + added
            config_module.set_config(cfg)
        return {"status": "ok", "added": len(added)}

    # ------------------------------------------------------------------ models

    def get_models_status(self) -> dict[str, Any]:
        cfg = config_module.get_config()
        return models.download_status(cfg["stt"]["language"], cfg["stt"]["whisper_model"])

    def download_models(self) -> dict[str, Any]:
        cfg = config_module.get_config()

        def worker() -> None:
            def progress(stage: str, fraction: float, message: str) -> None:
                self._app.broadcast(
                    {
                        "type": "model_progress",
                        "stage": stage,
                        "progress": fraction,
                        "message": message,
                    }
                )

            try:
                models.ensure_all(
                    cfg["stt"]["language"], cfg["stt"]["whisper_model"], progress
                )
                self._app.broadcast({"type": "models_ready"})
                self._app.engine.request_reload()
            except Exception as exc:
                log.error("Model download failed: %s", exc)
                self._app.broadcast({"type": "model_error", "error": str(exc)})

        threading.Thread(target=worker, name="model-download", daemon=True).start()
        return {"status": "started"}

    # ------------------------------------------------------------------ updates

    def get_version(self) -> dict[str, Any]:
        info = check_for_update()
        info["repo"] = GITHUB_URL
        return info

    def start_update(self) -> dict[str, Any]:
        if not is_frozen():
            return {"status": "error", "reason": "source-build"}

        def progress(fraction: float) -> None:
            self._app.broadcast({"type": "update_progress", "stage": "download", "progress": fraction})

        def worker() -> None:
            try:
                target = Path(tempfile.gettempdir()) / "Okay-Garmin-update"
                setup, version = download_verified_setup(target, progress)
                self._app.broadcast({"type": "update_progress", "stage": "launch", "progress": 1.0})
                log.info("Starting the %s setup", version)
                subprocess.Popen(
                    [str(setup), "--update", "--wait", str(os.getpid())],
                    close_fds=True,
                )
            except (UpdateError, OSError) as exc:
                log.error("Update failed: %s", exc)
                self._app.broadcast({"type": "update_error", "error": str(exc)})
                return
            except Exception as exc:
                log.exception("Update crashed")
                self._app.broadcast({"type": "update_error", "error": str(exc)})
                return
            self._app.quit()

        threading.Thread(target=worker, name="update", daemon=True).start()
        return {"status": "started"}

    def uninstall(self) -> dict[str, Any]:
        uninstaller = app_dir() / "uninstall.exe"
        if not is_frozen() or not uninstaller.is_file():
            return {"status": "error", "reason": "not-installed"}
        try:
            subprocess.Popen([str(uninstaller), "--uninstall"], close_fds=True)
        except OSError as exc:
            return {"status": "error", "reason": str(exc)}
        return {"status": "ok"}

    def get_app_info(self) -> dict[str, Any]:
        return {
            "version": f"v{__version__}",
            # Fixed, not a setting -- the UI shows it but cannot change it.
            "wake_word": WAKE_WORD,
            "repo": GITHUB_URL,
            "frozen": is_frozen(),
            "config_path": str(config_module.config_path()),
            "log_path": str(log_dir()),
        }

    # ------------------------------------------------------------------ spotify

    def get_spotify_status(self) -> dict[str, Any]:
        status = self._app.engine.spotify.status()
        status["configured"] = bool(config_module.get("spotify.client_id", "").strip())
        status["redirect_uri"] = "http://127.0.0.1:8888/callback"
        return status

    def connect_spotify(self) -> dict[str, Any]:
        """Run the PKCE flow in the background; the browser does the talking."""
        client_id = config_module.get("spotify.client_id", "").strip()
        if not client_id:
            return {"status": "error", "reason": "no-client-id"}

        def worker() -> None:
            try:
                self._app.engine.spotify.authorize(client_id)
                self._app.broadcast({"type": "spotify_connected"})
            except SpotifyError as exc:
                log.warning("Spotify authorisation failed: %s", exc)
                self._app.broadcast({"type": "spotify_auth_error", "error": str(exc)})
            except Exception as exc:
                log.exception("Spotify authorisation crashed")
                self._app.broadcast({"type": "spotify_auth_error", "error": str(exc)})

        threading.Thread(target=worker, name="spotify-auth", daemon=True).start()
        return {"status": "started"}

    def disconnect_spotify(self) -> dict[str, Any]:
        self._app.engine.spotify.disconnect()
        return {"status": "ok"}

    # ------------------------------------------------------------------ overlay

    def start_overlay_placement(self) -> dict[str, Any]:
        return self._app.overlay.start_placement()

    def end_overlay_placement(self) -> dict[str, Any]:
        return self._app.overlay.end_placement()

    def preview_overlay(self) -> dict[str, Any]:
        """Flash a sample card so scale and position can be judged."""
        overlay = self._app.overlay
        overlay.show()
        overlay.handle_event(
            {
                "type": "now_playing",
                "title": "Bohemian Rhapsody",
                "subtitle": "Queen",
                "kind": "track",
                "image": None,
            }
        )
        overlay.hide(after=3.5)
        return {"status": "ok"}

    # ------------------------------------------------------------------ window

    def minimize_window(self) -> dict[str, Any]:
        if self._app.window is not None:
            self._app.window.minimize()
        return {"status": "ok"}

    def hide_window(self) -> dict[str, Any]:
        self._app.hide_settings()
        return {"status": "ok"}

    def quit_app(self) -> dict[str, Any]:
        self._app.quit()
        return {"status": "ok"}


def _dig(data: dict, path: tuple[str, ...]) -> Any:
    node: Any = data
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node
