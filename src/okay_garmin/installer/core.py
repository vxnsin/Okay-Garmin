"""Install, update and uninstall without Inno Setup. Per user, never needs admin rights."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import winreg
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..paths import data_dir, is_frozen, resource_path
from ..single_instance import MUTEX_NAME, QUIT_EVENT_NAME, signal_existing_instance
from ..version import APP_NAME, GITHUB_URL, __version__

log = logging.getLogger("okay_garmin.installer")

APP_EXE = f"{APP_NAME}.exe"
UNINSTALL_EXE = "uninstall.exe"
PUBLISHER = "Vensin"
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"
INNO_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8E4C1F62-6D3A-4F58-9B2E-7A15C0D9E413}_is1"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Files the Inno Setup and v2 builds left behind that v3 no longer ships.
LEGACY_FILES = ("unins000.exe", "unins000.dat", "unins000.msg", "update.exe")

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008

Progress = Callable[[float, str], None]


@dataclass
class InstallOptions:
    target: Path
    desktop_shortcut: bool = False
    autostart: bool = True
    launch: bool = True
    language: str = "de"
    update: bool = False


def default_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / APP_NAME


def _read_key(path: str, name: str) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return None


def installed_dir() -> Path | None:
    for key, name in ((UNINSTALL_KEY, "InstallLocation"), (INNO_KEY, "InstallLocation"), (INNO_KEY, "Inno Setup: App Path")):
        value = _read_key(key, name)
        if value and Path(value.strip('"')).is_dir():
            return Path(value.strip('"'))
    return None


def installed_version() -> str | None:
    return _read_key(UNINSTALL_KEY, "DisplayVersion") or _read_key(INNO_KEY, "DisplayVersion")


def payload_path() -> Path:
    return resource_path("payload.zip")


def has_payload() -> bool:
    return payload_path().is_file()


def _app_running() -> bool:
    import win32api
    import win32event

    try:
        handle = win32event.OpenMutex(0x00100000, False, MUTEX_NAME)  # SYNCHRONIZE
    except Exception:
        return False
    win32api.CloseHandle(handle)
    return True


def close_running_app(timeout: float = 10.0) -> None:
    if _app_running():
        log.info("Asking the running app to quit")
        signal_existing_instance(QUIT_EVENT_NAME)
        deadline = time.monotonic() + timeout
        while _app_running() and time.monotonic() < deadline:
            time.sleep(0.2)
    # Old builds without the quit event, or a hung process.
    subprocess.run(
        ["taskkill", "/F", "/IM", APP_EXE],
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )
    time.sleep(0.4)


def wait_for_pid(pid: int, timeout: float = 30.0) -> None:
    import win32api
    import win32event

    try:
        handle = win32api.OpenProcess(0x00100000, False, pid)
    except Exception:
        return
    try:
        win32event.WaitForSingleObject(handle, int(timeout * 1000))
    finally:
        win32api.CloseHandle(handle)


def _retry(action: Callable[[], None], what: str, attempts: int = 25) -> None:
    for attempt in range(attempts):
        try:
            action()
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if attempt == attempts - 1:
                raise OSError(f"{what}: {exc}") from exc
            time.sleep(0.2)


def _remove_tree(path: Path) -> None:
    if path.exists():
        _retry(lambda: shutil.rmtree(path), f"could not remove {path}")


def _remove_file(path: Path) -> None:
    _retry(lambda: path.unlink(), f"could not remove {path}")


def _shell():
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    return win32com.client.Dispatch("WScript.Shell")


def start_menu_dir() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def desktop_dir() -> Path:
    return Path(_shell().SpecialFolders("Desktop"))


def _make_shortcut(link: Path, target: Path) -> None:
    shortcut = _shell().CreateShortcut(str(link))
    shortcut.TargetPath = str(target)
    shortcut.WorkingDirectory = str(target.parent)
    shortcut.IconLocation = f"{target},0"
    shortcut.Description = "Offline voice control for Windows"
    shortcut.Save()


def _set_run_value(exe: Path | None) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if exe is None:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{exe}"')


def autostart_enabled() -> bool:
    return _read_key(RUN_KEY, APP_NAME) is not None


def _delete_key(path: str) -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        pass


def _dir_size_kb(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) // 1024


def _register(target: Path, version: str) -> None:
    uninstaller = target / UNINSTALL_EXE
    values = {
        "DisplayName": APP_NAME,
        "DisplayVersion": version,
        "Publisher": PUBLISHER,
        "DisplayIcon": str(target / APP_EXE),
        "InstallLocation": str(target),
        "UninstallString": f'"{uninstaller}" --uninstall',
        "QuietUninstallString": f'"{uninstaller}" --uninstall --silent',
        "URLInfoAbout": GITHUB_URL,
        "HelpLink": f"{GITHUB_URL}/issues",
    }
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, _dir_size_kb(target))
    _delete_key(INNO_KEY)


def launch_app(target: Path) -> None:
    exe = target / APP_EXE
    if exe.is_file():
        subprocess.Popen(
            [str(exe)],
            cwd=str(target),
            close_fds=True,
            creationflags=DETACHED_PROCESS,
        )


def install(options: InstallOptions, progress: Progress) -> None:
    target = options.target
    log.info("Installing %s to %s (update=%s)", __version__, target, options.update)
    progress(0.02, "close")
    close_running_app()

    target.mkdir(parents=True, exist_ok=True)
    progress(0.08, "clean")
    for name in LEGACY_FILES:
        try:
            _remove_file(target / name)
        except OSError:
            log.warning("Left %s behind", name)
    # A stale runtime folder would mix old and new libraries.
    _remove_tree(target / "_internal")

    with zipfile.ZipFile(payload_path()) as archive:
        members = archive.infolist()
        total = sum(m.file_size for m in members) or 1
        done = 0
        for member in members:
            _retry(lambda m=member: archive.extract(m, target), f"could not write {member.filename}")
            done += member.file_size
            progress(0.1 + 0.75 * done / total, "copy")

    progress(0.88, "register")
    _register(target, __version__)

    progress(0.92, "shortcuts")
    legacy_group = start_menu_dir() / APP_NAME
    _remove_tree(legacy_group)
    _make_shortcut(start_menu_dir() / f"{APP_NAME}.lnk", target / APP_EXE)
    desktop_link = desktop_dir() / f"{APP_NAME}.lnk"
    if options.desktop_shortcut:
        _make_shortcut(desktop_link, target / APP_EXE)
    elif not options.update:
        _remove_file(desktop_link)

    if options.update:
        if autostart_enabled():
            _set_run_value(target / APP_EXE)
    else:
        _set_run_value(target / APP_EXE if options.autostart else None)

    config_dir = data_dir()
    if not (config_dir / "config.json").exists():
        (config_dir / "first-run.json").write_text(
            json.dumps({"language": options.language}), encoding="utf-8"
        )

    progress(1.0, "done")
    log.info("Install finished")
    if options.launch or options.update:
        launch_app(target)


def uninstall(remove_data: bool, progress: Progress) -> None:
    target = installed_dir()
    log.info("Uninstalling from %s (remove data: %s)", target, remove_data)
    progress(0.05, "close")
    close_running_app()

    progress(0.2, "shortcuts")
    _remove_file(start_menu_dir() / f"{APP_NAME}.lnk")
    _remove_tree(start_menu_dir() / APP_NAME)
    try:
        _remove_file(desktop_dir() / f"{APP_NAME}.lnk")
    except OSError as exc:
        log.warning("%s", exc)
    _set_run_value(None)

    progress(0.35, "files")
    if target is not None:
        _remove_tree(target)
    _delete_key(UNINSTALL_KEY)
    _delete_key(INNO_KEY)

    if remove_data:
        progress(0.8, "data")
        _remove_tree(data_dir())
    progress(1.0, "done")
    log.info("Uninstall finished")


def relocate_if_needed(argv: list[str]) -> bool:
    """Run the uninstaller from %TEMP% so it can delete its own folder. True means: exit now."""
    if not is_frozen() or "--relocated" in argv:
        return False
    target = installed_dir()
    exe = Path(sys.executable).resolve()
    if target is None or target.resolve() not in exe.parents:
        return False
    copy = Path(tempfile.gettempdir()) / f"{APP_NAME}-uninstall-{os.getpid()}.exe"
    shutil.copy2(exe, copy)
    subprocess.Popen([str(copy), *argv, "--relocated"], close_fds=True)
    return True


def delete_self_later() -> None:
    """A running exe cannot delete itself, so a hidden cmd does it a moment after we exit."""
    if not is_frozen():
        return
    exe = Path(sys.executable)
    subprocess.Popen(
        f'cmd /c ping 127.0.0.1 -n 3 >nul & del /f /q "{exe}"',
        creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
        close_fds=True,
    )
