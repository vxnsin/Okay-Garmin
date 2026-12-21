"""Spoken timers ("Okay Garmin, Timer fünf Minuten")."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .stt.matching import extract_number, normalize

UNITS = [
    (("sekunde", "sekunden", "second", "seconds", "sek", "sec"), 1),
    (("minute", "minuten", "minutes", "min"), 60),
    (("stunde", "stunden", "hour", "hours"), 3600),
]

HALF_WORDS = {"halbe", "halben", "half"}


def parse_duration(text: str) -> float | None:
    """Seconds from "5 minuten", "zwei stunden", "halbe stunde", "90 sekunden"."""
    words = normalize(text).split()
    number = extract_number(text)
    # "eine halbe Stunde": the article reads as the number one.
    if HALF_WORDS.intersection(words) and number in (None, 1):
        number = 0.5
    if number is None:
        return None
    unit = 60
    for names, seconds in UNITS:
        if any(word in names for word in words):
            unit = seconds
            break
    duration = number * unit
    return duration if 0 < duration <= 24 * 3600 else None


def describe(seconds: float, language: str) -> str:
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    de = language == "de"
    parts = []
    if hours:
        parts.append(f"{hours} {'Std.' if de else 'h'}")
    if minutes:
        parts.append(f"{minutes} min")
    if secs:
        parts.append(f"{secs} {'Sek.' if de else 's'}")
    return " ".join(parts) or "0 s"


@dataclass
class Timer:
    id: int
    label: str
    ends_at: float
    handle: threading.Timer


class TimerManager:
    def __init__(self, on_done: Callable[[dict], None]) -> None:
        self._on_done = on_done
        self._timers: dict[int, Timer] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def start(self, seconds: float, label: str) -> dict:
        with self._lock:
            timer_id = self._next_id
            self._next_id += 1
            handle = threading.Timer(seconds, self._fire, args=(timer_id,))
            handle.daemon = True
            self._timers[timer_id] = Timer(timer_id, label, time.time() + seconds, handle)
        handle.start()
        return {"id": timer_id, "label": label, "ends_at": time.time() + seconds}

    def _fire(self, timer_id: int) -> None:
        with self._lock:
            timer = self._timers.pop(timer_id, None)
        if timer is not None:
            self._on_done({"id": timer.id, "label": timer.label})

    def cancel_all(self) -> int:
        with self._lock:
            timers = list(self._timers.values())
            self._timers.clear()
        for timer in timers:
            timer.handle.cancel()
        return len(timers)

    def active(self) -> list[dict]:
        with self._lock:
            return [
                {"id": t.id, "label": t.label, "ends_at": t.ends_at}
                for t in sorted(self._timers.values(), key=lambda t: t.ends_at)
            ]
