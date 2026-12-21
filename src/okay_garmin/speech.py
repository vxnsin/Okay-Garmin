"""Spoken replies through the Windows voices (SAPI), fully offline."""

from __future__ import annotations

import queue
import threading

from .logging_setup import get_logger

log = get_logger("speech")

# SAPI language ids: 407 German, 409 US English, 809 British English.
LANGUAGE_IDS = {"de": ("407",), "en": ("409", "809")}


class Speaker:
    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._thread: threading.Thread | None = None

    def say(self, text: str, language: str = "de") -> None:
        if not text:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="speech", daemon=True)
            self._thread.start()
        self._queue.put((text, language))

    def _run(self) -> None:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
        except Exception as exc:
            log.warning("No speech engine available: %s", exc)
            return

        chosen = None
        while True:
            text, language = self._queue.get()
            if chosen != language:
                self._pick_voice(voice, language)
                chosen = language
            try:
                voice.Speak(text)
            except Exception as exc:
                log.warning("Speaking failed: %s", exc)

    @staticmethod
    def _pick_voice(voice, language: str) -> None:
        wanted = LANGUAGE_IDS.get(language, ())
        try:
            tokens = voice.GetVoices()
            for i in range(tokens.Count):
                token = tokens.Item(i)
                lang = (token.GetAttribute("Language") or "").lower()
                if any(code in lang.split(";") for code in wanted):
                    voice.Voice = token
                    return
        except Exception as exc:
            log.debug("Could not pick a voice: %s", exc)
