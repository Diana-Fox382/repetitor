"""Процесс-помощник рядом с окном: голос и чтение текста со снимков.

Большие библиотеки и модели держат сотни мегабайт, а то и гигабайты, и вернуть их целиком может только завершение процесса.
Поэтому они живут отдельно от окна: запускаются, когда понадобились, и закрываются, когда без дела. Заодно сбой драйвера или
библиотеки окно не роняет. Между ними соединение внутри компьютера, одна строчка JSON на сообщение.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("tutor")

APP_DIR = Path(__file__).resolve().parent
START_WAIT = 120             # столько ждём, пока новый процесс отзовётся: первый запуск после включения компьютера бывает долгим
ENV = "REPETITOR_LINK"
CONSOLE = APP_DIR / "console.log"


class Link:
    """Запущенный процесс и соединение с ним."""

    def __init__(self, command: list, on_message, on_gone):
        self.on_message, self.on_gone = on_message, on_gone
        self.over = threading.Event()
        self._lock = threading.Lock()
        self._wait: list[bytes] = []         # что сказать ему, когда он отзовётся
        self._file = self._conn = None
        self._token = secrets.token_hex(16)  # чужая программа вместо него подключиться не сможет
        self._server = socket.create_server(("127.0.0.1", 0))
        self._server.settimeout(.3)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", **{ENV: f"{self._server.getsockname()[1]}:{self._token}"})
        with open(CONSOLE, "ab") as out:
            self.p = subprocess.Popen(command, cwd=str(APP_DIR), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._run, daemon=True, name="child-link").start()

    def send(self, **msg) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            if self._file is None:
                self._wait.append(data)
                return
            try:
                self._file.write(data)
                self._file.flush()
            except (OSError, ValueError):
                pass                          # он закрылся: об этом скажет _run

    def close(self) -> None:
        """Завершить процесс. Сохранять ему нечего, поэтому сразу."""
        self.over.set()
        try:
            self.p.kill()
        except OSError:
            pass

    def _accept(self):
        end, last = time.monotonic() + START_WAIT, False
        while time.monotonic() < end and not self.over.is_set() and not last:
            last = self.p.poll() is not None  # уже закрылся: ещё раз посмотрим, не успел ли он подключиться
            try:
                conn, _ = self._server.accept()
            except (TimeoutError, socket.timeout):
                continue
            conn.settimeout(10)
            f = conn.makefile("rwb")
            try:
                if json.loads(f.readline(300) or b"{}").get("token") == self._token:
                    conn.settimeout(None)
                    return conn, f
            except (OSError, ValueError, AttributeError):
                pass
            conn.close()
        return None, None

    def _run(self) -> None:
        try:
            self._conn, f = self._accept()
            if f is None:
                return
            with self._lock:
                for data in self._wait:
                    f.write(data)
                f.flush()
                self._wait.clear()
                self._file = f
            for line in f:
                self.on_message(self, json.loads(line))
        except (OSError, ValueError) as e:
            if not self.over.is_set():
                log.info("child process: %s", e)
        finally:
            self._server.close()
            if self._conn:
                try:
                    self._conn.shutdown(socket.SHUT_RDWR)   # с той стороны это сигнал закрыться
                except OSError:
                    pass
                self._conn.close()
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()
            self.over.set()
            self.on_gone(self)


def connect():
    """Со стороны помощника: файл, через который он говорит с окном. Кончился: окно закрылось или велело закончить."""
    port, token = os.environ.pop(ENV).split(":")
    sock = socket.create_connection(("127.0.0.1", int(port)), timeout=20)
    sock.settimeout(None)
    f = sock.makefile("rwb")
    f.write((json.dumps({"token": token}) + "\n").encode())
    f.flush()
    try:
        import faulthandler
        faulthandler.enable()                 # след настоящего падения останется в console.log
    except Exception:
        pass
    return f


def priority(low: bool) -> None:
    """low: уступать процессор остальным программам, пока они чем-то заняты."""
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x4000 if low else 0x20)  # BELOW_NORMAL, NORMAL
