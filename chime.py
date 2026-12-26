"""Звонок помидора, когда окно свёрнуто в глазик. В открытом окне такой же звонок играет страница
(ui/pomodoro.js, bell), а спрятанная страница может и промолчать, поэтому здесь его собирает и играет сама программа."""
from __future__ import annotations

import array
import io
import logging
import math
import sys
import threading
import wave
from functools import lru_cache

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
RATE = 44100
NOTES = (523.25, 659.25, 783.99)
FIRST, STEP = 0.05, 0.24    # когда звучит первая нота и через сколько следующая
# призвуки одной ноты: (во сколько раз выше, громкость, сколько секунд затихает)
BELL = ((1, .2, 1.6), (2, .07, .9), (3.01, .03, .5), (5.4, .012, .2))
PIXEL = ((1, .2, .45),)


def _period(pixel: bool, hz: float, n: int = 1024) -> list:
    """Одно колебание: у колокольчика синус, у пиксельной темы прямоугольник без призвуков выше слышимых."""
    top = max(1, int(RATE / 2 / hz)) if pixel else 1
    return [sum(math.sin(math.tau * i * h / n) / h for h in range(1, min(top, 40) + 1, 2)) * (4 / math.pi if pixel else 1)
            for i in range(n)]


@lru_cache(maxsize=4)
def sound(up: bool, pixel: bool) -> bytes:
    """Звонок в формате WAV. up: три ноты вверх (пора за работу), иначе вниз (пора отдохнуть)."""
    parts = PIXEL if pixel else BELL
    total = [0.0] * int(RATE * (FIRST + STEP * 2 + max(p[2] for p in parts) + .06))
    for i, note in enumerate(NOTES if up else NOTES[::-1]):
        start = int(RATE * (FIRST + STEP * i))
        for ratio, volume, length in parts:
            hz = note * ratio
            table, step, phase = _period(pixel, hz), hz * 1024 / RATE, 0.0
            rise, n = int(RATE * .008), int(RATE * length)
            fade, level = (1e-4 / volume) ** (1 / (n - rise)), volume   # как exponentialRampToValueAtTime
            for j in range(n):
                if j < rise:
                    v = volume * j / rise
                else:
                    level *= fade
                    v = level
                total[start + j] += v * table[int(phase) & 1023]
                phase += step
    data = array.array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in total))
    if sys.byteorder == "big":
        data.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data.tobytes())
    return out.getvalue()


def play(up: bool, pixel: bool) -> None:
    """Позвонить, не задерживая остальных."""
    if not IS_WINDOWS:
        return

    def go():
        try:
            import winsound
            winsound.PlaySound(sound(up, pixel), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            log.exception("chime")
    threading.Thread(target=go, daemon=True, name="chime").start()
