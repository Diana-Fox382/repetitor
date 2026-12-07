"""Свайпалка для фото: папка по одному снимку, влево удалить, вправо оставить, вверх «решу потом».

Во время свайпов ничего не удаляется, только ставятся пометки; они сохраняются по папке, так
что можно закрыть и продолжить с того же места. Удаляет в конце модуль безопасности
(safety.py), одним пакетом и после подтверждения. ИИ здесь не нужен, и никуда ничего не уходит.

Странице окна файлы с диска напрямую не показать, поэтому фото уменьшаются (с поворотом по
EXIF, HEIC в обычный JPEG) в ui/tmp/swipe, а видео и GIF отдаёт свой маленький адрес на
127.0.0.1: только зарегистрированные файлы, только с секретным ключом в адресе, с докачкой
(Range), чтобы видео можно было мотать.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("tutor")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif", ".tif", ".tiff"}
VIDEO_PLAY = {".mp4", ".webm", ".m4v"}             # играет встроенный <video>
VIDEO_OTHER = {".mov", ".avi", ".mkv", ".wmv", ".3gp", ".mts"}  # показываем значком с именем и размером
PREVIEW_SIDE = 1600
MAX_FILES = 20000

try:  # HEIC с телефонов: если библиотека есть, Pillow научится их открывать
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF = True
except Exception:
    HEIF = False


def kind_of(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_PLAY:
        return "video"
    if ext in VIDEO_OTHER:
        return "other"
    return ""


def scan(folder: str, subfolders: bool) -> list[dict]:
    """Фото и видео в папке (по желанию с подпапками), по имени. Ссылки не раскрываются."""
    out, stack = [], [folder]
    while stack and len(out) < MAX_FILES:
        d = stack.pop(0)
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
        except OSError:
            continue
        subdirs = []
        for e in entries:
            try:
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    if subfolders and not e.name.startswith((".", "$")):
                        subdirs.append(e.path)
                    continue
                k = kind_of(e.name)
                if not k:
                    continue
                st = e.stat(follow_symlinks=False)
                out.append({"rel": os.path.relpath(e.path, folder), "name": e.name, "kind": k,
                            "size": st.st_size, "mtime": st.st_mtime})
            except OSError:
                continue
        stack[0:0] = subdirs
    return out


def folder_key(folder: str) -> str:
    return hashlib.sha1(os.path.normcase(os.path.abspath(folder)).encode("utf-8")).hexdigest()[:16]


class Progress:
    """Пометки по папке: swipe/<ключ>.json. Пишется после каждого свайпа, атомарно."""

    def __init__(self, base: Path):
        self.base = Path(base)
        self._lock = threading.Lock()

    def path(self, folder: str) -> Path:
        return self.base / (folder_key(folder) + ".json")

    def load(self, folder: str) -> dict:
        try:
            d = json.loads(self.path(folder).read_text("utf-8"))
            if isinstance(d, dict) and isinstance(d.get("marks"), dict):
                return d
        except (OSError, ValueError):
            pass
        return {"folder": folder, "marks": {}, "pos": 0, "subfolders": False}

    def save(self, folder: str, data: dict) -> None:
        with self._lock:
            self.base.mkdir(parents=True, exist_ok=True)
            p = self.path(folder)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(dict(data, folder=folder, saved=time.time()), ensure_ascii=False), "utf-8")
            os.replace(tmp, p)

    def forget(self, folder: str) -> None:
        try:
            self.path(folder).unlink()
        except OSError:
            pass


def make_preview(src: str, dst: Path, side: int = PREVIEW_SIDE) -> tuple[int, int]:
    """Уменьшенная копия для окна: поворот по EXIF, прозрачность на белом, JPEG."""
    from PIL import Image, ImageOps
    with Image.open(src) as im:
        im.seek(0)
        im = ImageOps.exif_transpose(im)
        im.thumbnail((side, side))
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp.jpg")
        im.save(tmp, "JPEG", quality=86)
        os.replace(tmp, dst)
        return im.size


class MediaServer:
    """Отдаёт видео и GIF как есть: только зарегистрированные файлы, только с ключом."""

    def __init__(self, port: int | None = None):
        self.token = secrets.token_urlsafe(16)
        self.files: dict[str, str] = {}
        srv_self = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                parts = self.path.split("?")[0].strip("/").split("/")
                if len(parts) != 3 or parts[0] != "m" or parts[1] != srv_self.token or parts[2] not in srv_self.files:
                    self.send_error(404)
                    return
                path = srv_self.files[parts[2]]
                try:
                    size = os.path.getsize(path)
                    f = open(path, "rb")
                except OSError:
                    self.send_error(404)
                    return
                with f:
                    start, end = 0, size - 1
                    rng = self.headers.get("Range", "")
                    if rng.startswith("bytes="):
                        a, _, b = rng[6:].split(",")[0].partition("-")
                        try:
                            if a:
                                start = int(a)
                                end = int(b) if b else size - 1
                            elif b:
                                start = max(0, size - int(b))
                        except ValueError:
                            pass
                        end = min(end, size - 1)
                        if start > end:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.end_headers()
                            return
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    else:
                        self.send_response(200)
                    self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(end - start + 1))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    f.seek(start)
                    left = end - start + 1
                    try:
                        while left > 0:
                            chunk = f.read(min(1 << 20, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                    except (ConnectionError, OSError):
                        pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port or 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        fid = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:20]
        self.files[fid] = path
        return f"http://127.0.0.1:{self.port}/m/{self.token}/{fid}"

    def clear(self) -> None:
        self.files.clear()

    def close(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


class Swiper:
    """Одна открытая папка: список, превью, пометки, итог."""

    def __init__(self, progress: Progress, preview_dir: Path, media_port=None):
        self.progress = progress
        self.preview_dir = Path(preview_dir)
        self._media = None
        self._media_port = media_port
        self.folder = ""
        self.items: list[dict] = []
        self.state: dict = {}
        self._lock = threading.Lock()

    def media(self) -> MediaServer:
        if self._media is None:
            self._media = MediaServer(self._media_port() if callable(self._media_port) else self._media_port)
        return self._media

    def open(self, folder: str, subfolders: bool) -> dict:
        folder = os.path.abspath(folder)
        if not os.path.isdir(folder):
            return {"error": "Такой папки нет."}
        items = scan(folder, subfolders)
        st = self.progress.load(folder)
        if bool(st.get("subfolders")) != bool(subfolders):
            st["subfolders"] = bool(subfolders)
        names = {i["rel"] for i in items}
        st["marks"] = {k: v for k, v in st.get("marks", {}).items() if k in names and v in ("del", "keep", "later")}
        with self._lock:
            self.folder, self.items, self.state = folder, items, st
            if self._media:
                self._media.clear()
        for n, it in enumerate(items):
            it["id"] = str(n)
            it["mark"] = st["marks"].get(it["rel"], "")
        pos = next((n for n, it in enumerate(items) if not it["mark"]), len(items))
        self.progress.save(folder, st)
        return {"folder": folder, "subfolders": bool(subfolders), "items": items, "pos": pos,
                "resumed": bool(st["marks"]), "heif": HEIF}

    def _item(self, iid) -> dict | None:
        try:
            return self.items[int(iid)]
        except (ValueError, IndexError, TypeError):
            return None

    def view(self, iid) -> dict:
        """Чем показать: превью для фото, адрес для видео и GIF, значок для остального."""
        it = self._item(iid)
        if not it:
            return {"error": "Нет такого файла."}
        path = os.path.join(self.folder, it["rel"])
        if it["kind"] == "video" or it["name"].lower().endswith(".gif"):
            return {"id": it["id"], "url": self.media().url(path), "kind": "video" if it["kind"] == "video" else "image"}
        if it["kind"] != "image":
            return {"id": it["id"], "kind": "other"}
        key = hashlib.sha1(f"{path}|{it['size']}|{it['mtime']}".encode("utf-8")).hexdigest()[:20]
        dst = self.preview_dir / (key + ".jpg")
        try:
            if not dst.exists():
                w, h = make_preview(path, dst)
            else:
                from PIL import Image
                with Image.open(dst) as im:
                    w, h = im.size
        except Exception as e:
            log.info("swipe preview %s: %s", it["name"], e)
            heic = it["name"].lower().endswith((".heic", ".heif"))
            return {"id": it["id"], "kind": "other",
                    "note": "Для HEIC нужна библиотека pillow-heif." if heic and not HEIF else "Не открылось как картинка."}
        return {"id": it["id"], "kind": "image", "url": "tmp/swipe/" + dst.name, "w": w, "h": h}

    def mark(self, iid, mark: str) -> dict:
        it = self._item(iid)
        if not it or mark not in ("del", "keep", "later", ""):
            return {"error": "Нет такого файла."}
        with self._lock:
            it["mark"] = mark
            if mark:
                self.state["marks"][it["rel"]] = mark
            else:
                self.state["marks"].pop(it["rel"], None)
            self.progress.save(self.folder, self.state)
        return self.counts()

    def counts(self) -> dict:
        dels = [i for i in self.items if i["mark"] == "del"]
        return {"total": len(self.items), "seen": sum(1 for i in self.items if i["mark"]),
                "del": len(dels), "del_size": sum(i["size"] for i in dels),
                "later": sum(1 for i in self.items if i["mark"] == "later")}

    def paths(self, iids) -> list[str]:
        out = []
        for i in iids or []:
            it = self._item(i)
            if it and it["mark"] == "del":
                out.append(os.path.join(self.folder, it["rel"]))
        return out

    def finished(self, removed: list[str]) -> None:
        """Что ушло в Корзину или карантин, из пометок убираем; пустой прогресс стираем."""
        gone = {os.path.normcase(os.path.relpath(p, self.folder)) for p in removed}
        with self._lock:
            self.state["marks"] = {k: v for k, v in self.state["marks"].items() if os.path.normcase(k) not in gone}
            self.items = [i for i in self.items if os.path.normcase(i["rel"]) not in gone]
            for n, it in enumerate(self.items):
                it["id"] = str(n)
            if self.items and any(not i["mark"] or i["mark"] == "later" for i in self.items):
                self.progress.save(self.folder, self.state)
            else:
                self.progress.forget(self.folder)

    def close(self) -> None:
        if self._media:
            self._media.close()
            self._media = None
