"""Свайпалка для файлов, внутренняя часть: что показывать и что пропускать, почему файл не нужен (копии, лишние
установщики, распакованные архивы…), порядки, что внутри файла (PDF, .ai, документы, таблицы, архивы, шрифты, значок
программы, ярлыки), память о решённом, и всё это через tutor.Api."""
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_swipe_files_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK / "app", ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "pomodoro.json", "*.log",
                                                                  ".git", ".venv", "models", "tests", "swipe"))
sys.path.insert(0, str(WORK / "app"))
import dossier  # noqa: E402
import filepeek as fp  # noqa: E402
import safety  # noqa: E402
import swipe  # noqa: E402
import swipe_files as sf  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


# ------------------------------------------------------------------ заготовки: настоящие файлы, собранные здесь же
DAY, NOW = 86400, time.time()


def put(path, data=b"x", days=30):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    os.utime(path, (NOW - days * DAY, NOW - days * DAY))
    return path


def zipped(files) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def picture(color, size=(300, 200), fmt="PNG", **kw) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, fmt, **kw)
    return b.getvalue()


def make_exe(icon: bytes) -> bytes:
    """Крошечный .exe с одним значком: заголовки и таблица ресурсов, как у настоящего."""
    def directory(rows):
        return struct.pack("<IIHHHH", 0, 0, 0, 0, 0, len(rows)) + b"".join(struct.pack("<II", i, o) for i, o in rows)
    sub, rva = 0x80000000, 0x1000
    group = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHIH", 64, 64, 0, 0, 1, 32, len(icon), 7)
    # корень 32 байта, потом по два уровня на значок (3) и группу (14), потом адреса данных, потом сами данные
    tree = directory([(3, sub | 32), (14, sub | 80)]) + directory([(7, sub | 56)]) + directory([(1033, 128)]) \
        + directory([(1, sub | 104)]) + directory([(1033, 144)]) \
        + struct.pack("<IIII", rva + 160, len(icon), 0, 0) + struct.pack("<IIII", rva + 160 + len(icon), len(group), 0, 0)
    res = tree + icon + group
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<II", opt, 112 + 16, rva, len(res))
    pe = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, len(opt), 0x22) + bytes(opt) \
        + b".rsrc\0\0\0" + struct.pack("<IIII", len(res), rva, len(res), 0x200) + b"\0" * 16
    head = bytearray(64)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 64)
    return (bytes(head) + pe).ljust(0x200, b"\0") + res


def make_lnk(target: str) -> bytes:
    """Ярлык с путём в Юникоде и списком идентификаторов перед ним."""
    wide = (target + "\0").encode("utf-16-le")
    info = struct.pack("<IIIIIIIII", 0x24 + 1 + len(wide) + 2, 0x24, 1, 0, 0x24, 0, 0x24, 0x25, 0x25 + len(wide)) + b"\0" + wide + b"\0\0"
    return b"\x4c\0\0\0" + b"\0" * 16 + struct.pack("<I", 0x83) + b"\0" * 52 + struct.pack("<H", 6) + b"\x04\0ab\0\0" + info


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
X = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
DOCX = zipped({"[Content_Types].xml": "<x/>", "word/document.xml": f"<w:document {W}><w:body><w:p><w:r><w:t>Договор</w:t></w:r><w:r><w:tab/>"
               "<w:t>№ 5</w:t></w:r></w:p><w:p/><w:p><w:r><w:t>Второй абзац</w:t></w:r></w:p></w:body></w:document>"})
XLSX = zipped({"xl/worksheets/sheet1.xml": f'<worksheet {X}><sheetData><row r="1"><c r="A1" t="s"><v>1</v></c><c r="C1" t="s"><v>0</v></c></row>'
               '<row r="2"><c r="A2"><v>3.14159265</v></c><c r="B2" t="inlineStr"><is><t>сразу</t></is></c><c r="C2" t="b"><v>1</v></c></row>'
               "</sheetData></worksheet>",
               "xl/sharedStrings.xml": f"<sst {X}><si><t>Сумма</t></si><si><r><t>Ф</t></r><r><t>ИО</t></r></si></sst>"})
sheet = Image.new("RGB", (400, 560), "white")
ImageDraw.Draw(sheet).rectangle((50, 50, 350, 200), fill="#c0392b")
b = io.BytesIO()
sheet.save(b, "PDF", save_all=True, append_images=[sheet, sheet])
PDF = b.getvalue()
FONT = (SRC / "ui" / "fonts" / "Nunito.ttf").read_bytes()

# ------------------------------------------------------------------ что внутри файла
T = WORK / "peek"
w, h, pages = fp.pdf_page(str(put(T / "a.pdf", PDF)), T / "a.jpg", 1600)
px = Image.open(T / "a.jpg").getpixel((w // 2, h // 4))
check("PDF: the first page as a picture, and how many pages", pages == 3 and max(w, h) == 1600 and px[0] > 170 and px[1] < 80, (w, h, pages, px))
check(".ai: there is a PDF inside", fp.pdf_page(str(put(T / "b.ai", PDF)), T / "b.jpg", 600)[1] == 600)
check(".docx: paragraphs, tabs, no empty lines", fp.office_text(str(put(T / "w.docx", DOCX))).split("\n") == ["Договор № 5", "Второй абзац"])
odt = zipped({"content.xml": '<o xmlns:t="urn:x"><t:h>Глава</t:h><t:p>Текст <t:span>внутри</t:span></t:p></o>'})
check(".odt too", fp.office_text(str(put(T / "o.odt", odt))) == "Глава\nТекст внутри")
check(".xlsx: shared, inline, yes/no, long numbers", fp.table_rows(str(put(T / "t.xlsx", XLSX))) == [["ФИО", "", "Сумма"], ["3.14", "сразу", "да"]],
      fp.table_rows(str(T / "t.xlsx")))
check(".csv in the Windows encoding, with semicolons", fp.table_rows(str(put(T / "c.csv", "Имя;Сумма\nАнна;10,5\n".encode("cp1251"))))
      == [["Имя", "Сумма"], ["Анна", "10,5"]])
check("text: UTF-8 cut in the middle of a letter, UTF-16, cp1251, not a text", [fp.decode("Привет".encode()[:-1]), fp.decode("Привет".encode("utf-16")),
      fp.decode("Привет".encode("cp1251")), fp.decode(b"\x7fELF\0\0")] == ["Приве", "Привет", "Привет", ""])
check("text on the card: no control characters, no double gaps, long lines cut", fp.lines("a\x07b\r\n\r\n\r\n\r\nc" + "d" * 500) ==
      ["ab", "", "c" + "d" * (fp.LINE_CHARS - 1) + "…"])
page = "<html><head><title>Мой &amp; рецепт</title></head><body><script>alert(1)</script><h1>Пирог</h1><p>Мука, <b>яйца</b></p></body></html>"
check("a saved web page: title and text, no scripts", fp.lines(fp.web_text(str(put(T / "p.html", page)))) == ["Мой & рецепт", "", "Пирог", "Мука, яйца"])
dos = zipped({"AAAAA/BBBBBBBB.abr": b"123", "AAAAA/CCCCC/D.png": b"45"})  # имена в кодировке DOS, как пишет старый архиватор
for a, z in (("AAAAA", "Кисти"), ("BBBBBBBB", "акварель"), ("CCCCC", "маски")):
    dos = dos.replace(a.encode(), z.encode("cp866"))
z = fp.zip_list(str(put(T / "r.zip", dos)))
check("ZIP: Russian DOS names, one common folder is opened", z["root"] == "Кисти" and [(r["name"], r["dir"], r["files"]) for r in z["list"]]
      == [("маски", True, 1), ("акварель.abr", False, 1)] and z["files"] == 2 and z["size"] == 5, z)
many = fp.zip_list(str(put(T / "m.zip", zipped({f"{i:03}.txt": b"1" for i in range(40)}))))
check("ZIP: a long list is short on the card", len(many["list"]) == fp.LIST and many["more"] == 40 - fp.LIST and not many["root"])
icon = fp.exe_icon(str(put(T / "p.exe", make_exe(picture("#00aa55", (64, 64))))))
check("program: its icon from the file itself", icon.size == (64, 64) and icon.getpixel((5, 5))[:3] == (0, 170, 85))
check("not a program, or a broken one: no icon and no crash", fp.exe_icon(str(put(T / "n.exe", b"MZ" + b"\0" * 600))) is None)
f = fp.font_sample(str(put(T / "n.ttf", FONT)), T / "n.png")
check("font: a sample, its name, there are Russian letters", f["cyr"] and "Nunito" in f["name"] and Image.open(T / "n.png").size == (f["w"], f["h"]), f)
check("shortcut: where it leads", fp.lnk_target(str(put(T / "s.lnk", make_lnk("C:\\Игры\\Кот.exe")))) == "C:\\Игры\\Кот.exe", fp.lnk_target(str(T / "s.lnk")))
check("link to a site, torrent, book", fp.url_target(str(put(T / "s.url", "[InternetShortcut]\r\nURL=https://krita.org/\r\n"))) == "https://krita.org/"
      and fp.torrent_name(str(put(T / "s.torrent", b"d4:infod6:lengthi5e4:name" + str(len("Фильм".encode())).encode() + b":" + "Фильм".encode() + b"ee"))) == "Фильм"
      and fp.book(str(put(T / "s.fb2", '<?xml version="1.0" encoding="windows-1251"?><author><first-name>Анна</first-name><last-name>К.</last-name></author>'
                          "<book-title>Лис</book-title>".encode("cp1251")))) == ["Лис", "Анна К."])
kra = zipped({"mimetype": "application/x-krita", "preview.png": picture("red", (90, 60)), "mergedimage.png": picture("blue", (900, 600))})
check("a drawing with a ready picture inside: the big one is taken", Image.open(fp.inner_picture(str(put(T / "k.kra", kra)))).size == (900, 600))

# ------------------------------------------------------------------ «Загрузки»: что показывать
HOME = WORK / "home"
DL = HOME / "Downloads"
same = picture("#334455", (800, 600), "JPEG")
put(DL / "кот.jpg", same, 20)
put(DL / "кот (1).jpg", same, 18)
put(DL / "кот — копия.jpg", same, 25)
edge = b"A" * sf.HASH_EDGE + b"1" * 5000 + b"Z" * sf.HASH_EDGE
put(DL / "a.bin", edge)
put(DL / "b.bin", edge.replace(b"1" * 5000, b"2" * 5000))  # начало и конец те же, середина другая
put(DL / "krita-5.2.2-setup.exe", make_exe(picture("#00aa55", (64, 64))), 400)
put(DL / "obs-installer.exe", b"MZ other")
put(DL / "launcher.exe", b"MZ launcher!")
pack = {"Кисти/мокрая.abr": b"12345", "Кисти/сухая.abr": b"123"}
put(DL / "Кисти.zip", zipped(pack))
for n, d in pack.items():
    put(DL / n, d)
put(DL / "Шрифты.zip", zipped({"a.ttf": b"12345"}))
put(DL / "Шрифты" / "a.ttf", b"123")  # распакован, но файл другого размера: это уже не то же самое
put(DL / "Уроки.rar", b"Rar!")
put(DL / "Уроки" / "1.txt", b"1")
put(DL / "Неподтверждённый 1.crdownload", b"123", 5)
put(DL / "сейчас качается.crdownload", b"123", 0)
put(DL / "пустой.txt", b"", 3)
put(DL / "нет такой.lnk", make_lnk("/nowhere/app.exe"))
put(DL / "есть.lnk", make_lnk(str(SRC / "README.md")))
put(DL / "счёт.pdf", PDF, 100)
put(DL / "лого.ai", PDF + b"\n%ai", 7)
put(DL / "смета.xlsx", XLSX)
put(DL / "обработка.epf", b"1c")
put(DL / "desktop.ini", b"x")
put(DL / ".скрытый", b"x")
put(DL / "~$договор.docx", b"x")
put(DL / "refs" / "1.png", picture("red"))
put(DL / "refs" / "2.png", picture("blue"))
put(DL / "refs" / "вложено" / "3.png", picture("green"))
put(DL / "Portable" / "app.exe", b"MZ")
put(DL / "Portable" / "a.dll", b"1")
put(DL / "Portable" / "b.dll", b"1")
put(DL / "Пустая" / "x", b"").unlink()
put(DL / "Репетитор" / "tutor.py", b"x")
put(DL / "С базой" / "вложено" / "db.1cd", b"x")
os.symlink(SRC, DL / "ссылка")
zones = safety.Zones(roots=["/"], system_root="/", windows=["/usr", "/etc"], programs=["/opt"], program_data=["/srv"], users=str(WORK), profile=str(HOME),
                     containers=[str(HOME), str(DL), str(HOME / "Documents")], own=[str(DL / "Репетитор")], quarantine_home=str(WORK / "q"))
cleaner = safety.Cleaner(zones, WORK / "log.jsonl", safety.DevBackend())
guard = sf.Guard(cleaner)
items, skipped = sf.scan(str(DL), "whole", guard)
kinds = {i["name"]: i["kind"] for i in items}
check("hidden, service, links, 1C bases and what is being downloaded are not shown", skipped == 2 and not {
      "desktop.ini", ".скрытый", "~$договор.docx", "обработка.epf", "сейчас качается.crdownload", "ссылка"} & set(kinds), (skipped, sorted(kinds)))
check("folders come as one card, the tutor's own folder never", kinds.get("refs") == "folder" and "Репетитор" not in kinds
      and not any(os.sep in i["rel"] for i in items))
check("kinds of files", [kinds[n] for n in ("krita-5.2.2-setup.exe", "Кисти.zip", "счёт.pdf", "лого.ai", "смета.xlsx", "кот.jpg", "есть.lnk", "a.bin")]
      == ["setup", "archive", "doc", "design", "table", "image", "link", "code"])
deep = {i["rel"]: i["kind"] for i in sf.scan(str(DL), "inside", guard)[0]}
check("files inside folders, if asked; a program's folder is still one card", os.path.join("refs", "вложено", "3.png") in deep and "refs" not in deep
      and deep.get("Portable") == "folder" and not any(r.startswith("Portable" + os.sep) for r in deep), sorted(deep))
check("no folders at all, if asked", all(i["kind"] != "folder" for i in sf.scan(str(DL), "no", guard)[0]))
check("words for the type", [sf.type_name(n, sf.kind_of(n)) for n in ("a.zip", "a.docx", "a.jpg", "a.qwe", "README", "a.crdownload", "a.msi")]
      == ["Архив ZIP", "Документ Word", "Картинка JPG", "Файл .QWE", "Файл без расширения", "Недокачанный файл", "Установщик"])
check("how long it lies here", [sf.age_text(NOW - d * DAY, NOW).split(",")[0] for d in (0, 1, 5, 21, 90, 400, 2000)]
      == ["здесь с сегодняшнего дня", "здесь со вчерашнего дня", "лежит 5 дней", "лежит 21 день", "лежит 3 месяца", "лежит больше года", "лежит больше 5 лет"])

(HOME / "AppData" / "Local" / "Google").mkdir(parents=True)
why = {p: guard.root(str(p)) for p in ("/", "/usr/share", "/opt", HOME / "AppData" / "Local", DL / "Репетитор", DL / "С базой" / "вложено", DL, HOME)}
check("places that cannot be cleaned are refused at once, not after a hundred swipes", all(why[p] for p in list(why)[:6]) and not why[DL] and not why[HOME], why)
put(HOME / "Documents" / "1Cv8.1CD", b"1c")
put(HOME / "Documents" / "отчёт.txt", b"1")
check("next to a 1C base the safety module gives nothing away: said at the start", "1С" in guard.root(str(HOME / "Documents"))
      and not cleaner.check(str(HOME / "Documents" / "отчёт.txt"))["ok"])
shutil.rmtree(HOME / "Documents")

# ------------------------------------------------------------------ почему не нужен
PROGS = [{"key": "Krita_x64", "name": "Krita (x64) 5.2.2", "version": "5.2.2.100", "publisher": "Krita Foundation", "location": ""},
         {"key": "OBS", "name": "OBS Studio", "version": "30.2.3", "publisher": "OBS", "location": ""},
         {"key": "Epic", "name": "Epic Games Launcher", "version": "1.3", "publisher": "Epic Games", "location": ""},
         {"key": "{ABC}", "name": "Python 3.12.10 (64-bit)", "version": "3.12.10", "publisher": "", "location": ""}]
VER = {"krita-5.2.2-setup.exe": {"product": "Krita", "version": "5.2.2", "company": "Krita Foundation"},
       "obs-installer.exe": {"product": "OBS Studio", "version": "31.0.0"}}
dossier.version_info = lambda p: VER.get(os.path.basename(p), {})
check("installed: by product, by the file name, by the .msi code", sf.installed_as("x.exe", {"product": "Krita"}, PROGS)["key"] == "Krita_x64"
      and sf.installed_as("krita-setup.exe", {"product": "Nullsoft"}, PROGS)["key"] == "Krita_x64"
      and sf.installed_as("x.msi", {"code": "{abc}"}, PROGS)["key"] == "{ABC}")
check("«Launcher» and «Setup» alone prove nothing", sf.installed_as("launcher.exe", {}, PROGS) is None and sf.installed_as("setup.exe", {}, PROGS) is None)
check("versions", sf.version_tuple("5.2.2+git") < sf.version_tuple("5.10") and sf.version_tuple("2024") == () and sf.version_tuple("") == ())
got = []
S = sf.FileSwiper(WORK / "state", WORK / "prev", cleaner, notify=lambda e, d: got.append((e, d)), programs=lambda: PROGS)


def ready(timeout=10):
    end = time.time() + timeout
    while S._job is not None and time.time() < end:
        time.sleep(0.02)
    return S.payload()


r = S.open(str(DL), "whole", "junk")
check("«сначала мусор» is searched in the background", r["analyzing"] and r["order"] == "junk" and r["skipped"] == 2)
o = ready()
name = {i["id"]: i["name"] for i in S.items}
seq, tags = [name[i] for i in o["seq"]], {name[k]: [t[1] for t in v] for k, v in o["tags"].items()}
check("junk first, the copies start with the original", seq[:11] == ["Неподтверждённый 1.crdownload", "Пустая", "пустой.txt", "кот.jpg", "кот — копия.jpg",
      "кот (1).jpg", "krita-5.2.2-setup.exe", "Кисти.zip", "Уроки.rar", "нет такой.lnk", "a.bin"], seq)
check("and each says why", tags["кот.jpg"] == ["Есть 2 точные копии"] and tags["кот (1).jpg"] == ["Точная копия «кот.jpg»"]
      and tags["krita-5.2.2-setup.exe"] == ["Уже стоит: Krita (x64) 5.2.2"] and tags["Кисти.zip"] == ["Уже распакован: «Кисти»"]
      and tags["нет такой.lnk"] == ["Ярлык в никуда"] and tags["Пустая"] == ["Пустая папка"], tags)
pair = {name[a]: name[b] for a, b in o["pairs"].items()}
check("an archive and the folder it was unpacked to know about each other", pair["Кисти.zip"] == "Кисти" and pair["Кисти"] == "Кисти.zip"
      and pair["Уроки"] == "Уроки.rar" and "Шрифты" not in pair, pair)
check("same size, same beginning and end, but not a copy", "a.bin" not in tags and "b.bin" not in tags)
check("a newer version than the installed one is not junk", tags["obs-installer.exe"] == ["Новее, чем стоит: OBS Studio"] and "launcher.exe" not in tags)
check("unpacked, but something differs: not called unpacked; .rar only by the folder's name", "Шрифты.zip" not in tags
      and tags["Уроки.rar"] == ["Уже распакован: «Уроки»"] and "есть.lnk" not in tags)
check("what was found is counted", o["found"] == {"part": 1, "empty": 2, "setup": 1, "unpacked": 2, "dead": 1, "copy": 2}, o["found"])
check("the whole file is read only when both ends are the same", sum("full" in v for v in S.info.values()) == 5 and "full" not in S.info.get("счёт.pdf", {}), S.info)
got.clear()
r = S.open(str(DL), "whole", "junk")
check("the second time the contents are not read again", not [i for i in S._twins(False) + S._twins(True)])
ready()

# ------------------------------------------------------------------ порядки
ids = {i["name"]: i["id"] for i in S.items}
dossier.zone_identifier = lambda p: {"кот.jpg": {"ZoneId": "3", "HostUrl": "https://i.pinimg.com/1.jpg", "ReferrerUrl": "https://ru.pinterest.com/pin/1"},
                                     "счёт.pdf": {"ZoneId": "3", "HostUrl": "https://www.bank.example/s.pdf"},
                                     "смета.xlsx": {"ZoneId": "3"}}.get(os.path.basename(p), {})
S.set_order("size")
o = ready()
size = {i["id"]: i["size"] for i in S.items}
check("by weight: big first, folders are measured too", [size[i] for i in o["seq"]] == sorted(size.values(), reverse=True)
      and o["sizes"][ids["Кисти"]] == 8 and size[ids["refs"]] > 300, o["sizes"])
S.set_order("small")
check("by weight: small first", [size[i] for i in ready()["seq"]] == sorted(size.values()))
age = {i["id"]: max(i["born"], i["mtime"]) for i in S.items}
old, new = S.set_order("old"), S.set_order("new")
check("by date: old first with a month on the card, or new first", [age[i] for i in old["seq"]] == sorted(age.values()) and name[old["seq"][0]] == "krita-5.2.2-setup.exe"
      and [age[i] for i in new["seq"]] == sorted(age.values(), reverse=True) and old["months"][ids["счёт.pdf"]] == swipe.month_label(NOW - 100 * DAY))
k = S.set_order("kinds")
labels = [k["months"][i] for i in k["seq"]]
check("by kind: together, with the name of the kind", labels == sorted(labels, key=[v[1] for v in sf.KINDS.values()].index) and labels[0] == "Недокачанное", labels)
S.set_order("site")
o = ready()
check("by site: known sites, then the internet, then unknown", [(name[i], o["months"][i]) for i in o["seq"][:3]] == [("счёт.pdf", "bank.example"),
      ("кот.jpg", "ru.pinterest.com"), ("смета.xlsx", "Из интернета, сайт неизвестен")] and o["months"][o["seq"][-1]].startswith("Не скачано"), o["seq"][:4])
check("by name", [name[i] for i in S.set_order("name")["seq"]] == [i["name"] for i in S.items])

# ------------------------------------------------------------------ карточка
v = S.view(ids["счёт.pdf"])
check("card: a PDF page, what it is, where from, how long here", v["kind"] == "image" and (WORK / "prev" / Path(v["url"]).name).exists() and v["open"]
      and v["about"][:2] == ["PDF", "3 страницы"] and v["about"][-1] == "скачано с bank.example" and "лежит 3 месяца" in v["about"][2], v["about"])
v = S.view(ids["лого.ai"])
check("card: .ai is drawn, and what was not downloaded is called her work", v["kind"] == "image" and v["title"] == "Рисунок Illustrator"
      and ["blur", "Похоже на твою работу"] in v["tags"])
v = S.view(ids["krita-5.2.2-setup.exe"])
check("card: a program with its icon, name and maker; it cannot be started from here", v["kind"] == "icon" and v["icon"].endswith(".png") and not v["open"]
      and v["lines"] == ["Krita 5.2.2", "Krita Foundation"] and v["note"] == "На компьютере уже стоит Krita (x64) 5.2.2.", v)
v = S.view(ids["refs"])
check("card: a folder of pictures shows them, with size and count", v["kind"] == "image" and v["files"] == 3 and v["size"] > 300 and "3 картинки" in v["about"], v)
v = S.view(ids["Portable"])
check("card: a program that works from its folder is marked", v["kind"] == "list" and ["blur", "Программа работает прямо отсюда"] in v["tags"]
      and [x["name"] for x in v["list"]] == ["a.dll", "app.exe", "b.dll"])
v = S.view(ids["С базой"])
check("card: a folder with a 1C base inside says at once it cannot be removed", "1С" in v.get("note", ""), v)
v = S.view(ids["есть.lnk"])
check("card: a shortcut is only a shortcut", v["lines"] == [str(SRC / "README.md")] and "только ярлык" in v["note"] and not v["open"])
check("card: tables", S.view(ids["смета.xlsx"])["rows"][0] == ["ФИО", "", "Сумма"])
S.items[int(ids["смета.xlsx"])]["cloud"] = True
v = S.view(ids["смета.xlsx"])
check("card: a file that lives only in the cloud is not read", v["kind"] == "icon" and "rows" not in v and "облаке" in v["note"] and not v["open"])
(DL / "launcher.exe").unlink()
check("card: gone meanwhile", S.view(ids["launcher.exe"])["gone"])
put(DL / "битый.pdf", b"%PDF-1.4 oops")
put(DL / "битый.docx", b"PK oops")
S.open(str(DL), "whole", "name")
ids = {i["name"]: i["id"] for i in S.items}
check("card: broken files are shown as an icon", S.view(ids["битый.pdf"])["kind"] == "icon" and S.view(ids["битый.docx"])["kind"] == "icon")
check("what may be opened by a double click", [sf.can_open(n, sf.kind_of(n)) for n in ("a.pdf", "a.zip", "a.mp3", "a.exe", "a.bat", "a.html", "a.xlsm", "a.svg", "a.lnk")]
      == [True, True, True] + [False] * 6)

# ------------------------------------------------------------------ память о решённом
for n in ("кот.jpg", "счёт.pdf", "refs"):
    S.mark(ids[n], "keep")
S.mark(ids["кот (1).jpg"], "del")
check("photos of the same folder have their own marks", not swipe.Progress(WORK / "state").load(str(DL))["marks"])
put(DL / "счёт.pdf", PDF + b"%new", 0)  # пришёл новый счёт с тем же именем
r = S.open(str(DL), "whole", "name")
marks = {i["name"]: i["mark"] for i in r["items"] if i["mark"]}
check("what was decided is remembered, but not for a new file with an old name", marks == {"кот.jpg": "keep", "refs": "keep", "кот (1).jpg": "del"}, marks)
for i in S.items:
    if not i["mark"]:
        S.mark(i["id"], "keep")
victim = S.paths([i["id"] for i in S.items])
os.unlink(victim[0])
S.finished(victim)
put(DL / "новый.txt", b"1", 0)
r = S.open(str(DL), "whole", "name")
check("after everything is decided, next time only new files are left", [i["name"] for i in r["items"] if not i["mark"]] == ["новый.txt"] and r["resumed"]
      and r["items"][r["pos"]]["name"] == "новый.txt")
(HOME / "Documents").mkdir()
pl = sf.places(WORK / "state", cleaner)
check("quick places: only those that exist, how many are new", [p["key"] for p in pl] == ["downloads", "documents"] and pl[0]["fresh"] == 1 and pl[0]["seen"]
      and pl[0]["files"] + pl[0]["folders"] == len(r["items"]) and pl[1]["files"] == 0, pl)
S.close()


# ------------------------------------------------------------------ .msi: разбор таблицы через msi.dll на подделке
class Fn:
    def __init__(self, f):
        self.f = f

    def __call__(self, *a):
        return self.f(*a)


class FakeMsi:
    table = {"ProductName": "Python 3.12.10 (64-bit)", "ProductVersion": "3.12.10150.0", "ProductCode": "{ABC}"}

    def __init__(self):
        self.open, self.closed, self.asked = 0, [], ""
        self.MsiOpenDatabaseW = Fn(lambda p, mode, h: self.give(h, 0 if p.endswith("ok.msi") and mode is None else 1))
        self.MsiDatabaseOpenViewW = Fn(self.view)
        self.MsiViewExecute = Fn(lambda v, r: 0)
        self.MsiViewFetch = Fn(lambda v, r: self.give(r, 0 if self.asked in self.table else 259))
        self.MsiRecordGetStringW = Fn(self.text)
        self.MsiCloseHandle = Fn(lambda h: self.closed.append(h.value) or 0)

    def give(self, ref, code):
        if code == 0:
            self.open += 1
            ref._obj.value = self.open
        return code

    def view(self, h, sql, ref):
        self.asked = sql.split("'")[1]
        return self.give(ref, 0)

    def text(self, rec, i, buf, n):
        buf.value = self.table[self.asked]
        return 0


import ctypes  # noqa: E402

msi = FakeMsi()
ctypes.WinDLL, dossier.IS_WINDOWS = lambda n: msi, True
info = dossier.msi_info("C:\\ok.msi")
check(".msi: name, version and code from its own table, all handles closed", info == {"product": "Python 3.12.10 (64-bit)", "version": "3.12.10150.0", "code": "{ABC}"}
      and sorted(msi.closed) == list(range(1, msi.open + 1)), (info, msi.closed, msi.open))
check(".msi that does not open", dossier.msi_info("C:\\bad.msi") == {})
dossier.IS_WINDOWS = False
del ctypes.WinDLL

# ------------------------------------------------------------------ tutor.Api
os.environ["HOME"] = str(HOME)
(WORK / "app" / "config.json").write_text(json.dumps({"api_key": "k", "model": "m", "base_url": "http://127.0.0.1:9/v1", "update_check": False}), "utf-8")
import tutor  # noqa: E402

assert tutor.IMPORT_ERROR is None, tutor.IMPORT_ERROR
api = tutor.Api()
api._started.set()
info = api.ready()
check("api: defaults for files", info["swipe_files_order"] == "junk" and info["swipe_files_dirs"] == "whole")
check("api: quick places", [p["key"] for p in api.swipe_places()["places"]] == ["downloads", "documents"])
r = api.swipe_open(str(DL), "no", "size", "file")
saved = json.loads((WORK / "app" / "config.json").read_text("utf-8"))
check("api: opens files, remembers the order and the folders choice, photos keep their own", r["order"] == "size" and r["emoji"]["setup"] == "📦"
      and saved["swipe_files_order"] == "size" and saved["swipe_files_dirs"] == "no" and saved.get("swipe_order", "name") == "name", r.get("error"))
check("api: the order is changed for files, not for photos", api.swipe_order("old")["order"] == "old" and api._cfg["swipe_files_order"] == "old"
      and api.swipe_order("months")["order"] == "old")
ids = {i["name"]: i["id"] for i in r["items"]}
check("api: a program is not started from the card", "сам не открывает" in api.swipe_launch(ids["obs-installer.exe"])["error"]
      and "Windows" in api.swipe_launch(ids["счёт.pdf"])["error"] and "error" in api.swipe_launch("999") and "error" in api.swipe_reveal("999"))
api.swipe_mark(ids["b.bin"], "del")
plan = api.swipe_finish([ids["b.bin"], ids["a.bin"]])
check("api: only the marked goes to the usual check", [i["name"] for i in plan["items"]] == ["b.bin"] and plan["items"][0]["ok"], plan)
done = api.clean_do(plan["token"], ["0"], "quarantine")
after = api.swipe_done([x["path"] for x in done["results"] if x["ok"]])
check("api: moved to quarantine by the safety module and gone from the cards", done["done"] == 1 and not (DL / "b.bin").exists()
      and all(i["name"] != "b.bin" for i in after["items"]) and after["counts"]["del"] == 0, done)
photo = api.swipe_open(str(DL), False, "name")
check("api: the photo swiper works as before", photo["order"] == "name" and {i["kind"] for i in photo["items"]} == {"image"} and "emoji" not in photo)
check("api: forbidden folder", "error" in api.swipe_open("/usr", "whole", "", "file"))
api._cfg["cleanup_tools"] = False
check("api: cleanup is off: nothing opens", "error" in api.swipe_open(str(DL), "whole", "", "file") and "error" in api.swipe_places())
api._cfg["cleanup_tools"] = True
api._on_closed()
shutil.rmtree(WORK, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
