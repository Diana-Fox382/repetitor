"""Подготовка текста ответа к озвучке.

В голосовом режиме модель пишет в начале ответа блок ```speak с короткой
устной версией. Здесь мы достаём этот блок прямо из потока, пока ответ
ещё пишется, режем его на фразы и приводим их к виду, который синтезатор
прочитает правильно: без разметки, с числами словами и английскими словами
русскими буквами.

Модуль не зависит от тяжёлых библиотек и проверяется отдельно.
"""
from __future__ import annotations

import re

try:  # числа словами; без библиотеки читаем по цифрам
    from num2words import num2words as _num2words
except Exception:  # pragma: no cover
    _num2words = None

_SPEAK_FULL = re.compile(r"```[ \t]*speak[^\n]*\n(.*?)```", re.S | re.I)
_SPEAK_OPEN = re.compile(r"```[ \t]*speak[^\n]*\n", re.I)
_FENCE_FULL = re.compile(r"```[^\n]*\n.*?```", re.S)
_FENCE_TAIL = re.compile(r"```.*$", re.S)
_RAW_SVG = re.compile(r"<svg\b[\s\S]*?(?:</svg\s*>|$)", re.I)


def extract_speak(text: str) -> tuple[str | None, bool]:
    """Содержимое блока speak и признак, что блок уже закрыт."""
    m = _SPEAK_FULL.search(text)
    if m:
        return m.group(1), True
    m = _SPEAK_OPEN.search(text)
    if m:
        return text[m.end():], False
    return None, False


def strip_speak(text: str) -> str:
    return _SPEAK_FULL.sub("", text)


def spoken_body(text: str) -> str:
    """Текст ответа без блоков кода и SVG. Начало не меняется по мере роста текста."""
    t = _SPEAK_FULL.sub("\n", text)
    t = _FENCE_FULL.sub("\n", t)
    t = _FENCE_TAIL.sub("", t)
    t = _RAW_SVG.sub("", t)
    return t


# ------------------------------------------------------------------ фразы

_SENT_END = re.compile(r"[.!?…]+[»\"')\]]*(?=\s)|\n")
_LIST_MARK = re.compile(r"^\s*\d+[.)]$")
# «т. е.», «и т.д.», «см.», «рис.»: точка после сокращения не конец фразы
_ABBR_END = re.compile(r"(?:^|[\s(«\"])(?:т\.\s?[едп]|т|е|д|п|см|рис|стр|напр|англ|др|пр|ок|мин|макс|ср)\.$", re.I)


def split_complete(text: str, final: bool) -> tuple[list[str], int]:
    """Режет на законченные фразы. Возвращает фразы и сколько символов съедено."""
    sentences: list[str] = []
    start = 0
    for m in _SENT_END.finditer(text):
        piece = text[start:m.end()]
        if _LIST_MARK.match(piece):  # «1.» в начале пункта списка
            continue
        if piece[-1:] == "." and _ABBR_END.search(piece.rstrip()):
            continue
        if piece.strip():
            sentences.append(piece.strip())
        start = m.end()
    if final:
        tail = text[start:].strip()
        if tail:
            sentences.append(tail)
        start = len(text)
    return sentences, start


def chunk_long(s: str, limit: int = 200) -> list[str]:
    """Слишком длинную фразу делим по запятым, чтобы синтезатор не захлёбывался."""
    if len(s) <= limit:
        return [s]
    parts, cur = [], ""
    for piece in re.split(r"(?<=[,;:])\s+", s):
        if cur and len(cur) + len(piece) + 1 > limit:
            parts.append(cur)
            cur = piece
        else:
            cur = f"{cur} {piece}".strip()
    if cur:
        parts.append(cur)
    out = []
    for p in parts:  # совсем без запятых: режем по словам
        while len(p) > limit:
            cut = p.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    return out


# ------------------------------------------------------------------ английский, клавиши, числа

_LETTERS = {
    "a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч",
    "i": "ай", "j": "джей", "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "оу", "p": "пи",
    "q": "кью", "r": "ар", "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл ю", "x": "икс",
    "y": "уай", "z": "зет",
}
_KEYS = {
    "ctrl": "контрол", "control": "контрол", "shift": "шифт", "alt": "альт", "enter": "энтер",
    "esc": "эскейп", "escape": "эскейп", "tab": "таб", "space": "пробел", "win": "вин",
    "cmd": "команд", "del": "делит", "delete": "делит", "backspace": "бэкспейс", "home": "хоум",
    "end": "энд", "insert": "инсерт", "pageup": "пейдж ап", "pagedown": "пейдж даун",
}
_TERMS = {
    "illustrator": "иллюстратор", "photoshop": "фотошоп", "adobe": "адоби", "tool": "тул",
    "tools": "тулз", "width": "видс", "pen": "пен", "direct": "директ", "selection": "селекшн",
    "anchor": "анкор", "point": "поинт", "points": "поинтс", "stroke": "строук", "fill": "филл",
    "layers": "лэйерс", "layer": "лэйер", "pathfinder": "пасфайндер", "shape": "шейп",
    "builder": "билдер", "outline": "аутлайн", "expand": "экспанд", "appearance": "эпиранс",
    "live": "лайв", "corners": "корнерс", "corner": "корнер", "object": "обджект",
    "objects": "обджектс", "path": "пас", "effect": "эффект", "window": "виндоу", "view": "вью",
    "edit": "эдит", "select": "селект", "type": "тайп", "brush": "браш", "brushes": "брашес",
    "blob": "блоб", "art": "арт", "profile": "профайл", "profiles": "профайлс", "round": "раунд",
    "cap": "кэп", "miter": "майтер", "join": "джойн", "bevel": "бэвел", "limit": "лимит",
    "properties": "пропертиз", "swatches": "свотчес", "artboard": "артборд",
    "gradient": "градиент", "eyedropper": "айдроппер", "zoom": "зум", "smooth": "смус",
    "pencil": "пенсил", "paintbrush": "пейнтбраш", "eraser": "ирейзер", "curvature": "кёрвачер",
    "group": "груп", "ungroup": "ангруп", "symbol": "симбол", "blend": "бленд", "mesh": "меш",
    "flip": "флип", "along": "элонг", "across": "экросс", "side": "сайд", "total": "тотал",
    "image": "имидж", "trace": "трейс", "preview": "превью", "mode": "мод", "add": "эд",
    "to": "ту", "on": "он", "top": "топ", "align": "элайн", "transform": "трансформ",
    "unite": "юнайт", "minus": "майнус", "front": "фронт", "back": "бэк", "paste": "пейст",
    "in": "ин", "place": "плейс", "file": "файл", "export": "экспорт", "save": "сейв",
    "as": "эз", "new": "нью", "document": "документ", "color": "колор", "panel": "панел",
    "menu": "меню", "the": "зе", "and": "энд", "of": "оф", "for": "фор", "with": "виз",
    "settings": "сеттингс", "show": "шоу", "widget": "виджет", "hide": "хайд",
    "convert": "конверт", "ok": "окей", "cancel": "кэнсел", "apply": "эплай",
    "relative": "рэлатив", "absolute": "эбсолют", "rotate": "ротейт", "reflect": "рифлект",
    "scale": "скейл", "warp": "ворп", "free": "фри", "rectangle": "ректэнгл",
    "ellipse": "эллипс", "polygon": "полигон", "star": "стар", "line": "лайн", "knife": "найф",
    "scissors": "сизорс", "hand": "хэнд", "undo": "андо", "redo": "ридо", "lock": "лок",
    "graphic": "график", "styles": "стайлз", "style": "стайл", "character": "кэрэктер",
    "paragraph": "параграф", "opacity": "опасити", "transparency": "транспаренси",
    "blending": "блендинг", "multiply": "малтиплай", "screen": "скрин", "overlay": "оверлей",
    "unity": "юнити", "hierarchy": "хайрарки", "inspector": "инспектор", "console": "консоль", "project": "проджект",
    "scene": "син", "game": "гейм", "play": "плей", "pause": "поз", "component": "компонент", "components": "компонентс",
    "gameobject": "геймобджект", "rigidbody": "риджидбоди", "collider": "коллайдер", "trigger": "триггер", "is": "из",
    "prefab": "префаб", "asset": "ассет", "assets": "ассетс", "package": "пэкидж", "manager": "менеджер",
    "build": "билд", "animator": "аниматор", "animation": "анимейшн", "controller": "контроллер", "canvas": "канвас",
    "camera": "камера", "main": "мейн", "light": "лайт", "directional": "дирекшнл", "cube": "кьюб", "sphere": "сфиа",
    "plane": "плейн", "position": "позишн", "rotation": "ротейшн", "mass": "масс", "gravity": "грэвити", "use": "юз",
    "script": "скрипт", "create": "криэйт", "empty": "эмпти", "start": "старт", "update": "апдейт", "input": "инпут",
    "system": "систем", "physics": "физикс", "box": "бокс", "capsule": "капсул", "sprite": "спрайт", "renderer": "рендерер",
    "material": "матириал", "shader": "шейдер", "cinemachine": "синемашин", "player": "плеер", "sorting": "сортинг",
    "order": "ордер", "tag": "тэг", "static": "стэтик", "button": "баттон", "event": "ивент", "youtube": "ютуб",
    "enter": "энтер", "exit": "экзит", "null": "нал", "reference": "референс", "exception": "эксепшн", "fixed": "фиксд",
    "collision": "коллижн", "time": "тайм", "delta": "дельта", "get": "гет", "set": "сет", "private": "прайват",
}
_DIGRAPHS = [("sh", "ш"), ("ch", "ч"), ("th", "с"), ("ph", "ф"), ("oo", "у"), ("ee", "и"),
             ("ea", "и"), ("ou", "ау"), ("ck", "к"), ("qu", "кв"), ("wh", "в"), ("ay", "эй"),
             ("ey", "эй"), ("ai", "эй"), ("oa", "оу"), ("ow", "оу"), ("kn", "н")]
_SINGLE = dict(zip("abcdefghijklmnopqrstuvwxyz",
                   ["а", "б", "к", "д", "е", "ф", "г", "х", "и", "дж", "к", "л", "м", "н", "о", "п",
                    "к", "р", "с", "т", "у", "в", "в", "кс", "и", "з"]))
_DIGITS = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
# русские сокращения из 1С и бухгалтерии: синтезатор сам их не прочитает
_RU_ABBR = {
    "НДФЛ": "эн дэ эф эл", "СНИЛС": "снилс", "ИНН": "и эн эн", "КПП": "ка пэ пэ", "РСВ": "эр эс вэ",
    "ЕФС": "е эф эс", "СФР": "эс эф эр", "ФСС": "эф эс эс", "ПФР": "пэ эф эр", "ФНС": "эф эн эс",
    "ЕНП": "е эн пэ", "ЕНС": "е эн эс", "КБК": "ка бэ ка", "ОКТМО": "октмо", "МРОТ": "мрот",
    "ГПХ": "гэ пэ ха", "ЗУП": "зуп", "ИТС": "и тэ эс", "ЕЦП": "е цэ пэ", "СЭДО": "сэдо",
    "ЭЛН": "э эл эн", "НДС": "эн дэ эс", "ИП": "и пэ", "ООО": "о о о", "ТК": "тэ ка", "РФ": "эр эф",
}
_RU_ABBR_RE = re.compile(r"(?<![А-ЯЁа-яё])(" + "|".join(sorted(_RU_ABBR, key=len, reverse=True)) + r")(?![А-ЯЁа-яё])")
_ONE_C_RE = re.compile(r"(?<!\w)1\s?[СC](?!\w)")
_SHARP_RE = re.compile(r"(?<!\w)[СC]#(?!\w)")


def _number_words(num: str) -> str:
    try:
        value = float(num.replace(",", ".")) if ("." in num or "," in num) else int(num)
        if _num2words is not None:
            return _num2words(value, lang="ru")
    except (ValueError, OverflowError, NotImplementedError):
        pass
    return " ".join(_DIGITS[int(d)] for d in num if d.isdigit())


def _translit_word(word: str) -> str:
    low = word.lower()
    if low in _TERMS:
        return _TERMS[low]
    parts = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", word).split()
    if len(parts) > 1:  # OnTriggerEnter, MeshRenderer: имена из кода читаем по словам
        return " ".join(map(_translit_word, parts))
    if word.isupper() and len(word) <= 5:  # SVG, RGB, UI: по буквам
        return " ".join(_LETTERS.get(ch, ch) for ch in low)
    out, i = [], 0
    while i < len(low):
        pair = low[i:i + 2]
        hit = next((ru for en, ru in _DIGRAPHS if pair == en), None)
        if hit:
            out.append(hit)
            i += 2
            continue
        out.append(_SINGLE.get(low[i], ""))
        i += 1
    res = "".join(out)
    if len(low) > 3 and low.endswith("e") and not low.endswith("ee"):
        res = res[:-1]
    return res


def _key_combo(m: re.Match) -> str:
    parts = [p for p in re.split(r"\s*\+\s*", m.group(0)) if p]
    words = []
    for p in parts:
        low = p.lower()
        if low in _KEYS:
            words.append(_KEYS[low])
        elif re.fullmatch(r"f\d{1,2}", low):
            words.append("эф " + _number_words(low[1:]))
        elif len(p) == 1 and p.isalpha():
            words.append(_LETTERS.get(low, p))
        elif p.isdigit():
            words.append(_number_words(p))
        else:
            words.append(_translit_word(p))
    return " ".join(words)


_COMBO_RE = re.compile(r"\b(?:Ctrl|Control|Shift|Alt|Win|Cmd)(?:\s*\+\s*[A-Za-z0-9]+)+\b", re.I)
_FKEY_RE = re.compile(r"\bF(\d{1,2})\b")
_UNITS = [
    (r"px\b|пикс\.?(?!\w)", ("пиксель", "пикселя", "пикселей")),
    (r"pt\b|пт\b", ("пункт", "пункта", "пунктов")),
    (r"%", ("процент", "процента", "процентов")),
    (r"°", ("градус", "градуса", "градусов")),
    (r"mm\b|мм\b", ("миллиметр", "миллиметра", "миллиметров")),
    (r"cm\b|см\b", ("сантиметр", "сантиметра", "сантиметров")),
]
_UNIT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(" + "|".join(f"(?:{p})" for p, _ in _UNITS) + ")", re.I)
_ABBR = [(r"\bт\.\s?е\.", "то есть"), (r"\bт\.\s?д\.", "так далее"), (r"\bт\.\s?п\.", "тому подобное"),
         (r"(?<!\d)(?<!\d\s)\bсм\.(?=\s)", "смотри"), (r"\bрис\.", "рисунок"), (r"\bнапр\.", "например"),
         (r"\bангл\.", "по-английски"), (r"\bмакс\.", "максимум"), (r"\bмин\.", "минимум")]
_SYMBOLS = [("&", " и "), ("=", " равно "), ("~", " около "), ("≈", " около "), ("/", ", "),
            ("\\", ", "), ("_", " "), (">", ", "), ("<", ", "), ("(", ", "), (")", ", "),
            ("[", ", "), ("]", ", "), ("{", ", "), ("}", ", "), ("#", " "), ("№", " номер ")]


# num2words всегда считает в мужском роде, а минута и секунда женского: «одну минуту», «две секунды»
_FEM_RE = re.compile(r"\b(один|два)(?=\s+(?:минут|секунд)([аыу])\b)")


def _feminine(m: re.Match) -> str:
    return "две" if m.group(1) == "два" else "одну" if m.group(2) == "у" else "одна"


def _plural(num: str, forms: tuple[str, str, str]) -> str:
    if "." in num or "," in num:
        return forms[1]  # «две целых пять десятых пикселя»
    n = int(num) % 100
    if 11 <= n <= 14:
        return forms[2]
    n %= 10
    return forms[0] if n == 1 else forms[1] if 2 <= n <= 4 else forms[2]


def _unit(m: re.Match) -> str:
    num, unit = m.group(1), m.group(2)
    for pat, forms in _UNITS:
        if re.fullmatch(pat, unit, re.I):
            return f"{_number_words(num)} {_plural(num, forms)}"
    return m.group(0)


def normalize_for_tts(s: str) -> str:
    """Одна фраза -> текст, который русский синтезатор прочитает без запинок."""
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"^\s*(#{1,6}|>|[-*•]|\d+[.)])\s+", "", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])", "", s)
    s = s.replace("|", ", ").replace("→", ", ").replace("←", ", ").replace("×", " на ")
    s = re.sub(r"#[0-9a-fA-F]{3,8}\b", "", s)  # коды цветов вслух не нужны
    for pat, rep in _ABBR:  # сокращение в конце фразы сохраняет точку
        s = re.sub(pat + r"(?=\s+(?-i:[А-ЯЁA-Z])|\s*$)", rep + ".", s, flags=re.I)
        s = re.sub(pat, rep, s, flags=re.I)
    s = _ONE_C_RE.sub("один эс", s)
    s = _SHARP_RE.sub("си шарп", s)
    s = _RU_ABBR_RE.sub(lambda m: _RU_ABBR[m.group(1)], s)
    s = _COMBO_RE.sub(_key_combo, s)
    s = _FKEY_RE.sub(lambda m: "эф " + _number_words(m.group(1)), s)
    s = _UNIT_RE.sub(_unit, s)
    s = re.sub(r"\d+(?:[.,]\d+)?", lambda m: _number_words(m.group(0)), s)
    s = _FEM_RE.sub(_feminine, s)
    s = re.sub(r"[A-Za-z][A-Za-z']*", lambda m: _KEYS.get(m.group(0).lower()) or _translit_word(m.group(0)), s)
    s = s.replace("+", " плюс ")
    for sym, rep in _SYMBOLS:
        s = s.replace(sym, rep)
    s = re.sub(r"[^\w\s.,!?…:;\-—«»\"']", " ", s)
    s = re.sub(r"\s+([.,!?…:;])", r"\1", s)
    s = re.sub(r"([,:;])(?:\s*[,:;])+", r"\1", s)       # «, ,» после замен
    s = re.sub(r"(^|[.!?…])\s*[,:;]\s*", r"\1 ", s)    # запятая в начале фразы
    s = re.sub(r"[,:;]\s*([.!?…])", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip(" ,;:")
    return s if re.search(r"[А-Яа-яЁё]", s) else ""


# ------------------------------------------------------------------ поток ответа

class SpeechFeeder:
    """Получает куски ответа по мере написания и отдаёт новые фразы для озвучки.

    mode="short": озвучивается блок ```speak (если модель его не написала,
    то первые fallback_sentences фраз ответа). mode="detail": тоже блок speak, он длиннее,
    а без него звучат первые пять фраз. mode="full": весь текст.
    """

    def __init__(self, mode: str = "short", fallback_sentences: int | None = None, wait_chars: int = 300):
        self.mode = mode
        if fallback_sentences is None:
            fallback_sentences = 5 if mode == "detail" else 2
        self.fallback_sentences = fallback_sentences
        self.wait_chars = wait_chars
        self.raw = ""
        self.pos = 0
        self.basis: str | None = None   # "speak", "body" или "fallback"
        self.spoken = 0

    def feed(self, delta: str) -> list[str]:
        self.raw += delta
        return self._take(final=False)

    def finish(self) -> list[str]:
        return self._take(final=True)

    def _source(self, final: bool) -> tuple[str | None, bool]:
        if self.mode == "full":
            self.basis = "body"
            return spoken_body(self.raw), final
        content, complete = extract_speak(self.raw)
        if self.basis in (None, "speak") and content is not None:
            self.basis = "speak"
            return content, final or complete
        if self.basis is None:
            if not final and len(self.raw) < self.wait_chars:
                return None, False  # блок speak может появиться чуть позже
            self.basis = "fallback"
        if self.basis == "fallback":
            return spoken_body(self.raw), final
        return None, False

    def _take(self, final: bool) -> list[str]:
        if self.mode == "off":
            return []
        text, is_final = self._source(final)
        if text is None or self.pos > len(text):
            return []
        pieces, used = split_complete(text[self.pos:], is_final)
        self.pos += used
        out: list[str] = []
        for p in pieces:
            if self.basis == "fallback" and self.spoken >= self.fallback_sentences:
                break
            norm = normalize_for_tts(p)
            if norm:
                out.extend(chunk_long(norm))
                self.spoken += 1
        return out


# ----------------------------------------------------------------- пункты, которые называет голос
# Пометки на экране появляются вместе с голосом: «Первое…» показывает пункт 1, «второе…» пункт 2.
_ORDINAL_STEMS = (
    (1, r"перв(?:ое|ый|ая|ую|ого|ой|ом|ым|ые|ых|ыми)|во-первых"),
    (2, r"втор(?:ое|ой|ая|ую|ого|ом|ым|ые|ых|ыми)|во-вторых"),
    (3, r"трет(?:ье|ий|ья|ью|ьего|ьей|ьем|ьим|ьи|ьих|ьими)|в-третьих"),
    (4, r"четв[её]рт(?:ое|ый|ая|ую|ого|ой|ом|ым|ые|ых)|в-четв[её]ртых"),
    (5, r"пят(?:ое|ый|ая|ую|ого|ой|ом|ым|ые|ых)|в-пятых"),
    (6, r"шест(?:ое|ой|ая|ую|ого|ом|ым|ые|ых)|в-шестых"),
    (7, r"седьм(?:ое|ой|ая|ую|ого|ом|ым|ые|ых)|в-седьмых"),
    (8, r"восьм(?:ое|ой|ая|ую|ого|ом|ым|ые|ых)|в-восьмых"),
    (9, r"девят(?:ое|ый|ая|ую|ого|ой|ом|ым|ые|ых)"),
    (10, r"десят(?:ое|ый|ая|ую|ого|ой|ом|ым|ые|ых)"),
)
_CARDINAL = {"один": 1, "одна": 1, "одно": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
             "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10}
_ORDINAL_RE = [(n, re.compile(r"(?<![а-яё-])(?:" + stem + r")(?![а-яё])", re.I)) for n, stem in _ORDINAL_STEMS]
_LABELED_RE = re.compile(r"(?<![а-яё])(?:номер|пункт|пункте|пунктом|цифр[аеуой]|кружок|кружке|кружком|"
                         r"метк[аеуи]|пометк[аеуи])\s+(?:№\s*)?(" + "|".join(_CARDINAL) + r"|\d{1,2})(?![а-яё\d])",
                         re.I)


def ordinals(text: str) -> list[int]:
    """Номера пунктов, которые называет фраза, по порядку: «Первое… второе…» -> [1, 2],
    «пункт три» -> [3]. Повторы не дублируются."""
    found = []
    for n, rx in _ORDINAL_RE:
        found += [(m.start(), n) for m in rx.finditer(text or "")]
    for m in _LABELED_RE.finditer(text or ""):
        w = m.group(1).lower()
        found.append((m.start(), int(w) if w.isdigit() else _CARDINAL[w]))
    out = []
    for _, n in sorted(found):
        if n not in out:
            out.append(n)
    return out
