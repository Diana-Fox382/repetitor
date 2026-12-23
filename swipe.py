"""Свайпалка для фото: папка по одному снимку, влево удалить, вправо оставить, вверх «решу потом».

Во время свайпов ничего не удаляется, только ставятся пометки; они сохраняются по папке, так
что можно закрыть и продолжить с того же места. Удаляет в конце модуль безопасности
(safety.py), одним пакетом и после подтверждения. ИИ здесь не нужен, и никуда ничего не уходит.

Странице окна файлы с диска напрямую не показать, поэтому фото уменьшаются (с поворотом по
EXIF, HEIC в обычный JPEG) в ui/tmp/swipe, а видео и GIF отдаёт свой маленький адрес на
127.0.0.1: только зарегистрированные файлы, только с секретным ключом в адресе, с докачкой
(Range), чтобы видео можно было мотать.

Этап 2, порядок показа: по имени, «сначала мусор», по месяцам, сначала большие. Мусор ищется тут же,
на компьютере, без ИИ и без сети: скриншоты (по имени, папке и размеру экрана без сведений о камере),
почти чёрные кадры, серии почти одинаковых кадров (отпечаток dHash: 64 бита, сравниваются соседние
по времени снимки) и размытые снимки (разброс Лапласа на уменьшенной копии). Итоги разбора
запоминаются по папке (swipe/<ключ>.info.json), второй раз не пересчитываются.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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
    """Пометки по папке: swipe/<ключ>.json. Пишется после каждого свайпа, атомарно.
    suffix: у файлов (swipe_files.py) пометки свои, чтобы не путались с пометками фото из той же папки."""

    def __init__(self, base: Path, suffix: str = ""):
        self.base = Path(base)
        self.suffix = suffix
        self._lock = threading.Lock()

    def path(self, folder: str) -> Path:
        return self.base / (folder_key(folder) + self.suffix + ".json")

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


# ------------------------------------------------------------------ «сначала мусор» и другие порядки
ORDERS = ("name", "junk", "months", "size")
INFO_VERSION = 1
ANALYZE_SIDE = 512        # на такой копии считаются отпечаток и резкость
ANALYZE_WORKERS = 4
BLUR_LIMIT = 30.0         # резкость ниже: «похоже, размытое» (на снимках: резкие от 170, заметно смазанные до 50)
DARK_MEAN, DARK_SPREAD = 20, 12   # почти чёрный кадр (снято в кармане): темно и ровно
SIMILAR_STRONG = 6        # отличий в отпечатке из 64: почти наверняка тот же кадр
SIMILAR_NEAR = 10         # столько тоже, если сняты подряд, в пределах SERIES_GAP
SIMILAR_FIRST = 12        # и не дальше этого от первого кадра серии
SERIES_GAP = 120          # секунд
MONTHS = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
          "Ноябрь", "Декабрь")
SHOT_NAME = re.compile(r"screen[ _-]?shot|screencap|скриншот|снимок экрана|^scr(n|een)?[_ -]", re.I)
REC_NAME = re.compile(r"screen[ _-]?record|запись экрана|screenrecorder", re.I)
SHOT_DIRS = {"screenshots", "screenshot", "снимки экрана", "скриншоты", "screen recordings", "screenrecorder",
             "screenrecordings"}
# экраны телефонов и компьютеров (короткая сторона, длинная): скриншот без сведений о камере
PHONE_SIZES = {(640, 1136), (720, 1280), (720, 1440), (720, 1520), (720, 1600), (750, 1334), (828, 1792),
               (1080, 1920), (1080, 2160), (1080, 2220), (1080, 2280), (1080, 2310), (1080, 2340), (1080, 2400),
               (1080, 2408), (1080, 2412), (1080, 2436), (1080, 2460), (1084, 2412), (1116, 2484), (1125, 2436),
               (1170, 2532), (1179, 2556), (1200, 2640), (1206, 2622), (1220, 2712), (1224, 2700), (1240, 2772),
               (1242, 2208), (1242, 2688), (1260, 2800), (1264, 2780), (1280, 2800), (1284, 2778), (1290, 2796),
               (1320, 2868), (1440, 2560), (1440, 2960), (1440, 3040), (1440, 3088), (1440, 3120), (1440, 3200)}
DESKTOP_SIZES = {(768, 1366), (720, 1280), (800, 1280), (1024, 1280), (900, 1440), (864, 1536), (900, 1600),
                 (1050, 1680), (1080, 1920), (1200, 1920), (1080, 2560), (1440, 2560), (1600, 2560), (1800, 2880),
                 (1440, 3440), (2160, 3840), (2880, 5120), (1080, 5760), (1080, 3840), (1440, 5120)}


def ham(a: str, b: str) -> int:
    """Сколько бит из 64 отличается в двух отпечатках."""
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except (TypeError, ValueError):
        return 64


def dhash(g) -> str:
    """Отпечаток картинки (dHash): уменьшить до 9×8 в серых тонах и сравнить соседние точки в строках.
    Похожие кадры дают почти одинаковые отпечатки, даже если чуть сдвинуты, светлее или пережаты."""
    from PIL import Image
    s = g.resize((9, 8), Image.BILINEAR)
    px = s.tobytes()
    v = 0
    for row in range(8):
        for col in range(8):
            v = (v << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return "%016x" % v


def sharpness(g) -> float:
    """Резкость: разброс Лапласа (насколько резко меняется яркость между соседними точками). Края копии
    не считаются: фильтр оставляет их как были."""
    from PIL import ImageFilter, ImageStat
    lap = g.filter(ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=128))
    w, h = lap.size
    if w > 8 and h > 8:
        lap = lap.crop((2, 2, w - 2, h - 2))
    return float(ImageStat.Stat(lap).var[0])


def exif_time(s: str) -> float:
    """«2023:05:12 10:00:00» из EXIF в секунды; 0: не разобрать."""
    m = re.match(r"\s*(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", s or "")
    return _when(*(int(x) for x in m.groups())) if m else 0.0


def name_time(name: str) -> float:
    """Дата в имени файла: IMG_20230512_123456, Screenshot_2023-05-12-12-34-56, photo_2023-05-12_12-34-56."""
    m = re.search(r"(?<!\d)((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?:[-_ T.]?(\d{2})[-_.:]?(\d{2})[-_.:]?(\d{2}))?(?!\d)",
                  name or "")
    if not m:
        return 0.0
    y, mo, d = int(m[1]), int(m[2]), int(m[3])
    hh, mm, ss = (int(m[4]), int(m[5]), int(m[6])) if m[4] else (12, 0, 0)
    return _when(y, mo, d, hh, mm, ss)


def _when(y, mo, d, hh, mm, ss) -> float:
    if not (1990 <= y <= time.localtime().tm_year + 1 and 1 <= mo <= 12 and 1 <= d <= 31 and hh < 24 and mm < 60
            and ss < 61):
        return 0.0
    try:
        return max(0.0, time.mktime((y, mo, d, hh, mm, ss, 0, 0, -1)))
    except (OverflowError, ValueError):
        return 0.0


def month_label(t: float) -> str:
    lt = time.localtime(t)
    return f"{MONTHS[lt.tm_mon - 1]} {lt.tm_year}"


def analyze_file(path: str, size: int, mtime: float, full: bool = True) -> dict:
    """Что известно о снимке. Быстро (заголовок): размер в точках, формат, есть ли сведения о камере, когда
    снято. Полно (уменьшенная копия): отпечаток, резкость, почти чёрный ли."""
    from PIL import Image, ImageStat
    out: dict = {"sig": [size, round(mtime, 3)], "w": 0, "h": 0, "fmt": "", "cam": False, "taken": 0.0}
    with Image.open(path) as im:
        out["fmt"] = (im.format or "").upper()
        w, h = im.size
        try:
            ex = im.getexif()
        except Exception:
            ex = {}
        if ex:
            if ex.get(0x0112) in (5, 6, 7, 8):  # снято боком
                w, h = h, w
            out["cam"] = bool(str(ex.get(271) or "").strip() or str(ex.get(272) or "").strip())
            when = ""
            try:
                when = str(ex.get_ifd(0x8769).get(36867) or "")
            except Exception:
                pass
            out["taken"] = exif_time(when or str(ex.get(306) or ""))
        out["w"], out["h"] = w, h
        if full:
            try:
                im.draft("L", (ANALYZE_SIDE, ANALYZE_SIDE))  # JPEG сразу разжимается уменьшенным: в разы быстрее
            except Exception:
                pass
            g = im.convert("L")
            g.thumbnail((ANALYZE_SIDE, ANALYZE_SIDE))
            st = ImageStat.Stat(g)
            out.update(dh=dhash(g), sharp=round(sharpness(g), 1),
                       dark=st.mean[0] < DARK_MEAN and st.stddev[0] < DARK_SPREAD)
    return out


def fresh(info: dict | None, it: dict, full: bool) -> bool:
    """Разбор годится: файл тот же (размер и время), и есть всё, что нужно."""
    if not info or info.get("sig") != [it["size"], round(it["mtime"], 3)]:
        return False
    return not full or "dh" in info or bool(info.get("bad"))


def shot_reason(it: dict, info: dict, folder_name: str = "") -> str:
    """Скриншот ли это: имя, папка «Screenshots», размер экрана без сведений о камере."""
    parts = [x.lower() for x in re.split(r"[\\/]", it.get("rel") or "")[:-1]] + [folder_name.lower()]
    if REC_NAME.search(it["name"]):
        return "Запись экрана"
    if SHOT_NAME.search(it["name"]) or any(x in SHOT_DIRS for x in parts):
        return "Запись экрана" if it["kind"] != "image" else "Скриншот"
    if it["kind"] != "image" or not info or info.get("cam") or not info.get("w"):
        return ""
    size = (min(info["w"], info["h"]), max(info["w"], info["h"]))
    if info.get("fmt") == "PNG" and (size in PHONE_SIZES or size in DESKTOP_SIZES):
        return "Похоже на скриншот"
    if info.get("fmt") in ("JPEG", "HEIF", "WEBP") and size in PHONE_SIZES:
        return "Похоже на скриншот"
    return ""


def is_blurry(info: dict) -> bool:
    """Размытым считается только снимок с камеры, не маленький и не почти чёрный: у картинок и схем
    плавные переходы бывают нарочно."""
    return bool(info and info.get("cam") and "sharp" in info and not info.get("dark")
                and min(info.get("w", 0), info.get("h", 0)) >= 400 and info.get("fmt") not in ("PNG", "GIF")
                and info["sharp"] < BLUR_LIMIT)


def build_order(items: list[dict], info: dict, mode: str, folder_name: str = "") -> dict:
    """Порядок показа (список id) и пометки на карточках. items в порядке имён, у каждого id."""
    mode = mode if mode in ORDERS else "name"
    tags: dict[str, list] = {}
    when: dict[str, float] = {}
    kind: dict[str, str] = {}
    for it in items:
        inf = info.get(it["rel"]) or {}
        if not fresh(inf, it, False):
            inf = {}
        when[it["id"]] = inf.get("taken") or name_time(it["name"]) or it["mtime"]
        t = []
        shot = shot_reason(it, inf, folder_name)
        if shot:
            t.append(["shot", shot])
            kind[it["id"]] = "shot"
        elif inf.get("dark"):
            t.append(["dark", "Почти чёрный кадр"])
            kind[it["id"]] = "dark"
        elif is_blurry(inf):
            t.append(["blur", "Похоже, размытое"])
            kind[it["id"]] = "blur"
        if t:
            tags[it["id"]] = t
    # серии почти одинаковых кадров: соседние по времени снимки с близкими отпечатками
    cands = [it for it in items if (info.get(it["rel"]) or {}).get("dh") and fresh(info.get(it["rel"]), it, True)
             and kind.get(it["id"]) not in ("shot", "dark")]
    cands.sort(key=lambda it: (when[it["id"]], it["rel"].lower()))
    groups, cur = [], []
    for it in cands:
        if cur:
            a, b, first = info[cur[-1]["rel"]], info[it["rel"]], info[cur[0]["rel"]]
            d = ham(a["dh"], b["dh"])
            near = a.get("taken") and b.get("taken") and abs(b["taken"] - a["taken"]) <= SERIES_GAP
            if (d <= SIMILAR_STRONG or (d <= SIMILAR_NEAR and near)) and ham(first["dh"], b["dh"]) <= SIMILAR_FIRST:
                cur.append(it)
                continue
        if len(cur) > 1:
            groups.append(cur)
        cur = [it]
    if len(cur) > 1:
        groups.append(cur)
    series: dict[str, dict] = {}
    for g, grp in enumerate(groups):
        best = max(grp, key=lambda it: (info[it["rel"]].get("sharp", 0), info[it["rel"]].get("w", 0)
                                        * info[it["rel"]].get("h", 0), it["size"]))
        k = 0
        for it in [best] + [x for x in grp if x is not best]:
            k += 1
            series[it["id"]] = {"g": g, "k": k, "of": len(grp), "best": it is best}
            tag = ["best", f"Лучший из {len(grp)} похожих"] if it is best else ["sim", f"Похожий кадр ({k} из {len(grp)})"]
            tags[it["id"]] = [tag] + tags.get(it["id"], [])
    found = {"shot": sum(1 for v in kind.values() if v == "shot"), "dark": sum(1 for v in kind.values() if v == "dark"),
             "blur": sum(1 for i, v in kind.items() if v == "blur" and i not in series),
             "similar": sum(1 for v in series.values() if not v["best"]), "series": len(groups)}
    if mode == "size":
        seq = sorted(items, key=lambda it: (-it["size"], it["rel"].lower()))
    elif mode == "months":
        seq = sorted(items, key=lambda it: (when[it["id"]], it["rel"].lower()))
    elif mode == "junk":  # почти чёрные, скриншоты, серии (лучший первым), размытые, остальное по имени
        by = {it["id"]: it for it in items}
        seq, used = [], set()

        def put(lst):
            for it in lst:
                if it["id"] not in used:
                    used.add(it["id"])
                    seq.append(it)
        put([it for it in items if kind.get(it["id"]) == "dark"])
        put([it for it in items if kind.get(it["id"]) == "shot"])
        for grp in groups:
            put(sorted(grp, key=lambda it: series[it["id"]]["k"]))
        put([it for it in items if kind.get(it["id"]) == "blur"])
        put(items)
        seq = [by[it["id"]] for it in seq]
    else:
        seq = list(items)
    months = {it["id"]: month_label(when[it["id"]]) for it in items} if mode == "months" else {}
    return {"order": mode, "seq": [it["id"] for it in seq], "tags": tags, "series": series, "months": months,
            "found": found}


class InfoCache:
    """Итоги разбора по папке: swipe/<ключ>.info.json."""

    def __init__(self, base: Path, suffix: str = ""):
        self.base = Path(base)
        self.suffix = suffix
        self._lock = threading.Lock()

    def path(self, folder: str) -> Path:
        return self.base / (folder_key(folder) + self.suffix + ".info.json")

    def load(self, folder: str) -> dict:
        try:
            d = json.loads(self.path(folder).read_text("utf-8"))
            if isinstance(d, dict) and d.get("v") == INFO_VERSION and isinstance(d.get("items"), dict):
                return d["items"]
        except (OSError, ValueError):
            pass
        return {}

    def save(self, folder: str, items: dict) -> None:
        with self._lock:
            self.base.mkdir(parents=True, exist_ok=True)
            p = self.path(folder)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps({"v": INFO_VERSION, "folder": folder, "items": items}, ensure_ascii=False), "utf-8")
            os.replace(tmp, p)


class Swiper:
    """Одна открытая папка: список, превью, пометки, порядок показа, итог.
    Файлам (swipe_files.FileSwiper) своё нужно в scan, _todo, _analyze, payload и view, остальное общее."""

    orders = ORDERS

    def __init__(self, progress: Progress, preview_dir: Path, media_port=None, notify=None, info_cache=None):
        self.progress = progress
        self.preview_dir = Path(preview_dir)
        self._media = None
        self._media_port = media_port
        self.folder = ""
        self.items: list[dict] = []
        self.state: dict = {}
        self._lock = threading.Lock()
        self.notify = notify or (lambda event, data: None)  # ход разбора и готовый порядок: в окно
        self.cache = info_cache or InfoCache(progress.base, progress.suffix)
        self.info: dict = {}   # итоги разбора по относительному пути
        self.order = "name"
        self._job = None       # метка текущего разбора: новый порядок, другая папка или закрытие делают её чужой

    def media(self) -> MediaServer:
        if self._media is None:
            self._media = MediaServer(self._media_port() if callable(self._media_port) else self._media_port)
        return self._media

    def scan(self, folder: str, subfolders) -> list[dict]:
        return scan(folder, subfolders)

    def same(self, state: dict, it: dict) -> bool:
        """Годится ли этому файлу пометка от прошлого раза."""
        return True

    def open(self, folder: str, subfolders, order: str = "name") -> dict:
        folder = os.path.abspath(folder)
        if not os.path.isdir(folder):
            return {"error": "Такой папки нет."}
        items = self.scan(folder, subfolders)
        st = self.progress.load(folder)
        st["subfolders"] = subfolders
        names = {i["rel"]: i for i in items}
        st["marks"] = {k: v for k, v in st.get("marks", {}).items()
                       if k in names and v in ("del", "keep", "later") and self.same(st, names[k])}
        for n, it in enumerate(items):
            it["id"] = str(n)
            it["mark"] = st["marks"].get(it["rel"], "")
        with self._lock:
            self._job = None
            self.folder, self.items, self.state = folder, items, st
            self.info = self.cache.load(folder)
            if self._media:
                self._media.clear()
        pos = next((n for n, it in enumerate(items) if not it["mark"]), len(items))
        self.progress.save(folder, st)
        return {"folder": folder, "subfolders": subfolders, "items": items, "pos": pos,
                "resumed": bool(st["marks"]), "heif": HEIF} | self.set_order(order)

    # ---- порядок показа и разбор «мусора»
    def _todo(self, order: str) -> list[dict]:
        """Какие снимки ещё не разобраны для этого порядка: «сначала мусор» смотрит картинку целиком,
        «по месяцам» хватает заголовка (когда снято)."""
        if order not in ("junk", "months"):
            return []
        full = order == "junk"
        return [it for it in self.items if it["kind"] == "image" and not fresh(self.info.get(it["rel"]), it, full)]

    def payload(self) -> dict:
        """Порядок для окна: список id, пометки на карточках, серии, месяцы, что нашлось."""
        with self._lock:
            items, info, order, folder = list(self.items), dict(self.info), self.order, self.folder
        return build_order(items, info, order, os.path.basename(folder)) | {"folder": folder}

    def set_order(self, order: str) -> dict:
        """Сменить порядок. Если для него нужен разбор, он идёт в фоне: ход приходит событием swipeAnalyze,
        готовый порядок событием swipeOrdered. Пока разбор идёт, порядок по тому, что уже известно."""
        order = order if order in self.orders else "name"
        with self._lock:
            self.order = order
            todo = self._todo(order)
            job = self._job = object() if todo else None
        p = self.payload()
        p.update(analyzing=bool(todo), total=len(todo))
        if todo:
            threading.Thread(target=self._analyze, args=(job, todo, order == "junk"), daemon=True).start()
        return p

    def _analyze(self, job, todo: list[dict], full: bool) -> None:
        folder, total, done, last = self.folder, len(todo), 0, 0.0
        ex = ThreadPoolExecutor(max_workers=ANALYZE_WORKERS)
        try:
            futs = {ex.submit(analyze_file, os.path.join(folder, it["rel"]), it["size"], it["mtime"], full): it
                    for it in todo}
            for f in as_completed(futs):
                it = futs[f]
                try:
                    inf = f.result()
                except Exception as e:  # не открылось как картинка: больше не пробуем, пока файл тот же
                    log.info("swipe analyze %s: %s", it["name"], e)
                    inf = {"sig": [it["size"], round(it["mtime"], 3)], "bad": True}
                with self._lock:
                    if self._job is not job:
                        return
                    self.info[it["rel"]] = inf
                done += 1
                now = time.monotonic()
                if now - last > 0.25 or done == total:
                    last = now
                    self.notify("swipeAnalyze", {"folder": folder, "done": done, "total": total, "full": full})
                if done % 300 == 0:
                    self._save_info(folder)
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        with self._lock:
            if self._job is not job:
                return
            self._job = None
        self._save_info(folder)
        self.notify("swipeOrdered", self.payload())

    def _save_info(self, folder: str) -> None:
        """Итоги разбора на диск: нынешние файлы и те, что ещё лежат в папке (например, в подпапках)."""
        with self._lock:
            if folder != self.folder:
                return
            now = {it["rel"] for it in self.items}
            info = {k: v for k, v in self.info.items() if k in now or os.path.exists(os.path.join(folder, k))}
        try:
            self.cache.save(folder, info)
        except OSError:
            log.exception("swipe info save")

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

    def pause(self) -> None:
        self._job = None  # разбор, если шёл, остановится

    def close(self) -> None:
        self.pause()
        if self._media:
            self._media.close()
            self._media = None
