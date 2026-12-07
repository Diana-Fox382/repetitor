"""Один Репетитор на компьютере. Второй запуск (например, из меню правой кнопки «Что это за файл?»)
не открывает второе окно, а передаёт пути уже открытому и закрывается.

Как устроено: открытый Репетитор слушает 127.0.0.1 на случайном порту и записывает порт и
одноразовый ключ в instance.json рядом с программой. Без ключа сообщение не принимается.
Чтобы два запуска одновременно не стали оба «первыми», первым считается тот, кто захватил
файл instance.lock.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("tutor")
BATCH_SECONDS = 0.8   # Проводник запускает программу на каждый выбранный файл: собираем их в одну пачку


class Lock:
    def __init__(self, path: Path):
        self.path = path
        self._f = None

    def acquire(self) -> bool:
        try:
            self._f = open(self.path, "a+")
            if sys.platform == "win32":
                import msvcrt
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if self._f:
                self._f.close()
                self._f = None
            return False


def send(info_path: Path, message: dict, timeout: float = 3.0) -> bool:
    try:
        info = json.loads(info_path.read_text("utf-8"))
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout) as s:
            s.sendall(json.dumps(message | {"token": info["token"]}, ensure_ascii=False).encode("utf-8") + b"\n")
            s.shutdown(socket.SHUT_WR)
            return s.recv(16).startswith(b"ok")
    except (OSError, ValueError, KeyError):
        return False


def hand_over(app_dir: Path, message: dict, wait: float = 15.0) -> bool:
    """Отдать сообщение уже открытому Репетитору. Ждёт, если он как раз запускается."""
    info = app_dir / "instance.json"
    deadline = time.monotonic() + wait
    while True:
        if send(info, message):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.3)


class Server:
    """Слушает сообщения от новых запусков: {"show": true} или {"ask": [пути]}."""

    def __init__(self, app_dir: Path, on_message):
        self.info = app_dir / "instance.json"
        self.on_message = on_message
        self.token = secrets.token_urlsafe(16)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self._pending: list[str] = []
        self._timer = None
        self._lock = threading.Lock()
        self.info.write_text(json.dumps({"port": self.port, "token": self.token, "pid": os.getpid()}), "utf-8")
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn) -> None:
        with conn:
            conn.settimeout(5)
            data = b""
            try:
                while len(data) < 200_000:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                msg = json.loads(data.decode("utf-8"))
            except (OSError, ValueError):
                return
            if not isinstance(msg, dict) or not secrets.compare_digest(str(msg.get("token", "")), self.token):
                return
            try:
                conn.sendall(b"ok")
            except OSError:
                pass
        paths = [str(p) for p in (msg.get("ask") or []) if isinstance(p, str) and p.strip()]
        if paths:
            self.add_paths(paths)
        else:
            self.on_message({"show": True})

    def add_paths(self, paths: list[str]) -> None:
        with self._lock:
            self._pending.extend(paths)
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(BATCH_SECONDS, self._flush)
            self._timer.daemon = True
            self._timer.start()

    def _flush(self) -> None:
        with self._lock:
            paths, self._pending, self._timer = list(dict.fromkeys(self._pending))[:15], [], None
        if paths:
            self.on_message({"ask": paths})

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            if json.loads(self.info.read_text("utf-8")).get("pid") == os.getpid():
                self.info.unlink()
        except (OSError, ValueError):
            pass
