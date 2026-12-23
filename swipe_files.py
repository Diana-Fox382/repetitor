"""Свайпалка для файлов: «Загрузки» и другие папки по одной карточке. Влево удалить, вправо оставить, вверх «решу потом».

Механизм общий с фото (swipe.py): пока свайпаешь, ставятся только пометки, они сохраняются по папке, а удаляет в
конце модуль безопасности, пакетом и после подтверждения. Здесь своё для файлов: что показывать и что пропускать,
что это за файл и что в нём (filepeek.py), и почему он, скорее всего, не нужен.

Папка внутри идёт одной карточкой целиком: распакованный архив не превращается в тысячу карточек. В папки, где лежит
программа, Свайпалка не заглядывает никогда: без одного своего файла программа перестала бы запускаться.

«Сначала мусор» ищется на компьютере, без ИИ и без сети: точные копии (сверяется содержимое, а не имя), установщики
программ, которые уже стоят, распакованные архивы, недокачанное, пустое и ярлыки в никуда.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import dossier
import filepeek
import safety
import swipe
from core import plural_ru
from mover import GENERIC_WORDS

log = logging.getLogger("tutor")

# сначала мусор, по видам, по весу (большие или маленькие), по дате (старые или новые), по имени, по сайту
ORDERS = ("junk", "kinds", "size", "small", "old", "new", "name", "site")
DIRS = ("whole", "inside", "no")   # папки внутри: целиком одной карточкой, разбирать файлы и в них, не показывать
DAY = 86400.0
HASH_EDGE = 64 * 1024              # сначала сверяем начало и конец, а целиком читаем, только если они совпали
HASH_CHUNK = 1 << 20
UNPACKED_MAX = 5000                # столько файлов архива сверяем с распакованной папкой
PEEK_ENTRIES = 3000                # столько файлов папки смотрим, чтобы сказать, что в ней
BUSY_DOWNLOAD = 3600.0             # недокачанный файл моложе часа ещё качается: его не показываем

# вид: (значок, как называется группа, сколько таких файлов в папке, расширения). Порядок видов: как в «По видам»
KINDS = {
    "part": ("⏳", "Недокачанное", ("недокачанный", "недокачанных", "недокачанных"),
             ".crdownload .part .partial .opdownload .download .aria2 .!ut .!qb"),
    "setup": ("📦", "Программы и установщики", ("программа", "программы", "программ"),
              ".exe .msi .msix .msixbundle .appx .appxbundle .apk .dmg .pkg .deb .rpm"),
    "archive": ("🗜️", "Архивы и образы", ("архив", "архива", "архивов"),
                ".zip .rar .7z .tar .gz .tgz .bz2 .xz .zst .cab .iso .img"),
    "folder": ("📁", "Папки", ("папка", "папки", "папок"), ""),
    "link": ("🔗", "Ярлыки и ссылки", ("ярлык", "ярлыка", "ярлыков"), ".lnk .url .website .torrent"),
    "doc": ("📄", "Документы", ("документ", "документа", "документов"),
            ".pdf .doc .docx .odt .rtf .txt .md .epub .fb2 .djvu .pages .log .srt"),
    "table": ("📊", "Таблицы", ("таблица", "таблицы", "таблиц"), ".xls .xlsx .xlsm .csv .tsv .ods .numbers"),
    "slides": ("📽️", "Презентации", ("презентация", "презентации", "презентаций"), ".ppt .pptx .pps .ppsx .odp .key"),
    "web": ("🌐", "Веб-страницы", ("веб-страница", "веб-страницы", "веб-страниц"), ".html .htm .xhtml .mht .mhtml"),
    "image": ("🖼️", "Картинки", ("картинка", "картинки", "картинок"),
              " ".join(sorted(swipe.IMAGE_EXT)) + " .svg .avif .jfif .ico"),
    "video": ("🎞️", "Видео", ("видео", "видео", "видео"),
              " ".join(sorted(swipe.VIDEO_PLAY | swipe.VIDEO_OTHER)) + " .flv .mpg .mpeg .ts .m2ts .vob"),
    "audio": ("🎵", "Музыка и звук", ("звук", "звука", "звуков"),
              ".mp3 .wav .ogg .oga .m4a .flac .aac .opus .wma .aif .aiff .mid"),
    "brush": ("🖌️", "Кисти и пресеты", ("набор кистей", "набора кистей", "наборов кистей"),
              ".abr .asl .grd .pat .atn .act .ase .aco .csh .shc .cube .3dl .sut .brushset .brush .kpp .bundle .gbr .aia"),
    "font": ("🔤", "Шрифты", ("шрифт", "шрифта", "шрифтов"), ".ttf .otf .ttc .woff .woff2"),
    "design": ("🎨", "Рисунки и проекты", ("рабочий файл", "рабочих файла", "рабочих файлов"),
               ".ai .ait .psd .psb .eps .indd .idml .cdr .clip .csp .kra .ora .xcf .sai .sai2 .procreate .afdesign .afphoto "
               ".afpub .sketch .fig .xd .fla .xfl .tvpp .moho .anme .oca .blend .c4d .ma .mb .max .fbx .obj .stl .ztl .zpr "
               ".aep .prproj .drp .veg .als .flp"),
    "code": ("🧩", "Скрипты и данные", ("файл с данными", "файла с данными", "файлов с данными"),
             ".py .js .ts .jsx .css .json .xml .yml .yaml .toml .ini .cfg .sql .sh .bat .cmd .ps1 .vbs .reg .ipynb .dll .dat .bin"),
    "other": ("❔", "Остальное", ("другой файл", "других файла", "других файлов"), ""),
}
BY_EXT = {ext: kind for kind, (_, _, _, exts) in KINDS.items() for ext in exts.split()}
WORDS = {
    ".pdf": "PDF", ".doc": "Документ Word", ".docx": "Документ Word", ".odt": "Документ LibreOffice", ".rtf": "Документ RTF",
    ".txt": "Текст", ".md": "Текст", ".log": "Журнал программы", ".srt": "Субтитры", ".epub": "Книга", ".fb2": "Книга",
    ".djvu": "Книга DjVu", ".xls": "Таблица Excel", ".xlsx": "Таблица Excel", ".xlsm": "Таблица Excel с макросами",
    ".ppt": "Презентация", ".pptx": "Презентация", ".ppsx": "Презентация", ".exe": "Программа или установщик",
    ".msi": "Установщик", ".msix": "Установщик", ".msixbundle": "Установщик", ".appx": "Установщик",
    ".appxbundle": "Установщик", ".apk": "Приложение для Android", ".dmg": "Установщик для Mac", ".pkg": "Установщик для Mac",
    ".deb": "Установщик для Linux", ".rpm": "Установщик для Linux", ".iso": "Образ диска", ".img": "Образ диска",
    ".lnk": "Ярлык", ".url": "Ссылка на сайт", ".website": "Ссылка на сайт", ".torrent": "Торрент",
    ".ai": "Рисунок Illustrator", ".ait": "Шаблон Illustrator", ".psd": "Рисунок Photoshop", ".psb": "Рисунок Photoshop",
    ".eps": "Вектор EPS", ".svg": "Вектор SVG", ".indd": "Вёрстка InDesign", ".cdr": "Рисунок CorelDRAW",
    ".clip": "Рисунок Clip Studio", ".csp": "Рисунок Clip Studio", ".kra": "Рисунок Krita", ".procreate": "Рисунок Procreate",
    ".sai": "Рисунок SAI", ".sai2": "Рисунок SAI", ".xcf": "Рисунок GIMP", ".fla": "Анимация Animate", ".blend": "Сцена Blender",
    ".aep": "Проект After Effects", ".prproj": "Проект Premiere", ".abr": "Кисти Photoshop", ".sut": "Кисть Clip Studio",
    ".atn": "Операции Photoshop", ".asl": "Стили Photoshop", ".grd": "Градиенты", ".pat": "Узоры Photoshop",
    ".ase": "Образцы цвета", ".aco": "Образцы цвета", ".cube": "Цветокоррекция (LUT)",
}
FALLBACK = {"part": "Недокачанный файл", "archive": "Архив", "image": "Картинка", "video": "Видео", "audio": "Звук",
            "font": "Шрифт", "web": "Веб-страница", "table": "Таблица", "slides": "Презентация", "brush": "Пресет"}
SKIP_NAMES = {"desktop.ini", "thumbs.db", "ehthumbs.db", "ntuser.dat"}
PROGRAM_MARKS = {"node_modules", ".git", "package.json", "pyvenv.cfg", "unins000.exe", "resources.pak"}  # папка с программой
# папки, где программы держат своё: сохранения игр, настройки, шаблоны. Обычно лежат в «Документах»
PROGRAM_DATA = re.compile(r"(my games|saved games|rockstar games|ea games|electronic arts|adobe|(windows)?powershell|visual studio.*|"
                          r"custom office templates|настраиваемые шаблоны office|zoom|maya|3ds ?max.*|zbrush.*|blender|corel.*|"
                          r"clip ?studio.*|celsys.*|tvpaint.*|toon boom.*|fl studio|image-line|the witcher.*|1c|1с)$", re.I)
COPY_NAME = re.compile(r"(\s*\(\d+\)|[\s_-]+(копия|copy)(\s*\(\d+\))?|^(копия|copy of)\s.*)$", re.I)
# что можно открыть двойным щелчком без опаски; программы, скрипты и файлы с макросами отсюда не запускаются
OPENABLE = {"image", "video", "audio", "doc", "table", "slides", "font", "design"}
NOT_OPENABLE = {".xlsm", ".svg"}
OPENABLE_EXT = {".zip", ".rar", ".7z"}
MONTHS_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
              "декабря")


# ------------------------------------------------------------------ что это за файл
def ext_of(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def kind_of(name: str) -> str:
    return BY_EXT.get(ext_of(name), "other")


def type_name(name: str, kind: str) -> str:
    """«Архив ZIP», «Документ Word», «Файл .XYZ»."""
    ext = ext_of(name)
    if ext in WORDS:
        return WORDS[ext]
    if kind == "folder":
        return "Папка"
    big = ext[1:].upper()
    if kind in FALLBACK:
        return FALLBACK[kind] + (" " + big if big and kind not in ("part", "font", "web") else "")
    return f"Файл .{big}" if big else "Файл без расширения"


def can_open(name: str, kind: str) -> bool:
    ext = ext_of(name)
    return kind == "folder" or ext in OPENABLE_EXT or (kind in OPENABLE and ext not in NOT_OPENABLE)


def day_text(t: float) -> str:
    lt = time.localtime(t)
    return f"{lt.tm_mday} {MONTHS_GEN[lt.tm_mon - 1]} {lt.tm_year}"


def age_text(born: float, now: float) -> str:
    """Сколько лежит: «здесь со вчерашнего дня», «лежит 9 месяцев, с 14 марта 2026»."""
    days = int((now - born) // DAY)
    if born <= 0 or days < 0:
        return ""
    if days < 1:
        return "здесь с сегодняшнего дня"
    if days < 2:
        return "здесь со вчерашнего дня"
    if days < 45:
        long = f"{days} {plural_ru(days, ('день', 'дня', 'дней'))}"
    elif days < 365:
        m = round(days / 30.44)
        long = f"{m} {plural_ru(m, ('месяц', 'месяца', 'месяцев'))}"
    else:
        y = int(days / 365.25) or 1
        long = "больше года" if y == 1 else f"больше {y} лет"
    return f"лежит {long}, с {day_text(born)}"


def site_of(zone: dict) -> str:
    """С какого сайта скачано: страница, где нажали «скачать», понятнее адреса хранилища файлов."""
    for key in ("ReferrerUrl", "HostUrl"):
        host = urlparse(zone.get(key) or "").hostname or ""
        if "." in host:
            return host.removeprefix("www.")
    return ""


# ------------------------------------------------------------------ обход папки
def is_empty(path: str) -> bool:
    with os.scandir(path) as it:
        return next(it, None) is None


def is_program_folder(path: str) -> bool:
    """Программа, которая работает прямо из этой папки (или исходники): разбирать её по файлам нельзя."""
    exe = dll = 0
    try:
        with os.scandir(path) as it:
            for n, e in enumerate(it):
                low = e.name.lower()
                if low in PROGRAM_MARKS:
                    return True
                exe += low.endswith(".exe")
                dll += low.endswith((".dll", ".pyd", ".so"))
                if exe and dll >= 2:
                    return True
                if n > PEEK_ENTRIES:
                    break
    except OSError:
        pass
    return False


def born_of(st: os.stat_result) -> float:
    """Когда файл появился в этой папке. Дата изменения не годится: у распакованного она бывает из прошлого века."""
    t = getattr(st, "st_birthtime", None) or (st.st_ctime if safety.IS_WINDOWS else st.st_mtime)
    return float(t or 0)


class Guard:
    """Что из этого можно трогать. Спрашивает модуль безопасности заранее, чтобы в конце, после сотни свайпов,
    не выяснилось, что отсюда ничего удалять нельзя. Последнее слово всё равно за ним, перед самым удалением."""

    def __init__(self, cleaner: "safety.Cleaner"):
        self.cleaner = cleaner

    def _appdata(self, path: str) -> bool:
        return safety.inside(safety.norm(path), safety.norm(os.path.join(self.cleaner.zones.profile, "AppData")))

    def root(self, folder: str) -> str:
        """Почему эту папку разбирать нельзя. Пусто: можно."""
        c = self.cleaner.check(folder, deep=False, stats=False)
        if self._appdata(folder):
            return "Здесь данные программ, а не твои файлы: без них программы ломаются."
        if c["kind"] == "root" and safety.norm(folder).rstrip(os.sep) == self.cleaner.zones.system_root.rstrip(os.sep):
            return "Это корень системного диска, его Репетитор не трогает. Выбери папку внутри."
        if self.cleaner.is_1c(safety.real(folder)):  # рядом с базой модуль безопасности не отдаст ни одного файла
            return "Здесь лежит база 1С: рядом с ней уборка ничего не удаляет. Перенеси базу в свою папку, и остальное можно будет разобрать."
        if c["ok"] or c["kind"] in ("container", "contains", "root"):  # саму папку убрать нельзя, а файлы в ней можно
            return ""
        return c["reason"] or "Эту папку Репетитор не трогает."

    def folder(self, path: str) -> tuple[bool, bool]:
        """Про папку внутри: (можно ли убрать её целиком, можно ли заглянуть)."""
        c = self.cleaner.check(path, deep=False, stats=False)
        look = (c["ok"] or c["kind"] == "container") and not self._appdata(path)
        return bool(c["ok"]) and look, look


def scan(folder: str, dirs: str, guard: Guard, now: float | None = None) -> tuple[list[dict], int]:
    """Карточки по именам и сколько пропущено: базы 1С и то, что ещё качается. Скрытое и служебное не считается."""
    now = time.time() if now is None else now
    out: list[dict] = []
    skipped, stack = 0, [folder]
    while stack and len(out) < swipe.MAX_FILES:
        d = stack.pop(0)
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        deeper = []
        for e in entries:
            try:
                low = e.name.lower()
                if low.startswith((".", "$", "~$")) or low in SKIP_NAMES or safety.is_link(e.path):
                    continue
                st = e.stat(follow_symlinks=False)
                attrs = getattr(st, "st_file_attributes", 0)
                if attrs & (safety.FILE_ATTRIBUTE_HIDDEN | safety.FILE_ATTRIBUTE_SYSTEM):
                    continue
                item = {"rel": os.path.relpath(e.path, folder), "name": e.name, "mtime": st.st_mtime, "born": born_of(st)}
                if attrs & safety.CLOUD_ONLY_ATTRS:
                    item["cloud"] = True  # читать нельзя: Windows начала бы скачивать файл из облака
                if e.is_dir(follow_symlinks=False):
                    if dirs == "no":
                        continue
                    whole, look = guard.folder(e.path)
                    program = is_program_folder(e.path)
                    if dirs == "inside" and look and not program:
                        deeper.append(e.path)
                    elif whole:
                        out.append(item | {"kind": "folder", "size": 0, "program": program, "empty": is_empty(e.path)})
                    continue
                if low.endswith(safety.ONE_C_EXT) or low in safety.ONE_C_NAMES:
                    skipped += 1
                    continue
                kind = kind_of(e.name)
                if kind == "part" and now - st.st_mtime < BUSY_DOWNLOAD:
                    skipped += 1
                    continue
                out.append(item | {"kind": kind, "size": st.st_size})
            except OSError:
                continue
        stack[0:0] = deeper
    return out, skipped


# ------------------------------------------------------------------ почему не нужен
def file_hash(path: str, full: bool, alive=lambda: True) -> str:
    """Отпечаток содержимого: начало и конец (быстро) или весь файл (точно)."""
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        if full:
            while alive():
                chunk = f.read(HASH_CHUNK)
                if not chunk:
                    return h.hexdigest()
                h.update(chunk)
            return ""
        h.update(f.read(HASH_EDGE))
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - HASH_EDGE))
        h.update(f.read(HASH_EDGE))
    return h.hexdigest()


def version_tuple(s: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d{1,9}", re.split(r"[+\s(]", (s or "").strip())[0])[:4]]
    return tuple(nums + [0] * (4 - len(nums))) if len(nums) > 1 else ()


def installed_as(name: str, about: dict, programs: list[dict]) -> dict | None:
    """Стоит ли уже программа из этого установщика: по коду .msi, по названию продукта, по имени файла.
    Совпасть должно хоть одно своё слово: «Launcher» или «Setup» есть у каждого второго."""
    code = about.get("code") or ""
    for info in ([about] if about.get("product") or code else []) + [{}]:
        m = dossier.match_installed(name, info, code, programs)
        if not m:
            continue
        if code and m["key"].upper() == code.upper():
            return m
        said = dossier._words(info.get("product") or re.sub(r"setup|install(er)?", " ", os.path.splitext(name)[0], flags=re.I))
        if (said & dossier._words(m["name"])) - GENERIC_WORDS:
            return m
    return None


def setup_facts(path: str, programs: list[dict]) -> dict:
    """Что за программа внутри установщика и стоит ли она уже."""
    low = path.lower()
    about = dossier.msi_info(path) if low.endswith(".msi") else dossier.version_info(path) if low.endswith(".exe") else {}
    out = {k: about[k] for k in ("product", "company", "version", "description") if about.get(k)}
    m = installed_as(os.path.basename(path), about, programs)
    if m:
        mine = version_tuple(about.get("version") or next(iter(re.findall(r"\d+(?:\.\d+)+", os.path.basename(path))), ""))
        have = version_tuple(m.get("version") or "")
        out["installed"] = {"name": m["name"], "version": m.get("version") or "", "newer": bool(mine and have and mine > have)}
    return out


def unpacked_at(path: str) -> str:
    """Имя соседней папки (или файла), куда архив уже распакован. ZIP сверяется по именам и размерам всех файлов,
    а RAR и 7z мы читать не умеем: у них смотрим только на папку с таким же именем. Пусто: не распакован."""
    parent, name = os.path.split(path)
    stem = re.sub(r"\.tar$", "", os.path.splitext(name)[0], flags=re.I)
    stems = list(dict.fromkeys([stem, COPY_NAME.sub("", stem).strip()]))
    if not name.lower().endswith(".zip"):
        for s in stems if ext_of(name) not in (".iso", ".img", ".cab") else []:
            d = os.path.join(parent, s)
            if s and os.path.isdir(d) and not is_empty(d):
                return s
        return ""
    import zipfile
    with zipfile.ZipFile(path) as z:
        files = [(filepeek.zip_name(i).replace("\\", "/"), i.file_size) for i in z.infolist() if not i.is_dir()]
    if not files:
        return ""
    files = files[::max(1, len(files) // UNPACKED_MAX)]

    def all_in(base: str) -> bool:
        for n, size in files:
            try:
                if os.path.getsize(os.path.join(base, *n.split("/"))) != size:
                    return False
            except OSError:
                return False
        return True
    for s in stems:
        if s and os.path.isdir(os.path.join(parent, s)) and all_in(os.path.join(parent, s)):
            return s
    return files[0][0].split("/", 1)[0] if all_in(parent) else ""


def dead_link(path: str) -> str:
    """Куда вёл ярлык, если этого места больше нет. Флешку, которой сейчас нет, и сеть не трогаем."""
    if not path.lower().endswith(".lnk"):
        return ""
    target = filepeek.lnk_target(path)
    drive = os.path.splitdrive(target)[0]
    if not target or target.startswith("\\\\") or "%" in target or not os.path.isdir((drive + os.sep) if drive else os.sep):
        return ""
    try:
        os.lstat(target)
    except (FileNotFoundError, NotADirectoryError):
        return target
    except OSError:  # не пускают посмотреть: значит, что-то там есть
        pass
    return ""


# ------------------------------------------------------------------ порядок показа
def copy_groups(items: list[dict], info: dict) -> list[list[dict]]:
    """Точные копии: одинаковое содержимое целиком. Первым стоит тот, что похож на оригинал: без «(1)» и «копия» в
    имени, а из таких самый старый."""
    by: dict[tuple, list] = {}
    for it in items:
        inf = info.get(it["rel"]) or {}
        if it["kind"] != "folder" and it["size"] and inf.get("full") and inf.get("sig") == sig_of(it):
            by.setdefault((it["size"], inf["full"]), []).append(it)
    first = lambda it: (bool(COPY_NAME.search(os.path.splitext(it["name"])[0])), it["born"], len(it["name"]), it["rel"])  # noqa: E731
    return [sorted(g, key=first) for g in by.values() if len(g) > 1]


def build_order(items: list[dict], info: dict, live: dict, mode: str, sites: dict | None = None) -> dict:
    """Порядок показа и пометки на карточках, в том же виде, что у фото (swipe.build_order)."""
    mode = mode if mode in ORDERS else "junk"
    tags: dict[str, list] = {}
    why: dict[str, str] = {}
    series: dict[str, dict] = {}
    groups = copy_groups(items, info)
    for g, grp in enumerate(groups):
        n = len(grp) - 1
        for k, it in enumerate(grp):
            series[it["id"]] = {"g": g, "k": k + 1, "of": len(grp), "best": k == 0}
            tags[it["id"]] = [["best", f"Есть {n} {plural_ru(n, ('точная копия', 'точные копии', 'точных копий'))}"] if k == 0
                              else ["sim", f"Точная копия «{grp[0]['name']}»"]]
    for it in items:
        lv, tag = live.get(it["rel"]) or {}, None
        inst = lv.get("installed")
        if it["kind"] == "part":
            why[it["id"]], tag = "part", ["sim", "Не докачался"]
        elif it.get("empty") or (it["kind"] != "folder" and not it["size"]):
            why[it["id"]], tag = "empty", ["sim", "Пустая папка" if it["kind"] == "folder" else "Пустой файл"]
        elif inst and inst["newer"]:
            tag = ["blur", f"Новее, чем стоит: {inst['name']}"]
        elif inst:
            why[it["id"]], tag = "setup", ["sim", f"Уже стоит: {inst['name']}"]
        elif lv.get("unpacked"):
            why[it["id"]], tag = "unpacked", ["sim", f"Уже распакован: «{lv['unpacked']}»"]
        elif lv.get("dead"):
            why[it["id"]], tag = "dead", ["sim", "Ярлык в никуда"]
        if tag:
            tags.setdefault(it["id"], []).append(tag)
    # архив и папка из него: если один уже в «удалить», на втором окно предупредит
    folder = {it["rel"]: it["id"] for it in items if it["kind"] == "folder"}
    pairs = {it["id"]: folder[lv["unpacked"]] for it in items if (lv := live.get(it["rel"]) or {}).get("unpacked") in folder}
    pairs |= {v: k for k, v in pairs.items()}
    found = {k: sum(1 for v in why.values() if v == k) for k in ("part", "empty", "setup", "unpacked", "dead")}
    found["copy"] = sum(1 for s in series.values() if not s["best"])
    labels: dict[str, str] = {}
    touched = lambda it: max(it["born"], it["mtime"])  # noqa: E731
    if mode in ("size", "small"):
        side = -1 if mode == "size" else 1
        seq = sorted(items, key=lambda it: (side * it["size"], it["rel"].lower()))
    elif mode in ("old", "new"):
        side = 1 if mode == "old" else -1
        seq = sorted(items, key=lambda it: (side * touched(it), it["rel"].lower()))
        labels = {it["id"]: swipe.month_label(touched(it)) for it in items}
    elif mode == "site":  # сайты по алфавиту, неизвестно откуда в конце
        where = {it["id"]: (sites or {}).get(it["rel"]) or "" for it in items}
        seq = sorted(items, key=lambda it: (where[it["id"]] == "", where[it["id"]] == "?", where[it["id"]], it["rel"].lower()))
        labels = {i: {"?": "Из интернета, сайт неизвестен", "": "Не скачано или неизвестно откуда"}.get(w, w) for i, w in where.items()}
    elif mode == "kinds":
        rank = {k: n for n, k in enumerate(KINDS)}
        seq = sorted(items, key=lambda it: (rank[it["kind"]], it["rel"].lower()))
        labels = {it["id"]: KINDS[it["kind"]][1] for it in items}
    elif mode == "junk":
        seq, used = [], set()

        def put(lst):
            for it in lst:
                if it["id"] not in used:
                    used.add(it["id"])
                    seq.append(it)
        for k in ("part", "empty"):
            put([it for it in items if why.get(it["id"]) == k])
        for grp in groups:
            put(grp)
        for k in ("setup", "unpacked", "dead"):
            put([it for it in items if why.get(it["id"]) == k])
        put(items)
    else:
        seq = list(items)
    return {"order": mode, "seq": [it["id"] for it in seq], "tags": tags, "series": series, "months": labels, "found": found, "pairs": pairs}


def sig_of(it: dict) -> list:
    """Тот ли это файл, что в прошлый раз. У папки размер узнаётся позже, поэтому только дата."""
    return [0 if it["kind"] == "folder" else it["size"], round(it["mtime"], 3)]


# ------------------------------------------------------------------ главное
class FileSwiper(swipe.Swiper):
    """Открытая папка с файлами. Пометки, отмена и итог достались от фото, здесь обход, порядок и карточка."""

    orders = ORDERS

    def __init__(self, base: Path, preview_dir: Path, cleaner, media_port=None, notify=None, programs=None):
        super().__init__(swipe.Progress(base, "-files"), preview_dir, media_port=media_port, notify=notify)
        self.guard = Guard(cleaner)
        self.live: dict = {}      # что узнали сейчас и не храним: программу могли поставить, архив распаковать
        self.sites: dict = {}     # откуда скачан файл
        self.skipped = 0
        self._ask_programs = programs or dossier.installed_programs
        self._programs: list | None = None
        self._programs_lock = threading.Lock()

    def programs(self) -> list[dict]:
        with self._programs_lock:
            if self._programs is None:
                self._programs = self._ask_programs()
            return self._programs

    def scan(self, folder: str, dirs) -> list[dict]:
        self.live, self.sites, self._programs = {}, {}, None
        items, self.skipped = scan(folder, dirs, self.guard)
        return items

    def open(self, folder: str, dirs="whole", order: str = "junk") -> dict:
        folder = os.path.abspath(folder)
        if not os.path.isdir(folder):
            return {"error": "Такой папки нет."}
        why = self.guard.root(folder)
        if why:
            return {"error": why}
        return super().open(folder, dirs if dirs in DIRS else "whole", order) | {"skipped": self.skipped}

    def same(self, state: dict, it: dict) -> bool:
        """Пометка от прошлого раза годится, только если файл тот же: новый «счёт.pdf» с тем же именем решаем заново."""
        return (state.get("sigs") or {}).get(it["rel"]) == sig_of(it)

    def mark(self, iid, mark: str) -> dict:
        it = self._item(iid)
        if it:
            with self._lock:
                self.state.setdefault("sigs", {})[it["rel"]] = sig_of(it)
        return super().mark(iid, mark)

    def finished(self, removed: list[str]) -> None:
        """Решённое помним и после удаления: в следующий раз в «Загрузках» покажется только новое."""
        super().finished(removed)
        with self._lock:
            marks = self.state["marks"]
            self.state["sigs"] = {k: v for k, v in (self.state.get("sigs") or {}).items() if k in marks}
            self.progress.save(self.folder, self.state)

    def path(self, iid) -> str:
        it = self._item(iid)
        return os.path.join(self.folder, it["rel"]) if it else ""

    # ---- порядок и разбор
    def payload(self) -> dict:
        with self._lock:
            items, info, live, order, folder = list(self.items), dict(self.info), dict(self.live), self.order, self.folder
            sites = dict(self.sites)
        sizes = {it["id"]: it["size"] for it in items if "files" in it}  # размеры папок узнаются по ходу
        return build_order(items, info, live, order, sites) | {"folder": folder, "sizes": sizes}

    def _twins(self, full: bool) -> list[dict]:
        """Кого ещё сверить, чтобы найти копии. Сначала файлы одного размера: у них смотрим начало и конец.
        Целиком (full) читаем только те, у кого и начало, и конец совпали."""
        by: dict[tuple, list] = {}
        for it in self.items:
            if it["kind"] == "folder" or not it["size"] or it.get("cloud"):
                continue
            inf = self.info.get(it["rel"]) or {}
            if inf.get("sig") != sig_of(it):
                inf = {}
            by.setdefault((it["size"], inf.get("quick")) if full else (it["size"],), []).append((it, inf))
        need = "full" if full else "quick"
        return [it for key, g in by.items() if len(g) > 1 and (not full or key[1]) for it, inf in g
                if not inf.get(need) and not inf.get("bad")]

    def _todo(self, order: str) -> list[dict]:
        if order in ("size", "small"):
            return [it for it in self.items if it["kind"] == "folder" and "files" not in it]
        if order == "site":
            return [it for it in self.items if it["kind"] != "folder" and it["rel"] not in self.sites]
        if order != "junk":
            return []
        need = {it["id"] for it in self._twins(False)} | {it["id"] for it in self._twins(True)}
        return [it for it in self.items if it["id"] in need
                or (it["kind"] in ("setup", "archive", "link") and it["rel"] not in self.live)]

    def _site(self, it: dict) -> str:
        """С какого сайта файл: Windows помнит это у скачанного. «?»: из интернета, но без адреса (например, из
        мессенджера). Пусто: не скачан или неизвестно. У файлов из облака не спрашиваем."""
        if it["rel"] not in self.sites:
            zone = {} if it.get("cloud") else dossier.zone_identifier(os.path.join(self.folder, it["rel"]))
            self.sites[it["rel"]] = site_of(zone) or ("?" if zone else "")
        return self.sites[it["rel"]]

    def _learn(self, it: dict) -> None:
        """Узнать о файле то, что нужно порядку: размер папки, стоит ли программа, распакован ли архив."""
        path = os.path.join(self.folder, it["rel"])
        if it["kind"] == "folder":
            c = self.guard.cleaner.check(path, deep=False)
            it.update(size=c["size"], files=c["files"], denied="" if c["ok"] else c["reason"])
        elif it["rel"] not in self.live and it["kind"] in ("setup", "archive", "link"):
            fact: dict = {}
            if not it.get("cloud"):
                try:
                    if it["kind"] == "setup":
                        fact = setup_facts(path, self.programs())
                    elif it["kind"] == "archive":
                        fact = {"unpacked": unpacked_at(path)}
                    else:
                        fact = {"dead": dead_link(path)}
                except Exception as e:
                    log.info("swipe facts %s: %s", it["name"], e)
            self.live[it["rel"]] = fact

    def _hash(self, it: dict, full: bool, alive) -> None:
        inf = self.info.get(it["rel"]) or {}
        if inf.get("sig") != sig_of(it):
            inf = {"sig": sig_of(it)}
        try:
            got = {"full" if full else "quick": file_hash(os.path.join(self.folder, it["rel"]), full, alive)}
        except OSError as e:
            log.info("swipe hash %s: %s", it["name"], e)
            got = {"bad": True}
        with self._lock:
            if alive():
                self.info[it["rel"]] = inf | got

    def _analyze(self, job, todo: list[dict], full: bool) -> None:
        alive = lambda: self._job is job  # noqa: E731
        folder, done, total, last = self.folder, 0, len(todo), 0.0
        learn = self._site if self.order == "site" else self._learn
        quick = {it["id"] for it in self._twins(False)} if self.order == "junk" else set()

        def step(it, what):
            nonlocal done, last
            if not alive():
                return False
            try:
                what()
            except Exception:
                log.exception("swipe files: %s", it["name"])
            done += 1
            if time.monotonic() - last > 0.25 or done >= total:
                last = time.monotonic()
                self.notify("swipeAnalyze", {"folder": folder, "done": min(done, total), "total": total, "full": self.order == "junk"})
            return True
        for it in todo:
            if not step(it, lambda: (learn(it), it["id"] in quick and self._hash(it, False, alive))):
                return
        if self.order == "junk":
            twins = self._twins(True)
            total = done + len(twins)
            for it in twins:
                if not step(it, lambda: self._hash(it, True, alive)):
                    return
        with self._lock:
            if self._job is not job:
                return
            self._job = None
        self._save_info(folder)
        self.notify("swipeOrdered", self.payload())

    # ---- карточка
    def view(self, iid) -> dict:
        it = self._item(iid)
        if not it:
            return {"error": "Нет такого файла."}
        path, kind, name = os.path.join(self.folder, it["rel"]), it["kind"], it["name"]
        v = {"id": it["id"], "kind": "icon", "emoji": KINDS[kind][0], "title": type_name(name, kind), "path": path,
             "about": [], "tags": [], "open": can_open(name, kind) and not it.get("cloud")}
        if not os.path.lexists(path):
            return v | {"gone": True, "open": False}
        if it.get("cloud"):
            v["note"] = "Хранится только в облаке: места на диске не занимает."
        else:
            try:
                self._look(it, path, v)
            except Exception as e:  # битый, под паролем, непонятный: обойдёмся значком
                log.info("swipe peek %s: %s", name, e)
                v["kind"] = "icon"
        now = time.time()
        when = [age_text(it["born"], now)]
        if kind != "folder" and it["mtime"] - it["born"] > DAY and it["mtime"] <= now:
            when.append("последняя правка " + day_text(it["mtime"]))
        site = "" if kind == "folder" else self._site(it)
        if kind == "design" and not site:  # не из интернета: скорее всего, нарисовано здесь
            v["tags"].append(["blur", "Похоже на твою работу"])
        source = {"?": "скачано из интернета", "": ""}.get(site, "скачано с " + site)
        v["about"] = [x for x in [v["title"], *v["about"], *when, source] if x]
        return v

    def _file(self, path: str, it: dict, ext: str) -> Path:
        key = hashlib.sha1(f"{path}|{it['size']}|{it['mtime']}|f".encode("utf-8")).hexdigest()[:20]
        return self.preview_dir / (key + ext)

    def _picture(self, v: dict, dst: Path, w: int, h: int) -> None:
        v.update(kind="image", url="tmp/swipe/" + dst.name, w=w, h=h)

    def _look(self, it: dict, path: str, v: dict) -> None:
        """Чем показать файл этого вида."""
        kind, ext = it["kind"], ext_of(it["name"])
        if kind == "folder":
            self._look_folder(it, path, v)
        elif ext in (".pdf", ".ai", ".ait"):
            dst = self._file(path, it, ".jpg")
            w, h, pages = filepeek.pdf_page(path, dst, swipe.PREVIEW_SIDE)
            self._picture(v, dst, w, h)
            if pages > 1:
                v["about"].append(f"{pages} {plural_ru(pages, ('страница', 'страницы', 'страниц'))}")
        elif ext in (".svg", ".avif", ".gif"):  # окно умеет показывать их само
            v.update(kind="image", url=self.media().url(path))
        elif kind == "image" or ext in (".psd", ".psb"):
            dst = self._file(path, it, ".jpg")
            self._picture(v, dst, *swipe.make_preview(path, dst))
        elif ext in swipe.VIDEO_PLAY:
            v.update(kind="video", url=self.media().url(path))
        elif kind == "audio":
            v.update(kind="audio", url=self.media().url(path))
        elif kind == "font":
            dst = self._file(path, it, ".png")
            f = filepeek.font_sample(path, dst)
            self._picture(v, dst, f["w"], f["h"])
            v["about"] += [f["name"], "" if f["cyr"] else "без русских букв"]
        elif kind == "setup":
            self._learn(it)
            self._look_setup(it, path, v)
        elif ext in (".zip", ".cbz"):
            z = filepeek.zip_list(path)
            v.update(kind="list", list=z["list"], more=z["more"], root=z["root"])
            v["about"].append(f"{z['files']} {plural_ru(z['files'], ('файл', 'файла', 'файлов'))}, распакованным {safety.human(z['size'])}")
            if z["locked"]:
                v["about"].append("под паролем")
        elif kind == "table" and ext in (".xlsx", ".xlsm", ".csv", ".tsv"):
            v.update(kind="table", rows=filepeek.table_rows(path))
        elif ext == ".lnk":
            target = filepeek.lnk_target(path)
            v["lines"] = [target] if target else []
            v["note"] = "Это только ярлык: сама программа или папка останется на месте."
        elif ext in (".url", ".website"):
            v["lines"] = [filepeek.url_target(path)]
        elif ext == ".torrent":
            v["lines"] = [filepeek.torrent_name(path)]
        elif ext in (".epub", ".fb2"):
            v["lines"] = filepeek.book(path)
        else:
            self._look_text(kind, ext, path, it, v)
        if v["kind"] in ("text", "table") and not (v.get("lines") or v.get("rows")):
            v["kind"] = "icon"

    def _look_text(self, kind: str, ext: str, path: str, it: dict, v: dict) -> None:
        if ext in (".kra", ".ora", ".procreate", ".sketch", ".xd", ".pptx", ".ppsx", ".docx", ".odt", ".odp"):
            pic = filepeek.inner_picture(path)
            if pic:
                dst = self._file(path, it, ".jpg")
                self._picture(v, dst, *swipe.make_preview(pic, dst))
                return
        if ext in (".docx", ".odt"):
            v.update(kind="text", lines=filepeek.lines(filepeek.office_text(path)))
        elif kind == "web":
            v.update(kind="text", lines=filepeek.lines(filepeek.web_text(path)))
        elif ext in (".txt", ".md", ".log", ".srt") or kind in ("code", "other"):  # неизвестное: вдруг это текст
            v.update(kind="text", lines=filepeek.lines(filepeek.read_text(path)))

    def _look_setup(self, it: dict, path: str, v: dict) -> None:
        fact = self.live.get(it["rel"]) or {}
        name = fact.get("product") or fact.get("description") or ""
        v["lines"] = [x for x in (" ".join(x for x in (name, fact.get("version")) if x), fact.get("company")) if x]
        inst = fact.get("installed")
        if inst:
            known = not inst["version"] or re.search(r"\d+\.\d", inst["name"])  # версия бывает уже в названии
            v["note"] = "На компьютере уже стоит " + inst["name"] + ("" if known else " " + inst["version"]) + "."
        if path.lower().endswith(".exe"):
            icon = filepeek.exe_icon(path)
            if icon:
                dst = self._file(path, it, ".png")
                dst.parent.mkdir(parents=True, exist_ok=True)
                icon.save(dst, "PNG")
                v["icon"] = "tmp/swipe/" + dst.name

    def _look_folder(self, it: dict, path: str, v: dict) -> None:
        self._learn(it)
        v.update(size=it["size"], files=it["files"], kind="list", **filepeek.folder_list(path))
        if it.get("denied"):  # внутри нашлась база 1С: удалить не выйдет, скажем сразу
            v["note"] = it["denied"]
        count: dict[str, int] = {}
        pictures: list[str] = []
        seen, stack = 0, [path]
        while stack and seen < PEEK_ENTRIES:
            try:
                with os.scandir(stack.pop(0)) as es:
                    for e in sorted(es, key=lambda x: x.name.lower()):
                        seen += 1
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                            continue
                        k = kind_of(e.name)
                        count[k] = count.get(k, 0) + 1
                        if k == "image" and len(pictures) < 12 and ext_of(e.name) not in (".svg", ".ico", ".avif"):
                            pictures.append(e.path)
            except OSError:
                continue
        top = sorted(count.items(), key=lambda kv: -kv[1])[:3]
        v["about"].append(", ".join(f"{n} {plural_ru(n, KINDS[k][2])}" for k, n in top))
        if it.get("program"):
            v["tags"].append(["blur", "Программа работает прямо отсюда"])
        elif PROGRAM_DATA.match(it["name"]):
            v["tags"].append(["blur", "Здесь программа хранит своё"])
        elif len(pictures) > 1 and count.get("image", 0) * 2 >= sum(count.values()):  # папка с картинками: показать их
            dst = self._file(path, it, ".jpg")
            w, h = filepeek.mosaic(pictures, dst)
            if w:
                self._picture(v, dst, w, h)


# ------------------------------------------------------------------ быстрый выбор
PLACES = (("downloads", "📥", "Загрузки", "Downloads"), ("desktop", "🖥️", "Рабочий стол", "Desktop"),
          ("documents", "🗂️", "Документы", "Documents"))


def places(base: Path, cleaner, dirs: str = "whole") -> list[dict]:
    """Кнопки «Загрузки», «Рабочий стол», «Документы»: где лежат, сколько там всего и сколько ещё не решено."""
    out, guard, progress = [], Guard(cleaner), swipe.Progress(base, "-files")
    for key, icon, name, english in PLACES:
        path = safety.known_folder(safety.KNOWN_FOLDERS[key]) or os.path.join(cleaner.zones.profile, english)
        if not os.path.isdir(path) or guard.root(path):
            continue
        items, _ = scan(path, dirs, guard)
        st = progress.load(os.path.abspath(path))
        sigs = st.get("sigs") or {}
        fresh = sum(1 for it in items if it["rel"] not in st["marks"] or sigs.get(it["rel"]) != sig_of(it))
        out.append({"key": key, "icon": icon, "name": name, "path": path, "files": sum(it["kind"] != "folder" for it in items),
                    "folders": sum(it["kind"] == "folder" for it in items), "size": sum(it["size"] for it in items),
                    "fresh": fresh, "seen": bool(st["marks"])})
    return out
