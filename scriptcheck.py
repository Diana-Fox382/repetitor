"""Проверка скрипта для Illustrator перед запуском («Сделай за меня»).

Раньше скрипт проверялся поиском слов: есть ли в нём File или Folder рядом с remove, rename и
подобным. Такую проверку легко пройти, даже не желая того: app.activeDocument.fullName.remove()
удаляет файл работы без единого слова File, REP.doc.save() сохраняет поверх, а имя, собранное из
кусочков ("Fi" + "le") или взятое через obj[имя], поиск слов не видит вовсе.

Теперь так:
1. Скрипт разбирается на части так же, как его читает сам JavaScript: строки, комментарии,
   регулярные выражения, числа и имена отдельно. Слово в строке или комментарии ничему не мешает,
   а имя в коде видно всегда, как его ни прячь.
2. Запрещены имена, через которые скрипт добирается до файлов на диске (File, Folder, fullName,
   path, file...), сохраняет, закрывает, экспортирует или печатает документ, выполняет код из
   строки (eval, Function, constructor, $...) или говорит с другими программами и сетью.
3. Обращение через квадратные скобки obj[...] может достать любое свойство по имени, собранному
   уже во время работы. Поэтому каждое такое место в коде модели оборачивается в __REP_index(...):
   номер проходит, всё остальное останавливает скрипт с понятной ошибкой.
4. Всё, что нельзя разобрать однозначно, не запускается: лучше лишний отказ, чем пропуск.

Скрипты «Сделай за меня» рисуют и меняют объекты в открытом документе. Файлы на диске убирает
только уборка (safety.py), с проверками и подтверждением.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

GUARD_NAME = "__REP_index"
# Проверка квадратных скобок во время работы: её объявление стоит перед кодом модели.
GUARD_JS = """var __REP_Error = Error;
function __REP_index(k, line) {
    if (arguments.length !== 2 || typeof k !== "number") {
        throw new __REP_Error("Скрипт остановлен в строке " + line + ": в квадратных скобках можно писать только номер, "
            + "например items[i]. Объект по имени ищи через getByName(\\"имя\\"), свойство пиши через точку.");
    }
    return k;
}
"""

_FILES = "это доступ к файлам на диске"
_SAVE = "это сохранение, закрытие, экспорт или печать файла"
_CODE = "так скрипт может выполнить код из строки или обойти проверку"
_OUTSIDE = "это связь с другими программами, сетью или настройками Illustrator"
_TAIL = ("Скрипты «Сделай за меня» только рисуют и меняют объекты в открытом документе, "
         "а файлы на диске убираются только через уборку, с проверками и подтверждением.")

# Нельзя нигде: ни как имя, ни после точки.
BANNED_ANYWHERE = {
    "File": _FILES, "Folder": _FILES, "XMPFile": _FILES,
    "Socket": _OUTSIDE, "ExternalObject": _OUTSIDE, "BridgeTalk": _OUTSIDE, "HttpConnection": _OUTSIDE,
    "XMPMeta": _OUTSIDE, "system": _OUTSIDE, "callSystem": _OUTSIDE, "getenv": _OUTSIDE, "setenv": _OUTSIDE,
    "sendScriptMessage": _OUTSIDE, "loadAction": _OUTSIDE, "unloadAction": _OUTSIDE,
    "eval": _CODE, "Function": _CODE, "$": _CODE, "constructor": _CODE, "caller": _CODE, "callee": _CODE,
    "reflect": _CODE, "watch": _CODE, "unwatch": _CODE, "global": _CODE, "evalFile": _CODE,
    "getOwnPropertyDescriptor": _CODE, "defineProperty": _CODE, "defineProperties": _CODE,
    "Proxy": _CODE, "Reflect": _CODE, "scheduleTask": _CODE, "executeScript": _CODE, "doScript": _CODE,
    "Window": _CODE, "ScriptUI": _CODE,
}
# Нельзя как свойство (после точки). Как имя своей переменной можно: var path = ... ничего не открывает.
BANNED_PROPERTY = {
    "fullName": _FILES, "path": _FILES, "file": _FILES, "fsName": _FILES, "absoluteURI": _FILES,
    "fileName": _FILES, "getFiles": _FILES, "rename": _FILES, "execute": _FILES, "open": _FILES,
    "relink": _FILES, "colorSettingsList": _FILES, "PPDFileList": _FILES, "getPPDFileInfo": _FILES,
    "getPresetFileOfType": _FILES, "getIsFileOpen": _FILES, "loadColorSettings": _FILES, "showPresets": _FILES,
    "importCharacterStyles": _FILES, "importParagraphStyles": _FILES, "importPDFPreset": _FILES,
    "importPrintPreset": _FILES, "importPerspectiveGridPreset": _FILES, "importVariables": _FILES,
    "save": _SAVE, "saveAs": _SAVE, "saveNoUI": _SAVE, "saved": _SAVE, "close": _SAVE, "quit": _SAVE,
    "print": _SAVE, "exportFile": _SAVE, "exportForScreens": _SAVE, "exportPDFPreset": _SAVE,
    "exportPrintPreset": _SAVE, "exportPerspectiveGridPreset": _SAVE, "exportVariables": _SAVE,
    "imageCapture": _SAVE, "windowCapture": _SAVE,
    "preferences": _OUTSIDE, "saveWorkspace": _OUTSIDE, "deleteWorkspace": _OUTSIDE,
}
# Команды меню, которые трогают файлы, документ целиком, другие программы или сеть.
MENU_DENY = ("save", "export", "package", "collect", "close", "quit", "exit", "revert", "print", "place",
             "open", "new", "script", "action", "batch", "cloud", "share", "publish", "librar", "stock",
             "link", "embed", "import", "browse", "download", "upload", "sync", "preference", "workspace",
             "plugin", "extension", "update", "help", "web", "mail")

KEYWORDS = frozenset(("break case catch continue default delete do else finally for function if in "
                      "instanceof new return switch this throw try typeof var void while with "
                      "null true false").split())
VALUE_KEYWORDS = frozenset(("this", "null", "true", "false"))
HEADER_KEYWORDS = frozenset(("if", "while", "for", "with", "switch", "catch"))
PUNCT = sorted((">>>= === !== >>> <<= >>= == != <= >= && || ++ -- += -= *= %= &= |= ^= << >> "
                "{ } ( ) [ ] ; , < > + - * % & | ^ ! ~ ? : = .").split(), key=len, reverse=True)
CLOSER = {")": "(", "]": "[", "}": "{"}
DIGITS = "0123456789"
HEX = DIGITS + "abcdefABCDEF"
_DIRECTIVE = re.compile(r"@\s*(?:include|includepath|target|targetengine|script|strict|engine)\b", re.I)


class ScriptProblem(Exception):
    def __init__(self, line: int, text: str):
        super().__init__(text)
        self.line = line
        self.text = text


@dataclass
class Tok:
    kind: str           # name, num, str, regex, punct
    value: str
    line: int
    start: int
    end: int
    header: bool = False   # ) закрывает заголовок if/while/for/switch/catch
    member: bool = False   # [ это obj[...], а не массив; ] закрывает такой [
    open_line: int = 0     # у закрывающей скобки: строка, где стоит открывающая


def _id_start(c: str) -> bool:
    return c in "$_" or unicodedata.category(c) in ("Lu", "Ll", "Lt", "Lm", "Lo", "Nl")


def _id_part(c: str) -> bool:
    return _id_start(c) or c in "\u200c\u200d" or unicodedata.category(c) in ("Mn", "Mc", "Nd", "Pc")


def _space(c: str) -> bool:
    return c in " \t\v\f" or unicodedata.category(c) == "Zs"


def _is_property(toks: list[Tok], i: int) -> bool:
    """Имя стоит после точки: obj.имя."""
    return i > 0 and toks[i - 1].kind == "punct" and toks[i - 1].value == "."


def _ends_expression(toks: list[Tok]) -> bool | None:
    """Закончилось ли перед этим местом выражение. От этого зависит, что значат / и [:
    деление или регулярное выражение, obj[...] или новый массив. None: по записи не понять."""
    if not toks:
        return False
    t = toks[-1]
    if t.kind in ("num", "str", "regex"):
        return True
    if t.kind == "name":
        if _is_property(toks, len(toks) - 1):  # obj.if[...] это свойство, а не слово if
            return True
        return t.value not in KEYWORDS or t.value in VALUE_KEYWORDS
    if t.value == ")":
        return not t.header
    if t.value == "]":
        return True
    if t.value in ("}", "++", "--"):
        return None
    return False


def _directive(body: str, line: int) -> None:
    if body.strip().startswith("@") or _DIRECTIVE.search(body):
        raise ScriptProblem(line, "служебная команда ExtendScript в комментарии (//@include и подобные)")


def _scan_string(src: str, i: int, line: int) -> int:
    q, j, n = src[i], i + 1, len(src)
    while j < n:
        ch = src[j]
        if ch == q:
            return j + 1
        if ch == "\n" or (ch == "\\" and j + 1 < n and src[j + 1] == "\n"):
            break
        j += 2 if ch == "\\" else 1
    raise ScriptProblem(line, "строка в кавычках не закрыта до конца строки")


def _scan_regex(src: str, i: int, line: int) -> int:
    j, n, in_class = i + 1, len(src), False
    while j < n:
        ch = src[j]
        if ch == "\n" or (ch == "\\" and j + 1 < n and src[j + 1] == "\n"):
            break
        if ch == "\\":
            j += 2
            continue
        if in_class:
            if ch == "/":  # старый ES3 закончил бы выражение здесь, а новый нет: прочтения разошлись бы
                raise ScriptProblem(line, "знак / внутри [...] в регулярном выражении, пиши \\/")
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "/":
            j += 1
            while j < n and _id_part(src[j]):
                j += 1
            return j
        j += 1
    raise ScriptProblem(line, "регулярное выражение /…/ не закрыто")


def _scan_number(src: str, i: int, line: int) -> int:
    n, j = len(src), i
    if src.startswith(("0x", "0X"), i):
        j = i + 2
        while j < n and src[j] in HEX:
            j += 1
        if j == i + 2:
            raise ScriptProblem(line, "непонятное число")
    else:
        while j < n and src[j] in DIGITS:
            j += 1
        if j < n and src[j] == ".":
            j += 1
            while j < n and src[j] in DIGITS:
                j += 1
        if j < n and src[j] in "eE":
            k = j + 1
            if k < n and src[k] in "+-":
                k += 1
            if not (k < n and src[k] in DIGITS):
                raise ScriptProblem(line, "непонятное число")
            j = k
            while j < n and src[j] in DIGITS:
                j += 1
    if j < n and (_id_part(src[j]) or src[j] == "\\"):
        raise ScriptProblem(line, "непонятное число")
    return j


def tokenize(src: str) -> list[Tok]:
    """Скрипт -> части по правилам JavaScript (ES3, как в ExtendScript). Заодно проверяет,
    что скобки сходятся, и отмечает, где obj[...], а где новый массив."""
    toks: list[Tok] = []
    stack: list[Tok] = []  # открытые ( [ {
    i, n, line = 0, len(src), 1
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if _space(c):
            i += 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            _directive(src[i + 2:j], line)
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise ScriptProblem(line, "комментарий /* не закрыт")
            _directive(src[i + 2:j], line)
            line += src.count("\n", i, j)
            i = j + 2
            continue
        if c == "/":
            ends = _ends_expression(toks)
            if ends is None:
                raise ScriptProblem(line, f"после «{toks[-1].value}» непонятно, деление это или регулярное выражение")
            if not ends:
                j = _scan_regex(src, i, line)
                toks.append(Tok("regex", src[i:j], line, i, j))
            else:
                op = "/=" if src.startswith("/=", i) else "/"
                j = i + len(op)
                toks.append(Tok("punct", op, line, i, j))
            i = j
            continue
        if c in "'\"":
            j = _scan_string(src, i, line)
            toks.append(Tok("str", src[i:j], line, i, j))
            i = j
            continue
        if c in DIGITS or (c == "." and i + 1 < n and src[i + 1] in DIGITS):
            j = _scan_number(src, i, line)
            toks.append(Tok("num", src[i:j], line, i, j))
            i = j
            continue
        if _id_start(c):
            j = i + 1
            while j < n and _id_part(src[j]):
                j += 1
            if j < n and src[j] == "\\":
                raise ScriptProblem(line, "обратная косая черта \\ в имени")
            toks.append(Tok("name", src[i:j], line, i, j))
            i = j
            continue
        if c == "#":
            raise ScriptProblem(line, "служебная команда ExtendScript (#include и подобные)")
        if c == "\\":
            raise ScriptProblem(line, "обратная косая черта \\ вне строки")
        op = next((p for p in PUNCT if src.startswith(p, i)), None)
        if op is None:
            raise ScriptProblem(line, f"непонятный знак «{c}»")
        t = Tok("punct", op, line, i, i + len(op))
        if op.startswith("<") and _ends_expression(toks) is not True:
            # «<» там, где ждут значение, в ExtendScript это XML-запись (E4X): внутри неё кавычка не открывает
            # строку, и код за ней прочитался бы не так, как его видит проверка
            raise ScriptProblem(line, "XML-запись <...> (E4X)")
        if op in ("(", "[", "{"):
            if op == "(":
                prev = toks[-1] if toks else None
                t.header = bool(prev and prev.kind == "name" and prev.value in HEADER_KEYWORDS
                                and not _is_property(toks, len(toks) - 1))
            elif op == "[":
                ends = _ends_expression(toks)
                if ends is None:
                    raise ScriptProblem(line, f"после «{toks[-1].value}» непонятно, это obj[...] или новый массив")
                t.member = ends
            stack.append(t)
        elif op in CLOSER:
            if not stack or stack[-1].value != CLOSER[op]:
                raise ScriptProblem(line, f"лишняя или не та скобка «{op}»")
            opener = stack.pop()
            t.header = opener.header
            t.member = opener.member
            t.open_line = opener.line
            if t.member and toks and toks[-1] is opener:
                raise ScriptProblem(line, "пустые квадратные скобки")
        elif op == "," and stack and stack[-1].member:
            raise ScriptProblem(line, "запятая внутри obj[...]")
        elif op == "--" and len(toks) >= 2 and toks[-1].value == "!" and toks[-2].value == "<" \
                and toks[-2].end == toks[-1].start and toks[-1].end == i:
            raise ScriptProblem(line, "запись <!-- (в JavaScript это начало комментария)")
        elif op == ">" and toks and toks[-1].value == "--" and toks[-1].end == i \
                and (len(toks) == 1 or toks[-2].line < toks[-1].line):
            raise ScriptProblem(line, "запись --> в начале строки (в JavaScript это комментарий)")
        toks.append(t)
        i += len(op)
    if stack:
        raise ScriptProblem(stack[-1].line, f"скобка «{stack[-1].value}» не закрыта")
    return toks


def _menu_command(toks: list[Tok], i: int) -> None:
    """app.executeMenuCommand("имя"): только готовое имя в кавычках и не из запретных."""
    t = toks[i]
    ok = (i + 3 < len(toks) and toks[i + 1].value == "(" and toks[i + 2].kind == "str"
          and toks[i + 3].value == ")" and "\\" not in toks[i + 2].value)
    if not ok:
        raise ScriptProblem(t.line, "executeMenuCommand без готового имени команды в кавычках")
    name = toks[i + 2].value[1:-1]
    low = name.lower()
    if any(w in low for w in MENU_DENY):
        raise ScriptProblem(t.line, f"команда меню «{name}»: она трогает файлы, документ целиком или другие программы")


def check_names(toks: list[Tok]) -> None:
    for i, t in enumerate(toks):
        if t.kind == "punct":
            if t.value == "." and (i + 1 >= len(toks) or toks[i + 1].kind != "name"):
                raise ScriptProblem(t.line, "после точки должно идти имя")
            continue
        if t.kind != "name":
            continue
        name, prop = t.value, _is_property(toks, i)
        if name.startswith("__"):
            raise ScriptProblem(t.line, f"имя {name}: {_CODE}")
        if name in BANNED_ANYWHERE:
            raise ScriptProblem(t.line, f"{name}: {BANNED_ANYWHERE[name]}")
        if name == "with" and not prop:
            raise ScriptProblem(t.line, f"with: {_CODE}")
        if name == "REP" and not prop and not (i + 1 < len(toks) and toks[i + 1].value == "."):
            raise ScriptProblem(t.line, "REP можно использовать только как REP.что-то, не переназначая и не передавая")
        if name == "executeMenuCommand":
            _menu_command(toks, i)
        if prop and name in BANNED_PROPERTY:
            rep_path = (name == "path" and i >= 2 and toks[i - 2].kind == "name" and toks[i - 2].value == "REP"
                        and not _is_property(toks, i - 2))
            if not rep_path:
                raise ScriptProblem(t.line, f".{name}: {BANNED_PROPERTY[name]}")


def _normalize(code: str) -> str:
    return str(code or "").strip().replace("\r\n", "\n").replace("\r", "\n")


def prepare(code: str) -> tuple[str, str]:
    """Код модели -> (почему нельзя запускать или пусто, код с проверкой квадратных скобок).
    Строки не сдвигаются: номер строки в ошибке Illustrator совпадает с кодом в карточке."""
    src = _normalize(code)
    try:
        for k, c in enumerate(src):
            # U+2028 и U+2029 JavaScript считает переводом строки. Невидимые знаки форматирования (Cf)
            # старый ES3 вырезает до разбора: «Fi\u200ble» стал бы File, а «/\u200b*» началом комментария.
            if c in "\u2028\u2029" or unicodedata.category(c) == "Cf":
                raise ScriptProblem(src.count("\n", 0, k) + 1, f"невидимый служебный знак U+{ord(c):04X}")
        toks = tokenize(src)
        check_names(toks)
    except ScriptProblem as p:
        return f"Этот скрипт не запущу: в строке {p.line} {p.text}. {_TAIL}", ""
    inserts = []
    for t in toks:
        if t.kind == "punct" and t.member:
            if t.value == "[":
                inserts.append((t.end, GUARD_NAME + "("))
            else:
                inserts.append((t.start, f", {t.open_line})"))
    out, last = [], 0
    for pos, text in sorted(inserts, key=lambda x: x[0]):
        out.append(src[last:pos])
        out.append(text)
        last = pos
    out.append(src[last:])
    return "", "".join(out)


def check(code: str) -> str:
    """Пусто, если скрипт можно запускать, иначе объяснение: его видит она и, по кнопке
    «Попросить исправить», модель."""
    return prepare(code)[0]
