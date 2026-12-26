"""Что внутри папки и файла для нейросети (contents.py): обход, список, который сходится до последнего файла, ряды кадров,
служебные папки, пароли, тексты целиком и началом, лист с картинками, пределы, и чтение каждого вида файлов.

Файлы настоящие, собраны здесь же: PDF, документы, таблицы, книги, архивы, базы, рисунок Photoshop."""
import io
import os
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import contents as c  # noqa: E402
import dossier  # noqa: E402
import safety  # noqa: E402

T = Path(tempfile.gettempdir()) / "rep_contents_test"
shutil.rmtree(T, ignore_errors=True)
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


# ------------------------------------------------------------------ заготовки
DAY, NOW = 86400, time.time()


def put(path, data=b"x", days=30):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    os.utime(path, (NOW - days * DAY, NOW - days * DAY))
    return str(path)


def zipped(files) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def picture(color, size=(300, 200), fmt="PNG", **kw) -> bytes:
    b = io.BytesIO()
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).ellipse((10, 10, size[0] // 2, size[1] // 2), fill="white")
    im.save(b, fmt, **kw)
    return b.getvalue()


def make_docx(*paras) -> bytes:
    return zipped({"word/document.xml": '<w:document xmlns:w="w"><w:body>' + "".join(f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in paras)
                   + "</w:body></w:document>"})


def make_xlsx(**sheets) -> bytes:
    """Листы нарочно лежат в файлах не по порядку: порядок задаёт только оглавление книги."""
    n, files = len(sheets), {}
    files["xl/workbook.xml"] = '<workbook xmlns:r="r"><sheets>' + "".join(
        f'<sheet name="{x}" sheetId="{i}" r:id="rId{i}"/>' for i, x in enumerate(sheets, 1)) + "</sheets></workbook>"
    files["xl/_rels/workbook.xml.rels"] = "<Relationships>" + "".join(
        f'<Relationship Id="rId{i}" Target="worksheets/sheet{n + 1 - i}.xml"/>' for i in range(1, n + 1)) + "</Relationships>"
    for i, rows in enumerate(sheets.values(), 1):
        files[f"xl/worksheets/sheet{n + 1 - i}.xml"] = (
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(
                "<row>" + "".join(f'<c r="{chr(65 + k)}{r}" t="inlineStr"><is><t>{v}</t></is></c>' for k, v in enumerate(row)) + "</row>"
                for r, row in enumerate(rows, 1)) + "</sheetData></worksheet>")
    return zipped(files)


def make_pdf(*pages) -> bytes:
    objs, kids = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"], []
    for t in pages:
        body = "BT /F1 14 Tf 60 780 Td " + " ".join(f"({x}) Tj 0 -18 Td" for x in t.split("\n")) + " ET"
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs)} 0 R >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    return out + f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010} 00000 n \n".encode() for o in at) \
        + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF".encode()


def make_psd(size=(120, 80), names=("Фон", "Кот")) -> bytes:
    """Рисунок Photoshop: пустые слои с русскими именами и сплошной цвет."""
    w, h = size
    recs = b""
    for n in names:
        raw = n.encode("cp1251")
        name = bytes([len(raw)]) + raw
        name += b"\0" * (-len(name) % 4)
        extra = struct.pack(">II", 0, 0) + name
        recs += struct.pack(">iiiiH", 0, 0, 0, 0, 3) + b"".join(struct.pack(">hI", k, 2) for k in range(3)) + b"8BIMnorm" + bytes([255, 0, 0, 0]) \
            + struct.pack(">I", len(extra)) + extra
    info = struct.pack(">h", len(names)) + recs + b"\0\0" * 3 * len(names)
    info += b"\0" * (len(info) % 2)
    layers = struct.pack(">I", len(info)) + info + struct.pack(">I", 0)
    return (b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, h, w, 8, 3) + struct.pack(">II", 0, 0) + struct.pack(">I", len(layers)) + layers
            + struct.pack(">H", 0) + bytes([200]) * (w * h) + bytes([60]) * (w * h) + bytes([90]) * (w * h))


def by_name(o):
    return {p["rel"]: p for p in o["pieces"]}


# ------------------------------------------------------------------ личное
yes = ["Пароли/почта.txt", "пароль от вайфая.docx", "key.pem", "id_rsa", ".env", "prod.env", "паспорт скан.jpg", "Cookies", "Login Data",
       "Кошелёк/a.txt", "my_secret.txt", "seed phrase.txt", "база.kdbx", "СНИЛС мама.pdf", "ИНН.pdf"]
no = ["readme.txt", "Инновации.docx", "ключевая сцена.psd", "Договор.docx", "environment.md", "токены персонажей.png", "wallpaper.jpg", "Ключи от моря/глава.md"]
check("passwords, keys and personal papers are known by the name of the file or of its folder", all(map(c.secret, yes)) and not any(map(c.secret, no)),
      ([x for x in yes if not c.secret(x)], [x for x in no if c.secret(x)]))
said = ('Сервер: password = hunter2secret\nпароль: qwerty123\n{"api_key": "abcd1234efgh"}\nAuthorization: Bearer abcdef.ghijk\nsk-abcdefghijklmnopqrstuv\n'
        "ftp://anna:tajna@site.example/x\nghp_" + "a" * 30 + "\n-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\nконец")
hid = c.mask(said)
check("passwords inside ordinary texts are closed with stars", not any(x in hid for x in ("hunter2", "qwerty", "abcd1234", "abcdef.", "sk-abc", "tajna", "ghp_a", "MIIabc"))
      and hid.count("***") >= 8 and "ftp://***@site.example/x" in hid and hid.endswith("конец"), hid)
plain = "Мы забыли пароль и пошли гулять. Токен стоит 5 монет. https://krita.org/ru/ password"
check("ordinary words stay as they are", c.mask(plain) == plain, c.mask(plain))
check("half of a symbol and control characters do not break the request", c.clean("a\ud83dб\x07\0в\n") == "a\ufffdбв\n")

# ------------------------------------------------------------------ обход и список
S = T / "Маленькая"
put(S / "readme.txt", "Проект «Кот»", 3)
put(S / "Эскизы" / "кот.png", picture("#aa5500"), 9)
put(S / "Эскизы" / "старые" / "лиса.png", picture("#0055aa"), 90)
put(S / "a" / "b" / "c" / "note.md", "не забыть звук", 5)
(S / "Пустая").mkdir()
try:
    os.symlink(SRC, S / "ссылка наружу")
except OSError:     # Windows без режима разработчика ссылки создавать не даёт
    pass
linked = (S / "ссылка наружу").is_symlink()
w = c.walk(str(S))
text, named = c.tree(w.top)
check("a small folder: everything by name, with size and date", named == 4 and all(x in text for x in ("readme.txt · 23 Б · ", "кот.png", "лиса.png", "note.md"))
      and time.strftime("%d.%m.%Y", time.localtime(NOW - 3 * DAY)) in text, text)
check("a chain of single folders is one line, an empty one is named", "a/b/c/ (1 файл" in text and "Пустая/ … пусто" in text, text)
check("links to other places are counted, but not followed", w.links == linked and "tutor.py" not in text and w.top.count == 4
      and any("Ссылок на другие места: 1" in x for x in c.facts(str(S), w)) == linked)

B = T / "Большая"
for i in range(1, 241):
    put(B / "Рендер" / f"frame_{i:04}.png", b"0" * 900, i % 40)
for i in range(700):
    put(B / "tool" / "node_modules" / "lib" / f"m{i % 7}" / f"файл{i}x.js", b"1")
for i in range(130):
    put(B / "Заметки" / (chr(1072 + i % 32) * 3 + chr(1072 + i // 32) + ".md"), "мысль " * 40, i)
put(B / "Заметки" / "readme про всё.md", "главное тут", 400)
for i in range(90):
    put(B / f"Клиент {chr(65 + i % 26)}{chr(65 + i // 26)}" / "договор.docx", make_docx("Договор"), i)
put(B / "видео.mp4", b"\0\0\0\x20ftypisom" + b"0" * 90_000, 2)
w = c.walk(str(B))
text, named = c.tree(w.top)


def counted(text):  # сколько файлов спрятано в свёрнутых строках: «… 700 файлов», «… и ещё 114 файлов», «… и ещё 20 папок, в них 20 файлов»
    return sum(int(re.sub(r"\D", "", n)) for n in re.findall(r"… (?:и ещё )?(?:[\d ]+ пап\w+, в них )?([\d ]+) файл", text))


total = 240 + 700 + 131 + 90 + 1
check("a big one: not longer than allowed, and not a single file is lost", len(text) <= c.TREE_CHARS + 1500 and w.top.count == total and named + counted(text) == total,
      (len(text), named, counted(text), total))
check("frames of one shot are one line", "frame_0001.png … frame_0240.png · 240 файлов подряд" in text, text[:600])
check("service folders stay closed, but it is said what is there", re.search(r"tool/node_modules/lib/ … 700 файлов", text) and "файл1x.js" not in text, text[-900:])
check("the telling file is on the list, however many there are around", "readme про всё.md" in text)
tight, named2 = c.tree(w.top, 1500)
check("little space: shorter, and still nothing is lost", len(tight) < 2600 and named2 + counted(tight) == total, (len(tight), named2, counted(tight), total))
f = "\n".join(c.facts(str(B), w))
check("the main thing in a few lines", f"Всего внутри: {c.spaced(total)} файл" in f and "картинки 240" in f and "Самые большие: видео.mp4" in f and "Последнее изменение: " in f, f)

cut = c.walk(str(B), limit=300)
check("a huge folder: the top is read, and it is said that the view is not full", not cut.full and cut.top.dirs and "Обзор неполный" in "\n".join(c.facts(str(B), cut))
      and "не прочитана" in c.tree(cut.top)[0])
real_scan = os.scandir
os.scandir = lambda p: (_ for _ in ()).throw(PermissionError(13, "нет")) if str(p).endswith("Рендер") else real_scan(p)
shut = c.walk(str(B))
os.scandir = real_scan
check("a folder Windows does not let into is not a crash", shut.closed == 1 and shut.top.count == total - 240 and "Рендер/ … не прочитана" in c.tree(shut.top)[0])
check("an empty folder", c.facts(str(S / "Пустая"), c.walk(str(S / "Пустая"))) == ["Внутри нет ни одного файла."])

# ------------------------------------------------------------------ обзор с содержимым
O = T / "Проект"
put(O / "readme.txt", "Анимация «Кот и море».\npassword: hunter2secret\n", 2)
put(O / "Документы" / "Договор.docx", make_docx("Договор № 17", "Сдать до 1 марта."), 4)
put(O / "Документы" / "дневник.md", "# Дневник\n" + "\n".join(f"День {i}: рисовала море и чаек над ним." for i in range(900)), 5)
put(O / "Пароли" / "почта.txt", "mail 12345 tajna", 6)
put(O / "закрыто" / "ключ внутри.txt", "этого не показывать", 7)
put(O / "паспорт.png", picture("red"), 8)
put(O / "битая.png", b"\x89PNG oops" * 90, 8)
for i in range(60):
    put(O / "Кадры" / f"кадр {i}.png", picture((i * 4, 90, 160)), 9)
for i in range(3):
    put(O / "Эскизы" / f"эскиз {i}.jpg", picture((20, i * 80, 200), (900, 500), "JPEG"), 10)
o = c.overview(str(O), True, avoid=lambda p: "закрыто" in p)
p, st = by_name(o), o["stats"]
long = os.path.join("Документы", "дневник.md")
check("contents: short texts whole, long ones only the beginning, and it is said which is which", p["readme.txt"]["whole"] and not p[long]["whole"]
      and len(p[long]["text"]) > 2500 and p[os.path.join("Документы", "Договор.docx")]["text"] == "Договор № 17\nСдать до 1 марта.", {k: (len(v["text"]), v["whole"]) for k, v in p.items()})
check("contents: a password in the text is closed", "hunter2" not in p["readme.txt"]["text"] and "***" in p["readme.txt"]["text"])
seen = c.overview_text(o)
check("contents: personal files and forbidden places are only names", "почта.txt" in seen and "tajna" not in seen and "этого не показывать" not in seen
      and st["secret"] == 2 and "Похоже на пароли, ключи или личные документы: 2 файла" in seen, st)
check("pictures: one sheet from all the folders, a broken one is skipped", st["pictures"] == c.SHEET - 1 and st["all_pictures"] == 64 and "паспорт.png" not in o["pictures"]
      and "битая.png" not in o["pictures"] and sum(x.startswith("Эскизы") for x in o["pictures"]) == 3 and o["sheet"].width == c.SHEET_SIDE and o["sheet"].height < 1300, (st, o["pictures"]))
check("the text says what is on the sheet and in what order", f"лист с маленькими копиями картинок, {st['pictures']} из 64: 1: " in seen and "целиком]" in seen and "только начало]" in seen)
bare = c.overview(str(O), False)
check("without permission: the list only", not bare["pieces"] and bare["sheet"] is None and "Сдать до" not in c.overview_text(bare) and "Договор.docx" in c.overview_text(bare)
      and not bare["stats"]["content"])
short = c.overview_text(o, 2500)
check("several folders at once: each takes its share", len(short) < 3600 and "readme.txt" in short and len(short) < len(seen) / 2, (len(short), len(seen)))
N = T / "Сто заметок"
for i in range(100):
    put(N / f"{chr(1072 + i % 32)}{chr(1072 + i // 32)}.txt", f"заметка {i}: " + "слово " * 500, i)
put(N / "Отчёт" / "итог.txt", "итоговый отчёт", 50)
o = c.overview(str(N), True)
check("a hundred notes in one folder do not push out the other folder", os.path.join("Отчёт", "итог.txt") in by_name(o) and len(o["pieces"]) == 7
      and sum(len(x["text"]) for x in o["pieces"]) <= c.PIECES_CHARS + 20, [(x["rel"], len(x["text"])) for x in o["pieces"]])
one = c.overview(os.path.dirname(put(T / "Один" / "письмо.txt", "Мама, привет! " + "Приедем в субботу. " * 90)), True)
check("the only document in the folder goes whole, even if it is one long line", one["pieces"][0]["whole"] and one["pieces"][0]["text"].endswith("субботу."))

# ------------------------------------------------------------------ каждый вид файла
F = T / "files"


def read(name, data, **kw):
    return c.read(put(F / name, data), **kw)


r = read("договор.docx", make_docx("Договор № 5", "Второй абзац"))
check(".docx", r["text"] == "Договор № 5\nВторой абзац" and r["type"] == "Документ Word" and not r["pictures"] and r["note"].startswith("Изменён "), r)
r = read("смета.xlsx", make_xlsx(Работа=[["Этап", "Сумма"], ["Эскизы", "6000"]], Расходы=[["Кисти", "900"]], Пусто=[]))
check(".xlsx: every sheet, in the order of the book", r["text"] == "Лист «Работа»\nЭтап | Сумма\nЭскизы | 6000\n\nЛист «Расходы»\nКисти | 900\n\nЛист «Пусто»: пусто", r["text"])
r = read("длинная.csv", "Что;Сколько\n" + "\n".join(f"кисть {i};{i}" for i in range(9000)))
check("a long table: the beginning, and it is said that there is more", r["text"].count("\n") == c.ROWS and r["text"].endswith(c.CUT + "дальше ещё строки]"), (r["text"].count("\n"), r["text"][-90:]))
r = read("широкая.csv", "Имя;Рассказ\n" + "\n".join(f"{i};" + "слово " * 40 for i in range(900)))
check("a table that does not fit: said in the note", c.READ_CHARS - 9 < len(r["text"]) <= c.READ_CHARS and "показана часть" in r["note"], (len(r["text"]), r["note"]))
r = read("ansi.txt", "Привет из старой программы\r\nпароль: qwerty123".encode("cp1251"))
check("a text in the old Windows encoding, the password is closed", r["text"] == "Привет из старой программы\nпароль: ***", r["text"])
r = read("журнал.log", "\n".join(f"{i} строка журнала" for i in range(60_000)))
check("a very long text: the beginning, the end, and how much there is", r["text"].startswith("0 строка") and r["text"].endswith("59999 строка журнала")
      and "пропущена середина" in r["text"] and len(r["text"]) <= c.READ_CHARS + 100 and "показана часть" in r["note"], (len(r["text"]), r["note"]))
r = read("письмо.rtf", rb"{\rtf1\ansi\ansicpg1251{\fonttbl{\f0 Times;}}\f0 \'cf\'f0\'e8\'e2\'e5\'f2, \u1084?\u1080?\u1088?!\par Second line}")
check(".rtf", r["text"] == "Привет, мир!\nSecond line", r["text"])
words = "\n".join(f"line {i} of the page with several words" for i in range(20))
r = read("текст.pdf", make_pdf(words, "Second page"))
check("PDF with a text: the text by pages and the first page as a picture", "[Страница 2]\nSecond page" in r["text"] and len(r["pictures"]) == 1 and max(r["pictures"][0][0].size) == 1500
      and "картинкой приложена только первая" in r["note"], (r["note"], len(r["pictures"])))
pages = [Image.new("RGB", (300, 420), (i * 30, 90, 90)) for i in range(6)]
b = io.BytesIO()
pages[0].save(b, "PDF", save_all=True, append_images=pages[1:])
r = read("скан.pdf", b.getvalue())
check("a scanned PDF: several pages as pictures", not r["text"] and len(r["pictures"]) == c.PDF_PICTURES and "Страниц: 6, картинкой приложены первые 4." in r["note"], r["note"])
check("…or fewer, when many files are sent at once", len(c.read(str(F / "скан.pdf"), most=1)["pictures"]) == 1)
para = "Лис бежал по снегу и думал о море. " * 20
r = read("книга.fb2", '<?xml version="1.0"?><description><author><first-name>Анна</first-name><last-name>К.</last-name></author>'
         f"<book-title>Лис</book-title></description><body><p>{para}</p></body>")
check("a book: title, author, whole paragraphs", r["text"].startswith("Лис, Анна К.") and para.strip() in r["text"], r["text"][:200])
part = "<html><head><title>x</title></head><body><h1>{}</h1><p>{}</p></body></html>".format
opf = ('<package><metadata><dc:title>Дорога</dc:title><dc:creator>Анна К.</dc:creator></metadata><manifest><item id="two" href="a%20b.xhtml"/>'
       '<item href="z.xhtml" id="one"/></manifest><spine><itemref idref="one"/><itemref linear="yes" idref="two"/></spine></package>')
files = {"OEBPS/a b.xhtml": part("Глава 2", "Конец пути"), "OEBPS/z.xhtml": part("Глава 1", "Начало пути")}
r, r2 = read("книга.epub", zipped(files | {"OEBPS/content.opf": opf})), read("без описания.epub", zipped(files))
check(".epub: pages in the order of the book, not of the file names", r["text"] == "Дорога, Анна К.\n\nГлава 1\nНачало пути\nГлава 2\nКонец пути", r["text"])
check(".epub without its description is read too", r2["text"] == "Глава 2\nКонец пути\nГлава 1\nНачало пути", r2["text"])
r = read("доклад.pptx", zipped({f"ppt/slides/slide{i}.xml": f'<p xmlns:a="a"><a:t>{t}</a:t></p>' for i, t in ((10, "Планы"), (2, "Итоги"))}))
check(".pptx: slides in their order", r["text"] == "Слайдов: 2\nСлайд 1: Итоги\nСлайд 2: Планы", r["text"])
r = read("набор.zip", zipped({f"pack/tile_{i:03}.png": b"1" * 9 for i in range(30)} | {"pack/readme.txt": "привет"}))
check("an archive: its list, without unpacking", "31 файл" in r["text"] and "tile_000.png … tile_029.png" in r["text"] and "привет" not in r["text"], r["text"])
db = sqlite3.connect(F / "app.db")
db.execute("create table songs(id, title)")
db.executemany("insert into songs values(?,?)", [(i, "песня") for i in range(22)])
db.commit()
db.close()
r = c.read(str(F / "app.db"))
check("a database: tables and columns, not the data", r["text"] == "Таблиц: 1\nsongs: id, title (22 строки)", r["text"])
r = read("что-то.xyz", b"\1\2\0\3" * 200 + b"UnityPlayer.dll version 2021" + b"\0" * 40 + "Сохранение игры Ведьмак".encode("utf-16-le") + b"\0" * 9)
check("an unknown file: the words inside it", "UnityPlayer.dll version 2021" in r["text"] and "Сохранение игры Ведьмак" in r["text"], r["text"])
r = read("заявление.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 500 + "Заявление о приёме на работу".encode("cp1251") + b"\0" * 99)
check("an old Word document: its words too", "старый документ Office" in r["text"] and "Заявление о приёме на работу" in r["text"], r["text"])
r = read("страница.url", "[InternetShortcut]\nURL=https://example.org/a\n")
check("a link: where it leads", r["text"] == "Ссылка на сайт: https://example.org/a", r["text"])
dossier.version_info = lambda p: {"product": "Krita", "version": "5.2.2", "company": "Krita Foundation"} if "krita" in p else {}
dossier.signatures = lambda ps, t=0: {ps[0]: {"status": "Valid", "signer": "Krita Foundation"}}
r = read("krita.exe", b"MZ" + b"0" * 900)
check("a program: what it says about itself, it is not started", r["text"].split("\n") == ["Программа: Krita", "Производитель: Krita Foundation", "Версия: 5.2.2",
      "Цифровая подпись: действительна, Krita Foundation"], r["text"])
r = read("кот.jpg", picture("#c0392b", (4000, 3000), "JPEG"))
check("a picture goes as a picture, not bigger than needed", not r["text"] and max(r["pictures"][0][0].size) == 1568 and r["pictures"][0][1] == "«кот.jpg»", r)
fr = [Image.new("RGB", (160, 120), (i * 10, 80, 200 - i * 8)) for i in range(20)]
b = io.BytesIO()
fr[0].save(b, "GIF", save_all=True, append_images=fr[1:], duration=50)
r = read("прыжок.gif", b.getvalue())
check("an animation: the frames in a row, how many and how long", "Это анимация: 20 кадров, 1,0 с" in r["note"] and r["pictures"][0][0].width == c.SHEET_SIDE, r["note"])
r = read("кот.psd", make_psd())
check("a Photoshop drawing: the picture and the names of its layers", r["pictures"][0][0].size == (120, 80) and "Слоёв: 2. Фон, Кот" in r["note"], (r["note"], r["pictures"]))
r = read("шрифт.ttf", (SRC / "ui" / "fonts" / "Nunito.ttf").read_bytes())
check("a font: a sample", "Nunito" in r["pictures"][0][1] and not r["text"], r)
r = read("мультик.mp4", b"\0\0\0\x20ftypisom" + b"0" * 900)
check("a video: it is honestly said that the model will not see it", "Видео нейросети не передаётся" in r["note"] and not r["text"] and not r["pictures"], r)
r = read("ключ.pem", "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----")
check("something personal attached by hand: a warning, and the key itself is closed", r["warn"] and "abc" not in r["text"], r)
check("an empty, a broken and a missing file", read("пусто.txt", b"")["note"] == "Файл пустой." and "не вышло" in read("битый.docx", b"PK\3\4oops")["note"]
      and "не прочитался" in c.read(str(F / "нет.txt"))["error"])
real_stat = os.stat


class Cloud:  # файл OneDrive, которого на диске нет: чтение начало бы его скачивать
    st_size, st_mtime, st_mode, st_file_attributes = 900, NOW, 0o100644, safety.CLOUD_ONLY_ATTRS


put(F / "облако.docx")
os.stat = lambda p, *a, **k: Cloud if str(p).endswith("облако.docx") else real_stat(p, *a, **k)
r = c.read(str(F / "облако.docx"))
os.stat = real_stat
check("a file that lives only in the cloud is not downloaded", "только в облаке" in r.get("error", ""), r)
r = c.read(str(O), avoid=lambda p: "закрыто" in p)
check("a folder can be attached too", r["type"] == "Папка" and "Всего внутри" in r["text"] and r["pictures"] and "этого не показывать" not in r["text"], (r["type"], r["text"][:200]))
print("\nfails:", fails)
sys.exit(1 if fails else 0)
