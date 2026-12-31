"""Чтение текста со снимка прямо на компьютере: где стоит каждая строка и что в ней написано.

Нужно экранному переводу: место строки должно быть известно до точки, а нейросети в интернете показывают его на глаз.
Читают модели PP-OCR (PaddlePaddle, лицензия Apache-2.0) в сборке проекта RapidOCR, считает их onnxruntime. Подготовка
картинки и разбор ответа свои, поэтому большой OpenCV не нужен. Всё ставится один раз, когда понадобится: около 70 МБ.
Снимок при чтении никуда не отправляется.

Читает отдельный процесс (Host и serve): в памяти окна моделей нет, а программам рядом он уступает процессор.
"""
from __future__ import annotations

import base64
import hashlib
import importlib
import importlib.util
import io
import json
import logging
import math
import os
import queue
import subprocess
import sys
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests
from PIL import Image

import child

log = logging.getLogger("tutor")

FOLDER = Path(__file__).resolve().parent / "models" / "ocr"
PACKAGES = ("onnxruntime>=1.17,<2", "numpy>=1.26")
MODELS = {  # имя: (размер, отпечаток, путь на запасном адресе)
    "PP-OCRv6_det_small.onnx": (9_929_594, "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f", "PP-OCRv6/det/"),
    "PP-OCRv6_rec_small.onnx": (21_234_383, "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884", "PP-OCRv6/rec/"),
    "eslav_PP-OCRv5_rec_mobile.onnx": (7_911_802, "08705d6721849b1347d26187f15a5e362c431963a2a62bfff4feac578c489aab", "PP-OCRv5/rec/"),
}
FIND, READ, SLAVIC = MODELS          # найти строки, прочитать (китайский, японский и все языки на латинице), прочитать кириллицу
# первые две модели лежат прямо в пакете RapidOCR: его раздаёт PyPI, откуда ставятся и библиотеки
WHEEL = ("https://files.pythonhosted.org/packages/95/6b/9867b4316ef83931a631470c9a79145a4f1206866085363b012b7bf58c75/rapidocr-3.10.1-py3-none-any.whl",
         27_292_350, "2ee479ab844a802aaffb22b8dd3ae05b5a5f73094578cfdd533c16bf8431a31d")
STORE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/"
REDIST = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

LONG = 2560                  # длиннее этого картинку для поиска строк уменьшаем
SURE = .8                    # ниже этой уверенности строка сомнительная
TALL = 48                    # высота строки, к которой привыкла читающая модель
THREADS = max(2, min(6, (os.cpu_count() or 2) // 2))   # не весь процессор: рядом открыта программа, в которой она работает
IDLE = 300                   # через столько секунд без дела читающий процесс закрывается
LOST = "Чтение текста неожиданно остановилось. Попробуй ещё раз."


class OcrError(Exception):
    """Текст прочитать нечем или не вышло. Сообщение уже для неё. link: что открыть, чтобы починить."""

    def __init__(self, text: str, link: str = ""):
        super().__init__(text)
        self.link = link


class Stopped(Exception):
    """Нажали «Остановить»."""


@dataclass
class Line:
    """Строка на снимке: место (точки, с небольшим запасом вокруг букв), текст и уверенность. Пустой текст: строка есть, но
    такими буквами модель читать не умеет."""
    box: tuple[int, int, int, int]
    text: str
    sure: float

    @property
    def h(self) -> int:
        return self.box[3] - self.box[1]

    @property
    def w(self) -> int:
        return self.box[2] - self.box[0]


# --------------------------------------------------------------------------
# Установка
# --------------------------------------------------------------------------

def missing(folder: Path = FOLDER) -> list[str]:
    """Каких моделей ещё нет. Недокачанные не считаются."""
    return [n for n, (size, _, _) in MODELS.items() if not (folder / n).is_file() or (folder / n).stat().st_size != size]


def libraries() -> bool:
    return all(importlib.util.find_spec(n) for n in ("numpy", "onnxruntime"))


def ready(folder: Path = FOLDER) -> bool:
    """Можно ли читать. Без модели для кириллицы можно: такие строки прочитает нейросеть, которая переводит."""
    return libraries() and not set(missing(folder)) & {FIND, READ}


def left_to_load(folder: Path = FOLDER) -> int:
    """Сколько примерно осталось скачать, в байтах."""
    need = set(missing(folder))
    return ((0 if libraries() else 33_000_000) + (WHEEL[1] if need & {FIND, READ} else 0) + (MODELS[SLAVIC][0] if SLAVIC in need else 0))


def _load(url: str, size: int, sha: str, on_bytes, stop) -> bytes:
    """Скачать файл и проверить, что это он. on_bytes(n): пришло ещё n байт."""
    data, check = bytearray(), hashlib.sha256()
    with requests.get(url, timeout=(10, 40), stream=True) as r:
        if r.status_code != 200:
            raise OcrError(f"Сервер с моделями ответил ошибкой {r.status_code}.")
        for chunk in r.iter_content(1 << 16):
            if stop():
                raise Stopped
            data += chunk
            check.update(chunk)
            on_bytes(len(chunk))
            if len(data) > size:
                break
    if len(data) != size or check.hexdigest() != sha:
        raise OcrError("Скачалось не то, что ожидалось. Попробуй ещё раз.")
    return bytes(data)


def _keep(folder: Path, name: str, data: bytes) -> None:
    size, sha, _ = MODELS[name]
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise OcrError("Модель для чтения скачалась с ошибкой. Попробуй ещё раз.")
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (name + ".part")
    part.write_bytes(data)
    part.replace(folder / name)


def install(python: str, on_progress=lambda text, done, total: None, stop=lambda: False, folder: Path = FOLDER, run=subprocess.run) -> None:
    """Поставить всё, чего не хватает. python: какой программой ставить библиотеки. on_progress(что сейчас, скачано, всего)."""
    total, got = max(1, left_to_load(folder)), [0]

    def tell(text: str):
        on_progress(text, min(got[0], total), total)

    def bytes_in(text):
        last = [0]

        def more(n):
            got[0] += n
            if got[0] - last[0] > 400_000:
                last[0] = got[0]
                tell(text)
        return more
    if not libraries():
        tell("Ставлю библиотеки…")
        r = run([python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", *PACKAGES], stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        importlib.invalidate_caches()
        if r.returncode or not libraries():
            log.error("ocr: pip: %s", (r.stdout or b"").decode("utf-8", "replace")[-1500:])
            raise OcrError("Библиотеки для чтения текста не поставились. Проверь интернет и попробуй ещё раз. Подробности в tutor.log.")
        got[0] += 33_000_000
    if stop():
        raise Stopped
    need = [n for n in missing(folder) if n != SLAVIC]
    if need:
        text = "Скачиваю модели, которые читают текст…"
        before = got[0]
        try:
            with zipfile.ZipFile(io.BytesIO(_load(*WHEEL, bytes_in(text), stop))) as z:
                for name in need:
                    _keep(folder, name, z.read(f"rapidocr/models/{name}"))
        except (requests.exceptions.RequestException, OcrError, KeyError, zipfile.BadZipFile) as e:
            log.info("ocr: package: %s, trying the store", e)  # те же файлы лежат и по другому адресу
            got[0] = before
            for name in need:
                size, sha, path = MODELS[name]
                try:
                    _keep(folder, name, _load(STORE + path + name, size, sha, bytes_in(text), stop))
                except requests.exceptions.RequestException:
                    raise OcrError("Модели для чтения текста не скачались. Проверь интернет и попробуй ещё раз.") from None
    if SLAVIC in missing(folder):
        size, sha, path = MODELS[SLAVIC]
        try:
            _keep(folder, SLAVIC, _load(STORE + path + SLAVIC, size, sha, bytes_in("Учусь читать кириллицу…"), stop))
        except (requests.exceptions.RequestException, OcrError) as e:
            log.info("ocr: no Cyrillic model yet: %s", e)  # не беда: такие строки прочитает нейросеть
    on_progress("Готово", total, total)


# --------------------------------------------------------------------------
# Чтение
# --------------------------------------------------------------------------

def _boxes(np, mask, prob) -> list[tuple]:
    """Связные пятна маски: (x0, y0, x1, y1, средняя уверенность). Соединяем отрезки соседних строк, которые касаются."""
    h, w = mask.shape
    pad = np.zeros((h, w + 2), np.int8)
    pad[:, 1:-1] = mask
    d = np.diff(pad, axis=1)
    ys, xs = np.nonzero(d == 1)
    _, xe = np.nonzero(d == -1)
    if not len(ys):
        return []
    parent = list(range(len(ys)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    start = np.searchsorted(ys, np.arange(h + 1)).tolist()
    lx, rx = xs.tolist(), xe.tolist()
    for y in range(1, h):
        a, ae, b, be = start[y - 1], start[y], start[y], start[y + 1]
        while a < ae and b < be:
            if lx[a] <= rx[b] and lx[b] <= rx[a]:
                ra, rb = root(a), root(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
            if rx[a] < rx[b]:
                a += 1
            else:
                b += 1
    roots = np.array([root(i) for i in range(len(ys))], int)
    total = np.zeros((h, w + 1), np.float32)
    total[:, 1:] = np.cumsum(prob, axis=1)
    s, n = total[ys, xe] - total[ys, xs], xe - xs
    order = np.argsort(roots, kind="stable")
    edges = np.nonzero(np.diff(roots[order]))[0] + 1
    return [(int(xs[g].min()), int(ys[g].min()), int(xe[g].max()), int(ys[g].max()) + 1, float(s[g].sum() / n[g].sum()))
            for g in np.split(order, edges)]


def _split(np, px, box: tuple) -> list[tuple]:
    """Разрезать место строки там, где между словами большой просвет: пункты меню и столбцы таблицы это разные надписи.
    px: снимок в серых тонах."""
    x0, y0, x1, y1 = box
    h = y1 - y0
    if x1 - x0 < h * 2.5:
        return [box]
    cut = px[y0 + h // 5:y1 - h // 5, x0:x1]
    paper = np.bincount(cut.ravel() >> 3, minlength=32).argmax() * 8 + 4
    ink = (np.abs(cut.astype(np.int16) - int(paper)) > 34).any(axis=0)
    cols = np.nonzero(ink)[0]
    if len(cols) < 2:
        return [box]
    gaps = np.nonzero(np.diff(cols) > h * .62)[0]
    if not len(gaps):
        return [box]
    edges = [x0] + [x0 + int(v) for g in gaps for v in ((cols[g] * 3 + cols[g + 1]) // 4 + 1, (cols[g] + cols[g + 1] * 3) // 4)] + [x1]
    return [(a, y0, b, y1) for a, b in zip(edges[::2], edges[1::2]) if b - a > 3]


def doubtful(text: str, sure: float, w: float, h: float) -> bool:
    """Прочитано, похоже, не всё: чужие буквы модель молча пропускает, и для такой длинной строки знаков слишком мало."""
    return sure < SURE or len(text.replace(" ", "")) * h < w * .75


def cyrillic(text: str) -> float:
    """Какая часть букв русские или другая кириллица."""
    letters = [c for c in text if c.isalpha()]
    return sum("\u0400" <= c <= "\u052f" for c in letters) / len(letters) if letters else 0.0


class Reader:
    """Читает строки со снимков. Модели загружаются при первом чтении и остаются в памяти."""

    def __init__(self, folder: Path = FOLDER):
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._np = self._ort = None
        self._runs: dict = {}

    def _model(self, name: str):
        """(сеанс, её знаки) или None, если такой модели нет."""
        if self._ort is None:
            try:
                import numpy
                import onnxruntime
            except ImportError as e:
                log.error("ocr: %s", e)
                if "DLL" in str(e):  # библиотека на месте, но ей не хватает части Windows
                    raise OcrError("Чтению текста не хватает части Windows от Microsoft (Visual C++). Поставь её по ссылке и перезапусти Репетитора.", REDIST) from None
                raise OcrError("Библиотеки для чтения текста не поставлены.") from None
            self._np, self._ort = numpy, onnxruntime
        if name not in self._runs:
            path = self.folder / name
            if not path.is_file():
                return None
            opts = self._ort.SessionOptions()
            opts.log_severity_level = 3
            opts.enable_cpu_mem_arena = False      # снимки разного размера: иначе память остаётся занятой
            opts.intra_op_num_threads = THREADS
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")   # без дела потоки ждут, а не крутятся
            run = self._ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
            signs = run.get_modelmeta().custom_metadata_map.get("character", "").splitlines()
            self._runs[name] = run, [""] + signs + [" "]
        return self._runs[name]

    def warm(self) -> None:
        """Проверить, что всё работает: загрузить модели заранее. Чего не хватает, скажет OcrError."""
        with self._lock:
            for name in (FIND, READ, SLAVIC):
                self._model(name)

    def close(self) -> None:
        """Освободить память."""
        with self._lock:
            self._runs.clear()

    def find(self, img: Image.Image, scale: float = 1.0) -> list[tuple[int, int, int, int]]:
        """Где на картинке строки текста. scale: масштаб экрана: при 150 % буквы крупнее, и искать их можно на уменьшенной."""
        np = self._np
        w, h = img.size
        k = min(1.0, 1 / max(1.0, scale), LONG / max(w, h))
        if min(w, h) * k < 736:                    # маленькому кусочку полезно увеличение
            k = max(k, min(1.5, 736 / min(w, h)))
        nw, nh = max(32, round(w * k / 32) * 32), max(32, round(h * k / 32) * 32)
        x = np.asarray(img if (nw, nh) == (w, h) else img.resize((nw, nh), Image.BILINEAR), np.float32)[:, :, ::-1]
        x = (x / 255 - .5) / .5
        run, _ = self._model(FIND)
        p = run.run(None, {run.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0, 0]
        m = p > .3
        m[1:] |= m[:-1].copy()
        m[:, 1:] |= m[:, :-1].copy()
        out = []
        for x0, y0, x1, y1, sure in _boxes(np, m, p):
            bw, bh = x1 - x0, y1 - y0
            if sure < .5 or min(bw, bh) < 3:
                continue
            d = bw * bh * 1.6 / (2 * (bw + bh))    # модель обводит середину строки: возвращаем края
            b = (max(0, math.floor((x0 - d) * w / nw)), max(0, math.floor((y0 - d) * h / nh)), min(w, math.ceil((x1 + d) * w / nw)), min(h, math.ceil((y1 + d) * h / nh)))
            if b[2] - b[0] > 3 and b[3] - b[1] > 3:
                out.append(b)
        return out

    def _read(self, img: Image.Image, boxes: list, name: str, stop=lambda: False, wider: float = 1.0) -> list[tuple[str, float]]:
        """Что написано в каждом месте и насколько это точно. wider: растянуть строки вширь."""
        np = self._np
        run, signs = self._model(name)
        out: list[tuple[str, float]] = [("", 0.0)] * len(boxes)
        sent = run.get_inputs()[0].name
        ready = []
        for i, b in enumerate(boxes):
            c = img.crop(b)
            if c.height > c.width * 1.6 and c.height > 40:     # столбик: иероглифы сверху вниз
                c = c.transpose(Image.ROTATE_90)
            ready.append((c.resize((max(16, min(3200, math.ceil(TALL * wider * c.width / c.height))), TALL), Image.BILINEAR), i))
        ready.sort(key=lambda c: c[0].width)
        while ready:
            if stop():
                raise Stopped
            limit = max(320, ready[0][0].width * 1.3)          # вместе читаются строки похожей длины: лишнее поле справа мешает
            n = next((k for k, c in enumerate(ready[:8]) if c[0].width > limit), min(8, len(ready)))
            crops, part = [c for c, _ in ready[:n]], [i for _, i in ready[:n]]
            ready = ready[n:]
            wide = max(320, crops[-1].width)
            x = np.zeros((len(crops), 3, TALL, wide), np.float32)
            for j, c in enumerate(crops):
                x[j, :, :, :c.width] = ((np.asarray(c, np.float32)[:, :, ::-1] / 255 - .5) / .5).transpose(2, 0, 1)
            p = run.run(None, {sent: x})[0]
            best, sure = p.argmax(2), p.max(2)
            for j, i in enumerate(part):
                keep = np.ones(best.shape[1], bool)
                keep[1:] = best[j][1:] != best[j][:-1]             # повторы подряд это один знак
                keep &= best[j] != 0
                if keep.any():
                    out[i] = "".join(signs[t] for t in best[j][keep] if t < len(signs)).strip(), float(sure[j][keep].mean())
        return out

    def lines(self, img: Image.Image, scale: float = 1.0, stop=lambda: False) -> list[Line]:
        """Все строки картинки сверху вниз."""
        with self._lock:
            img = img.convert("RGB")
            if self._model(FIND) is None or self._model(READ) is None:
                raise OcrError("Модели для чтения текста не скачаны.")
            boxes = self.find(img, scale)
            if stop():
                raise Stopped
            grey = self._np.asarray(img.convert("L"))
            boxes = [b for box in boxes for b in _split(self._np, grey, box)]
            said = self._read(img, boxes, READ, stop)
            # «100» в тесной строке легко прочитать как «10»: сомнительные числа читаем ещё дважды и верим большинству
            nums = [i for i, (t, sure) in enumerate(said) if sure < .99 and any(c.isdigit() for c in t)]
            tight = [(b[0], b[1] + (b[3] - b[1]) // 9, b[2], b[3] - (b[3] - b[1]) // 9) for b in (boxes[i] for i in nums)]
            for i, *votes in zip(nums, self._read(img, [boxes[i] for i in nums], READ, stop, 1.3), self._read(img, tight, READ, stop, 1.15)):
                votes.append(said[i])
                said[i] = max(votes, key=lambda v: (sum(v[0] == q[0] for q in votes), v[1]))
            size = [(max(b[2] - b[0], b[3] - b[1]), min(b[2] - b[0], b[3] - b[1])) for b in boxes]
            odd = [i for i, (t, sure) in enumerate(said) if doubtful(t, sure, *size[i])]
            if odd and self._model(SLAVIC) is not None:
                for i, (text, sure) in zip(odd, self._read(img, [boxes[i] for i in odd], SLAVIC, stop)):
                    if not doubtful(text, sure, *size[i]) or (sure > said[i][1] and cyrillic(text) > .5):
                        said[i] = text, sure
            out = [Line(b, "" if sure < .6 else t, sure) for b, (t, sure) in zip(boxes, said)]
            # не прочиталось и на строку не похоже (рамка, полоска прокрутки): это не текст
            return sorted((x for x in out if x.text or x.w > x.h * 1.5), key=lambda x: (x.box[1], x.box[0]))


# --------------------------------------------------------------------------
# Отдельный процесс
# --------------------------------------------------------------------------

class Host:
    """Reader для окна: с ним работают так же, а читает на самом деле другой процесс. Просыпается сам или заранее (wake)."""

    def __init__(self, folder: Path = FOLDER, command: list | None = None, idle: float = IDLE):
        self.command = command or [sys.executable, str(Path(__file__).resolve()), "--serve", str(folder)]
        self.idle = idle
        self._lock = threading.Lock()
        self._link: child.Link | None = None
        self._asks: dict[int, queue.Queue] = {}
        self._asked = 0
        self._timer: threading.Timer | None = None

    @property
    def awake(self) -> bool:
        return self._link is not None

    def wake(self) -> None:
        """Скоро понадобится: пусть загружает модели, пока она выбирает место."""
        with self._lock:
            self._wake()

    def _wake(self) -> None:
        if self._link is None:
            self._link = child.Link(self.command, self._message, self._gone)
        self._later()

    def _later(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(self.idle, self._rest)
        self._timer.daemon = True
        self._timer.start()

    def _rest(self) -> None:
        with self._lock:
            if self._asks:                     # ещё читает
                self._later()
                return
        self.close()

    def close(self) -> None:
        """Закрыть процесс: Windows получит всю его память обратно."""
        with self._lock:
            link, self._link = self._link, None
            asks, self._asks = self._asks, {}
            if self._timer:
                self._timer.cancel()
        if link:
            link.close()
        for q in asks.values():
            q.put({"error": LOST})

    def _gone(self, link) -> None:
        with self._lock:
            if link is not self._link:
                return
            self._link = None
            asks, self._asks = self._asks, {}
        log.warning("ocr: the process ended by itself, code %s", link.p.poll())
        for q in asks.values():
            q.put({"error": LOST})

    def _message(self, link, m: dict) -> None:
        if "log" in m:
            log.log(m.get("level", logging.INFO), "%s", m["log"])
            return
        with self._lock:
            q = self._asks.pop(m.get("id"), None)
        if q:
            q.put(m)

    def _ask(self, stop, **msg) -> dict:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._wake()
            self._asked += 1
            n, link = self._asked, self._link
            self._asks[n] = q
        link.send(id=n, **msg)
        while True:
            try:
                got = q.get(timeout=.1)
                break
            except queue.Empty:
                if stop():
                    link.send(cmd="stop", id=n)
                    with self._lock:
                        self._asks.pop(n, None)
                    raise Stopped from None
        with self._lock:
            if self._link is link:
                self._later()
        if got.get("stopped"):
            raise Stopped
        if got.get("error"):
            raise OcrError(got["error"], got.get("link", ""))
        return got

    def warm(self) -> None:
        self._ask(lambda: False, cmd="warm")

    def lines(self, img: Image.Image, scale: float = 1.0, stop=lambda: False) -> list[Line]:
        img = img.convert("RGB")
        got = self._ask(stop, cmd="read", size=img.size, scale=scale, rgb=base64.b64encode(img.tobytes()).decode("ascii"))
        return [Line(tuple(box), text, sure) for box, text, sure in got["lines"]]


class Server:
    """Читающий процесс: выполняет просьбы окна по одной."""

    def __init__(self, f, reader: Reader):
        self._f, self._out, self.reader = f, threading.Lock(), reader
        self._jobs: queue.Queue = queue.Queue()
        self._stopped: set[int] = set()
        threading.Thread(target=self._work, daemon=True, name="ocr").start()

    def send(self, **msg) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._out:
            try:
                self._f.write(data)
                self._f.flush()
            except (OSError, ValueError):
                os._exit(0)                    # окна больше нет

    def take(self, m: dict) -> None:
        if m["cmd"] == "stop":
            self._stopped.add(m["id"])
        else:
            self._jobs.put(m)

    def _work(self) -> None:
        try:
            self.reader.warm()                 # модели нужны в любом случае, а чего не хватает, скажет первый же ответ
        except OcrError:
            pass
        except Exception as e:
            self.send(log=f"ocr: {type(e).__name__}: {e}", level=logging.ERROR)
        while True:
            self.send(**self.answer(self._jobs.get()))

    def answer(self, m: dict) -> dict:
        n = m["id"]
        try:
            if m["cmd"] == "warm":
                self.reader.warm()
                return {"id": n}
            img = Image.frombytes("RGB", tuple(m["size"]), base64.b64decode(m.pop("rgb")))
            got = self.reader.lines(img, m["scale"], lambda: n in self._stopped)
            return {"id": n, "lines": [[[int(v) for v in x.box], x.text, float(x.sure)] for x in got]}
        except Stopped:
            return {"id": n, "stopped": True}
        except OcrError as e:
            return {"id": n, "error": str(e), "link": e.link}
        except Exception as e:
            self.send(log=f"ocr: {type(e).__name__}: {e}", level=logging.ERROR)
            return {"id": n, "error": f"Не получилось прочитать текст: {e}"}


def serve(reader: Reader) -> None:
    f = child.connect()
    child.priority(True)
    server = Server(f, reader)
    try:
        for line in f:
            server.take(json.loads(line))
    except OSError:
        pass
    os._exit(0)                                # окно закрылось или велело спать


if __name__ == "__main__" and "--serve" in sys.argv:
    serve(Reader(Path(sys.argv[sys.argv.index("--serve") + 1])))
