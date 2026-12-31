"""Голос живёт отдельным процессом и просыпается, только когда он нужен.

Модели речи очень большие: с видеокартой Windows отводит под них больше 7 ГБ. Раньше они загружались вместе с окном при каждом
запуске и оставались в памяти, даже если голосом никто не пользовался. Вернуть такую память целиком может только завершение
процесса, поэтому у голоса он теперь свой: запускается, когда надо что-то сказать или разобрать, загружает лишь то, что для
этого нужно, и после десяти минут тишины закрывается. Заодно сбой драйвера или библиотеки не роняет окно.

VoiceHost это та сторона, что живёт в окне: с ним работают так же, как с voice.VoiceEngine. serve() это другая сторона, сам
процесс голоса. Между ними соединение внутри компьютера, одна строчка JSON на сообщение. Микрофон слушает окно: запись
начинается сразу, даже если распознавание ещё загружается.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import queue
import sys
import threading
import time
from pathlib import Path

import voice
from child import Link, connect, priority

log = logging.getLogger("voice")

IDLE = 600                   # столько секунд без дела голос остаётся в памяти
PAUSE = 60                   # короче этого молчание может быть паузой посреди ответа
HEAR_WAIT = 300              # и столько, пока он разберёт запись, считая загрузку модели
SULK = 120                   # закрылся сам: столько секунд для ответов его не будим, вдруг он падает каждый раз


class VoiceHost:
    """Голос для окна. Методы можно звать из любых потоков."""

    def __init__(self, cfg: dict, on_status=None, on_speaking=None, on_sentence=None, command: list | None = None, idle: float = IDLE):
        self.on_status = on_status or (lambda status: None)
        self.on_speaking = on_speaking or (lambda speaking: None)
        self.on_sentence = on_sentence or (lambda text: None)
        self.command = command or [sys.executable, str(Path(__file__).resolve()), "--serve"]
        self.idle, self.pause = idle, min(PAUSE, idle)
        self.recorder = voice.Recorder()
        self.missing: list[str] = []
        self._lock = threading.RLock()
        self._link: Link | None = None       # живой процесс, None: голос спит
        self._need: set[str] = set()         # что ему уже велели приготовить: speak, listen
        self._seq = self._ack = 0            # сколько просьб отправлено и до какой из них он дошёл
        self._loading = False
        self._last: dict = {}                # что он рассказал о себе в последний раз: видно в настройках, даже пока он спит
        self._broken, self._broken_at = "", 0.0  # почему и когда закрылся сам
        self._speaking, self._said = False, 0
        self._used: dict[str, float] = {}    # когда им последний раз пользовались
        self._asks: dict[int, queue.Queue] = {}
        self._asked = 0
        self._take(cfg)
        if self.on:
            self.missing = voice.missing_packages(("all", "stt", "tts"))

    def _take(self, cfg: dict) -> None:
        self.cfg = voice.voice_settings(cfg)
        self.program = str(cfg.get("program") or "illustrator")
        self.keep = cfg.get("voice_keep") is True     # держать наготове: не засыпать и просыпаться вместе с окном
        self.on = bool(self.cfg.get("voice_enabled", True))

    # ---------------------------------------------------------------- состояние

    def loading(self) -> bool:
        return self._link is not None and (self._ack < self._seq or self._loading)

    def can_speak(self) -> bool:
        return self.on and self._link is not None and self._ack >= self._seq and bool(self._last.get("can_speak"))

    def failed(self, what: str) -> bool:
        """Уже пробовал приготовиться говорить или слушать, и не вышло."""
        return (self._link is not None and what in self._need and not self.loading()
                and not self._last.get("can_listen" if what == "listen" else "can_speak"))

    def can_listen(self) -> bool:
        """Можно ли спрашивать голосом. Спящему тоже: пока идёт запись, он проснётся."""
        return self.on and not self.missing and not self.failed("listen")

    @property
    def speaking(self) -> bool:
        return self._speaking

    def status(self) -> dict:
        with self._lock:
            fish = self.cfg.get("tts_engine") == "fish"
            out = {"state": "ready", "note": "", "warning": "", "tts_error": "", "engine": "fish" if fish else "silero",
                   "fish": voice.fish_voice_id(self.cfg.get("fish_voice")) if fish else "", "fish_error": "",
                   "fish_model": self.cfg.get("fish_model") if fish else "", "stt": "", "rvc": "", "rvc_gpu": False,
                   "speakers": list(voice.DEFAULT_SPEAKERS), "tts_device": ""} | self._last
            if not self.on:
                out |= {"state": "off", "note": "голос выключен в настройках"}
            elif self.missing:
                out |= {"state": "missing", "note": "голос не установлен: запусти install_voice.bat"}
            elif self._link is None:
                out |= {"state": "error" if self._broken and time.monotonic() - self._broken_at < SULK else "sleep", "note": self._broken}
            elif self.loading():
                out |= {"state": "loading", "note": out["note"] if self._ack else "запускаю голос…"}
            return out | {"missing": self.missing, "can_speak": self.can_speak(), "can_listen": self.can_listen(), "speaking": self._speaking}

    def _tell(self) -> None:
        try:
            self.on_status(self.status())
        except Exception:
            log.exception("status callback")

    # ---------------------------------------------------------------- проснуться и заснуть

    def start(self) -> None:
        """Окно открылось. Голос при этом спит, если его не просили держать наготове."""
        if self.on:
            self.missing = voice.missing_packages(("all", "stt", "tts"))
        self._tell()
        if self.keep:
            self.wake("speak")
            self.wake("listen")

    def wake(self, what: str = "speak") -> bool:
        """Голос сейчас понадобится: speak (сказать) или listen (разобрать запись). Ждать не нужно, он готовится сам."""
        with self._lock:
            if not self.on or self.missing:
                return False
            again, asleep = self.failed(what), self._link is None
            self._used[what] = time.monotonic()
            if asleep:
                self._broken, self._need = "", set()
                self._ack, self._seq, self._said, self._loading = 0, 0, 0, False
                self._link = Link(self.command, self._message, self._gone)
                self._ask(cmd="apply", cfg=dict(self.cfg, program=self.program))
                threading.Thread(target=self._watch, args=(self._link,), daemon=True, name="voice-idle").start()
                log.info("voice: waking up to %s", what)
            if what not in self._need or again:
                self._need.add(what)
                self._ask(cmd="need", what=what)
        if asleep:
            self._tell()
        return True

    def sleep(self) -> None:
        """Закрыть процесс голоса: Windows получит всю его память обратно."""
        with self._lock:
            link, self._link = self._link, None
            spoke, asks = self._forget()
        if link:
            link.close()
        self._drop(spoke, asks, "голос выключился")
        self._tell()

    def close(self) -> None:
        """Окно закрывается. Рассказывать об этом уже некому, поэтому молча."""
        with self._lock:
            self.on = self.keep = False
            link, self._link = self._link, None
        if link:
            link.close()

    def _forget(self) -> tuple:
        spoke, asks = self._speaking, self._asks
        self._need, self._asks, self._speaking, self._loading = set(), {}, False, False
        return spoke, asks

    def _drop(self, spoke: bool, asks: dict, why: str) -> None:
        for q in asks.values():
            q.put(("", why))
        if spoke:
            self._call(self.on_speaking, False)

    def _gone(self, link: Link) -> None:
        """Соединение с процессом кончилось. Закрыли мы сами: ничего не делаем."""
        with self._lock:
            if link is not self._link:
                return
            self._link = None
            spoke, asks = self._forget()
            self._broken, self._broken_at = "голос неожиданно закрылся. Он запустится снова, когда понадобится", time.monotonic()
            log.warning("voice process ended by itself, code %s", link.p.poll())
        self._drop(spoke, asks, self._broken)
        self._tell()

    def _watch(self, link: Link) -> None:
        """Пока голос не спит: не пора ли ему спать."""
        while not link.over.wait(max(.05, min(10, self.idle / 6))):
            with self._lock:
                if link is not self._link:
                    return
                now = time.monotonic()
                if self._speaking:
                    self._used["speak"] = now
                if self._asks:
                    self._used["listen"] = now
                if self.keep or self._speaking or self._asks or self.loading():
                    continue
                rest = {k: now - v for k, v in self._used.items() if k in self._need}
                # Fish Audio просыпается за секунду, поэтому из-за него тяжёлое распознавание речи в памяти не держим
                ear = (self.cfg.get("tts_engine") == "fish" and rest.get("listen", 0) >= self.idle
                       and rest.get("speak", self.pause) >= self.pause)
                if min(rest.values(), default=self.idle) < self.idle and not ear:
                    continue
            log.info("voice: %d s without work, going to sleep", self.idle)
            self.sleep()
            return

    # ---------------------------------------------------------------- разговор с процессом

    def _ask(self, **msg) -> None:
        """Просьба, после которой голос изменится: пока он до неё не дошёл, говорить ему рано."""
        self._seq += 1
        self._link.send(seq=self._seq, **msg)

    @staticmethod
    def _call(fn, *args) -> None:
        try:
            fn(*args)
        except Exception:
            log.exception("voice callback")

    def _message(self, link: Link, m: dict) -> None:
        if link is not self._link:
            return
        ev = m.get("ev")
        if ev == "status":
            with self._lock:
                self._last, self._loading, self._ack = m["status"], m["loading"], m["ack"]
            self._tell()
        elif ev == "speaking":
            if not m["value"] and m["said"] < self._said:
                return                        # это он договорил прошлую фразу, а новая уже в пути
            self._speaking = m["value"]
            self._used["speak"] = time.monotonic()
            self._call(self.on_speaking, m["value"])
        elif ev == "sentence":
            self._call(self.on_sentence, m["text"])
        elif ev == "heard":
            with self._lock:
                q = self._asks.pop(m["id"], None)
            if q:
                q.put((m["text"], m["error"]))
        elif ev == "log":
            log.log(m["level"], "%s", m["text"])

    def apply(self, cfg: dict) -> None:
        """Новые настройки. Спящему их расскажем, когда проснётся."""
        with self._lock:
            was, was_on, kept = dict(self.cfg, program=self.program), self.on, self.keep
            self._take(cfg)
            now = dict(self.cfg, program=self.program)
            if self.on and self._link is None and now != was:
                self._last, self._broken = {}, ""     # прошлый рассказ был о другом голосе
            elif self.on and self._link is not None and now != was:
                self._ask(cmd="apply", cfg=now)
        if not self.on:
            self.sleep()
        elif not was_on or self.keep and not kept:
            self.start()
        else:
            self._tell()

    # ---------------------------------------------------------------- речь

    def say(self, text: str) -> None:
        with self._lock:
            if text.strip() and self.can_speak():
                self._said += 1
                self._speaking = True
                self._used["speak"] = time.monotonic()
                self._link.send(cmd="say", text=text, said=self._said)

    def try_fish(self, text: str, pitch: float, speed: float) -> bool:
        """Сказать пробную фразу голосом Fish Audio с этой высотой и темпом, ничего не сохраняя."""
        with self._lock:
            if not self.can_speak() or self.cfg.get("tts_engine") != "fish" or not self._last.get("fish"):
                return False
            self._said += 1
            self._used["speak"] = time.monotonic()
            self._link.send(cmd="try", text=text, pitch=pitch, speed=speed, said=self._said)
            return True

    def stop_speaking(self) -> None:
        with self._lock:
            self._speaking = False
            if self._link:
                self._link.send(cmd="stop")

    # ---------------------------------------------------------------- микрофон

    def record(self, stop_event: threading.Event):
        """Записать вопрос. Распознавание тем временем просыпается."""
        self.wake("listen")
        silence = voice._num(self.cfg.get("mic_silence_ms"), 2000, int)
        return self.recorder.record(stop_event, silence_ms=max(400, min(silence, 5000)))

    def transcribe(self, audio) -> str:
        import numpy as np
        sound = base64.b64encode((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()).decode("ascii")
        q: queue.Queue = queue.Queue()
        with self._lock:
            if not self.wake("listen"):
                raise RuntimeError("голос выключен")
            self._asked += 1
            n = self._asked
            self._asks[n] = q
            self._link.send(cmd="hear", id=n, audio=sound)
        try:
            text, error = q.get(timeout=HEAR_WAIT)
        except queue.Empty:
            self._asks.pop(n, None)
            raise RuntimeError("распознавание речи слишком долго не отвечает") from None
        if error:
            raise RuntimeError(error)
        return text


# --------------------------------------------------------------------------
# Сам процесс голоса
# --------------------------------------------------------------------------

class Server:
    """Отвечает окну: загружает модели, говорит и разбирает записи."""

    def __init__(self, f):
        self._f = f
        self._out = threading.Lock()
        self._state = threading.Lock()
        self._ack = self._said = 0
        self._gentle = False
        self.engine = voice.VoiceEngine({"voice_enabled": False}, on_status=lambda st: self.tell(), on_speaking=self._speaking,
                                        on_sentence=lambda text: self.send(ev="sentence", text=text))
        self.engine.need = set()

    def send(self, **msg) -> None:
        data = (json.dumps(msg, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self._out:
            try:
                self._f.write(data)
                self._f.flush()
            except (OSError, ValueError):
                os._exit(0)                   # окна больше нет

    def _speaking(self, value: bool) -> None:
        self.send(ev="speaking", value=value, said=self._said)

    def tell(self) -> None:
        with self._state:
            loading = self.engine.loading()
            if loading != self._gentle:
                self._gentle = loading
                priority(loading)
            self.send(ev="status", status=self.engine.status(), loading=loading, ack=self._ack)

    def do(self, m: dict) -> None:
        cmd, e = m["cmd"], self.engine
        if cmd == "apply":
            e.apply(m["cfg"])
        elif cmd == "need":
            e.prepare(m["what"])
        elif cmd == "say":
            self._said = m["said"]
            e.say(m["text"])
            if not e.speaking:                # не сказал: окно не должно думать, что он говорит
                self._speaking(False)
        elif cmd == "try":
            self._said = m["said"]
            e.try_fish(m["text"], m["pitch"], m["speed"])
        elif cmd == "stop":
            e.stop_speaking()
        elif cmd == "hear":
            threading.Thread(target=self._hear, args=(m["id"], m["audio"]), daemon=True, name="voice-hear").start()
        if "seq" in m:
            with self._state:
                self._ack = m["seq"]
            self.tell()

    def _hear(self, n: int, sound: str) -> None:
        import numpy as np
        text = error = ""
        try:
            audio = np.frombuffer(base64.b64decode(sound), "<i2").astype(np.float32) / 32768
            while self.engine.stt is None and self.engine.loading():
                time.sleep(.05)
            if self.engine.stt is None:
                raise RuntimeError("распознавание речи не загрузилось: " + self.engine.stt_note)
            text = self.engine.transcribe(audio)
        except Exception as e:
            log.exception("transcribe")
            error = str(e) or type(e).__name__
        self.send(ev="heard", id=n, text=text, error=error)


class ToWindow(logging.Handler):
    """Записи журнала уходят в окно: в tutor.log пишет только оно."""

    def __init__(self, server: Server):
        super().__init__(logging.INFO)
        self._server = server

    def emit(self, record: logging.LogRecord) -> None:
        try:
            who = "" if record.name == log.name else record.name + ": "
            self._server.send(ev="log", level=record.levelno, text=who + self.format(record)[-6000:])
        except Exception:
            self.handleError(record)


def serve() -> None:
    f = connect()
    server = Server(f)
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[ToWindow(server)])
    try:
        for line in f:
            try:
                server.do(json.loads(line))
            except Exception:
                log.exception("voice command")
    except OSError:
        pass
    os._exit(0)                               # окно закрылось или велело спать


if __name__ == "__main__" and "--serve" in sys.argv:
    serve()
