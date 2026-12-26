"""Что внутри: обзор папки и содержимое файлов для нейросети («Что это за файл?» и разговор о файле).

Папка уходит целиком: программа обходит её и составляет список всего, что в ней лежит, с размерами и датами. Маленькая
папка попадает в него вся по именам, в огромной по именам идёт самое важное, а остальное сводкой, и всегда сказано,
сколько свёрнуто. Если разрешено содержимое, к списку добавляются тексты и документы (короткие целиком, у длинных начало) и
лист с маленькими копиями картинок. Отдельный файл читается подробно: текст, таблица, страницы PDF, слои рисунка, таблицы базы.

Файлы только читаются, с пределами: ничего не запускается и не распаковывается на диск. Похожее на пароли, ключи и
паспорта само не уходит никогда, а пароли внутри обычных текстов заменяются звёздочками.
"""
from __future__ import annotations

import heapq
import html
import logging
import math
import os
import posixpath
import re
import tempfile
import time
import zipfile
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

import dossier
import filepeek
import safety
import swipe_files as kinds
from core import plural_ru

log = logging.getLogger("tutor")

WALK_SECONDS, WALK_FILES = 8.0, 150_000     # дольше и больше не обходим: обзор тогда неполный, и это в нём сказано
TREE_CHARS = 14_000                         # сколько знаков занимает список того, что внутри папки
PIECES, PIECE_CHARS, PIECES_CHARS = 14, 700, 12_000  # скольких файлов показать начало, сколько от каждого самое меньшее и от всех
PIECES_SECONDS, SHEET_SECONDS = 8.0, 8.0
SHEET, SHEET_SIDE = 24, 1400                # сколько картинок на листе и какой он ширины
PICTURE_PIXELS, PICTURE_BYTES = 90_000_000, 300 << 20   # картинки больше этого не открываем
READ_CHARS = 48_000                         # сколько знаков одного файла уходит в разговор
PDF_PAGES, PDF_PICTURES = 80, 4             # сколько страниц PDF читаем и сколько показываем картинкой
ROWS, COLS, SHEETS = 2000, 24, 20           # сколько клеток таблицы и листов, если хватит места
CUT = "[… "                                 # с этого начинается пометка, что дальше что-то пропущено
IN_CLOUD = "Файл хранится только в облаке, на диске его нет. Открой его сама, и он скачается."

# это само не уходит: только если приложить файл своими руками
SECRET = re.compile(r"парол|passw|секретн|secret|credential|private.?key|api.?key|cookies?$|login data|web data|паспорт|passport|"
                    r"снилс|\bинн\b|свидетельств|медкарт|recovery|2fa|wallet|кошел[её]к|seed.?phrase|id_(rsa|dsa|ecdsa|ed25519)|"
                    r"^\.env|\.env$|^\.?(netrc|pgpass|npmrc|pypirc)$", re.I)
SECRET_EXT = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".kdb", ".ppk", ".jks", ".keystore", ".ovpn", ".rdp", ".gpg", ".pgp", ".wallet"}
# а это прячем внутри текстов
HIDE = ((re.compile(r"-----BEGIN[^-]*PRIVATE KEY-----.*?(-----END[^-]*-----|$)", re.S), "*** приватный ключ ***"),
        (re.compile(r"(?i)(\b[\w.-]*(?:passw(?:or)?d|passwd|pwd|парол[ья]|secret|token|api[_-]?key|access[_-]?key|auth(?:orization)?)"
                    r"[\w-]*[\"']?\s*[:=]\s*(?:bearer\s+)?[\"']?)([^\s\"',;<>]{4,})"), r"\1***"),
        (re.compile(r"\b(sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|xox[abp]-[\w-]{10,}|"
                    r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,})"), "***"),
        (re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@"), r"\1***@"))

# имена, по которым о папке узнаёшь больше всего
TELLING = re.compile(r"read.?me|прочти|прочита|описани|инструкц|about|manifest|package\.json$|changelog|licen[sc]e|лиценз|^index\.|"
                     r"^main\.|проект|project|итог|финал|final|договор|отч[её]т|план|todo|setup|config|\.url$|\.lnk$|\.sln$", re.I)
# эти папки остаются одной строкой: там тысячи служебных файлов. Понадобятся, нейросеть попросит показать
BORING = re.compile(r"(node_modules|\.git|\.svn|\.hg|\.vs|\.idea|__pycache__|\.?venv|site-packages|.*cache.*|locales?|.*\.dist-info|obj|"
                    r"te?mp|logs?|crash.*|dumps?|objects)$", re.I)
PLAIN = {".txt", ".md", ".log", ".srt", ".vtt", ".ini", ".cfg", ".conf", ".json", ".jsonl", ".xml", ".yaml", ".yml", ".toml", ".bat", ".cmd",
         ".ps1", ".sh", ".vbs", ".reg", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".css", ".scss", ".py", ".pyw", ".ipynb", ".java", ".kt", ".c",
         ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".lua", ".sql", ".r", ".swift", ".gd", ".glsl", ".hlsl", ".obj", ".mtl",
         ".svg", ".tex", ".bib", ".nfo", ".diz", ".ics", ".vcf", ".eml", ".properties", ".gitignore", ".gradle", ".cmake", ".csproj", ".sln"}
NUMBER = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{16,}|\d+")
SERIES = 8                                  # столько похожих имён подряд уже ряд
MAGIC = ((b"SQLite format 3\0", "база данных SQLite"), (b"PK\3\4", "архив ZIP или документ на его основе"), (b"Rar!", "архив RAR"),
         (b"7z\xbc\xaf\x27\x1c", "архив 7-Zip"), (b"MZ", "программа или библиотека Windows"), (b"%PDF", "документ PDF"),
         (b"\x89PNG", "картинка PNG"), (b"\xff\xd8\xff", "картинка JPEG"), (b"GIF8", "картинка GIF"), (b"8BPS", "рисунок Photoshop"),
         (b"OggS", "звук или видео OGG"), (b"ID3", "музыка MP3"), (b"fLaC", "музыка FLAC"), (b"\x1f\x8b", "сжатый файл GZIP"),
         (b"\xd0\xcf\x11\xe0", "старый документ Office или установщик MSI"), (b"BLENDER", "сцена Blender"), (b"\x28\xb5\x2f\xfd", "сжатый файл Zstandard"),
         (b"Kaydara FBX", "модель FBX"), (b"glTF", "модель glTF"), (b"\0\0\1\0", "значок"), (b"UnityFS", "ресурсы игры на Unity"),
         (b"\x7fELF", "программа Linux"), (b"\x4c\0\0\0\1\x14\2\0", "ярлык Windows"))


def secret(rel: str) -> bool:
    """Похоже на пароли, ключи или документы вроде паспорта: по имени файла или папки, в которой он лежит."""
    parts = [p for p in re.split(r"[\\/]", rel) if p]
    return bool(parts) and (kinds.ext_of(parts[-1]) in SECRET_EXT
                            or any(SECRET.search(os.path.splitext(p)[0]) or SECRET.search(p) for p in parts))


def clean(text: str) -> str:
    """Без управляющих знаков и половинок символов: иначе запрос или история не запишутся."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def mask(text: str) -> str:
    """Тот же текст, но пароли, ключи и адреса с паролем закрыты звёздочками."""
    for what, to in HIDE:
        text = what.sub(to, text)
    return text


def spaced(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def files_word(n: int) -> str:
    return f"{spaced(n)} {plural_ru(n, ('файл', 'файла', 'файлов'))}"


def folders_word(n: int) -> str:
    return f"{spaced(n)} {plural_ru(n, ('папка', 'папки', 'папок'))}"


def day(t: float) -> str:
    try:
        return time.strftime("%d.%m.%Y", time.localtime(t)) if t > 0 else ""
    except (OSError, ValueError, OverflowError):
        return ""


# ------------------------------------------------------------------ обход
class File(NamedTuple):
    rel: str
    name: str
    size: int
    mtime: float
    cloud: bool = False


@dataclass
class Folder:
    """Папка обзора. size, count, kinds и sizes считаются вместе со всем, что глубже."""
    rel: str
    name: str
    depth: int = 0
    dirs: list = field(default_factory=list)
    files: list = field(default_factory=list)
    size: int = 0
    count: int = 0
    kinds: Counter = field(default_factory=Counter)
    sizes: Counter = field(default_factory=Counter)
    unread: bool = False        # не пустили или не успели: внутри может быть что угодно


class Walk(NamedTuple):
    top: Folder
    all: list                   # все папки, верхние раньше нижних
    links: int
    closed: int
    full: bool

    @property
    def files(self):
        return (f for d in self.all for f in d.files)


def total(folders: list) -> None:
    """Сложить размеры и число файлов снизу вверх. folders: верхние раньше нижних."""
    for d in reversed(folders):
        for f in d.files:
            k = kinds.kind_of(f.name)
            d.kinds[k] += 1
            d.sizes[k] += f.size
            d.size += f.size
            d.count += 1
        for s in d.dirs:
            d.kinds.update(s.kinds)
            d.sizes.update(s.sizes)
            d.size += s.size
            d.count += s.count


def walk(root: str, seconds: float = WALK_SECONDS, limit: int = WALK_FILES) -> Walk:
    """Всё, что внутри, слоями: сначала верхние папки, поэтому, если времени не хватило, неполной останется глубина.
    По ссылкам и связям папок не ходим: они ведут в другие места."""
    top = Folder("", os.path.basename(root.rstrip("\\/")) or root)
    folders, queue, end = [top], deque([top]), time.monotonic() + seconds
    links = closed = seen = 0
    full = True
    while queue:
        d = queue.popleft()
        if not full or seen >= limit or time.monotonic() > end:
            d.unread, full = True, False
            continue
        try:
            it = os.scandir(os.path.join(root, d.rel) if d.rel else root)
        except OSError:
            d.unread = True
            closed += 1
            continue
        with it:
            for e in it:
                seen += 1
                if seen % 2000 == 0 and time.monotonic() > end:
                    d.unread, full = True, False
                    break
                try:
                    st = e.stat(follow_symlinks=False)
                    attrs = getattr(st, "st_file_attributes", 0)
                    if e.is_symlink() or (attrs & safety.FILE_ATTRIBUTE_REPARSE_POINT and getattr(st, "st_reparse_tag", 0) in (
                            safety.IO_REPARSE_TAG_MOUNT_POINT, safety.IO_REPARSE_TAG_SYMLINK)):
                        links += 1
                        continue
                    rel = os.path.join(d.rel, e.name) if d.rel else e.name
                    if e.is_dir(follow_symlinks=False):
                        s = Folder(rel, e.name, d.depth + 1)
                        d.dirs.append(s)
                        folders.append(s)
                        queue.append(s)
                    else:
                        d.files.append(File(rel, e.name, st.st_size, st.st_mtime, bool(attrs & safety.CLOUD_ONLY_ATTRS)))
                except OSError:
                    continue
    total(folders)
    return Walk(top, folders, links, closed, full)


def zip_walk(path: str) -> Walk:
    """То же самое для архива ZIP: по его оглавлению, без распаковки."""
    top = Folder("", os.path.basename(path))
    by, folders = {"": top}, [top]

    def folder(rel: str) -> Folder:
        if rel not in by:
            head, _, name = rel.rpartition("/")
            up = folder(head)
            by[rel] = Folder(rel, name, up.depth + 1)
            up.dirs.append(by[rel])
            folders.append(by[rel])
        return by[rel]
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
    for i in infos[:WALK_FILES]:
        name = filepeek.zip_name(i).replace("\\", "/").strip("/")
        if not name:
            continue
        if i.is_dir():
            folder(name)
            continue
        try:
            when = time.mktime((*i.date_time, 0, 0, -1))
        except (ValueError, OverflowError):
            when = 0.0
        head, _, base = name.rpartition("/")
        folder(head).files.append(File(name, base, i.file_size, when))
    folders.sort(key=lambda d: d.depth)
    total(folders)
    return Walk(top, folders, 0, 0, len(infos) <= WALK_FILES)


# ------------------------------------------------------------------ список того, что внутри
def by_kind(count: Counter, sizes: Counter | None = None, limit: int = 6) -> str:
    """«картинки 1 100 (900 МБ), рабочие файлы 40»."""
    top = count.most_common(limit)
    out = [kinds.KINDS[k][1].lower() + " " + spaced(n) + (f" ({safety.human(sizes[k])})" if sizes else "") for k, n in top]
    return ", ".join(out) + (" и другое" if len(count) > limit else "")


def file_line(f: File) -> str:
    return " · ".join(x for x in (f.name, safety.human(f.size), day(f.mtime), "только в облаке" if f.cloud else "") if x)


def closed_line(d: Folder, label: str) -> str:
    """Папка одной строкой: она не раскрыта, но сказано, сколько и чего в ней."""
    if d.unread and not d.count:
        return f"{label}/ … не прочитана"
    if not d.count:
        return f"{label}/ … пусто" if not d.dirs else f"{label}/ … только пустые папки"
    least = "не меньше " if d.unread else ""
    return f"{label}/ … {least}{files_word(d.count)}, {safety.human(d.size)}: {by_kind(d.kinds, limit=3)}"


def squash(d: Folder) -> tuple[Folder, str]:
    """Папка, в которой лежит только одна папка, показывается вместе с ней: «a/b/c»."""
    label = d.name
    while len(d.dirs) == 1 and not d.files and not d.unread:
        d = d.dirs[0]
        label += "/" + d.name
    return d, label


def pick(files: list, n: int) -> tuple[list, list]:
    """Из многих файлов выбрать n говорящих: по имени, самые большие и самые новые. Остальные вторым списком."""
    files = sorted(files, key=lambda f: f.name.lower())
    if len(files) <= n:
        return files, []
    want: dict[str, File] = {}
    third = max(1, n // 3)
    for part in ([f for f in files if TELLING.search(f.name)], sorted(files, key=lambda f: -f.size), sorted(files, key=lambda f: -f.mtime)):
        for f in part[:third]:
            want.setdefault(f.rel, f)
    for f in files[::max(1, len(files) // n)]:
        if len(want) >= n:
            break
        want.setdefault(f.rel, f)
    return [f for f in files if f.rel in want], [f for f in files if f.rel not in want]


def series(files: list) -> tuple[list, list]:
    """Ряды вроде кадров анимации, где имена отличаются только числом или длинным кодом: (ряды по порядку, остальные файлы)."""
    by: dict[str, list] = {}
    for f in files:
        by.setdefault(NUMBER.sub("#", f.name.lower()), []).append(f)
    rows = [sorted(g, key=lambda f: ([int(x) for x in re.findall(r"\d{1,18}", f.name)], f.name))
            for k, g in by.items() if len(g) >= SERIES and "#" in k]
    used = {f.rel for g in rows for f in g}
    return sorted(rows, key=lambda g: g[0].name.lower()), [f for f in files if f.rel not in used]


def series_line(g: list) -> str:
    """«frame_0001.png … frame_0040.png · 40 файлов подряд · 85 КБ · 13.01.2026–07.02.2026»."""
    days = [f.mtime for f in g if f.mtime > 0] or [0]
    old, new = day(min(days)), day(max(days))
    return " · ".join(x for x in (f"{g[0].name} … {g[-1].name}", files_word(len(g)) + " подряд", safety.human(sum(f.size for f in g)),
                                  old if old == new else f"{old}–{new}") if x)


def shown(d: Folder, width: str) -> dict:
    """Что показать, раскрыв эту папку: подпапки, а потом строки про файлы. width: всё (all), главное (some) или совсем
    коротко (few). named: о скольких файлах сказано по имени."""
    most_dirs, most_files, most_rows = {"all": (400, 400, 60), "few": (12, 6, 4)}.get(
        width, (70 if d.depth == 0 else 40, {0: 60, 1: 30}.get(d.depth, 16), 12))
    subs = [squash(s) for s in d.dirs]
    hidden = []
    if len(subs) > most_dirs:
        big = sorted(subs, key=lambda s: (-s[0].count, s[1].lower()))
        subs, hidden = big[:most_dirs], big[most_dirs:]
    subs.sort(key=lambda s: s[1].lower())
    rows, single = series(d.files)
    rows.sort(key=lambda g: -len(g))
    rows, few = rows[:most_rows], [f for g in rows[most_rows:] for f in g]
    files, rest = pick(single, most_files)
    rest += few
    lines = [f"… и ещё {folders_word(len(hidden))}, в них {files_word(sum(s.count for s, _ in hidden))}"] if hidden else []
    lines += [file_line(f) for f in files] + [series_line(g) for g in rows]
    if rest:
        c = Counter(kinds.kind_of(f.name) for f in rest)
        lines.append(f"… и ещё {files_word(len(rest))}: {by_kind(c, limit=4)} («{rest[0].name}»" + (f" … «{rest[-1].name}»)" if len(rest) > 1 else ")"))
    return {"subs": subs, "lines": lines, "named": len(files) + sum(map(len, rows))}


def tree(top: Folder, budget: int = TREE_CHARS) -> tuple[str, int]:
    """Список того, что внутри, не длиннее budget знаков. Папки раскрываются слоями, пока есть место: сначала верхние.
    Возвращает текст и о скольких файлах в нём сказано по имени."""
    opened: dict[str, dict] = {}
    left, n = budget, 0

    def rank(d: Folder) -> tuple:
        return d.depth, -min(d.count, 300), d.rel.lower()
    heap = [(rank(top), n, top)]
    while heap:
        _, _, d = heapq.heappop(heap)
        share = {"all": {0: .6, 1: .3}.get(d.depth, .12), "some": 1.0 if d.depth == 0 else .5, "few": 1.0}  # одна папка не съедает всё место
        for width, part in share.items():
            got = shown(d, width)
            indent = 2 * d.depth + 1
            cost = sum(len(closed_line(s, label)) + indent for s, label in got["subs"]) + sum(len(x) + indent for x in got["lines"])
            if cost <= left * part:
                break
        else:
            if d is not top:
                continue        # даже коротко не влезла: останется одной строкой
        left -= cost
        opened[d.rel] = got
        for s, label in got["subs"]:
            if s.count and not any(BORING.match(x) for x in label.split("/")) and not (s.unread and not s.files and not s.dirs):
                n += 1
                heapq.heappush(heap, (rank(s), n, s))
    out: list[str] = []
    named = 0

    def write(d: Folder, level: int) -> None:
        nonlocal named
        pad = "  " * level
        got = opened[d.rel]
        for s, label in got["subs"]:
            if s.rel in opened:
                out.append(f"{pad}{label}/ ({files_word(s.count)}, {safety.human(s.size)})")
                write(s, level + 1)
            else:
                out.append(pad + closed_line(s, label))
        out.extend(pad + x for x in got["lines"])
        named += got["named"]
    write(top, 0)
    return "\n".join(out), named


def programs_in(root: str, w: Walk, limit: int = 6) -> list[str]:
    """Какие программы лежат внутри: название, производитель и версия из самих файлов."""
    exe = sorted((f for f in w.files if f.name.lower().endswith((".exe", ".msi")) and not f.cloud),
                 key=lambda f: (f.rel.count(os.sep), "unins" in f.name.lower(), -f.size))
    out, seen = [], set()
    for f in exe[:limit * 3]:
        path = os.path.join(root, f.rel)
        i = dossier.msi_info(path) if f.name.lower().endswith(".msi") else dossier.version_info(path)
        name = i.get("product") or i.get("description")
        if name and name not in seen:
            seen.add(name)
            out.append(f"{f.rel}: " + ", ".join(x for x in (f"«{name}»", i.get("version"), i.get("company")) if x))
        if len(out) >= limit:
            break
    return out


def facts(root: str, w: Walk) -> list[str]:
    """Главное о папке в нескольких строках перед списком."""
    top, files = w.top, [f for f in w.files]
    out = []
    if not files:
        return ["Внутри нет ни одного файла." if w.full and not w.closed else "Файлов внутри не видно: Windows не пустила посмотреть."]
    least = "" if w.full else "не меньше "
    out.append(f"Всего внутри: {least}{files_word(top.count)}"
               + (f" в {spaced(len(w.all) - 1)} {plural_ru(len(w.all) - 1, ('папке', 'папках', 'папках'))}" if len(w.all) > 1 else "")
               + f", {safety.human(top.size)}.")
    out.append("По видам: " + by_kind(top.kinds, top.sizes) + ".")
    now = time.time() + 86400
    dated = [f for f in files if 0 < f.mtime < now]
    if dated:
        new, old = max(dated, key=lambda f: f.mtime), min(dated, key=lambda f: f.mtime)
        out.append(f"Последнее изменение: {day(new.mtime)} («{new.rel}»)." + (f" Самый старый файл: {day(old.mtime)}." if day(old.mtime) != day(new.mtime) else ""))
    if len(files) > 12:
        big = sorted(files, key=lambda f: -f.size)[:5]
        out.append("Самые большие: " + "; ".join(f"{f.rel} ({safety.human(f.size)})" for f in big) + ".")
    if root:
        progs = programs_in(root, w)
        if progs:
            out.append("Программы внутри: " + "; ".join(progs) + ".")
        if kinds.is_program_folder(root):
            out.append("Похоже, программа работает прямо из этой папки или это исходники программы.")
        elif kinds.PROGRAM_DATA.match(top.name):
            out.append("В папках с таким именем программы обычно хранят своё: сохранения, настройки, шаблоны.")
    if w.links:
        out.append(f"Ссылок на другие места: {w.links}, их не раскрываю.")
    if w.closed:
        out.append(f"Не открылись: {folders_word(w.closed)} (нет доступа или слишком длинный путь).")
    if not w.full:
        out.append("Обзор неполный: папка очень большая, до самой глубины дойти не успел.")
    return out


# ------------------------------------------------------------------ чтение текста
def filled(text: str) -> list[str]:
    """Строки без пустых и без длинных промежутков внутри."""
    return [s for s in (re.sub(r"[ \t]{2,}", "  ", x).rstrip() for x in re.split(r"\r\n?|\n", text)) if s.strip()]


def squeeze(text: str, chars: int) -> tuple[str, bool]:
    """Выдержка: (текст, весь ли он сюда вошёл). Чем меньше места, тем короче каждая строка: так видно побольше разного,
    а не один длинный абзац."""
    rows = filled(text)
    if sum(len(s) + 1 for s in rows) <= chars:
        return "\n".join(rows), CUT not in text
    out, n, line = [], 0, max(200, chars // 3)
    for s in rows:
        s = s if len(s) <= line else s[:line] + "…"
        if n + len(s) > chars:
            out.append(s[:chars - n] + "…" if chars - n > 40 else "…")
            break
        out.append(s)
        n += len(s) + 1
    return "\n".join(out), False


def looks_text(text: str) -> bool:
    """Настоящий текст, а не байты, прочитанные как буквы."""
    head = text[:4000]
    bad = sum(1 for c in head if (ord(c) < 32 and c not in "\t\r\n\f\x1b") or c == "\ufffd" or 0x7f <= ord(c) < 0xa0)
    return bool(head.strip()) and bad <= len(head) * .02


def plain_text(path: str, chars: int) -> str:
    """Текст как есть. У длинного начало и конец, а посередине сказано, сколько пропущено."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        raw = f.read(chars * 4)
        text = filepeek.decode(raw)
        if not looks_text(text):
            return ""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if size <= len(raw) and len(text) <= chars:
            return text
        head, end = text[:chars * 3 // 4], ""
        if raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            f.seek(max(len(head.encode("utf-8", "replace")), size - chars // 2))
            end = filepeek.decode(f.read(chars // 2).partition(b"\n")[2]).replace("\r\n", "\n")[-chars // 4:]
    return f"{head}\n\n{CUT}тут пропущена середина, весь файл {safety.human(size)}]\n\n{end}".rstrip()


def rtf_text(path: str, chars: int) -> str:
    raw = filepeek.read_text(path, 2 << 20)
    if not raw.startswith("{\\rtf"):
        return raw[:chars]
    raw = re.sub(r"\{\\(\*|fonttbl|colortbl|stylesheet|info|pict|header|footer)[^{}]*(\{[^{}]*\}[^{}]*)*\}", " ", raw)
    spare = "" if "\\uc0" in raw else r"(\\'[0-9a-f]{2}|[^\\{}])?"    # после \uN обычно стоит запасной знак для старых программ
    raw = re.sub(r"\\u(-?\d+) ?" + spare, lambda m: chr(int(m[1]) % 65536), raw)
    raw = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes([int(m[1], 16)]).decode("cp1251", "replace"), raw)
    raw = re.sub(r"\\(par|line|row|page)\b ?", "\n", raw)
    return re.sub(r"[ \t]+", " ", re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", raw)).strip()[:chars]


def slides_text(path: str, chars: int) -> str:
    """Текст презентации по слайдам."""
    out, n = [], 0
    with zipfile.ZipFile(path) as z:
        names = [x for x in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", x)]
        for k, name in enumerate(sorted(names, key=lambda x: int(re.findall(r"\d+", x)[0])), 1):
            said = [el.text.strip() for tag, el in filepeek._xml(z, name, lambda: False) if tag == "t" and (el.text or "").strip()]
            if said:
                out.append(f"Слайд {k}: " + " / ".join(said))
                n += len(out[-1])
            if n > chars:
                break
        out.insert(0, f"Слайдов: {len(names)}")
    return "\n".join(out)[:chars]


def workbook(path: str) -> list[tuple[str, str]]:
    """Листы таблицы .xlsx: (название, файл внутри архива)."""
    with zipfile.ZipFile(path) as z:
        rels = {}
        name = filepeek._member(z, "xl/_rels/workbook.xml.rels")
        for tag, el in filepeek._xml(z, name, lambda: False) if name else ():
            if tag == "Relationship":
                rels[el.get("Id")] = "xl/" + (el.get("Target") or "").lstrip("/").removeprefix("xl/")
        out = []
        book = filepeek._member(z, "xl/workbook.xml")
        for tag, el in filepeek._xml(z, book, lambda: False) if book else ():
            if tag == "sheet":
                rid = next((v for k, v in el.attrib.items() if k.endswith("}id")), "")
                out.append((el.get("name") or "Лист", rels.get(rid, "")))
    return [(n, m) for n, m in out if m]


def table_text(path: str, chars: int, rows: int = ROWS) -> str:
    """Таблица строками, клетки через черту. У Excel все листы по очереди."""
    def said(member: str = "") -> str:
        got = filepeek.table_rows(path, rows + 1, COLS, member, 200)
        return "\n".join([" | ".join(r).rstrip(" |") for r in got[:rows]] + [f"{CUT}дальше ещё строки]"] * (len(got) > rows))
    if not path.lower().endswith((".xlsx", ".xlsm")):
        return said()[:chars]
    out, n, book = [], 0, workbook(path)
    for name, member in (book or [("Лист", "")])[:SHEETS]:
        part = said(member)
        out.append((f"Лист «{name}»" + ("\n" + part if part else ": пусто"))[:max(200, chars - n)])
        n += len(out[-1])
        if n >= chars:
            break
    if len(book) > len(out):
        out.append(f"{CUT}и ещё листов: {len(book) - len(out)}]")
    return "\n\n".join(out)


def pdf_text(path: str, chars: int) -> tuple[str, int]:
    """Текст PDF (и .ai) по страницам и сколько всего страниц."""
    import pypdfium2 as pdfium
    out, n = [], 0
    with filepeek._PDF_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            count = len(pdf)
            for i in range(min(count, PDF_PAGES)):
                page = pdf[i]
                part = page.get_textpage()
                said = re.sub(r"[ \t]+", " ", part.get_text_bounded().replace("\r\n", "\n")).strip()
                part.close()
                page.close()
                if said:
                    out.append(f"[Страница {i + 1}]\n{said}" if count > 1 else said)
                    n += len(said)
                if n > chars:
                    break
            text = "\n\n".join(out)
            if n <= chars and count > PDF_PAGES and text:
                text = f"{text[:chars - 60]}\n\n{CUT}дальше ещё страницы, всего их {count}]"
        finally:
            pdf.close()
    return text[:chars], count


def epub_pages(z: zipfile.ZipFile) -> list[str]:
    """Страницы книги .epub в том порядке, в котором их читают: он записан в её описании, имена файлов бывают любые."""
    names = z.namelist()
    opf = next((n for n in names if n.lower().endswith(".opf")), "")
    raw = filepeek.decode(z.read(opf)) if opf else ""
    where = {}
    for tag in re.findall(r"<item\b[^>]*>", raw):
        ident, href = (re.search(rf"""\b{k}\s*=\s*["']([^"']*)""", tag) for k in ("id", "href"))
        if ident and href:
            where[ident[1]] = posixpath.normpath(posixpath.join(posixpath.dirname(opf), unquote(html.unescape(href[1]))))
    order = [where.get(i) for i in re.findall(r"""<itemref\b[^>]*?\bidref\s*=\s*["']([^"']*)""", raw)]
    return [n for n in order if n in names] or sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))


def book_text(path: str, chars: int) -> str:
    """Книга: название, автор и начало."""
    try:
        about = ", ".join(filepeek.book(path))
    except Exception:           # описания нет или оно не читается: текст книги важнее
        about = ""
    if path.lower().endswith(".fb2"):
        raw = filepeek.read_text(path, 600_000)
        raw = re.sub(r"(?s)^.*?<body", "<body", raw)
    else:
        raw = ""
        with zipfile.ZipFile(path) as z:
            for n in epub_pages(z):
                if len(raw) > chars * 2:
                    break
                with z.open(n) as f:
                    raw += re.sub(r"(?is)<(head|style|script)\b.*?</\1>", " ", filepeek.decode(f.read(200_000)))
    raw = re.sub(r"(?i)</?(p|br|div|h\d|title|section|li)\b[^>]*>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]*>", "", raw))
    return (about + "\n\n" + "\n".join(filled(text))).strip()[:chars]


def sqlite_text(path: str) -> str:
    """Что за база: таблицы, их столбцы и сколько в них строк. Открывается только на чтение."""
    import sqlite3
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)
    try:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        out, end = [f"Таблиц: {len(names)}"], time.monotonic() + 3
        for t in names[:40]:
            q = '"' + t.replace('"', '""') + '"'
            cols = [r[1] for r in db.execute(f"PRAGMA table_info({q})")][:24]
            n = db.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0] if time.monotonic() < end else None
            out.append(f"{t}: {', '.join(cols)}" + (f" ({spaced(n)} {plural_ru(n, ('строка', 'строки', 'строк'))})" if n is not None else ""))
        return "\n".join(out)
    finally:
        db.close()


def wordy(s: str) -> bool:
    """Похоже на слова, а не на случайные байты: буквы одного алфавита, гласные на месте, регистр не скачет."""
    good = sum(len(w) for w in re.findall(r"[A-Za-z]+|[А-Яа-яЁё]+", s)
               if len(w) > 2 and re.search(r"[aeiouyаеёиоуыэюя]", w, re.I) and not re.search(r"[bcdfghjklmnpqrstvwxzбвгджзйклмнпрстфхцчшщъь]{6}", w, re.I)
               and (re.fullmatch(r"[A-Z]*[a-z]*([A-Z][a-z]+)*|[А-ЯЁ]?[а-яё]+|[А-ЯЁ]+", w)))
    return good >= 5 and good > len(s) * .6


def words_inside(raw: bytes, limit: int = 60) -> list[str]:
    """Читаемые слова внутри непонятного файла: по ним его часто узнают."""
    out: list[str] = []
    for m in re.finditer(rb"[\x20-\x7e\xc0-\xff\xa8\xb8\xab\xbb\xb9\x97]{6,}|(?:[\x20-\x7e\xab\xbb]\0|[\x01\x10-\x51]\x04){5,}", raw):
        b = m[0]
        s = b.decode("utf-16-le", "ignore") if b"\0" in b or b"\x04" in b else b.decode("cp1251", "ignore")
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) >= 6 and wordy(s) and s not in out:
            out.append(s[:120])
            if len(out) >= limit:
                break
    return out


def unknown_text(path: str, chars: int) -> str:
    """Непонятный файл: на что он похож по первым байтам и какие в нём слова. У старых .doc и .xls это почти весь текст."""
    with open(path, "rb") as f:
        raw = f.read(1 << 20)
    what = next((t for sign, t in MAGIC if raw.startswith(sign)), "")
    if raw[4:8] == b"ftyp":
        what = "видео, звук или фото (контейнер MP4)"
    elif raw[:4] == b"RIFF":
        what = {b"WAVE": "звук WAV", b"AVI ": "видео AVI", b"WEBP": "картинка WebP"}.get(raw[8:12], "файл RIFF")
    said = words_inside(raw, 600 if kinds.kind_of(path) in ("doc", "table", "slides") else 60)
    out = [f"По первым байтам это {what}." if what else "По первым байтам не понять, что это: " + raw[:16].hex(" ") + "."]
    if said:
        out.append("Читаемые слова внутри:\n" + "\n".join(said))
    return "\n".join(out)[:chars]


def exe_text(path: str, sign: bool = True) -> str:
    """О программе: название, производитель, версия, подпись и откуда скачана."""
    i = dossier.msi_info(path) if path.lower().endswith(".msi") else dossier.version_info(path)
    names = (("product", "Программа"), ("description", "Описание"), ("company", "Производитель"), ("version", "Версия"), ("original_name", "Имя при выпуске"))
    out = [f"{t}: {i[k]}" for k, t in names if i.get(k)]
    if sign:
        s = next(iter(dossier.signatures([path], 12).values()), {})
        if s:
            out.append("Цифровая подпись: " + (f"действительна, {s.get('signer')}" if s.get("status") == "Valid" else "нет" if s.get("status") == "NotSigned"
                                               else f"не прошла проверку ({s.get('status')})"))
    return "\n".join(out) or "О себе программа ничего не говорит: ни названия, ни производителя, ни версии."


def text_of(path: str, chars: int, deep: bool = True) -> str:
    """Содержимое файла словами. Пусто: словами его не передать. deep=False: только быстрое, для обзора папки."""
    ext, kind = kinds.ext_of(path), kinds.kind_of(path)
    if ext in (".docx", ".odt"):
        return filepeek.office_text(path, chars)[:chars]
    if ext in (".pptx", ".ppsx"):
        return slides_text(path, chars)
    if ext in (".xlsx", ".xlsm", ".csv", ".tsv"):
        return table_text(path, chars)
    if ext in (".pdf", ".ai", ".ait"):
        return pdf_text(path, chars)[0]
    if ext == ".rtf":
        return rtf_text(path, chars)
    if ext in (".epub", ".fb2"):
        return book_text(path, chars)
    if ext == ".lnk":
        return "Ярлык ведёт на: " + (filepeek.lnk_target(path) or "не на файл, а на раздел Windows или приложение из магазина")
    if ext in (".url", ".website"):
        return "Ссылка на сайт: " + filepeek.url_target(path)
    if ext == ".torrent":
        return "Торрент скачает: " + filepeek.torrent_name(path)
    if ext in (".zip", ".cbz"):
        w = zip_walk(path)
        return "\n".join(facts("", w)) + "\n\n" + tree(w.top, chars)[0] if deep else "Внутри: " + by_kind(w.top.kinds)
    if ext in (".exe", ".dll", ".msi", ".sys"):
        return exe_text(path) if deep else ""
    if ext in (".html", ".htm", ".xhtml", ".mht", ".mhtml") and (not deep or os.path.getsize(path) > chars):
        return filepeek.web_text(path)[:chars]
    if ext in PLAIN or kind in ("doc", "code", "other", "web", "table"):
        text = plain_text(path, chars)
        if text or not deep:
            return text
    if not deep or kind in ("image", "video", "audio", "font"):
        return ""
    with open(path, "rb") as f:
        base = f.read(16) == b"SQLite format 3\0"
    return sqlite_text(path) if base else unknown_text(path, chars)


# ------------------------------------------------------------------ картинки
def rgb(im):
    """Прозрачное на белом, повёрнутое как надо."""
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        return bg
    return im.convert("RGB")


def pdf_pictures(path: str, side: int, count: int) -> list:
    """Первые страницы PDF картинками."""
    import pypdfium2 as pdfium
    out = []
    with filepeek._PDF_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            for i in range(min(count, len(pdf))):
                page = pdf[i]
                w, h = page.get_size()
                out.append(page.render(scale=min(side / max(w, h, 1), 4)).to_pil().convert("RGB"))
                page.close()
        finally:
            pdf.close()
    return out


def picture(path: str, side: int):
    """Картинка файла: сам рисунок, первая страница PDF и .ai, готовая картинка внутри файла Krita или Procreate."""
    from PIL import Image
    ext = kinds.ext_of(path)
    if ext in (".pdf", ".ai", ".ait"):
        return pdf_pictures(path, side, 1)[0]
    src = path
    if ext in (".kra", ".ora", ".procreate", ".sketch", ".xd"):
        src = filepeek.inner_picture(path)
        if src is None:
            raise ValueError("внутри нет готовой картинки")
    elif os.path.getsize(path) > PICTURE_BYTES:
        raise ValueError("слишком большая")
    with Image.open(src) as im:
        if im.width * im.height > PICTURE_PIXELS:
            raise ValueError("слишком большая")
        if im.format == "JPEG":
            im.draft("RGB", (side, side))
        frames = getattr(im, "n_frames", 1)
        if frames > 1 and im.format in ("GIF", "WEBP", "PNG"):
            im.seek(min(frames // 2, 12))   # первый кадр часто пустой
        im.thumbnail((side, side))
        return rgb(im)


DRAWN = {".psd", ".psb", ".ai", ".ait", ".kra", ".ora", ".procreate", ".sketch", ".xd", ".pdf"}


def has_picture(name: str) -> bool:
    ext = kinds.ext_of(name)
    return ext in DRAWN or (kinds.kind_of(name) == "image" and ext not in (".svg", ".avif", ".ico"))


def shorten(text: str, width: float, font) -> str:
    """Имя, которое влезает: середина заменяется многоточием, расширение остаётся видно."""
    if font.getlength(text) <= width:
        return text
    keep = len(text)
    while keep > 4:
        keep -= 1
        s = text[:keep - keep // 2] + "…" + text[len(text) - keep // 2:]
        if font.getlength(s) <= width:
            return s
    return text[:4]


def collage(cells: list, width: int = SHEET_SIDE):
    """Лист: маленькие картинки рядами, у каждой номер и имя. cells: (картинка, подпись)."""
    from PIL import Image, ImageDraw
    import overlay
    gap, cap = 10, 24
    for cols in range(1, 7):        # столбцов как можно меньше, а картинки покрупнее, лишь бы лист не вытянулся вниз
        w, rows = (width - gap * (cols + 1)) // cols, math.ceil(len(cells) / cols)
        h = round(w * .75)
        if rows * (h + cap + gap) <= width * .8:
            break
    out = Image.new("RGB", (width, gap + rows * (h + cap + gap)), "#f1eff3")
    d = ImageDraw.Draw(out)
    font, bold = overlay.font(15), overlay.font(16, True)
    for i, (im, name) in enumerate(cells):
        x, y = gap + (i % cols) * (w + gap), gap + (i // cols) * (h + cap + gap)
        im = im.copy()
        im.thumbnail((w, h))
        d.rectangle((x, y, x + w - 1, y + h - 1), fill="#ffffff")
        out.paste(im, (x + (w - im.width) // 2, y + (h - im.height) // 2))
        tag = str(i + 1)
        tw = bold.getlength(tag) + 12
        d.rounded_rectangle((x + 4, y + 4, x + 4 + tw, y + 26), 6, fill="#2a2230")
        d.text((x + 10, y + 15), tag, font=bold, fill="#ffffff", anchor="lm")
        d.text((x + 2, y + h + cap // 2 + 1), shorten(name, w - 4, font), font=font, fill="#2a2230", anchor="lm")
    return out


def spread(files: list, limit: int) -> list:
    """По очереди из каждой папки: чтобы лист показывал всю папку, а не первые кадры одной съёмки."""
    by: dict[str, list] = {}
    for f in files:
        by.setdefault(os.path.dirname(f.rel), []).append(f)
    lines = []
    for g in by.values():
        g.sort(key=lambda f: f.name.lower())
        step = len(g) / min(len(g), limit)
        lines.append([g[int(i * step)] for i in range(min(len(g), limit))])
    out: list = []
    while lines and len(out) < limit:
        for g in lines:
            if len(out) < limit:
                out.append(g.pop(0))
        lines = [g for g in lines if g]
    return sorted(out, key=lambda f: f.rel.lower())


def sheet(root: str, files: list, seconds: float = SHEET_SECONDS):
    """(лист с картинками, какие на нём файлы по порядку) или (None, [])."""
    end, cells, used = time.monotonic() + seconds, [], []
    for f in spread(files, SHEET):
        if time.monotonic() > end:
            break
        try:
            cells.append((picture(os.path.join(root, f.rel), 420), f.name))
            used.append(f)
        except Exception as e:      # битая или незнакомая: обойдёмся без неё
            log.info("sheet %s: %s", f.name, e)
    return (collage(cells), used) if cells else (None, [])


# ------------------------------------------------------------------ обзор папки
def telling(f: File) -> float:
    """Насколько по началу этого файла станет понятно, что за папка."""
    kind, depth = kinds.kind_of(f.name), f.rel.count(os.sep)
    base = {"doc": 3.0, "table": 2.2, "slides": 2.4, "link": 2.0, "web": 1.4, "code": 1.0, "other": .3}.get(kind, 0)
    if not base:
        return 0
    if kinds.ext_of(f.name) in (".dll", ".dat", ".bin", ".log"):
        base = .2
    return base + (2.5 if TELLING.search(f.name) else 0) - depth * .5 - (2 if any(BORING.match(p) for p in f.rel.split(os.sep)[:-1]) else 0)


def pieces(root: str, files: list, seconds: float = PIECES_SECONDS) -> list[dict]:
    """Самые говорящие тексты и документы: {"rel", "text", "whole"}. Когда их мало, каждому достаётся больше места, поэтому
    короткие входят целиком, а у длинных остаётся начало."""
    end, left, out = time.monotonic() + seconds, PIECES_CHARS, []
    ranked = sorted((f for f in files if f.size and telling(f) > .5), key=lambda f: (-telling(f), -f.mtime, f.rel))
    few = len(ranked) <= PIECES
    per_folder: Counter = Counter()
    for i, f in enumerate(ranked):
        where, turns = os.path.dirname(f.rel), min(PIECES - len(out), len(ranked) - i)
        if turns <= 0 or left < 200 or time.monotonic() > end:
            break
        if per_folder[where] >= 6 and not few:
            continue            # одна папка с сотней заметок не занимает всё место
        room = min(left, max(PIECE_CHARS, left // turns))
        try:
            full = text_of(os.path.join(root, f.rel), room * 2, deep=False)
            text, whole = squeeze(mask(full), room)
        except Exception as e:
            log.info("piece %s: %s", f.name, e)
            continue
        if text:
            per_folder[where] += 1
            left -= len(text)
            out.append({"rel": f.rel, "text": text, "whole": whole and len(full) < room * 2})
    return out


def overview(path: str, content: bool = False, budget: int = TREE_CHARS, avoid=lambda path: False) -> dict:
    """Обзор папки. content: можно ли показывать, что внутри файлов. avoid(путь): откуда содержимое не брать никогда."""
    w = walk(path)
    text, named = tree(w.top, budget)
    out = {"facts": facts(path, w), "tree": text, "pieces": [], "sheet": None, "pictures": [],
           "stats": {"files": w.top.count, "dirs": len(w.all) - 1, "size": w.top.size, "named": named, "full": w.full,
                     "pieces": 0, "whole": 0, "pictures": 0, "all_pictures": 0, "secret": 0, "content": bool(content)}}
    if not content:
        return out
    can, hidden = [], 0
    for f in w.files:
        if f.cloud:
            continue
        if secret(f.rel):
            hidden += 1
        else:
            can.append(f)
    blocked = {d.rel for d in w.all if avoid(os.path.join(path, d.rel) if d.rel else path)}
    can = [f for f in can if os.path.dirname(f.rel) not in blocked]
    drawn = [f for f in can if has_picture(f.name) and f.size > 400]
    out["pieces"] = pieces(path, can)
    out["sheet"], used = sheet(path, drawn) if drawn else (None, [])
    out["pictures"] = [f.rel for f in used]
    out["stats"] |= {"pieces": len(out["pieces"]), "whole": sum(p["whole"] for p in out["pieces"]), "pictures": len(used),
                     "all_pictures": len(drawn), "secret": hidden}
    return out


def overview_text(o: dict, chars: int = 0) -> str:
    """Обзор словами: так его читает нейросеть и так он показан в «Что отправлено». chars: уложиться примерно в столько
    знаков (когда папок несколько), тогда список короче, а текстов приложено, сколько влезет."""
    out = ["\n".join(o["facts"])]
    left = (chars or 1 << 30) - len(out[0])
    if o["tree"]:
        text, room = o["tree"], left * 2 // 3 if o["pieces"] else left
        if len(text) > room:
            text = text[:max(0, room)].rsplit("\n", 1)[0] + "\n… список сокращён"
        left -= len(text)
        out.append("Список (папки со знаком «…» не раскрыты, рядом сказано, сколько в них):\n" + text)
    if o["stats"]["secret"]:
        out.append(f"Похоже на пароли, ключи или личные документы: {files_word(o['stats']['secret'])}. Их содержимое программа не показывает.")
    said = []
    for p in o["pieces"]:
        part = f"[{p['rel']}, {'целиком' if p['whole'] else 'только начало'}]\n<<<\n{p['text']}\n>>>"
        if len(part) <= left:
            said.append(part)
            left -= len(part)
    if said:
        out.append("Тексты и документы:\n" + "\n".join(said))
    if o["pictures"]:
        s = o["stats"]
        out.append(f"Приложен лист с маленькими копиями картинок, {s['pictures']} из {s['all_pictures']}: "
                   + "; ".join(f"{i}: {rel}" for i, rel in enumerate(o["pictures"], 1)))
    return clean("\n\n".join(x for x in out if x))


# ------------------------------------------------------------------ один файл подробно
def animation(path: str):
    """Кадры анимации (GIF, WebP, APNG) одним листом: по нему видно движение. None, если это не анимация."""
    from PIL import Image
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1)
        if n < 2 or im.format not in ("GIF", "WEBP", "PNG") or im.width * im.height * n > PICTURE_PIXELS * 4:
            return None
        want = sorted({round(i * (n - 1) / min(11, n - 1)) for i in range(min(12, n))})
        cells, long = [], 0
        for i in range(n):
            im.seek(i)
            long += im.info.get("duration") or 0
            if i in want:
                f = rgb(im.copy())
                f.thumbnail((460, 460))
                cells.append((f, f"кадр {i + 1}"))
        return collage(cells), n, long


def layers(path: str) -> str:
    """Слои рисунка Photoshop: их имена говорят, что это за работа."""
    from PIL import Image
    with Image.open(path) as im:
        names = [str(x[0]).strip() for x in getattr(im, "layers", []) or []]
    names = [x.encode("latin-1", "ignore").decode("cp1251", "replace") for x in names if x and not x.startswith("</")]
    return f"Слоёв: {len(names)}. " + ", ".join(names[:60]) + ("…" if len(names) > 60 else "") if names else ""


def _pictures(path: str, name: str, text: str, pages: int, most: int) -> tuple[list, list]:
    """(картинки с подписями, что о них сказать)."""
    ext, kind = kinds.ext_of(name), kinds.kind_of(name)
    if ext in (".pdf", ".ai", ".ait"):
        few = 1 if len(text) > 120 * max(1, min(pages, 4)) else most     # мало текста: скан или рисунок, показываем больше
        got = pdf_pictures(path, 1500, few)
        said = f"Страниц: {pages}, картинкой " + ("приложена только первая." if len(got) == 1 else f"приложены первые {len(got)}.")
        return [(im, f"страница {i} из «{name}»" if pages > 1 else f"«{name}»") for i, im in enumerate(got, 1)], [
            said] if pages > len(got) else []
    if ext in (".gif", ".webp", ".png"):
        a = animation(path)
        if a:
            return [(a[0], f"кадры анимации «{name}»")], [f"Это анимация: {a[1]} {plural_ru(a[1], ('кадр', 'кадра', 'кадров'))}"
                                                          + (f", {a[2] / 1000:.1f} с".replace(".", ",") if a[2] else "") + ". На листе кадры по порядку."]
    if has_picture(name):
        said = [layers(path)] if ext in (".psd", ".psb") else []
        return [(picture(path, 1568), f"«{name}»")], [x for x in said if x]
    if kind == "font":
        from PIL import Image
        with tempfile.TemporaryDirectory(prefix="rep_font_") as d:
            f = filepeek.font_sample(path, Path(d) / "f.png")
            with Image.open(Path(d) / "f.png") as im:
                return [(im.convert("RGB"), f"образец шрифта «{f['name']}»")], ["" if f["cyr"] else "Русских букв в шрифте нет."]
    return [], []


def read(path: str, chars: int = READ_CHARS, avoid=lambda path: False, most: int = PDF_PICTURES) -> dict:
    """Один файл (или папка) подробно, чтобы отправить его в разговор. most: сколько страниц PDF показать картинкой.
    {"name", "path", "type", "icon", "size", "text", "note", "warn", "pictures": [(картинка, подпись)]} или с "error"."""
    name = os.path.basename(path.rstrip("\\/")) or path
    kind = "folder" if os.path.isdir(path) else kinds.kind_of(name)
    out = {"name": name, "path": path, "type": kinds.type_name(name, kind), "icon": kinds.KINDS[kind][0], "size": 0, "text": "", "note": "",
           "warn": "Похоже на пароли, ключи или личный документ. Проверь, точно ли это отправлять."
           if secret(os.path.join(os.path.basename(os.path.dirname(path)), name)) else "", "pictures": []}
    try:
        st = os.stat(path)
        if kind == "folder":
            o = overview(path, not avoid(path), avoid=avoid)
            out |= {"size": o["stats"]["size"], "text": overview_text(o), "pictures": [(o["sheet"], f"картинки из папки «{name}»")] if o["sheet"] else []}
            return out
        out["size"] = st.st_size
        if not st.st_size:
            return out | {"note": "Файл пустой."}
        if getattr(st, "st_file_attributes", 0) & safety.CLOUD_ONLY_ATTRS:
            return out | {"error": IN_CLOUD}
    except OSError as e:
        return out | {"error": f"«{name}» не прочитался: {e.strerror or e}"}
    notes, pages, text = [], 0, ""
    try:
        if kinds.ext_of(name) in (".pdf", ".ai", ".ait"):
            text, pages = pdf_text(path, chars)
        else:
            text = text_of(path, chars)
        out["text"] = clean(mask(text)).strip()
    except Exception as e:      # битый, под паролем, непонятный: дальше попробуем картинкой
        log.info("read %s: %s", name, e)
        notes.append("Прочитать целиком не вышло: файл повреждён, под паролем или в незнакомом формате.")
    try:
        out["pictures"], said = _pictures(path, name, out["text"], pages, most)
        notes += said
        if out["pictures"]:
            notes = [n for n in notes if not n.startswith("Прочитать целиком")]
    except Exception as e:
        log.info("picture of %s: %s", name, e)
    if kind in ("video", "audio"):
        notes.append(("Видео" if kind == "video" else "Звук") + " нейросети не передаётся: она узнает только имя, размер и дату.")
    elif not out["text"] and not out["pictures"] and not notes:
        notes.append("Показать содержимое не получилось: это не текст и не картинка.")
    site = kinds.site_of(dossier.zone_identifier(path))
    if site:
        notes.append(f"Скачан с сайта {site}.")
    notes.append(f"Изменён {day(st.st_mtime)}.")
    if len(text) >= chars or CUT in text:
        notes.append("Файл длинный, показана часть.")
    out["note"] = " ".join(x for x in notes if x)
    return out
