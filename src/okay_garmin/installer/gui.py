"""Setup window and command line: Okay-Garmin-Setup.exe and uninstall.exe share this entry point."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from ..paths import icon_path, web_dir
from ..version import APP_NAME, __version__
from . import core

log = logging.getLogger("okay_garmin.installer")


def _setup_logging() -> None:
    logging.basicConfig(
        filename=str(Path(tempfile.gettempdir()) / f"{APP_NAME}-setup.log"),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def _system_language() -> str:
    import ctypes

    return "de" if (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x07 else "en"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="setup")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--wait", type=int, default=0)
    parser.add_argument("--dir", type=Path)
    parser.add_argument("--lang", choices=("de", "en"))
    parser.add_argument("--relocated", action="store_true")
    args, rest = parser.parse_known_args(argv)
    # The 2.x updater starts the new setup with Inno Setup switches.
    if {"/silent", "/verysilent"} & {a.lower() for a in rest}:
        args.silent = True
        args.update = True
    if not core.has_payload():
        args.uninstall = True
    return args


class SetupApi:
    def __init__(self, args: argparse.Namespace) -> None:
        self._args = args
        self._window = None
        self._target: Path | None = None
        self.busy = False

    def attach(self, window) -> None:
        self._window = window

    def _emit(self, event: dict[str, Any]) -> None:
        if self._window is None:
            return
        try:
            self._window.evaluate_js(f"window.setupEvent && window.setupEvent({json.dumps(event)})")
        except Exception:
            pass

    def get_info(self) -> dict[str, Any]:
        installed = core.installed_dir()
        mode = "uninstall" if self._args.uninstall else ("update" if self._args.update else "install")
        return {
            "mode": mode,
            "version": __version__,
            "installed_version": core.installed_version(),
            "dir": str(self._args.dir or installed or core.default_dir()),
            "language": self._args.lang or _system_language(),
            "autostart": core.autostart_enabled() if installed else True,
        }

    def pick_dir(self) -> str | None:
        import webview

        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if not result:
            return None
        chosen = Path(result[0])
        # Never spill the program files straight into a folder like Desktop.
        return str(chosen if chosen.name.lower() == APP_NAME.lower() else chosen / APP_NAME)

    def start(self, options: dict[str, Any]) -> dict[str, Any]:
        if self.busy:
            return {"status": "busy"}
        self.busy = True
        threading.Thread(target=self._run, args=(options,), daemon=True).start()
        return {"status": "started"}

    def _run(self, options: dict[str, Any]) -> None:
        def progress(fraction: float, stage: str) -> None:
            self._emit({"type": "progress", "progress": fraction, "stage": stage})

        try:
            if self._args.uninstall:
                core.uninstall(bool(options.get("remove_data")), progress)
            else:
                if self._args.wait:
                    progress(0.01, "wait")
                    core.wait_for_pid(self._args.wait)
                self._target = Path(options.get("dir") or core.default_dir())
                core.install(
                    core.InstallOptions(
                        target=self._target,
                        desktop_shortcut=bool(options.get("desktop")),
                        autostart=bool(options.get("autostart", True)),
                        launch=False,
                        language=options.get("language") or "de",
                        update=self._args.update,
                    ),
                    progress,
                )
                if self._args.update:
                    core.launch_app(self._target)
            self._emit({"type": "done"})
        except Exception as exc:
            log.exception("Setup failed")
            self._emit({"type": "error", "error": str(exc)})
        finally:
            self.busy = False

    def finish(self, launch: bool = False) -> None:
        if launch and self._target is not None:
            core.launch_app(self._target)
        self.close()

    def minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def close(self) -> None:
        if self.busy:
            return
        if self._window is not None:
            self._window.destroy()


def _run_silent(args: argparse.Namespace) -> int:
    def progress(fraction: float, stage: str) -> None:
        log.info("%3d%% %s", int(fraction * 100), stage)

    try:
        if args.uninstall:
            core.uninstall(remove_data=False, progress=progress)
        else:
            if args.wait:
                core.wait_for_pid(args.wait)
            installed = core.installed_dir()
            target = args.dir or installed or core.default_dir()
            core.install(
                core.InstallOptions(
                    target=Path(target),
                    autostart=core.autostart_enabled() if installed else True,
                    launch=args.update,
                    language=args.lang or _system_language(),
                    update=args.update or installed is not None,
                ),
                progress,
            )
    except Exception:
        log.exception("Silent setup failed")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _setup_logging()
    args = parse_args(argv)

    if args.uninstall:
        if core.relocate_if_needed(argv):
            return 0
        if args.wait:
            core.wait_for_pid(args.wait)

    if args.silent:
        code = _run_silent(args)
    else:
        import webview

        api = SetupApi(args)
        title = f"{APP_NAME} {'Uninstall' if args.uninstall else 'Setup'}"
        window = webview.create_window(
            title,
            str(web_dir() / "setup.html"),
            js_api=api,
            width=720,
            height=500,
            resizable=False,
            frameless=True,
            easy_drag=False,
            background_color="#000000",
        )
        api.attach(window)

        def on_closing() -> bool:
            return not api.busy

        window.events.closing += on_closing
        webview.start(icon=str(icon_path()))
        code = 0

    if args.uninstall and args.relocated:
        core.delete_self_later()
    return code
