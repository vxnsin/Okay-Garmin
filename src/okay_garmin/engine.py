"""The voice engine: wake spotting -> capture -> Whisper -> action.

Vosk spots an "okay" cheaply and continuously. The engine then keeps
recording (with two seconds of pre-roll) until the speaker pauses, and one
Whisper pass both confirms "Garmin" and yields the command. Saying only the
wake word plays the trigger sound and waits for the command separately.
"""

from __future__ import annotations

import collections
import threading
import time
import winsound
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import actions
from . import config as config_module
from . import models
from .logging_setup import get_logger
from .paths import sounds_dir
from .speech import Speaker
from .spotify import SpotifyClient, SpotifyError
from .stt import matching
from .stt.audio import BLOCK_SECONDS, AudioSource, rms_level
from .timers import TimerManager, describe, parse_duration

log = get_logger("engine")

SILENCE_TO_END = 0.8
WAKE_SILENCE_TO_END = 0.6
NO_SPEECH_TIMEOUT = 3.0
SPEECH_LEVEL = 0.05
PREROLL_SECONDS = 2.0
MIN_CAPTURE_BYTES = 9600  # 0.3 s of 16 kHz mono int16
LEVEL_EVENT_INTERVAL = 0.05

STATE_STARTING = "starting"
STATE_DOWNLOADING = "downloading"
STATE_LISTENING = "listening"
STATE_VERIFYING = "verifying"
STATE_ARMED = "armed"
STATE_RECORDING = "recording"
STATE_TRANSCRIBING = "transcribing"
STATE_EXECUTING = "executing"
STATE_PAUSED = "paused"
STATE_ERROR = "error"

# Types whose result is worth reading aloud when voice replies are set to "answers".
ANSWER_TYPES = {"info", "timer", "speak"}


@dataclass
class _Capture:
    # "wake": an "okay" was spotted, Whisper has to confirm it.
    # "command": the wake word stood alone, now waiting for the command.
    # "ptt": push-to-talk.
    mode: str
    buffer: bytearray = field(default_factory=bytearray)
    started_at: float = field(default_factory=time.monotonic)
    last_voice_at: float | None = None


class VoiceEngine:
    def __init__(self) -> None:
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._ptt_down = threading.Event()
        self._thread: threading.Thread | None = None

        self.spotify = SpotifyClient()
        self.speaker = Speaker()
        self.timers = TimerManager(self._timer_done)
        self._audio: AudioSource | None = None
        self._wake = None
        self._transcriber = None
        self._capture: _Capture | None = None
        self._preroll: collections.deque[bytes] = collections.deque(
            maxlen=int(PREROLL_SECONDS / BLOCK_SECONDS)
        )

        self.state = STATE_STARTING
        self.last_error: str | None = None
        self.history: list[dict[str, Any]] = []
        self.stats = {"wake": 0, "commands": 0, "rejected": 0}
        self._last_level_event = 0.0
        self._last_trigger = 0.0
        self._reload_requested = threading.Event()

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(listener)

    def emit(self, event: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                log.exception("Event listener failed")

    def _set_state(self, state: str, **extra: Any) -> None:
        self.state = state
        self.emit({"type": "state", "state": state, **extra})

    def _idle_state(self) -> str:
        return STATE_PAUSED if self.paused else STATE_LISTENING

    def _log_history(self, entry: dict[str, Any]) -> None:
        entry["at"] = time.time()
        self.history.append(entry)
        del self.history[:-40]
        self.emit({"type": "transcript", **entry})
        self.emit({"type": "stats", "stats": dict(self.stats)})

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="voice-engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.timers.cancel_all()
        if self._audio:
            self._audio.stop()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._paused.set()
            self._capture = None
            self._set_state(STATE_PAUSED)
        else:
            self._paused.clear()
            self._set_state(STATE_LISTENING)

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def request_reload(self) -> None:
        self._reload_requested.set()

    def ptt_press(self) -> None:
        if not self._paused.is_set():
            self._ptt_down.set()

    def ptt_release(self) -> None:
        self._ptt_down.clear()

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "paused": self.paused,
            "error": self.last_error,
            "history": self.history[-20:],
            "timers": self.timers.active(),
            "stats": dict(self.stats),
        }

    def _play(self, filename: str) -> None:
        if not config_module.get("sound_enabled", True):
            return
        path = sounds_dir() / filename
        if not path.is_file():
            return
        try:
            winsound.PlaySound(str(path), winsound.SND_ASYNC | winsound.SND_FILENAME)
        except Exception as exc:
            log.warning("Could not play %s: %s", filename, exc)

    def _language(self) -> str:
        return config_module.get("stt.language", "de") or "de"

    def _reply(self, command: dict | None, text: str) -> None:
        mode = config_module.get("voice_reply", "answers")
        if not text or mode == "off":
            return
        if mode == "answers" and (command is None or command.get("type") not in ANSWER_TYPES):
            return
        self.speaker.say(text, self._language())

    def _load_models(self) -> bool:
        cfg = config_module.get_config()
        language = cfg["stt"]["language"]
        size = cfg["stt"]["whisper_model"]

        status = models.download_status(language, size)
        if not (status["vosk"]["available"] and status["whisper"]["available"]):
            self._set_state(STATE_DOWNLOADING)

            def progress(stage: str, fraction: float, message: str) -> None:
                self.emit(
                    {"type": "model_progress", "stage": stage, "progress": fraction, "message": message}
                )

            try:
                models.ensure_all(language, size, progress)
            except Exception as exc:
                self.last_error = f"Model download failed: {exc}"
                log.error(self.last_error)
                self._set_state(STATE_ERROR, error=self.last_error)
                return False
            self.emit({"type": "models_ready"})

        model_path = models.vosk_model_path(language)
        if model_path is None:
            self.last_error = f"No wake-word model for language '{language}'"
            self._set_state(STATE_ERROR, error=self.last_error)
            return False

        from .stt.command_whisper import CommandTranscriber
        from .stt.wake_vosk import WakeSpotter

        try:
            self._wake = WakeSpotter(str(model_path))
        except Exception as exc:
            self.last_error = f"Wake-word model failed to load: {exc}"
            self._set_state(STATE_ERROR, error=self.last_error)
            return False

        def load_whisper() -> None:
            try:
                self._transcriber = CommandTranscriber(
                    size=size, language=language, compute_type=cfg["stt"]["compute_type"]
                )
                self.last_error = None
            except Exception as exc:
                self.last_error = f"Whisper failed to load: {exc}"
                log.error(self.last_error)
                self.emit({"type": "state", "state": STATE_ERROR, "error": self.last_error})

        self._transcriber = None
        threading.Thread(target=load_whisper, name="whisper-load", daemon=True).start()
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            self._reload_requested.clear()
            if not self._load_models():
                # Wait for a settings change (another language, a retry) instead of dying.
                while not self._stop.is_set() and not self._reload_requested.wait(1.0):
                    pass
                continue
            try:
                self._listen_loop()
            except Exception as exc:
                self.last_error = str(exc)
                log.exception("Voice loop crashed")
                self._set_state(STATE_ERROR, error=str(exc))
                time.sleep(3)
            finally:
                if self._audio:
                    self._audio.stop()
                    self._audio = None

    def _listen_loop(self) -> None:
        cfg = config_module.get_config()
        self._audio = AudioSource(device=cfg.get("input_device"))
        self._audio.start()
        self._preroll.clear()
        self._set_state(self._idle_state())

        while not self._stop.is_set() and not self._reload_requested.is_set():
            block = self._audio.read(timeout=0.5)
            if block is None:
                continue

            level = rms_level(block)
            now = time.monotonic()
            if now - self._last_level_event >= LEVEL_EVENT_INTERVAL:
                self._last_level_event = now
                self.emit({"type": "level", "level": round(level, 3)})

            if self._paused.is_set():
                continue

            if self._ptt_down.is_set() and (self._capture is None or self._capture.mode == "wake"):
                self._begin_capture("ptt")
            if self._capture is not None:
                self._continue_capture(block, level, now)
                continue

            self._preroll.append(block)
            if not config_module.get("wake_enabled", True):
                continue
            if self._wake.accept(block):
                if now - self._last_trigger < float(config_module.get("cooldown", 1.5)):
                    continue
                self._begin_capture("wake", preroll=b"".join(self._preroll))

    def _begin_capture(self, mode: str, preroll: bytes = b"") -> None:
        capture = _Capture(mode=mode)
        if preroll:
            capture.buffer.extend(preroll)
            # The spotter only fires while someone is speaking.
            capture.last_voice_at = time.monotonic()
        self._capture = capture
        self._preroll.clear()
        state = {"wake": STATE_VERIFYING, "command": STATE_ARMED, "ptt": STATE_RECORDING}[mode]
        self._set_state(state, mode=mode)

    def _continue_capture(self, block: bytes, level: float, now: float) -> None:
        capture = self._capture
        if capture is None:
            return

        capture.buffer.extend(block)
        if level >= SPEECH_LEVEL:
            if capture.last_voice_at is None and capture.mode == "command":
                self._set_state(STATE_RECORDING, mode=capture.mode)
            capture.last_voice_at = now

        elapsed = now - capture.started_at
        timeout = float(config_module.get("command_timeout", 8.0))

        if capture.mode == "ptt":
            if not self._ptt_down.is_set() or elapsed > timeout * 2:
                self._finish_capture()
            return

        if capture.last_voice_at is None:
            if elapsed > NO_SPEECH_TIMEOUT:
                self._abort_capture()
            return

        silence = WAKE_SILENCE_TO_END if capture.mode == "wake" else SILENCE_TO_END
        if now - capture.last_voice_at >= silence or elapsed > timeout:
            self._finish_capture()

    def _abort_capture(self) -> None:
        self._capture = None
        if self._wake is not None:
            self._wake.reset()
        self._set_state(self._idle_state())

    def _wait_for_whisper(self) -> bool:
        if self._transcriber is None:
            log.info("Whisper still loading -- waiting")
            for _ in range(150):
                if self._transcriber is not None or self._stop.is_set():
                    break
                time.sleep(0.1)
        return self._transcriber is not None

    def _finish_capture(self) -> None:
        capture = self._capture
        self._capture = None
        if capture is None:
            return

        pcm = bytes(capture.buffer)
        if len(pcm) < MIN_CAPTURE_BYTES:
            self._abort_capture()
            return

        if capture.mode != "wake":
            self._set_state(STATE_TRANSCRIBING)
        if not self._wait_for_whisper():
            self._log_history({"text": "", "matched": None, "score": 0.0, "error": "whisper-unavailable"})
            self._abort_capture()
            return

        text = self._transcriber.transcribe(pcm)
        found, remainder, wake_score = matching.split_wake(text)
        drain = True

        if capture.mode == "wake":
            if not found:
                self.stats["rejected"] += 1
                self.emit({"type": "stats", "stats": dict(self.stats)})
                log.debug("Not the wake word: %r (%.2f)", text, wake_score)
            else:
                self._last_trigger = time.monotonic()
                self.stats["wake"] += 1
                self.emit({"type": "wake"})
                if remainder:
                    self._handle_text(remainder, heard=text)
                else:
                    self._play("trigger.wav")
                    # Keep what was said while Whisper ran: it is the command.
                    drain = False
                    if self._wake is not None:
                        self._wake.reset()
                    self._begin_capture("command")
                    return
        else:
            self._handle_text(remainder if found else text, heard=text)

        if self._wake is not None:
            self._wake.reset()
        if drain and self._audio is not None:
            self._audio.drain()
        self._set_state(self._idle_state())

    def _handle_text(self, text: str, heard: str = "") -> None:
        if not text.strip():
            self._log_history({"text": heard, "matched": None, "score": 0.0})
            return

        cfg = config_module.get_config()
        command, score, argument = matching.best_command(
            text, cfg.get("voice_commands", []), float(cfg.get("match_threshold", 0.72))
        )

        self._log_history(
            {
                "text": text,
                "matched": command.get("command") if command else None,
                "type": command.get("type") if command else None,
                "score": round(score, 2),
                "argument": argument,
            }
        )

        if command is None:
            log.info("No command matched %r (best %.2f)", text, score)
            return

        self.stats["commands"] += 1
        self._play("action.wav")
        self._set_state(STATE_EXECUTING, command=command.get("command"))
        self.run_command(command, argument)

    def run_command(self, command: dict, argument: str = "") -> None:
        """Execute off the audio thread so a slow action cannot drop audio."""

        def worker() -> None:
            try:
                kind = command.get("type")
                if kind == "spotify":
                    outcome = {"ok": self._run_spotify(command, argument), "title": "", "subtitle": ""}
                elif kind == "timer":
                    outcome = self._run_timer(command, argument)
                else:
                    outcome = actions.execute(command, argument, self._language())
                self.emit({"type": "executed", "command": command.get("command"), **outcome})
                if outcome.get("title") or (outcome.get("subtitle") and kind != "spotify"):
                    self.emit({"type": "notice", "kind": kind, "value": command.get("value"), **outcome})
                if outcome.get("ok"):
                    self._reply(command, outcome.get("subtitle") or outcome.get("title") or "")
            except Exception:
                log.exception("Command execution failed")

        threading.Thread(target=worker, name="command-exec", daemon=True).start()

    def _run_timer(self, command: dict, argument: str) -> dict:
        de = self._language() == "de"
        if (command.get("value") or "start") == "cancel":
            count = self.timers.cancel_all()
            self.emit({"type": "timers", "timers": self.timers.active()})
            text = (f"{count} Timer gestoppt" if de else f"{count} timer(s) stopped") if count else (
                "Kein Timer aktiv" if de else "No timer running"
            )
            return {"ok": True, "title": text, "subtitle": text}

        seconds = parse_duration(argument)
        if seconds is None:
            return {"ok": False, "title": argument, "subtitle": "no-duration"}
        label = describe(seconds, self._language())
        self.timers.start(seconds, label)
        self.emit({"type": "timers", "timers": self.timers.active()})
        spoken = f"Timer für {label} läuft" if de else f"Timer set for {label}"
        return {"ok": True, "title": label, "subtitle": spoken}

    def _timer_done(self, timer: dict) -> None:
        de = self._language() == "de"
        self._play("trigger.wav")
        self.emit({"type": "timer_done", **timer})
        self.emit({"type": "timers", "timers": self.timers.active()})
        if config_module.get("voice_reply", "answers") != "off":
            self.speaker.say(
                f"Dein Timer über {timer['label']} ist abgelaufen" if de else f"Your {timer['label']} timer is done",
                self._language(),
            )

    SPOTIFY_NEEDS_ARGUMENT = {"play", "queue"}
    SPOTIFY_CHANGES_TRACK = {"next", "previous", "resume"}

    def _run_spotify(self, command: dict, argument: str) -> bool:
        action = (command.get("value") or "play").strip()

        delay = float(command.get("delay") or 0)
        if delay > 0:
            time.sleep(delay)

        if action in self.SPOTIFY_NEEDS_ARGUMENT and not argument:
            self.emit({"type": "spotify_error", "error": "nothing-said"})
            return False

        try:
            track, note = self._spotify_action(action, argument)
        except SpotifyError as exc:
            log.warning("Spotify: %s", exc)
            self.emit({"type": "spotify_error", "error": str(exc)})
            return False

        if track or note:
            self.emit({"type": "now_playing", "note": note, **(track or {})})
        return True

    def _spotify_action(self, action: str, argument: str):
        """Returns (track, note). Either may be None."""
        spotify = self.spotify

        if action == "play":
            return spotify.play(argument), "playing"
        if action == "queue":
            return spotify.enqueue(argument), "queued"
        if action == "current":
            return spotify.now_playing(), "current"

        if action == "shuffle_on":
            spotify.set_shuffle(True)
            return spotify.now_playing(), "shuffle_on"
        if action == "shuffle_off":
            spotify.set_shuffle(False)
            return spotify.now_playing(), "shuffle_off"
        if action == "shuffle_toggle":
            enabled = spotify.toggle_shuffle()
            return spotify.now_playing(), "shuffle_on" if enabled else "shuffle_off"

        if action == "repeat_track":
            spotify.set_repeat("track")
            return spotify.now_playing(), "repeat_track"
        if action == "repeat_all":
            spotify.set_repeat("context")
            return spotify.now_playing(), "repeat_all"
        if action == "repeat_off":
            spotify.set_repeat("off")
            return spotify.now_playing(), "repeat_off"
        if action == "repeat_cycle":
            mode = spotify.cycle_repeat()
            note = {"off": "repeat_off", "context": "repeat_all", "track": "repeat_track"}[mode]
            return spotify.now_playing(), note

        if action == "like":
            return spotify.set_saved(True), "liked"
        if action == "unlike":
            return spotify.set_saved(False), "unliked"
        if action == "like_toggle":
            track, saved = spotify.toggle_saved()
            return track, "liked" if saved else "unliked"

        if action in ("volume_up", "volume_down"):
            volume = spotify.nudge_volume(10 if action == "volume_up" else -10)
            track = spotify.now_playing() or {}
            return {**track, "volume": volume}, "volume"

        spotify.control(action)
        if action in self.SPOTIFY_CHANGES_TRACK:
            # Spotify needs a moment to switch before it reports the new track.
            time.sleep(0.6)
            return spotify.now_playing(), "playing"
        return None, action
