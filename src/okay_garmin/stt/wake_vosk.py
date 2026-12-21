"""Stage 1: an always-on, cheap spotter for the start of the wake word.

"garmin" is not in the vocabulary of any small Vosk model, and Vosk silently
drops unknown words from a grammar. v2 relied on that grammar and never fired.
Vosk now only listens for "okay"/"ok" followed by anything; Whisper decides
afterwards whether "Garmin" really followed (see matching.split_wake).
"""

from __future__ import annotations

import json

from ..logging_setup import get_logger

log = get_logger("wake")

GRAMMAR = ["okay [unk]", "ok [unk]", "okay", "ok", "[unk]"]
TRIGGER_WORDS = {"okay", "ok"}


class WakeSpotter:
    def __init__(self, model_path: str) -> None:
        from vosk import Model, SetLogLevel

        SetLogLevel(-1)
        self._model = Model(model_path)
        self._recognizer = self._build_recognizer()
        log.info("Wake spotter ready")

    def _build_recognizer(self):
        from vosk import KaldiRecognizer

        from .audio import SAMPLE_RATE

        recognizer = KaldiRecognizer(self._model, SAMPLE_RATE, json.dumps(GRAMMAR))
        recognizer.SetWords(False)
        return recognizer

    def reset(self) -> None:
        self._recognizer = self._build_recognizer()

    def accept(self, block: bytes) -> bool:
        """Feed one block; True as soon as an "okay" is heard."""
        try:
            if self._recognizer.AcceptWaveform(block):
                text = json.loads(self._recognizer.Result()).get("text", "")
            else:
                text = json.loads(self._recognizer.PartialResult()).get("partial", "")
        except Exception as exc:
            log.warning("Vosk decode failed: %s", exc)
            return False

        if TRIGGER_WORDS.intersection(text.split()):
            self.reset()
            return True
        return False
