"""Разведчик: что Репетитор может узнать о программах, не отправляя модели снимок экрана.

Смотрит на открытые окна Illustrator, Photoshop и 1С и пишет текстовый отчёт рядом с собой.
Ничего не нажимает, не меняет в документах и не ходит в интернет. Картинку с экрана берёт
только в память: сверить расчёт с настоящим краем листа и узнать, читает ли сама Windows
подписи на панелях. В 1С картинку не берёт совсем, а названия пишет только у кнопок и меню:
в полях и таблицах там чужие фамилии и суммы.

Запуск: scout.bat. Пакеты Репетитора не нужны, хватает самого Python.
    python scout.py --also notepad.exe      посмотреть ещё на одну программу
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
HERE = Path(__file__).resolve().parent
NO_WINDOW = 0x08000000

PROGRAMS = {
    "ai": ("Illustrator", re.compile(r"illustrator\.exe", re.I)),
    "ps": ("Photoshop", re.compile(r"photoshop\.exe", re.I)),
    "1c": ("1С", re.compile(r"1cv8[a-z]{0,2}\.exe", re.I)),   # и учебная версия, и тонкий клиент
}
COM_NAMES = {"ai": "Illustrator.Application", "ps": "Photoshop.Application"}

MAX_ITEMS = 4000        # больше элементов в одном окне не обходим
TREE_SECONDS = 25       # и дольше не ждём
GRID = (16, 10)         # сеткой из стольких точек проверяем, что Windows знает про каждое место окна
REPEATS = 5             # столько раз переспрашиваем скрипт, чтобы узнать обычную скорость


# ----------------------------------------------------------------- личное в отчёт не попадает

# В 1С названия есть только у того, что нажимают: это подписи самой программы, а не данные.
NAMED_1C = {"Button", "SplitButton", "MenuItem", "CheckBox", "RadioButton"}

_PERSON = re.compile(
    r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?(?:\s+[А-ЯЁ][а-яё]+)+"        # Иванова Мария Петровна
    r"|[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.(?:\s*[А-ЯЁ]\.)?"                    # Иванова М. П.
    r"|[А-ЯЁ]\.\s*(?:[А-ЯЁ]\.\s*)?[А-ЯЁ][а-яё]+"                    # М. П. Иванова
    r"|\b[А-ЯЁ]{3,}(?:\s+[А-ЯЁ]{3,})+\b"                            # ИВАНОВА МАРИЯ
    r"|\b[А-ЯЁ][а-яё]+(?:ов|ова|ев|ева|ёв|ёва|ин|ина|ын|ына|[сц]кий|[сц]кая|ко|ук|юк|ян|дзе)(?:[А-ЯЁ]{1,2})?\b")
_QUOTED = re.compile(r"«[^»]*»|\"[^\"]*\"|“[^”]*”")
_MAIL = re.compile(r"\S+@\S+")
_HOME = re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/:*?\"<>|]+", re.I)


def tidy(text: str, most: int = 70) -> str:
    """Название как есть: в одну строку, не длиннее most, без имени пользователя Windows в пути."""
    text = _HOME.sub("~", " ".join(str(text or "").split()))
    return text if len(text) <= most else text[:most - 1] + "…"


def calm(text: str) -> str:
    """Название кнопки 1С без личного: фамилии, организации, почта и любые цифры спрятаны."""
    text = _QUOTED.sub("«…»", _MAIL.sub("(почта)", tidy(text, 200)))
    return tidy(re.sub(r"\d", "0", _PERSON.sub("(имя)", text)), 60)


def shape(text: str) -> str:
    """Только вид текста: «Иванова М. П., 45 200,00» -> «Ххххххх Х. Х., 00 000,00»."""
    return tidy("".join("0" if c.isdigit() else ("Х" if c.isupper() else "х") if c.isalpha() else c
                        for c in str(text or "")), 40)


# ----------------------------------------------------------------- счёт и расчёты (без Windows)

LIMITS = {"Button": 120, "SplitButton": 60, "MenuItem": 80, "TabItem": 60, "CheckBox": 60}
RU = {"Button": "Кнопки", "SplitButton": "Кнопки со списком", "MenuItem": "Пункты меню", "TabItem": "Вкладки",
      "CheckBox": "Галочки", "RadioButton": "Переключатели", "Edit": "Поля", "ComboBox": "Поля со списком",
      "Text": "Надписи", "ListItem": "Строки списков", "TreeItem": "Ветки дерева", "DataItem": "Ячейки таблиц",
      "Hyperlink": "Ссылки", "Image": "Картинки", "Pane": "Области", "Group": "Группы", "Window": "Окна",
      "Custom": "Прочие", "Slider": "Ползунки", "ToolBar": "Панели кнопок", "Document": "Документы",
      "Table": "Таблицы", "DataGrid": "Таблицы с данными", "List": "Списки", "Tree": "Деревья",
      "HeaderItem": "Заголовки столбцов", "Tab": "Группы вкладок", "MenuBar": "Строки меню", "Menu": "Меню",
      "Header": "Заголовки таблиц", "TitleBar": "Заголовки окон", "ScrollBar": "Полосы прокрутки", "Thumb": "Бегунки",
      "StatusBar": "Строки состояния", "AppBar": "Панели приложения", "Separator": "Разделители", "ToolTip": "Подсказки",
      "ProgressBar": "Индикаторы", "Spinner": "Счётчики", "Calendar": "Календари", "?": "Неизвестные"}
PRESS = {"Button", "SplitButton", "MenuItem", "TabItem", "CheckBox", "RadioButton", "Hyperlink", "ListItem",
         "TreeItem", "ComboBox"}


def seen(item: dict) -> bool:
    return item["rect"][2] > 0 and item["rect"][3] > 0 and not item["off"]


def tally(items: list[dict], strict: bool = False) -> dict:
    """Счёт элементов окна по видам и их названия. strict: 1С, названия только у NAMED_1C и через calm,
    у остального лишь вид текста."""
    types: dict[str, Counter] = {}
    names: dict[str, list] = {}
    shapes: dict[str, list] = {}
    for it in items:
        kind, on = it["type"], seen(it)
        c = types.setdefault(kind, Counter())
        c.update(["all"] + ["named"] * bool(it["name"]) + ["seen"] * on + ["seen_named"] * bool(on and it["name"])
                 + ["with_id"] * bool(it["id"]) + it["can"])
        if not it["name"]:
            continue
        if strict and kind not in NAMED_1C:
            form = shape(it["name"])
            if form not in shapes.setdefault(kind, []) and len(shapes[kind]) < 8:
                shapes[kind].append(form)
        elif len(names.setdefault(kind, [])) < LIMITS.get(kind, 25):
            row = [calm(it["name"]) if strict else tidy(it["name"]), *it["rect"], int(on)]
            names[kind].append(row + [it["key"]] if it["key"] else row)
    return {"total": len(items), "types": {k: dict(v) for k, v in types.items()}, "names": names, "shapes": shapes,
            "classes": Counter(it["cls"] for it in items if it["cls"]).most_common(40),
            "frameworks": dict(Counter(it["fw"] or "?" for it in items)),
            "depth": max((it["depth"] for it in items), default=0)}


def pick_canvas(view: list, inner: list[dict]) -> list[dict]:
    """Какие внутренние окна похожи на холст: у холста те же пропорции, что у видимой части документа."""
    w, h = abs(view[2] - view[0]), abs(view[1] - view[3])
    fits = []
    for c in inner:
        if w and h and c["shown"] and c["w"] >= 200 and c["h"] >= 150:
            off = abs((c["w"] / c["h"]) / (w / h) - 1)
            if off < 0.03:
                fits.append({**c, "off": round(off, 4)})
    return sorted(fits, key=lambda c: (c["off"], c["w"] * c["h"]))[:3]


def illustrator_box(view: list, canvas: dict, board: list) -> list[float]:
    """Где на экране лист Illustrator: [слева, сверху, справа, снизу]. view и board в пунктах документа."""
    k = canvas["w"] / (view[2] - view[0])
    up = 1 if view[1] >= view[3] else -1        # у документа y обычно растёт вверх
    xs = [canvas["x"] + (board[i] - view[0]) * k for i in (0, 2)]
    ys = [canvas["y"] + (view[1] - board[i]) * k * up for i in (1, 3)]
    return [min(xs), min(ys), max(xs), max(ys)]


def photoshop_boxes(view: dict, size: list) -> dict[str, list[float]]:
    """То же для Photoshop. Как он считает свои координаты, нигде толком не описано, поэтому догадок две:
    сдвиг от угла холста или сразу от угла экрана."""
    active = view.get("activeView") or view
    g, t = active.get("globalBounds") or {}, active.get("viewTransform") or []
    if len(t) < 6 or not all(isinstance(v, (int, float)) for v in t[:6]):
        return {}
    w, h = size[0] * t[0], size[1] * t[3]
    out = {"от экрана": [t[4], t[5], t[4] + w, t[5] + h]}
    if isinstance(g.get("left"), (int, float)) and isinstance(g.get("top"), (int, float)):
        out["от холста"] = [g["left"] + t[4], g["top"] + t[5], g["left"] + t[4] + w, g["top"] + t[5] + h]
    return out


def edge(px: bytes, w: int, h: int, upright: bool) -> dict:
    """Самая заметная прямая граница в полоске картинки (BGRA): сдвиг от середины в пикселях и заметна ли она."""
    across, along = (w, h) if upright else (h, w)
    step = max(1, along // 60)
    jumps = []
    for i in range(across - 1):
        row = []
        for j in range(0, along, step):
            a = ((j * w + i) if upright else (i * w + j)) * 4
            b = a + (4 if upright else w * 4)
            row.append(abs(px[a] - px[b]) + abs(px[a + 1] - px[b + 1]) + abs(px[a + 2] - px[b + 2]))
        row.sort()
        jumps.append(row[len(row) // 2])
    best = max(range(across - 1), key=jumps.__getitem__)
    usual = sorted(jumps)[len(jumps) // 2]
    return {"shift": best + 1 - across // 2, "jump": jumps[best], "clear": jumps[best] >= max(18, usual * 3)}


def long_lines(px: bytes, w: int, h: int, most: int = 16) -> dict:
    """Самые длинные прямые границы картинки: {"x": [[где, доля высоты], ...], "y": ...}. Сама картинка не нужна дальше:
    если расчёт места промахнётся, по этим числам видно, где лист на самом деле."""
    out = {}
    for axis, across, along, near, row in (("x", w, h, 4, w * 4), ("y", h, w, w * 4, 4)):
        lanes = [along * (2 * i + 1) // 160 * row for i in range(80)]
        share = [0.0]
        for i in range(across - 1):
            at, up, down = i * near, 0, 0
            for lane in lanes:                  # у настоящего края светлее всегда с одной стороны, у рисунка как придётся
                a = at + lane
                b = a + near
                d = px[a] + px[a + 1] + px[a + 2] - px[b] - px[b + 1] - px[b + 2]
                up, down = up + (d > 24), down + (d < -24)
            share.append(max(up, down) / 80)
        peaks = [i for i in range(1, across - 1) if share[i] >= 0.2 and share[i] >= max(share[max(0, i - 2):i + 3])]
        out[axis] = sorted([i, round(share[i], 2)] for i in sorted(peaks, key=lambda i: -share[i])[:most])
    return out


def untouched(state: dict) -> bool:
    """Остался ли документ таким же: отметка «сохранён» и число шагов в истории до и после вопросов."""
    return all(state.get(a) == state.get(b) for a, b in (("savedBefore", "savedAfter"), ("historyBefore", "historyAfter")))


# ----------------------------------------------------------------- отчёт

def _n(n: int, one: str, few: str, many: str) -> str:
    form = many if 10 < n % 100 < 20 else {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)
    return f"{n} {form}"


def _sec(ms: float) -> str:
    return f"{ms / 1000:.1f} с".replace(".", ",") if ms >= 1000 else f"{ms:.0f} мс"


def _types(tree: dict, *kinds: str) -> Counter:
    total: Counter = Counter()
    for k in kinds:
        total.update(tree["types"].get(k, {}))
    return total


def brief(d: dict) -> list[str]:
    """Главное о программе, по строчке на каждый вопрос."""
    out = []
    if d.get("why"):
        return [d["why"]]
    w = d["window"]
    out.append(f"{d.get('exe', '')}, окно {w['w']}×{w['h']}, масштаб экрана {w['scale']} %"
               + (", запущена от администратора" if w.get("admin") else ""))
    tree = d.get("tree")
    if tree:
        press = _types(tree, *PRESS)
        out.append(f"Windows видит {_n(tree['total'], 'элемент', 'элемента', 'элементов')} за {_sec(tree['ms'])}"
                   + (" (обошёл не всё)" if tree.get("cut") else "")
                   + f". Из того, что нажимают, с названием {press['named']} из {press['all']}")
    if d.get("hits", {}).get("points"):
        h = d["hits"]
        out.append(f"Проверил {_n(h['points'], 'точку', 'точки', 'точек')} окна: что там находится, известно в {h['named']}")
    if d.get("place", {}).get("tried"):
        p = d["place"]
        out.append(f"Место кнопок верное: {p['same']} из {p['tried']}")
    menu = d.get("menu") or {}
    if menu.get("commands"):
        out.append(f"Меню читается без открывания: {_n(menu['commands'], 'команда', 'команды', 'команд')}, "
                   f"с горячими клавишами {menu['with_keys']}")
    elif "menu" in d and d["key"] != "1c":
        out.append("Меню как обычное меню Windows не читается")
    s = d.get("script")
    if s:
        if s.get("state"):
            out.append(f"Скрипт отвечает: первый раз за {_sec(s['ms'][0])}, потом за {_sec(sorted(s['ms'][1:] or s['ms'])[len(s['ms'][1:] or s['ms']) // 2])}")
            if not s["state"].get("documents"):
                out.append("Документ не открыт, поэтому про слои и холст узнать нечего")
        else:
            out.append(f"Скрипт не ответил: {s.get('error') or 'причина неизвестна'}")
    for c in d.get("canvas", []):
        good = [e for e in c["edges"].values() if e.get("clear")]
        close = [e for e in good if abs(e["shift"]) <= 2]
        if good:
            out.append(f"Место на холсте ({c['how']}): край листа нашёлся с {len(good)} сторон, "
                       f"из них точно там, где посчитано, {len(close)}; сдвиг "
                       + ", ".join(f"{side} {e['shift']:+d}" for side, e in c["edges"].items() if e.get("clear")) + " пикс.")
        else:
            out.append(f"Место на холсте ({c['how']}): сверить не вышло, край листа не виден")
    if "canvas" in d and not d["canvas"]:
        out.append("Место на холсте посчитать не вышло")
    o = d.get("ocr")
    if o:
        if o.get("error"):
            out.append(f"Подписи на панелях Windows не прочитала: {o['error']}")
        else:
            out.append(f"Подписи на панелях читает сама Windows, без модели: {_n(o['count'], 'слово', 'слова', 'слов')} "
                       f"за {_sec(o['ms'])}, язык {o['engine']}")
    return out + [f"Не получилось: {e}" for e in d.get("errors", [])]


def detail(d: dict) -> list[str]:
    """Подробности для человека: виды элементов и названия."""
    out = []
    tree = d.get("tree")
    if tree:
        out.append("Что видно через Windows, по видам:")
        for kind, c in sorted(tree["types"].items(), key=lambda kv: -kv[1]["all"]):
            line = f"  {RU.get(kind, kind)}: {c['all']}, с названием {c.get('named', 0)}, на экране {c.get('seen', 0)}"
            can = [f"{ru} {c[k]}" for k, ru in (("press", "нажать"), ("toggle", "переключить"), ("open", "раскрыть"),
                                                ("select", "выбрать"), ("value", "прочитать значение")) if c.get(k)]
            out.append(line + (". Программой можно: " + ", ".join(can) if can else ""))
        for kind, rows in tree["names"].items():
            out.append(f"  {RU.get(kind, kind)}, названия: " + "; ".join(dict.fromkeys(r[0] for r in rows)))
        for kind, forms in tree["shapes"].items():
            out.append(f"  {RU.get(kind, kind)}, вид текста без самого текста: " + "; ".join(forms))
    menu = d.get("menu") or {}
    if menu.get("top"):
        out.append("Меню: " + ", ".join(menu["top"]))
        out.append("  Например: " + "; ".join(menu["sample"]))
    return out


def compose(found: list[dict], when: datetime, system: str) -> str:
    """Весь отчёт: коротко, подробно и строки для разработки."""
    lines = [f"Разведка Репетитора, {when:%d.%m.%Y %H:%M}", system,
             "Ничего не нажимал, документы не менял, снимков не сохранял, в интернет не ходил.", ""]
    for d in found:
        lines += [f"=== {d['title']}" + (f" {d['version']}" if d.get("version") else "")]
        lines += ["• " + s for s in brief(d)] + [""]
    more = [(d, detail(d)) for d in found]
    if any(m for _, m in more):
        lines += ["", "ПОДРОБНО", ""]
        for d, m in more:
            if m:
                lines += [f"=== {d['title']}"] + m + [""]
    lines += ["", "ДАННЫЕ ДЛЯ РАЗРАБОТКИ", ""]
    lines += [json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in found]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------- что спросить у самих программ
#
# Скрипты только читают. Язык у обеих программ старый: JavaScript без JSON, let и стрелок.

_JS = r"""(function () {
var OUT = [];
function q(s) {
    s = String(s);
    var r = '"', i, c;
    for (i = 0; i < s.length; i++) {
        c = s.charCodeAt(i);
        if (c === 34 || c === 92) { r += '\\' + s.charAt(i); }
        else if (c < 32 || c > 126) { c = c.toString(16); r += '\\u' + '0000'.substr(c.length) + c; }
        else { r += s.charAt(i); }
    }
    return r + '"';
}
function val(v) {
    var i, a;
    if (v === null || v === undefined) { return 'null'; }
    if (typeof v === 'number') { return isFinite(v) ? String(v) : 'null'; }
    if (typeof v === 'boolean') { return String(v); }
    if (typeof v === 'object' && typeof v.length === 'number') {
        a = [];
        for (i = 0; i < v.length && i < 20; i++) { a.push(val(v[i])); }
        return '[' + a.join(',') + ']';
    }
    return q(v);
}
function raw(name, fn) {
    var v;
    try { v = fn(); } catch (e) { v = '{"error":' + q(e && e.message ? e.message : e) + '}'; }
    OUT.push(q(name) + ':' + v);
}
function put(name, fn) { raw(name, function () { return val(fn()); }); }
put('version', function () { return app.version; });
put('locale', function () { return app.locale; });
put('documents', function () { return app.documents.length; });
//BODY
return '{' + OUT.join(',') + '}';
})();"""

JS_ILLUSTRATOR = _JS.replace("//BODY", r"""
put('tool', function () { return app.getSelectedToolName(); });
if (app.documents.length > 0) {
    var doc = app.activeDocument, view = null, sel = null;
    try { view = doc.activeView; } catch (e1) { view = doc.views[0]; }
    try { sel = doc.selection; } catch (e2) { sel = null; }
    put('savedBefore', function () { return doc.saved; });
    put('units', function () { return String(doc.rulerUnits); });
    put('rulerOrigin', function () { return doc.rulerOrigin; });
    put('artboards', function () { return doc.artboards.length; });
    put('artboard', function () { return doc.artboards[doc.artboards.getActiveArtboardIndex()].artboardRect; });
    put('views', function () { return doc.views.length; });
    put('viewBounds', function () { return view.bounds; });
    put('viewCenter', function () { return view.centerPoint; });
    put('zoom', function () { return view.zoom; });
    put('rotate', function () { return view.rotateAngle; });
    put('screenMode', function () { return String(view.screenMode); });
    put('layers', function () { return doc.layers.length; });
    put('layerLocked', function () { return doc.activeLayer.locked; });
    put('items', function () { return doc.pageItems.length; });
    put('selected', function () { return sel ? sel.length : 0; });
    put('selectedType', function () { return sel && sel.length ? sel[0].typename : null; });
    put('selectedPoints', function () { return sel[0].pathPoints.length; });
    put('selectedClosed', function () { return sel[0].closed; });
    put('strokeWidth', function () { return doc.defaultStrokeWidth; });
    put('savedAfter', function () { return doc.saved; });
}""")

JS_PHOTOSHOP = _JS.replace("//BODY", r"""
function id(t) { return stringIDToTypeID(t); }
function ask(what, prop) {
    var r = new ActionReference();
    if (prop) { r.putProperty(id('property'), id(prop)); }
    r.putEnumerated(id(what), id('ordinal'), id('targetEnum'));
    return executeActionGet(r);
}
function dump(d, deep) {
    var out = [], i, k, n;
    for (i = 0; i < d.count; i++) {
        k = d.getKey(i);
        n = typeIDToStringID(k) || ('#' + k);
        out.push(q(n) + ':' + one(d, k, deep));
    }
    return '{' + out.join(',') + '}';
}
function one(d, k, deep) {
    var t, i, a, l;
    try {
        t = d.getType(k);
        if (t === DescValueType.BOOLEANTYPE) { return String(d.getBoolean(k)); }
        if (t === DescValueType.INTEGERTYPE) { return String(d.getInteger(k)); }
        if (t === DescValueType.DOUBLETYPE) { return val(d.getDouble(k)); }
        if (t === DescValueType.UNITDOUBLE) { return val(d.getUnitDoubleValue(k)); }
        if (t === DescValueType.STRINGTYPE) { return q(d.getString(k).substr(0, 60)); }
        if (t === DescValueType.ENUMERATEDTYPE) { return q(typeIDToStringID(d.getEnumerationValue(k))); }
        if (t === DescValueType.OBJECTTYPE) { return deep > 0 ? dump(d.getObjectValue(k), deep - 1) : '"..."'; }
        if (t === DescValueType.LISTTYPE) {
            l = d.getList(k);
            a = [];
            for (i = 0; i < l.count && i < 12; i++) { a.push(one(l, i, deep - 1)); }
            return '[' + a.join(',') + ']';
        }
        return q(String(t));
    } catch (e) { return q('?'); }
}
put('tool', function () { return app.currentTool; });
if (app.documents.length > 0) {
    var doc = app.activeDocument;
    put('savedBefore', function () { return doc.saved; });
    put('historyBefore', function () { return doc.historyStates.length; });
    put('size', function () { return [doc.width.as('px'), doc.height.as('px')]; });
    put('resolution', function () { return doc.resolution; });
    put('mode', function () { return String(doc.mode); });
    put('layers', function () { return doc.layers.length; });
    put('layerType', function () { return doc.activeLayer.typename; });
    put('layerKind', function () { return String(doc.activeLayer.kind); });
    put('background', function () { return doc.activeLayer.isBackgroundLayer; });
    put('mask', function () { return ask('layer', 'hasUserMask').getBoolean(id('hasUserMask')); });
    put('channel', function () { return ask('channel').getString(id('channelName')); });
    put('selection', function () { var b = doc.selection.bounds; return [b[0].as('px'), b[1].as('px'), b[2].as('px'), b[3].as('px')]; });
    put('quickMask', function () { return doc.quickMaskMode; });
    raw('zoom', function () { return dump(ask('document', 'zoom'), 1); });
    raw('viewInfo', function () { return dump(ask('document', 'viewInfo').getObjectValue(id('viewInfo')), 4); });
    put('historyAfter', function () { return doc.historyStates.length; });
    put('savedAfter', function () { return doc.saved; });
}""")

# Обе команды PowerShell без двойных кавычек: так их не портит командная строка.
PS_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$w = [System.Diagnostics.Stopwatch]::StartNew()
function Say($t) { [Console]::Out.WriteLine($t) }
$parts = [Console]::In.ReadToEnd().Trim() -split ' '
try { $app = [System.Runtime.InteropServices.Marshal]::GetActiveObject($parts[0]) }
catch { Say ('NOAPP ' + $_.Exception.Message); exit 0 }
Say ('CONNECT ' + $w.ElapsedMilliseconds)
$js = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[1]))
for ($i = 0; $i -le [int]$parts[2]; $i++) {
    $w.Restart()
    try { $r = $app.DoJavaScript($js) } catch { Say ('COMERR ' + $_.Exception.Message); exit 0 }
    Say ('MS ' + $w.ElapsedMilliseconds)
    if ($i -eq 0) { Say ('STATE ' + $r) }
}
"""

PS_OCR = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
function Say($t) { [Console]::Out.WriteLine($t) }
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime]
    Say ('LANGS ' + (@([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join ' '))
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) { Say 'NOENGINE'; exit 0 }
    Say ('ENGINE ' + $engine.RecognizerLanguage.LanguageTag + ' ' + [Windows.Media.Ocr.OcrEngine]::MaxImageDimension)
    $asTask = @([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0].MakeGenericMethod([Windows.Media.Ocr.OcrResult])
    $in = New-Object System.IO.BinaryReader([Console]::OpenStandardInput())
    $count = $in.ReadInt32()
    for ($i = 0; $i -lt $count; $i++) {
        $w = $in.ReadInt32(); $h = $in.ReadInt32()
        $bytes = $in.ReadBytes($w * $h * 4)
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $buffer = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($bytes)
        $bitmap = [Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer($buffer, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, $w, $h)
        $task = $asTask.Invoke($null, @($engine.RecognizeAsync($bitmap)))
        if (-not $task.Wait(20000)) { Say 'OCRERR no answer in 20 s'; exit 0 }
        Say ('TILE ' + $i + ' ' + $clock.ElapsedMilliseconds)
        foreach ($line in $task.Result.Lines) { foreach ($word in $line.Words) {
            $b = $word.BoundingRect
            Say ('WORD ' + $i + ' ' + [int]$b.X + ' ' + [int]$b.Y + ' ' + [int]$b.Width + ' ' + [int]$b.Height + ' ' + $word.Text)
        } }
    }
} catch { Say ('OCRERR ' + $_.Exception.Message) }
"""


def powershell(script: str, data: bytes, timeout: float) -> tuple[list[str], str]:
    """Выполнить команду Windows PowerShell. Возвращает (строки ответа, ошибка)."""
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        p = subprocess.run([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                           input=data, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode("utf-8-sig", "replace").splitlines(), f"не ответил за {timeout:.0f} с"
    except OSError as e:
        return [], f"PowerShell не запустился: {e}"
    return p.stdout.decode("utf-8-sig", "replace").splitlines(), tidy(p.stderr.decode("utf-8", "replace"), 300)


def read_script(lines: list[str], error: str) -> dict:
    """Разобрать ответ PS_SCRIPT."""
    out: dict = {"ms": []}
    for line in lines:
        word, _, rest = line.partition(" ")
        if word == "CONNECT":
            out["connect_ms"] = int(rest)
        elif word == "MS":
            out["ms"].append(int(rest))
        elif word == "STATE":
            try:
                out["state"] = json.loads(rest)
            except ValueError:
                out["error"], out["answer"] = "ответ не разобрался", tidy(rest, 300)
        elif word == "NOAPP":
            out["error"] = "программа не отзывается на связь через Windows: " + tidy(rest, 200)
        elif word == "COMERR":
            out["error"] = tidy(rest, 200)
    if not out.get("state"):
        out.setdefault("error", error or "ответа не было")
    return out


def read_ocr(lines: list[str], error: str, corners: list[tuple[int, int]], scale: int,
             own=lambda x, y, w, h: True) -> dict:
    """Разобрать ответ PS_OCR. Места слов переводим в пиксели экрана; own решает, наше ли это слово."""
    out: dict = {"count": 0, "ms": 0, "engine": "", "langs": "", "words": []}
    for line in lines:
        word, _, rest = line.partition(" ")
        if word == "LANGS":
            out["langs"] = rest
        elif word == "ENGINE":
            out["engine"], _, out["max_side"] = rest.partition(" ")
        elif word == "NOENGINE":
            out["error"] = "в системе нет языка для распознавания"
        elif word == "TILE":
            out["ms"] += int(rest.split()[1])
        elif word == "WORD":
            i, x, y, w, h, text = rest.split(" ", 5)
            left, top = corners[int(i)]
            box = left + int(x) // scale, top + int(y) // scale, int(w) // scale, int(h) // scale
            if not own(*box):
                continue
            out["count"] += 1
            if len(out["words"]) < 250:
                out["words"].append([tidy(text, 40), *box])
        elif word == "OCRERR":
            out["error"] = tidy(rest, 200)
    if (error and not out["count"]) or not out["engine"]:
        out.setdefault("error", error or "ответа не было")
    return out


# ----------------------------------------------------------------- Windows: окна, меню, кусочек экрана

if IS_WINDOWS:
    from ctypes import POINTER, byref, c_int, c_long, c_uint, c_void_p, wintypes

    H, DW = c_void_p, wintypes.DWORD
    ENUM = ctypes.WINFUNCTYPE(c_int, H, H)

    def _dll(name):
        return ctypes.WinDLL(name, use_last_error=True)

    def _f(dll, name, res, *args):
        f = getattr(dll, name)
        f.restype, f.argtypes = res, args
        return f

    _u, _k, _g, _a, _v = (_dll(n) for n in ("user32", "kernel32", "gdi32", "advapi32", "version"))
    EnumWindows = _f(_u, "EnumWindows", c_int, ENUM, H)
    EnumChildWindows = _f(_u, "EnumChildWindows", c_int, H, ENUM, H)
    GetClassName = _f(_u, "GetClassNameW", c_int, H, wintypes.LPWSTR, c_int)
    GetWindowText = _f(_u, "GetWindowTextW", c_int, H, wintypes.LPWSTR, c_int)
    GetWindowRect = _f(_u, "GetWindowRect", c_int, H, POINTER(wintypes.RECT))
    IsWindowVisible = _f(_u, "IsWindowVisible", c_int, H)
    IsIconic = _f(_u, "IsIconic", c_int, H)
    IsZoomed = _f(_u, "IsZoomed", c_int, H)
    IsHungAppWindow = _f(_u, "IsHungAppWindow", c_int, H)
    GetWindowLong = _f(_u, "GetWindowLongW", c_long, H, c_int)
    GetWindowThreadProcessId = _f(_u, "GetWindowThreadProcessId", DW, H, POINTER(DW))
    WindowFromPoint = _f(_u, "WindowFromPoint", H, wintypes.POINT)
    GetAncestor = _f(_u, "GetAncestor", H, H, c_uint)
    SetWindowPos = _f(_u, "SetWindowPos", c_int, H, H, c_int, c_int, c_int, c_int, c_uint)
    GetMenu = _f(_u, "GetMenu", H, H)
    GetSubMenu = _f(_u, "GetSubMenu", H, H, c_int)
    GetMenuItemCount = _f(_u, "GetMenuItemCount", c_int, H)
    GetMenuString = _f(_u, "GetMenuStringW", c_int, H, c_uint, wintypes.LPWSTR, c_int, c_uint)
    GetDC = _f(_u, "GetDC", H, H)
    ReleaseDC = _f(_u, "ReleaseDC", c_int, H, H)
    OpenProcess = _f(_k, "OpenProcess", H, DW, c_int, DW)
    CloseHandle = _f(_k, "CloseHandle", c_int, H)
    QueryFullProcessImageName = _f(_k, "QueryFullProcessImageNameW", c_int, H, DW, wintypes.LPWSTR, POINTER(DW))
    OpenProcessToken = _f(_a, "OpenProcessToken", c_int, H, DW, POINTER(H))
    GetTokenInformation = _f(_a, "GetTokenInformation", c_int, H, c_int, c_void_p, DW, POINTER(DW))
    CreateCompatibleDC = _f(_g, "CreateCompatibleDC", H, H)
    CreateDIBSection = _f(_g, "CreateDIBSection", H, H, c_void_p, c_uint, POINTER(c_void_p), H, DW)
    SelectObject = _f(_g, "SelectObject", H, H, H)
    DeleteObject = _f(_g, "DeleteObject", c_int, H)
    DeleteDC = _f(_g, "DeleteDC", c_int, H)
    SetStretchBltMode = _f(_g, "SetStretchBltMode", c_int, H, c_int)
    StretchBlt = _f(_g, "StretchBlt", c_int, H, c_int, c_int, c_int, c_int, H, c_int, c_int, c_int, c_int, DW)
    GetFileVersionInfoSize = _f(_v, "GetFileVersionInfoSizeW", DW, wintypes.LPCWSTR, POINTER(DW))
    GetFileVersionInfo = _f(_v, "GetFileVersionInfoW", c_int, wintypes.LPCWSTR, DW, DW, c_void_p)
    VerQueryValue = _f(_v, "VerQueryValueW", c_int, c_void_p, wintypes.LPCWSTR, POINTER(c_void_p), POINTER(c_uint))


def dpi_aware() -> None:
    """Чтобы все размеры были в настоящих пикселях экрана, а не в пересчитанных на масштаб."""
    for go in (lambda: _u.SetProcessDpiAwarenessContext(c_void_p(-4)),
               lambda: _dll("shcore").SetProcessDpiAwareness(2) == 0,
               lambda: _u.SetProcessDPIAware()):
        try:
            if go():
                return
        except (OSError, AttributeError):
            continue


def class_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    GetClassName(hwnd, buf, 256)
    return buf.value


def title_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    GetWindowText(hwnd, buf, 512)
    return buf.value


def box_of(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    GetWindowRect(hwnd, byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def pid_of(hwnd: int) -> int:
    pid = DW()
    GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def exe_of(pid: int) -> str:
    h = OpenProcess(0x1000, 0, pid)             # только узнать имя
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(32768), DW(32768)
        return buf.value if QueryFullProcessImageName(h, 0, buf, byref(n)) else ""
    finally:
        CloseHandle(h)


def is_admin(pid: int) -> bool:
    """Запущена ли программа с правами администратора: тогда Windows показывает её другим не полностью."""
    h = OpenProcess(0x1000, 0, pid)
    if not h:
        return False
    token = H()
    try:
        if not OpenProcessToken(h, 8, byref(token)):
            return ctypes.get_last_error() == 5
        value, n = DW(), DW()
        return bool(GetTokenInformation(token, 20, byref(value), 4, byref(n)) and value.value)
    finally:
        if token.value:
            CloseHandle(token)
        CloseHandle(h)


def version_of(path: str) -> str:
    size = GetFileVersionInfoSize(path, None) if path else 0
    if not size:
        return ""
    data, info, n = ctypes.create_string_buffer(size), c_void_p(), c_uint()
    if not (GetFileVersionInfo(path, 0, size, data) and VerQueryValue(data, "\\", byref(info), byref(n)) and n.value >= 16):
        return ""
    high, low = struct.unpack("<II", ctypes.string_at(info.value + 8, 8))
    return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"


def scale_of(hwnd: int) -> int:
    try:
        return round(_f(_u, "GetDpiForWindow", c_uint, H)(hwnd) / 96 * 100) or 100
    except AttributeError:
        return 100


def handles(parent: int = 0) -> list[int]:
    """Все окна рабочего стола или все внутренние окна программы."""
    out: list[int] = []
    cb = ENUM(lambda h, _: out.append(h) or 1)
    EnumChildWindows(parent, cb, None) if parent else EnumWindows(cb, None)
    return out


def inner_windows(hwnd: int) -> list[dict]:
    out = []
    for h in handles(hwnd):
        x, y, w, hh = box_of(h)
        out.append({"hwnd": h, "cls": class_of(h), "x": x, "y": y, "w": w, "h": hh, "shown": bool(IsWindowVisible(h))})
    return out


def read_menu(hwnd: int) -> dict:
    """Меню программы, если это обычное меню Windows: читается целиком, открывать его не нужно."""
    top, commands = [], []

    def text(menu, i):
        buf = ctypes.create_unicode_buffer(256)
        GetMenuString(menu, i, buf, 256, 0x400)
        return buf.value

    def walk(menu, path):
        for i in range(max(0, min(GetMenuItemCount(menu), 300))):
            if len(commands) > 3000 or len(path) > 5:
                return
            name, _, key = text(menu, i).partition("\t")
            name = tidy(name.replace("&", ""))
            sub = GetSubMenu(menu, i)
            if not path and name:
                top.append(name)
            if sub:
                walk(sub, path + [name])
            elif name:
                commands.append((" > ".join(path + [name]), key))

    menu = GetMenu(hwnd)
    if menu:
        walk(menu, [])
    keyed = [f"{n} ({k})" for n, k in commands if k]
    return {"top": top, "commands": len(commands), "with_keys": len(keyed),
            "sample": (keyed or [n for n, _ in commands])[::max(1, len(keyed or commands) // 25)][:25]}


def grab(x: int, y: int, w: int, h: int, scale: int = 1) -> bytes:
    """Кусочек экрана в память, BGRA. На диск ничего не пишется."""
    head = struct.pack("<IiiHHIIiiII", 40, w * scale, -h * scale, 1, 32, 0, 0, 0, 0, 0, 0)
    screen = GetDC(None)
    dc, bits = CreateCompatibleDC(screen), c_void_p()
    bmp = CreateDIBSection(screen, head, 0, byref(bits), None, 0)
    old = SelectObject(dc, bmp)
    try:
        SetStretchBltMode(dc, 4)
        if not StretchBlt(dc, 0, 0, w * scale, h * scale, screen, x, y, w, h, 0x00CC0020):
            raise OSError("экран не прочитался")
        _g.GdiFlush()
        px = bytearray(ctypes.string_at(bits.value, w * h * scale * scale * 4))
        px[3::4] = b"\xff" * (len(px) // 4)     # Windows оставляет прозрачность нулевой
        return bytes(px)
    finally:
        SelectObject(dc, old)
        DeleteObject(bmp)
        DeleteDC(dc)
        ReleaseDC(None, screen)


def top_at(x: int, y: int) -> int:
    h = WindowFromPoint(wintypes.POINT(int(x), int(y)))
    return GetAncestor(h, 2) or 0 if h else 0


def find_programs(also: list[str]) -> list[dict]:
    """Главные окна нужных программ: у каждой самое большое. Свёрнутые тоже отмечаем."""
    wanted = {**PROGRAMS, **{f"also:{n}": (n, re.compile(re.escape(n), re.I)) for n in also}}
    seen_windows: dict[str, list] = {k: [] for k in wanted}
    paths: dict[int, str] = {}
    for h in handles():
        if not IsWindowVisible(h):
            continue
        pid = pid_of(h)
        path = paths.setdefault(pid, exe_of(pid))
        for key, (_, rx) in wanted.items():
            if rx.fullmatch(os.path.basename(path)):
                x, y, w, hh = box_of(h)
                tool = GetWindowLong(h, -20) & 0x80
                seen_windows[key].append({"hwnd": h, "pid": pid, "path": path, "x": x, "y": y, "w": w, "h": hh,
                                          "icon": bool(IsIconic(h)), "tool": bool(tool)})
    out = []
    for key, windows in seen_windows.items():
        big = [w for w in windows if not w["icon"] and not w["tool"] and w["w"] >= 400 and w["h"] >= 300]
        main = max(big, key=lambda w: w["w"] * w["h"], default=None)
        out.append({"key": key, "title": wanted[key][0], "main": main, "all": windows,
                    "icon": not main and any(w["icon"] for w in windows)})
    return out


def in_sight(hwnd: int) -> bool:
    """Видно ли окно целиком, или его что-то закрывает. Свои же плавающие панели помехой не считаем."""
    x, y, w, h = box_of(hwnd)
    mine, seen_points = pid_of(hwnd), 0
    for i in range(25):
        top = top_at(x + w * (i % 5 + 0.5) / 5, y + h * (i // 5 + 0.5) / 5)
        seen_points += bool(top) and pid_of(top) == mine
    return seen_points >= 22


def bring(hwnd: int, title: str) -> bool:
    """Поднять окно над остальными. Меняется только порядок окон: ни щелчков, ни смены активного окна."""
    if not in_sight(hwnd):
        keep = 0x0001 | 0x0002 | 0x0010 | 0x4000        # размер, место и активность не трогать, зависшее окно не ждать
        if not GetWindowLong(hwnd, -20) & 0x8:
            SetWindowPos(hwnd, -1, 0, 0, 0, 0, keep)    # на миг поверх всех и сразу обратно в общий ряд, но уже сверху
            SetWindowPos(hwnd, -2, 0, 0, 0, 0, keep)
        time.sleep(0.8)                                 # дорисоваться
    if in_sight(hwnd):
        return True
    print(f"   Окно {title} чем-то закрыто. Щёлкни по нему, подожду 15 секунд…", flush=True)
    end = time.monotonic() + 15
    while time.monotonic() < end:
        time.sleep(0.3)
        if in_sight(hwnd):
            time.sleep(0.5)
            return True
    return False


# ----------------------------------------------------------------- глазами Windows: UI Automation
#
# Так программы для незрячих узнают, что есть в окне: названия, места, что можно нажать. Работает в
# отдельном процессе: если чужое окно зависнет на вопросе, разведчик просто закроет этот процесс.

TYPE_NAMES = ("Button Calendar CheckBox ComboBox Edit Hyperlink Image ListItem List Menu MenuBar MenuItem ProgressBar "
              "RadioButton ScrollBar Slider Spinner StatusBar Tab TabItem Text ToolBar ToolTip Tree TreeItem Custom "
              "Group Thumb DataGrid DataItem Document SplitButton Window Pane Header HeaderItem Table TitleBar "
              "Separator SemanticZoom AppBar").split()          # номера подряд от 50000
CAN = {30031: "press", 30041: "toggle", 30043: "value", 30028: "open", 30036: "select", 30034: "scroll",
       30040: "text", 30030: "grid"}
PROPS = (30001, 30003, 30005, 30006, 30011, 30012, 30022, 30024, *CAN)

if IS_WINDOWS:
    _ole, _aut = _dll("ole32"), _dll("oleaut32")
    CoCreateInstance = _f(_ole, "CoCreateInstance", c_long, c_void_p, H, DW, c_void_p, POINTER(H))
    SysStringLen = _f(_aut, "SysStringLen", c_uint, H)
    SysFreeString = _f(_aut, "SysFreeString", None, H)

    class VARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("_", ctypes.c_ushort * 3), ("val", ctypes.c_longlong)] + (
            [("more", c_void_p)] if ctypes.sizeof(c_void_p) == 8 else [])

    class Com:
        """Объект COM: методы вызываются по номеру из заголовка UIAutomationClient.h."""
        __slots__ = ("p",)

        def __init__(self, p):
            self.p = p

        def __call__(self, index, types=(), *args):
            table = ctypes.cast(self.p, POINTER(POINTER(c_void_p)))[0]
            hr = ctypes.WINFUNCTYPE(c_long, H, *types)(table[index])(self.p, *args)
            if hr < 0:
                raise OSError(f"0x{hr & 0xFFFFFFFF:08X}")

        def obj(self, index, types=(), *args):
            p = H()
            self(index, (*types, POINTER(H)), *args, byref(p))
            return Com(p.value) if p.value else None

        def out(self, index, kind):
            v = kind()
            self(index, (POINTER(kind),), byref(v))
            return v

        def text(self, index):
            b = self.out(index, H)
            if not b.value:
                return ""
            try:
                return ctypes.wstring_at(b.value, SysStringLen(b))
            finally:
                SysFreeString(b)

        def has(self, prop):
            v = VARIANT()
            self(12, (c_int, POINTER(VARIANT)), prop, byref(v))
            return v.vt == 11 and bool(v.val & 0xFFFF)

        def drop(self):
            if self.p:
                table = ctypes.cast(self.p, POINTER(POINTER(c_void_p)))[0]
                ctypes.WINFUNCTYPE(c_uint, H)(table[2])(self.p)
                self.p = None


def _guid(text: str):
    import uuid
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


class Eyes:
    """Обход окна через UI Automation. Всё нужное об элементе приходит одним ответом."""

    def __init__(self):
        _ole.CoInitializeEx(None, 0)
        p = H()
        new = CoCreateInstance(_guid("e22ad333-b25f-460c-83d0-0581107395c9"), None, 1,
                               _guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a"), byref(p))
        if new < 0:         # старая Windows: без своих пределов ожидания
            hr = CoCreateInstance(_guid("ff48dba4-60ef-4201-aa87-54103eef594e"), None, 1,
                                  _guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), byref(p))
            if hr < 0:
                raise OSError(f"UI Automation не запустился: 0x{hr & 0xFFFFFFFF:08X}")
        self.a = Com(p.value)
        if new >= 0:
            for index, ms in ((61, 3000), (63, 6000)):      # сколько ждать чужое окно
                try:
                    self.a(index, (DW,), ms)
                except OSError:
                    pass
        self.all = self.a.obj(21)
        self.cache = self.a.obj(20)
        for prop in PROPS:
            try:
                self.cache(3, (c_int,), prop)
            except OSError:
                pass

    def window(self, hwnd: int):
        return self.a.obj(10, (H, H), hwnd, self.cache.p)

    def at(self, x: int, y: int):
        return self.a.obj(11, (wintypes.POINT, H), wintypes.POINT(int(x), int(y)), self.cache.p)

    def find(self, el, scope: int) -> list:
        arr = el.obj(8, (c_int, H, H), scope, self.all.p, self.cache.p)
        if arr is None:
            return []
        try:
            return [e for e in (arr.obj(4, (c_int,), i) for i in range(arr.out(3, c_int).value)) if e]
        finally:
            arr.drop()

    @staticmethod
    def read(el, depth: int = 0) -> dict:
        def get(fn, *a, default=""):
            try:
                return fn(*a)
            except OSError:
                return default
        kind = get(el.out, 53, c_int, default=c_int(0)).value - 50000
        r = get(el.out, 75, wintypes.RECT, default=wintypes.RECT())
        return {"type": TYPE_NAMES[kind] if 0 <= kind < len(TYPE_NAMES) else "?", "name": get(el.text, 55).strip(),
                "rect": [r.left, r.top, r.right - r.left, r.bottom - r.top], "cls": get(el.text, 62),
                "id": get(el.text, 61), "key": tidy(get(el.text, 56), 30), "fw": get(el.text, 72),
                "off": bool(get(el.out, 70, c_int, default=c_int(0)).value),
                "can": [name for prop, name in CAN.items() if get(el.has, prop, default=False)], "depth": depth}


def same_place(want: dict, got: dict) -> bool:
    (x, y, w, h), (gx, gy, gw, gh) = want["rect"], got["rect"]
    inside = gx >= x - 2 and gy >= y - 2 and gx + gw <= x + w + 2 and gy + gh <= y + h + 2
    return inside or (bool(want["name"]) and want["name"] == got["name"])


def look(job: dict) -> None:
    """Дочерний процесс: обойти окна и печатать результаты по мере готовности, по строке JSON."""
    dpi_aware()
    strict = job["strict"]
    eyes = Eyes()

    def say(**data):
        print(json.dumps(data), flush=True)

    start = time.monotonic()
    items, queue = [], deque()
    for h in job["hwnds"]:
        try:
            el = eyes.window(h)
        except OSError as e:
            say(errors=[f"окно не отдало список элементов ({e})"])
            continue
        if el:
            items.append(eyes.read(el))
            queue.append((el, 0))
    told, missed = start, 0
    while queue and len(items) < MAX_ITEMS and time.monotonic() - start < TREE_SECONDS:
        el, depth = queue.popleft()
        try:
            for kid in eyes.find(el, 2):
                items.append(eyes.read(kid, depth + 1))
                queue.append((kid, depth + 1))
        except OSError:
            missed += 1                         # элемент исчез или не ответил
        el.drop()
        if time.monotonic() - told > 4:         # если нас закроют по времени, останется хотя бы это
            told = time.monotonic()
            say(tree={**tally(items, strict), "ms": int((told - start) * 1000), "cut": True, "missed": missed})
    ms = int((time.monotonic() - start) * 1000)
    say(tree={**tally(items, strict), "ms": ms, "cut": bool(queue), "missed": missed})

    # что Windows знает про каждое место окна
    hwnd = job["hwnds"][0]
    x, y, w, h = box_of(hwnd)
    points = named = 0
    kinds: Counter = Counter()
    clock = time.monotonic()
    for i in range(GRID[0] * GRID[1]):
        px, py = x + w * (i % GRID[0] + 0.5) / GRID[0], y + h * (i // GRID[0] + 0.5) / GRID[1]
        if top_at(px, py) != hwnd or time.monotonic() - clock > 12:
            continue
        points += 1
        try:
            el = eyes.at(px, py)
        except OSError:
            continue
        if el:
            got = eyes.read(el)
            el.drop()
            kinds[got["type"]] += 1
            named += bool(got["name"]) and got["rect"][2] * got["rect"][3] < w * h / 4
    say(hits={"points": points, "named": named, "kinds": dict(kinds), "ms": int((time.monotonic() - clock) * 1000)})

    # на месте ли кнопки: спрашиваем, что находится в середине каждой
    small = [it for it in items if it["name"] and it["type"] in PRESS and seen(it) and it["rect"][2] * it["rect"][3] < w * h / 4
             and top_at(it["rect"][0] + it["rect"][2] / 2, it["rect"][1] + it["rect"][3] / 2) == hwnd]
    tried = same = 0
    for it in small[::max(1, len(small) // 25)][:25]:
        try:
            el = eyes.at(it["rect"][0] + it["rect"][2] / 2, it["rect"][1] + it["rect"][3] / 2)
        except OSError:
            continue
        if el:
            tried, same = tried + 1, same + same_place(it, eyes.read(el))
            el.drop()
    say(place={"tried": tried, "same": same})

    # сколько занимает всё окно одним вопросом: так кнопку будет искать Репетитор
    if ms < 12000:
        try:
            root, clock = eyes.window(hwnd), time.monotonic()
            say(fast={"count": len(eyes.find(root, 7)), "ms": int((time.monotonic() - clock) * 1000)})
        except OSError as e:
            say(fast={"error": str(e)})


def look_apart(hwnds: list[int], strict: bool, limit: float = 75) -> dict:
    """look в отдельном процессе. Что успел рассказать до предела времени, то и берём."""
    job = json.dumps({"hwnds": hwnds, "strict": strict})
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--look", job], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    timer = threading.Timer(limit, p.kill)
    timer.start()
    out: dict = {"errors": []}
    trouble: list[bytes] = []
    drain = threading.Thread(target=lambda: trouble.append(p.stderr.read()), daemon=True)
    drain.start()
    try:
        for line in p.stdout:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            out["errors"] += data.pop("errors", [])
            out.update(data)
        code = p.wait()
    finally:
        late = not timer.is_alive()
        timer.cancel()
    drain.join(2)
    if late:
        out["errors"].append(f"окно не отвечало дольше {limit:.0f} с, взял что успел")
    elif code:
        last = (trouble[0] if trouble else b"").decode("utf-8", "replace").strip().splitlines()
        out["errors"].append("чтение окна прервалось: " + tidy(last[-1] if last else f"код {code}", 200))
    return out


# ----------------------------------------------------------------- сверка с экраном

def check_box(box: list[float], area: tuple[int, int, int, int], hwnd: int, band: int = 48) -> dict:
    """Есть ли край листа там, где он посчитан. area: видимая часть холста (x, y, ширина, высота)."""
    ax, ay, aw, ah = area
    left, top = max(box[0], ax) + 12, max(box[1], ay) + 12
    right, bottom = min(box[2], ax + aw) - 12, min(box[3], ay + ah) - 12
    out = {}
    if right - left < 40 or bottom - top < 40:
        return out
    for side, at in (("слева", box[0]), ("сверху", box[1]), ("справа", box[2]), ("снизу", box[3])):
        upright, pos = side in ("слева", "справа"), round(at)
        low, high = (ax, ax + aw) if upright else (ay, ay + ah)
        reach = min(band, pos - low, high - pos)        # у самого края холста полоска уже
        if reach < 6:
            out[side] = {"hidden": True}                # этот край за пределами окна
            continue
        x, y, w, h = ((pos - reach, round(top), reach * 2, round(bottom - top)) if upright
                      else (round(left), pos - reach, round(right - left), reach * 2))
        if top_at(x + w / 2, y + h / 2) != hwnd:
            out[side] = {"covered": True}
            continue
        out[side] = edge(grab(x, y, w, h), w, h, upright)
    return out


def check_canvas(d: dict, inner: list[dict], hwnd: int) -> list[dict]:
    """Посчитать, где на экране лист, и сверить с картинкой."""
    state = (d.get("script") or {}).get("state") or {}
    out = []
    if d["key"] == "ai":
        view, board = state.get("viewBounds"), state.get("artboard")
        if not (isinstance(view, list) and isinstance(board, list) and len(view) == len(board) == 4):
            return out
        for c in pick_canvas(view, inner):
            box = illustrator_box(view, c, board)
            out.append({"how": f"окно {c['cls']}", "canvas": [c["x"], c["y"], c["w"], c["h"]], "off": c["off"],
                        "box": [round(v, 1) for v in box],
                        "edges": check_box(box, (c["x"], c["y"], c["w"], c["h"]), hwnd)})
    elif isinstance(state.get("viewInfo"), dict) and isinstance(state.get("size"), list):
        art = art_area(d)
        area = tuple(round(v) for v in (art[0], art[1], art[2] - art[0], art[3] - art[1])) if art else box_of(hwnd)
        for how, box in photoshop_boxes(state["viewInfo"], state["size"]).items():
            out.append({"how": how, "box": [round(v, 1) for v in box], "edges": check_box(box, area, hwnd)})
    return out


def art_area(d: dict) -> tuple[float, float, float, float] | None:
    """Где в окне сам рисунок (слева, сверху, справа, снизу): слова оттуда в отчёте не нужны."""
    for c in d.get("canvas") or []:
        if "canvas" in c:
            x, y, w, h = c["canvas"]
            return x, y, x + w, y + h
    view = ((d.get("script") or {}).get("state") or {}).get("viewInfo") or {}
    g = (view.get("activeView") or view).get("globalBounds") or {}
    sides = [g.get(k) for k in ("left", "top", "right", "bottom")]
    return tuple(sides) if all(isinstance(v, (int, float)) for v in sides) else None


def read_panels(hwnd: int, art: tuple | None = None) -> dict:
    """Прочитать подписи на панелях распознаванием, которое встроено в Windows. Всё на этом компьютере.
    Слова с самого рисунка (art) и из чужих окон поверх в отчёт не берём."""
    if not in_sight(hwnd):
        return {"error": "окно чем-то закрыто"}
    x, y, w, h = box_of(hwnd)
    top = 8 if IsZoomed(hwnd) else 0            # невидимая рамка Windows, у развёрнутого окна она есть и сверху
    x, y, w, h = x + 8, y + top, w - 16, h - 8 - top
    scale = 1 if scale_of(hwnd) >= 150 else 2   # мелкий шрифт увеличиваем, крупный и так читается
    mine, cell = pid_of(hwnd), 24

    def cells():
        return {(i, j) for i in range(w // cell + 1) for j in range(h // cell + 1)
                if pid_of(top_at(x + i * cell + cell // 2, y + j * cell + cell // 2)) == mine}

    cols, rows = -(-w // 1200), -(-h // 1000)
    data, corners = [struct.pack("<i", cols * rows)], []
    open_before = cells()
    for i in range(cols * rows):
        tx, ty = x + w * (i % cols) // cols, y + h * (i // cols) // rows
        tw, th = x + w * (i % cols + 1) // cols - tx, y + h * (i // cols + 1) // rows - ty
        corners.append((tx, ty))
        data += [struct.pack("<ii", tw * scale, th * scale), grab(tx, ty, tw, th, scale)]
    clear = open_before & cells()               # что-то могло всплыть и пропасть, пока снимали

    def own(wx, wy, ww, wh):
        if art and art[0] < wx + ww / 2 < art[2] and art[1] < wy + wh / 2 < art[3]:
            return False
        return all((i, j) in clear for i in range((wx - x) // cell, (wx + ww - x) // cell + 1)
                   for j in range((wy - y) // cell, (wy + wh - y) // cell + 1))

    lines, error = powershell(PS_OCR, b"".join(data), 60)
    return read_ocr(lines, error, corners, scale, own)


# ----------------------------------------------------------------- всё вместе

def explore(p: dict, step=lambda s: None) -> dict:
    """Всё об одной программе. Каждая часть сама по себе: если одна не вышла, остальные всё равно есть."""
    d: dict = {"key": p["key"], "title": p["title"]}
    main = p["main"]
    if not main:
        d["why"] = ("Окно свёрнуто. Разверни его и запусти разведчика ещё раз" if p["icon"] else
                    "Открыто только маленькое окно. Открой документ или базу и запусти разведчика ещё раз" if p["all"]
                    else "Программа не запущена")
        return d
    hwnd, strict = main["hwnd"], p["key"] == "1c"
    d["version"], d["exe"] = version_of(main["path"]), os.path.basename(main["path"])
    d["window"] = {"cls": class_of(hwnd), "x": main["x"], "y": main["y"], "w": main["w"], "h": main["h"],
                   "scale": scale_of(hwnd), "admin": is_admin(main["pid"]), "hung": bool(IsHungAppWindow(hwnd)),
                   "title": (shape if strict else tidy)(title_of(hwnd))}
    d["errors"] = []

    def part(name, fn):
        step(name)
        try:
            return fn()
        except Exception as e:
            d["errors"].append(f"{name}: {type(e).__name__}: {tidy(str(e), 200)}")
            return None

    if not part("окно вперёд", lambda: bring(hwnd, p["title"])):
        d["errors"].append("окно осталось закрытым чем-то, поэтому сверка с экраном может быть неточной")
    inner = part("внутренние окна", lambda: inner_windows(hwnd)) or []
    d["inner"] = {"count": len(inner), "classes": Counter(c["cls"] for c in inner).most_common(40),
                  "big": [[c["cls"], c["x"], c["y"], c["w"], c["h"]] for c in
                          sorted((c for c in inner if c["shown"]), key=lambda c: -c["w"] * c["h"])[:40]]}
    d["others"] = [[class_of(w["hwnd"]), w["x"], w["y"], w["w"], w["h"]] for w in p["all"] if w is not main][:20]
    if not strict:
        d["menu"] = part("меню", lambda: read_menu(hwnd)) or {}
    floating = [w["hwnd"] for w in p["all"] if w is not main and not w["icon"] and w["w"] > 60 and w["h"] > 60][:8]
    got = part("что видит Windows", lambda: look_apart([hwnd, *floating], strict)) or {}
    d["errors"] += got.pop("errors", [])
    d.update(got)
    if p["key"] in COM_NAMES:
        js = JS_ILLUSTRATOR if p["key"] == "ai" else JS_PHOTOSHOP
        ask = f"{COM_NAMES[p['key']]} {base64.b64encode(js.encode()).decode()} {REPEATS}".encode()
        clock = time.monotonic()
        d["script"] = part("что расскажет сама программа",
                           lambda: read_script(*powershell(PS_SCRIPT, ask, 45))) or {}
        d["script"]["all_ms"] = int((time.monotonic() - clock) * 1000)
        if d["script"].get("state", {}).get("documents"):
            if not untouched(d["script"]["state"]):
                d["errors"].append("после вопросов программа считает документ изменённым, хотя разведчик его не менял")
            d["canvas"] = part("место на холсте", lambda: check_canvas(d, inner, hwnd)) or []
            x, y, w, h = box_of(hwnd)
            d["lines"] = part("прямые линии", lambda: long_lines(grab(x, y, w, h), w, h) if in_sight(hwnd) else None)
    if not strict:
        d["ocr"] = part("подписи на панелях", lambda: read_panels(hwnd, art_area(d)))
    return d


def save(text: str, when: datetime) -> Path:
    name = f"Разведка {when:%Y-%m-%d %H-%M}.txt"
    for folder in (HERE, Path.home() / "Desktop", Path.home()):
        try:
            (folder / name).write_text(text, encoding="utf-8-sig")
            return folder / name
        except OSError:
            continue
    raise OSError("не нашлось папки, куда записать отчёт")


def main(argv: list[str]) -> int:
    if argv[:1] == ["--look"]:
        look(json.loads(argv[1]))
        return 0
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if not IS_WINDOWS:
        print("Разведчик работает только в Windows.")
        return 1
    dpi_aware()
    print("Разведчик Репетитора\n"
          "Смотрит на окна Illustrator, Photoshop и 1С. Ничего не нажимает и не меняет.\n"
          "Пока он работает, окна сами выходят вперёд, а мышку лучше не трогать.\n", flush=True)
    also = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--also"]
    programs = find_programs(also)
    if not any(p["main"] for p in programs):
        for p in programs:
            print(f"{p['title']}: {explore(p)['why'][0].lower()}{explore(p)['why'][1:]}")
        print("\nОткрой Illustrator или Photoshop с любым рисунком (или базу 1С) и запусти разведчика ещё раз.")
        return 1
    when, found = datetime.now(), []
    for p in programs:
        print(f"{p['title']}" + (":" if p["main"] else ": программа не запущена" if not p["all"] else ": нет подходящего окна"), flush=True)
        d = explore(p, lambda s: print(f"   {s}…", flush=True))
        found.append(d)
        for line in brief(d) if p["main"] else []:
            print("   • " + line)
        print(flush=True)
    v = sys.getwindowsversion()
    system = (f"Windows {v.major}.{v.minor}.{v.build}, Python {sys.version.split()[0]} "
              f"{'64' if sys.maxsize > 2 ** 32 else '32'} бит")
    path = save(compose(found, when, system), when)
    print(f"Готово. Отчёт: {path}")
    try:
        subprocess.Popen(f'explorer /select,"{path}"')
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
