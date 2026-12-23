"""Что внутри файла: картинка или несколько строк для карточки «Свайпалки для файлов».

Файлы из «Загрузок» чужие, поэтому их только читают, понемногу и с пределами. Ничего из них не запускается,
не распаковывается на диск и никуда не отправляется. Если прочитать не вышло, функция вернёт пустое или бросит
исключение, и карточка обойдётся значком.
"""
from __future__ import annotations

import codecs
import csv
import html
import io
import os
import re
import struct
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

TEXT_BYTES = 8000            # сколько читаем из текстового файла
LINES, LINE_CHARS = 40, 220  # сколько строк и знаков в строке уходит на карточку
ROWS, COLS = 14, 8           # сколько клеток таблицы
LIST = 14                    # сколько строк в списке папки и архива
XML_MAX = 8 << 20            # больше стольких байт из одного файла внутри docx и xlsx не читаем
THUMB_MAX = 30 << 20         # больше такой готовой картинки внутри файла не берём
# готовые картинки внутри файлов, которые на деле zip: Krita, Procreate, Sketch, XD, презентации, документы
THUMBS = ("mergedimage.png", "preview.png", "quicklook/thumbnail.png", "previews/preview.png", "thumbnail.png",
          "thumbnails/thumbnail.png", "docprops/thumbnail.jpeg", "docprops/thumbnail.jpg", "docprops/thumbnail.png")
_PDF_LOCK = threading.Lock()  # PDFium нельзя звать из двух потоков сразу, даже для разных файлов


# ------------------------------------------------------------------ текст
def decode(raw: bytes) -> str:
    """Начало файла в текст: UTF-8, UTF-16 или русская кодировка Windows. Пусто: это не текст."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return codecs.getincrementaldecoder("utf-16")("replace").decode(raw)
    if b"\0" in raw:
        return ""
    try:  # обрезанный на полбуквы хвост ошибкой не считается
        return codecs.getincrementaldecoder("utf-8-sig")("strict").decode(raw)
    except UnicodeDecodeError:
        return raw.decode("cp1251", "replace")


def read_text(path: str, limit: int = TEXT_BYTES) -> str:
    with open(path, "rb") as f:
        return decode(f.read(limit))


def lines(text: str, n: int = LINES) -> list[str]:
    """Строки для карточки: без управляющих знаков и пустот подряд, не длиннее LINE_CHARS."""
    out: list[str] = []
    for s in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s).replace("\t", "    ").rstrip()
        if not s and (not out or not out[-1]):
            continue
        out.append(s[:LINE_CHARS] + ("…" if len(s) > LINE_CHARS else ""))
        if len(out) >= n:
            break
    while out and not out[-1]:
        out.pop()
    return out


def web_text(path: str) -> str:
    """Сохранённая веб-страница: заголовок и текст без разметки."""
    raw = read_text(path, 200_000)
    title = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    body = re.sub(r"(?is)<(script|style|head|svg|noscript)\b.*?(</\1>|$)", " ", raw)
    body = re.sub(r"(?i)<(br|/p|/div|/li|/h\d|/tr)\b[^>]*>", "\n", body)
    body = html.unescape(re.sub(r"(?s)<!--.*?(-->|$)|<[^>]*>", " ", body))
    body = "\n".join(re.sub(r"\s+", " ", s).strip() for s in body.split("\n"))
    head = re.sub(r"\s+", " ", html.unescape(title[1])).strip() if title else ""
    return (head + "\n\n" if head else "") + body


def _member(z: zipfile.ZipFile, name: str) -> str:
    """Имя внутри zip без разницы в регистре (у одних программ docProps, у других docprops)."""
    want = name.lower()
    return next((n for n in z.namelist() if n.lower() == want), "")


def _xml(z: zipfile.ZipFile, name: str, stop):
    """Элементы XML по мере чтения, не больше XML_MAX байт. stop() останавливает раньше."""
    parser, left = ET.XMLPullParser(["end"]), XML_MAX
    with z.open(name) as f:
        while left > 0 and not stop():
            chunk = f.read(min(65536, left))
            if not chunk:
                return
            left -= len(chunk)
            parser.feed(chunk)
            for _, el in parser.read_events():
                yield el.tag.rsplit("}", 1)[-1], el


def office_text(path: str, chars: int = 4000) -> str:
    """Начало документа .docx или .odt по абзацам."""
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        name = _member(z, "word/document.xml")
        odt = "" if name else _member(z, "content.xml")
        if not (name or odt):
            return ""
        for tag, el in _xml(z, name or odt, lambda: sum(map(len, out)) > chars):
            if tag == "p" or (odt and tag == "h"):
                s = "".join(el.itertext()) if odt else "".join(
                    " " if t.tag.endswith("}tab") else t.text or "" for t in el.iter() if t.tag.endswith(("}t", "}tab")))
                if s.strip():
                    out.append(s.strip())
                el.clear()
    return "\n".join(out)


def table_rows(path: str, most: int = ROWS, cols: int = COLS, member: str = "", chars: int = 60) -> list[list[str]]:
    """Первые most строк таблицы: .csv, .tsv и лист .xlsx (member: который, пусто: первый)."""
    if not path.lower().endswith((".xlsx", ".xlsm")):
        text = read_text(path, 40_000 if most <= ROWS else 400_000)
        head = text.split("\n", 1)[0]
        sep = max(";,\t|", key=head.count)
        rows = [r[:cols] for r in csv.reader(io.StringIO(text), delimiter=sep)]
        return [[c.strip()[:chars] for c in r] for r in rows if any(c.strip() for c in r)][:most]
    cells: list[list[tuple[str, str]]] = []   # (тип, значение); общий текст лежит в другом файле под номерами
    with zipfile.ZipFile(path) as z:
        sheet = (member and _member(z, member)) or _member(z, "xl/worksheets/sheet1.xml") or next(
            (n for n in sorted(z.namelist()) if n.startswith("xl/worksheets/") and n.endswith(".xml")), "")
        if not sheet:
            return []
        for tag, el in _xml(z, sheet, lambda: len(cells) >= most):
            if tag != "row":
                continue
            row = [("", "")] * cols
            for c in el:
                m = re.match(r"([A-Z]+)", c.get("r") or "")
                col = 0
                for ch in m[1] if m else "":
                    col = col * 26 + ord(ch) - 64
                if not 1 <= col <= cols:
                    continue
                val = "".join(x.text or "" for x in c.iter() if x.tag.endswith(("}v", "}t")))
                row[col - 1] = (c.get("t") or "n", val)
            el.clear()
            if any(v for _, v in row) and len(cells) < most:
                cells.append(row)
        need = {int(v) for r in cells for t, v in r if t == "s" and v.isdigit()}
        shared: dict[int, str] = {}
        strings = _member(z, "xl/sharedStrings.xml") if need else ""
        if strings:
            n = 0
            for tag, el in _xml(z, strings, lambda: n > max(need)):
                if tag == "si":
                    if n in need:
                        shared[n] = "".join(x.text or "" for x in el.iter() if x.tag.endswith("}t"))
                    n += 1
                    el.clear()

    def show(t: str, v: str) -> str:
        if t == "s":
            return shared.get(int(v), "") if v.isdigit() else ""
        if t == "b":
            return "да" if v == "1" else "нет"
        if t == "n" and re.fullmatch(r"-?\d+\.\d{3,}(E-?\d+)?", v or ""):
            return f"{float(v):.2f}"
        return v
    rows = [[show(t, v).strip()[:chars] for t, v in r] for r in cells]
    width = max((i + 1 for r in rows for i, c in enumerate(r) if c), default=0)
    return [r[:width] for r in rows]


def book(path: str) -> list[str]:
    """Книга: название и автор (.epub, .fb2)."""
    if path.lower().endswith(".epub"):
        with zipfile.ZipFile(path) as z:
            opf = next((n for n in z.namelist() if n.lower().endswith(".opf")), "")
            with z.open(opf) as f:
                raw = decode(f.read(100_000))
        found = [re.search(rf"<dc:{t}\b[^>]*>(.*?)</dc:{t}>", raw, re.S) for t in ("title", "creator")]
        return [re.sub(r"\s+", " ", html.unescape(m[1])).strip() for m in found if m]
    with open(path, "rb") as f:
        head = f.read(60_000)
    enc = re.search(rb'encoding="([\w-]+)"', head[:200])
    raw = head.decode(enc[1].decode() if enc else "utf-8", "replace")

    def one(tag: str) -> str:
        m = re.search(rf"<{tag}>(.*?)</{tag}>", raw, re.S)
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m[1]))).strip() if m else ""
    return [x for x in (one("book-title"), " ".join(x for x in (one("first-name"), one("last-name")) if x)) if x]


def torrent_name(path: str) -> str:
    """Что скачает торрент: имя из его описания."""
    with open(path, "rb") as f:
        raw = f.read(4 << 20)
    m = re.search(rb"4:name(\d{1,4}):", raw)
    return raw[m.end():m.end() + int(m[1])].decode("utf-8", "replace") if m else ""


# ------------------------------------------------------------------ списки: архив и папка
def zip_name(info: zipfile.ZipInfo) -> str:
    """Имя в архиве. Русские имена без пометки UTF-8 записаны в кодировке DOS, а zipfile читает их как cp437."""
    if info.flag_bits & 0x800 or info.filename.isascii():
        return info.filename
    try:
        return info.filename.encode("cp437").decode("cp866")
    except UnicodeError:
        return info.filename


def zip_list(path: str) -> dict:
    """Что в архиве ZIP, по верхним папкам. Если внутри одна папка, показываем уже её содержимое."""
    with zipfile.ZipFile(path) as z:
        infos = [(zip_name(i).replace("\\", "/"), i) for i in z.infolist()]
    files = [(n, i.file_size) for n, i in infos if not n.endswith("/")]
    top = {n.split("/", 1)[0] for n, _ in infos}
    root = ""
    if len(top) == 1 and any("/" in n for n, _ in files):
        root = next(iter(top)) + "/"
    got: dict[str, list] = {}
    for n, size in files:
        head, _, rest = n[len(root):].partition("/")
        rec = got.setdefault(head, [0, 0, bool(rest)])
        rec[0] += size
        rec[1] += 1
        rec[2] = rec[2] or bool(rest)
    rows = [{"name": k, "size": s, "files": c, "dir": d} for k, (s, c, d) in got.items()]
    rows.sort(key=lambda r: (not r["dir"], r["name"].lower()))
    return {"root": root.rstrip("/"), "list": rows[:LIST], "more": max(0, len(rows) - LIST), "files": len(files),
            "size": sum(s for _, s in files), "locked": any(i.flag_bits & 1 for _, i in infos)}


def folder_list(path: str) -> dict:
    """Что лежит прямо в папке: сначала папки, потом файлы."""
    rows = []
    with os.scandir(path) as it:
        for e in it:
            try:
                d = e.is_dir(follow_symlinks=False)
                rows.append({"name": e.name, "dir": d, "size": 0 if d else e.stat(follow_symlinks=False).st_size})
            except OSError:
                continue
    rows.sort(key=lambda r: (not r["dir"], r["name"].lower()))
    return {"list": rows[:LIST], "more": max(0, len(rows) - LIST)}


# ------------------------------------------------------------------ картинки
def pdf_page(path: str, dst: Path, side: int) -> tuple[int, int, int]:
    """Первая страница PDF (или .ai: внутри него PDF) картинкой. Ответ: ширина, высота, сколько страниц."""
    import pypdfium2 as pdfium
    with _PDF_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            pages = len(pdf)
            page = pdf[0]
            w, h = page.get_size()
            im = page.render(scale=min(side / max(w, h, 1), 4)).to_pil().convert("RGB")
            page.close()
        finally:
            pdf.close()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp.jpg")
    im.save(tmp, "JPEG", quality=88)
    os.replace(tmp, dst)
    return im.width, im.height, pages


def inner_picture(path: str) -> io.BytesIO | None:
    """Готовая картинка внутри файла (Krita, Procreate, Sketch, презентация)."""
    with zipfile.ZipFile(path) as z:
        by = {n.lower(): n for n in z.namelist()}
        for want in THUMBS:
            name = by.get(want)
            if name and z.getinfo(name).file_size <= THUMB_MAX:
                return io.BytesIO(z.read(name))
    return None


def font_sample(path: str, dst: Path) -> dict:
    """Образец шрифта: имя, алфавит и фраза. Есть ли в нём русские буквы, видно сразу."""
    from PIL import Image, ImageDraw, ImageFont

    data = Path(path).read_bytes()  # из памяти: открытый файл Windows не дала бы потом удалить

    def at(size):
        return ImageFont.truetype(io.BytesIO(data), size)
    f = at(40)

    def mask(ch):
        m = f.getmask(ch)
        return m.size, bytes(m)
    none = mask("\uffff")   # такого знака нет ни в одном шрифте: так выглядит «пустой квадратик»
    cyr = mask("Я") != none and mask("ж") != none
    name = " ".join(x for x in f.getname() if x)
    im = Image.new("RGB", (900, 520), "#fbfaf7")
    d = ImageDraw.Draw(im)
    text = (["АаБбВвГгДдЕеЖж", "Съешь ещё этих мягких", "французских булок"] if cyr
            else ["AaBbCcDdEeFfGg", "The quick brown fox", "jumps over the lazy dog"]) + ["0123456789 !?&"]
    y = 34
    for i, s in enumerate(text):
        size = 104 if i == 0 else 58
        while size > 14 and d.textlength(s, font=at(size)) > 830:
            size -= 4
        d.text((36, y), s, font=at(size), fill="#1d1a22")
        y += int(size * 1.32) + 10
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, "PNG")
    return {"w": im.width, "h": im.height, "name": name, "cyr": cyr}


def mosaic(paths: list[str], dst: Path, w: int = 900, h: int = 660) -> tuple[int, int]:
    """Четыре картинки из папки одной: по ней папку узнаёшь быстрее, чем по списку имён."""
    from PIL import Image, ImageOps
    cells = []
    for p in paths:
        try:
            with Image.open(p) as im:
                try:
                    im.draft("RGB", (w, h))
                except Exception:
                    pass
                cells.append(ImageOps.exif_transpose(im).convert("RGB"))
        except Exception:
            continue
        if len(cells) == 4:
            break
    if len(cells) < 2:
        return 0, 0
    gap, two = 8, len(cells) < 4
    size = ((w - gap) // 2, h if two else (h - gap) // 2)
    out = Image.new("RGB", (w, h), "#2a272c")
    for i, im in enumerate(cells[:2] if two else cells):
        out.paste(ImageOps.fit(im, size), ((i % 2) * (size[0] + gap), (i // 2) * (size[1] + gap)))
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.save(dst, "JPEG", quality=86)
    return w, h


def exe_icon(path: str):
    """Значок программы из самого .exe: таблицу ресурсов читаем сами, файл не запускается и не загружается."""
    from PIL import Image
    u16 = lambda b, o: struct.unpack_from("<H", b, o)[0]  # noqa: E731
    u32 = lambda b, o: struct.unpack_from("<I", b, o)[0]  # noqa: E731
    with open(path, "rb") as f:
        def at(pos: int, n: int) -> bytes:
            f.seek(pos)
            b = f.read(n)
            if len(b) < n:
                raise ValueError("файл короче, чем обещает заголовок")
            return b
        mz = at(0, 64)
        pe = u32(mz, 0x3C)
        head = at(pe, 24)
        if mz[:2] != b"MZ" or head[:4] != b"PE\0\0":
            return None
        opt = at(pe + 24, u16(head, 20))
        table = {0x10B: 96, 0x20B: 112}.get(u16(opt, 0), 0)
        if not table or len(opt) < table + 24:
            return None
        sections = [struct.unpack_from("<IIII", at(pe + 24 + len(opt) + 40 * i + 8, 16)) for i in range(min(u16(head, 6), 96))]

        def pos_of(rva: int) -> int:
            for vsize, va, rawsize, raw in sections:
                if va <= rva < va + max(vsize, rawsize):
                    return rva - va + raw
            raise ValueError("адрес вне файла")
        rva = u32(opt, table + 16)
        if not rva:
            return None
        base = pos_of(rva)

        def entries(off: int) -> list[tuple[int, int]]:
            h = at(base + off, 16)
            n = min(u16(h, 12) + u16(h, 14), 2000)
            raw = at(base + off + 16, 8 * n)
            return [(u32(raw, 8 * i), u32(raw, 8 * i + 4)) for i in range(n)]

        def data(off: int) -> bytes:
            for _ in range(4):  # имя, потом язык: берём первый
                if not off & 0x80000000:
                    break
                off = entries(off & 0x7FFFFFFF)[0][1]
            where, size = struct.unpack("<II", at(base + off, 8))
            return at(pos_of(where), min(size, 4 << 20))
        kinds = dict(entries(0))
        if 14 not in kinds or 3 not in kinds:
            return None
        group = data(entries(kinds[14] & 0x7FFFFFFF)[0][1])
        best = max((struct.unpack_from("<BBBBHHIH", group, 6 + 14 * i) for i in range(u16(group, 4))),
                   key=lambda e: (e[0] or 256, e[5]))
        icon = data(dict(entries(kinds[3] & 0x7FFFFFFF))[best[7]])
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", *best[:6], len(icon), 22) + icon
    return Image.open(io.BytesIO(ico)).convert("RGBA")


# ------------------------------------------------------------------ ярлыки
def lnk_target(path: str) -> str:
    """Куда ведёт ярлык .lnk. Пусто: ведёт не на файл (приложение из Store, раздел Параметров)."""
    with open(path, "rb") as f:
        b = f.read(65536)
    if len(b) < 76 or b[:4] != b"\x4c\0\0\0":
        return ""
    flags = struct.unpack_from("<I", b, 20)[0]
    pos = 76
    if flags & 1:
        pos += 2 + struct.unpack_from("<H", b, pos)[0]
    if not flags & 2:
        return ""
    size, head, has = struct.unpack_from("<III", b, pos)
    info = b[pos:pos + size]
    if not has & 1:
        return ""

    def text(off: int, wide: bool) -> str:
        if not off:
            return ""
        if wide:
            end = next((i for i in range(off, len(info) - 1, 2) if info[i:i + 2] == b"\0\0"), len(info))
            return info[off:end].decode("utf-16-le", "replace")
        return info[off:].split(b"\0", 1)[0].decode("mbcs" if os.name == "nt" else "cp1251", "replace")
    if head >= 0x24:
        full = text(struct.unpack_from("<I", info, 28)[0], True) + text(struct.unpack_from("<I", info, 32)[0], True)
        if full:
            return full
    return text(struct.unpack_from("<I", info, 16)[0], False) + text(struct.unpack_from("<I", info, 24)[0], False)


def url_target(path: str) -> str:
    """Адрес из ссылки .url."""
    m = re.search(r"(?im)^URL\s*=\s*(\S.*)$", read_text(path))
    return m[1].strip()[:300] if m else ""
