"""Разведчик (tools/scout.py): личное не попадает в отчёт, счёт элементов, расчёт места на холсте,
сверка с картинкой, разбор ответов PowerShell; скрипты для Illustrator и Photoshop в node на подделке программ."""
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import scout  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


# ------------------------------------------------------------------ личное
PEOPLE = ["Иванова Мария Петровна", "Петров-Водкин Кузьма Сергеевич", "Иванова М. П.", "М.П. Иванова", "ИВАНОВА МАРИЯ",
          "Сидоренко", "Достоевский", "Ким Анна", "Оганесян", "ПетроваАИ"]
for who in PEOPLE:
    got = scout.calm(f"{who}")
    check(f"calm hides {who}", not any(part in got for part in re.findall(r"[А-ЯЁа-яё]{3,}", who)), got)
check("calm hides money, dates, companies and mail",
      scout.calm("Оклад 45 200,00 с 01.02.2026, ООО «Ромашка», a.b@mail.ru") == "Оклад 00 000,00 с 00.00.0000, ООО «…», (почта)",
      scout.calm("Оклад 45 200,00 с 01.02.2026, ООО «Ромашка», a.b@mail.ru"))
for usual in ("Провести и закрыть", "Записать", "Создать", "Ещё", "Печать", "Начисление зарплаты и взносов", "Приём на работу",
              "Кадровый перевод", "Сервис и настройки", "Начальная страница", "Найти...", "Заполнить", "Расчётный листок",
              "Больничный лист", "Ведомость в банк", "Отмена", "ОК", "Закрыть (Esc)"):
    check(f"calm keeps the caption {usual}", scout.calm(usual) == usual, scout.calm(usual))
check("shape shows only the form", scout.shape("Иванова М. П., 45 200,00 руб.") == "Ххххххх Х. Х., 00 000,00 ххх.")
check("tidy hides the Windows user and cuts", scout.tidy(r"C:\Users\Диана\Desktop\Кот.ai") == r"~\Desktop\Кот.ai"
      and len(scout.tidy("а" * 200)) == 70)


# ------------------------------------------------------------------ счёт элементов
def el(kind, name="", rect=(10, 10, 80, 20), off=False, can=(), id_="", key=""):
    return {"type": kind, "name": name, "rect": list(rect), "off": off, "can": list(can), "id": id_, "key": key,
            "cls": "V8" + kind, "fw": "Win32", "depth": 3}


items = [el("Button", "Провести и закрыть", can=["press"], key="Ctrl+Enter"), el("Button", "Иванова Мария Петровна"),
         el("Button", rect=(0, 0, 0, 0)), el("Edit", "Иванова Мария Петровна", can=["value"]), el("DataItem", "45 200,00"),
         el("TabItem", "Начисление 0012 от 31.10.2026, Петрова А. И."), el("Text", "Сотрудник:", off=True)]
strict = scout.tally(items, strict=True)
line = json.dumps(strict, ensure_ascii=False)
check("strict report has captions of buttons only", "Провести и закрыть" in line and "Сотрудник" not in line, line)
check("strict report has no people, sums or numbers", not re.search(r"Иванов|Петров|Мари|45 200|0012|31\.10", line), line)
check("strict report still counts everything", strict["total"] == 7 and strict["types"]["Button"]["all"] == 3
      and strict["types"]["Button"]["named"] == 2 and strict["types"]["Button"]["seen"] == 2
      and strict["types"]["Text"].get("seen", 0) == 0 and strict["types"]["Edit"]["value"] == 1)
check("strict report keeps the form of the rest", strict["shapes"]["Edit"] == ["Ххххххх Ххххх Хххххххх"], str(strict["shapes"]))
plain = scout.tally(items)
check("other programs keep names, places and keys", plain["names"]["Button"][0] == ["Провести и закрыть", 10, 10, 80, 20, 1, "Ctrl+Enter"]
      and plain["names"]["Edit"][0][0].startswith("Иванова"))
many = scout.tally([el("Button", f"Кнопка {i}") for i in range(500)])
check("long lists are cut, the count is not", len(many["names"]["Button"]) == 120 and many["total"] == 500)

# ------------------------------------------------------------------ место на холсте
inner = [{"cls": "OWL.Dock", "x": 1500, "y": 60, "w": 300, "h": 900, "shown": True},
         {"cls": "Рамка", "x": 60, "y": 90, "w": 1400, "h": 900, "shown": True},
         {"cls": "Холст", "x": 80, "y": 110, "w": 1380, "h": 860, "shown": True},
         {"cls": "Скрытый", "x": 80, "y": 110, "w": 1380, "h": 860, "shown": False}]
view = [-100.0, 760.0, 1280.0, -100.0]              # видно 1380×860 пунктов, y вверх, масштаб 1:1
fit = scout.pick_canvas(view, inner)
check("canvas found by proportions", fit and fit[0]["cls"] == "Холст" and "Скрытый" not in [c["cls"] for c in fit], str(fit))
check("artboard in screen pixels", scout.illustrator_box(view, fit[0], [0, 600, 800, 0]) == [180.0, 270.0, 980.0, 870.0],
      str(scout.illustrator_box(view, fit[0], [0, 600, 800, 0])))
half = {"cls": "", "x": 0, "y": 0, "w": 690, "h": 430}
check("zoom is taken from the canvas size", scout.illustrator_box(view, half, [0, 600, 800, 0]) == [50.0, 80.0, 450.0, 380.0])
check("y down works too", scout.illustrator_box([0, 0, 1000, 500], {"x": 10, "y": 20, "w": 1000, "h": 500}, [100, 50, 300, 250])
      == [110.0, 70.0, 310.0, 270.0])
info = {"activeView": {"globalBounds": {"left": 60, "top": 90, "right": 1500, "bottom": 1000}, "viewTransform": [0.5, 0, 0, 0.5, 100, 40]}}
boxes = scout.photoshop_boxes(info, [2000, 1000])
check("photoshop: both guesses", boxes == {"от экрана": [100, 40, 1100.0, 540.0], "от холста": [160, 130, 1160.0, 630.0]}, str(boxes))
check("photoshop: nothing to guess from", scout.photoshop_boxes({}, [10, 10]) == {}
      and scout.photoshop_boxes({"activeView": {"viewTransform": [1, 0, "?", 1, 0, 0]}}, [10, 10]) == {})


# ------------------------------------------------------------------ край на картинке
def picture(w, h, paint):
    return b"".join(bytes(paint(x, y)) + b"\xff" for y in range(h) for x in range(w))


sheet = lambda x, y: (250, 250, 250) if x >= 23 else (60 + (y * 7) % 5, 60, 62)     # noqa: E731
got = scout.edge(picture(40, 90, sheet), 40, 90, True)
check("vertical edge found where it is", got["shift"] == 3 and got["clear"], str(got))
floor = lambda x, y: (40, 40, 40) if y >= 18 else (240, 240, 240)                    # noqa: E731
got = scout.edge(picture(70, 40, floor), 70, 40, False)
check("horizontal edge found where it is", got["shift"] == -2 and got["clear"], str(got))
got = scout.edge(picture(40, 40, lambda x, y: (100 + (x * y) % 6,) * 3), 40, 40, True)
check("no edge on a plain background", not got["clear"], str(got))
drawing = lambda x, y: ((x * 37 + y * 91) % 200,) * 3 if x < 20 and y % 3 else ((90,) * 3 if x < 20 else (255,) * 3)  # noqa: E731
got = scout.edge(picture(40, 120, drawing), 40, 120, True)
check("a drawing near the edge does not hide it", got["shift"] == 0 and got["clear"], str(got))

W, HH = 300, 200
page = bytearray(b"\x50\x50\x50\xff" * (W * HH))                   # серый холст, лист 70..230 на 30..170 и узор на нём
for y in range(30, 170):
    page[(y * W + 70) * 4:(y * W + 230) * 4] = b"\xff\xff\xff\xff" * 160
    for x in range(100, 140):
        page[(y * W + x) * 4] = (x * 31 + y * 17) % 256
lines = scout.long_lines(bytes(page), W, HH)
check("the sheet is seen by its long lines", {70, 230} <= {x for x, _ in lines["x"]} and {30, 170} <= {y for y, _ in lines["y"]}, str(lines))

# ------------------------------------------------------------------ ответы PowerShell
r = scout.read_script(["CONNECT 640", "MS 210", 'STATE {"documents":1,"zoom":66.7}', "MS 31", "MS 29"], "")
check("script answer", r["state"]["zoom"] == 66.7 and r["ms"] == [210, 31, 29] and "error" not in r)
check("program is not running", "error" in scout.read_script(["NOAPP Операция недоступна"], ""))
check("busy program", scout.read_script(["CONNECT 5", "COMERR Приложение занято"], "")["error"] == "Приложение занято")
check("silence is an error", scout.read_script([], "не ответил за 45 с")["error"] == "не ответил за 45 с")
check("broken answer is an error", "error" in scout.read_script(["STATE {oops"], ""))
o = scout.read_ocr(["LANGS en-US ru", "ENGINE ru 10000", "TILE 0 120", "WORD 0 20 40 60 24 Слои", "TILE 1 90",
                    "WORD 1 8 8 100 20 Обводка и ещё"], "", [(0, 0), (900, 10)], 2)
check("words come with screen places", o["words"] == [["Слои", 10, 20, 30, 12], ["Обводка и ещё", 904, 14, 50, 10]]
      and o["count"] == 2 and o["ms"] == 210 and o["engine"] == "ru", str(o))
o = scout.read_ocr(["ENGINE ru 10000", "TILE 0 5", "WORD 0 20 40 60 24 Слои", "WORD 0 400 40 60 24 Чужое"], "", [(0, 0)], 1, lambda x, y, w, h: x < 100)
check("words of other windows are left out", [w[0] for w in o["words"]] == ["Слои"] and o["count"] == 1, str(o))
check("the drawing itself is known", scout.art_area({"canvas": [{"canvas": [10, 20, 100, 50]}]}) == (10, 20, 110, 70)
      and scout.art_area({"script": {"state": {"viewInfo": {"activeView": {"globalBounds": {"left": 1, "top": 2, "right": 3, "bottom": 4}}}}}}) == (1, 2, 3, 4)
      and scout.art_area({"canvas": [], "script": {"state": {"viewInfo": {"error": "?"}}}}) is None and scout.art_area({}) is None)
check("no answer at all is told", scout.read_ocr([], "", [], 2)["error"] == "ответа не было" and scout.read_script([], "")["error"] == "ответа не было")
check("no language for reading", "error" in scout.read_ocr(["LANGS ", "NOENGINE"], "", [], 2))
for script in (scout.PS_SCRIPT, scout.PS_OCR):
    check("PowerShell command has no double quotes and no $input", '"' not in script and not re.search(r"\$input\b", script, re.I))
ONLY_READ = re.compile(r"\.(?:save|saveAs|close|quit|remove|add|exportFile|exportDocument|undo|redo|cut|paste|doScript)\s*\("
                       r"|executeAction\s*\(|executeMenuCommand|selectTool|runMenuItem|doAction|\bFile\b|\bFolder\b"
                       r"|(?:doc|app|view|sel)\w*(?:\.\w+)+\s*=[^=]")
for name, script in (("Illustrator", scout.JS_ILLUSTRATOR), ("Photoshop", scout.JS_PHOTOSHOP)):
    check(f"{name}: the script only reads", not ONLY_READ.search(script), str(ONLY_READ.search(script)))
source = Path(scout.__file__).read_text("utf-8")
check("no clicks, keys or messages to other windows",
      not re.search(r"SendInput|mouse_event|keybd_event|SetCursorPos|(?:Send|Post)Message|SetForegroundWindow|SetFocus|ShowWindow", source))
moves = re.findall(r"SetWindowPos\(([^)]*)\)", source)
check("windows are only raised, not moved or activated", moves == ["hwnd, -1, 0, 0, 0, 0, keep", "hwnd, -2, 0, 0, 0, 0, keep"]
      and "keep = 0x0001 | 0x0002 | 0x0010 | 0x4000" in source, str(moves))
check("no internet", not re.search(r"\b(?:requests|urllib|socket|http)\b", source))

# ------------------------------------------------------------------ скрипты на подделке программ
NODE = shutil.which("node")
FAKE = r"""
const js = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const touched = [];
const watch = (o, path) => new Proxy(o, {
  get: (t, k) => { const v = t[k]; return v && typeof v === 'object' && !Array.isArray(v) ? watch(v, path + '.' + String(k)) : v; },
  set: (t, k) => { touched.push(path + '.' + String(k)); return true; }});
const board = {artboardRect: [0, 600, 800, 0]};
const path1 = {typename: 'PathItem', pathPoints: [1, 2, 3], closed: true};
const doc = {saved: false, rulerUnits: 'RulerUnits.Points', rulerOrigin: [0, 0],
  artboards: {length: 2, 1: board, getActiveArtboardIndex: () => 1}, views: [], layers: [1, 2, 3], pageItems: {length: 42},
  activeView: {bounds: [-100, 760, 1280, -100], centerPoint: [590, 330], zoom: 1, screenMode: 'ScreenMode.DESKTOP'},
  activeLayer: {locked: false}, selection: [path1], defaultStrokeWidth: 4};
Object.defineProperty(doc.activeView, 'rotateAngle', {get() { throw new Error('Нет такого «свойства»'); }});
const ai = {version: '30.1', locale: 'ru_RU', documents: {length: 1}, activeDocument: doc,
  getSelectedToolName: () => { throw new Error('an Illustrator error occurred'); }};
const run = (code, app, more) => new Function('app', ...Object.keys(more), 'return ' + code.trim().replace(/;$/, ''))(app, ...Object.values(more));
const out = {ai: run(js[0], watch(ai, 'app'), {}), empty: run(js[0], watch({version: '30.1', locale: 'ru_RU', documents: {length: 0}}, 'app'), {})};

// Photoshop: описания (ActionDescriptor) со всеми видами значений
const T = {BOOLEANTYPE: 'b', INTEGERTYPE: 'i', DOUBLETYPE: 'd', UNITDOUBLE: 'u', STRINGTYPE: 's', ENUMERATEDTYPE: 'e', OBJECTTYPE: 'o', LISTTYPE: 'l'};
const desc = (rows) => ({count: rows.length, getKey: (i) => rows[i][0], row(k) { return rows.find((r) => r[0] === k) || rows[k]; },
  getType(k) { return this.row(k)[1]; }, getBoolean(k) { return this.row(k)[2]; }, getInteger(k) { return this.row(k)[2]; },
  getDouble(k) { return this.row(k)[2]; }, getUnitDoubleValue(k) { return this.row(k)[2]; }, getString(k) { return this.row(k)[2]; },
  getEnumerationValue(k) { return this.row(k)[2]; }, getObjectValue(k) { return this.row(k)[2]; }, getList(k) { return this.row(k)[2]; }});
const list = (type, values) => desc(values.map((v, i) => [i, type, v]));
const active = desc([['globalBounds', T.OBJECTTYPE, desc([['top', T.INTEGERTYPE, 90], ['left', T.DOUBLETYPE, 60.5]])],
  ['viewTransform', T.LISTTYPE, list(T.DOUBLETYPE, [0.5, 0, 0, 0.5, 100, 40])], ['strange', 'z', 1]]);
const props = {hasUserMask: desc([['hasUserMask', T.BOOLEANTYPE, true]]), zoom: desc([['zoom', T.UNITDOUBLE, 0.5]]),
  viewInfo: desc([['viewInfo', T.OBJECTTYPE, desc([['activeView', T.OBJECTTYPE, active], ['mode', T.ENUMERATEDTYPE, 'pixelRGB'], ['name', T.STRINGTYPE, 'Кот "1"']])]])};
class ActionReference { putProperty(a, b) { this.prop = b; } putEnumerated(a) { this.what = a; } }
const px = (v) => ({as: () => v});
const pdoc = {saved: true, historyStates: {length: 7}, width: px(2000), height: px(1000), resolution: 300, mode: 'DocumentMode.RGB', layers: [1, 2],
  activeLayer: {typename: 'ArtLayer', kind: 'LayerKind.NORMAL', isBackgroundLayer: false}, quickMaskMode: false,
  selection: {get bounds() { throw new Error('Нет выделения'); }}};
out.ps = run(js[1], watch({version: '26.1', locale: 'ru_RU', documents: {length: 1}, currentTool: 'moveTool', activeDocument: pdoc}, 'app'),
  {ActionReference, DescValueType: T, stringIDToTypeID: (s) => s, typeIDToStringID: (s) => s,
   executeActionGet: (r) => { if (!props[r.prop]) { throw new Error('нет ' + r.what); } return props[r.prop]; }});
out.touched = touched;
console.log(JSON.stringify(out));
"""
if NODE:
    p = subprocess.run([NODE, "-e", FAKE], input=json.dumps([scout.JS_ILLUSTRATOR, scout.JS_PHOTOSHOP]).encode(), capture_output=True)
    check("scripts run on the fake programs", p.returncode == 0, p.stderr.decode()[-600:])
    out = json.loads(p.stdout or b"{}")
    check("answers are plain ASCII JSON", all(out[k].isascii() for k in ("ai", "empty", "ps")))
    ai, empty, ps = (json.loads(out[k]) for k in ("ai", "empty", "ps"))
    check("illustrator state", ai["artboard"] == [0, 600, 800, 0] and ai["viewBounds"] == [-100, 760, 1280, -100] and ai["zoom"] == 1
          and ai["items"] == 42 and ai["selected"] == 1 and ai["selectedPoints"] == 3 and ai["selectedClosed"] is True, str(ai))
    check("one failed question does not spoil the rest", ai["rotate"] == {"error": "Нет такого «свойства»"} and "error" in ai["tool"])
    check("no document is not an error", empty["documents"] == 0 and "artboard" not in empty)
    check("photoshop state", ps["size"] == [2000, 1000] and ps["tool"] == "moveTool" and ps["mask"] is True and ps["zoom"] == {"zoom": 0.5}
          and "error" in ps["selection"], str(ps))
    check("photoshop view", scout.photoshop_boxes(ps["viewInfo"], ps["size"])["от холста"] == [160.5, 130, 1160.5, 630.0]
          and ps["viewInfo"]["name"] == 'Кот "1"' and ps["viewInfo"]["activeView"]["strange"] == "z", str(ps["viewInfo"]))
    check("nothing was written into the programs", out["touched"] == [], str(out["touched"]))
    check("the same document before and after", scout.untouched(ai) and scout.untouched(ps) and scout.untouched(empty)
          and not scout.untouched({**ps, "historyAfter": 8}) and not scout.untouched({**ai, "savedAfter": True}))
else:
    print("SKIP node не найден")

# ------------------------------------------------------------------ отчёт целиком
edges = {"слева": {"shift": 0, "jump": 300, "clear": True}, "сверху": {"shift": 1, "jump": 280, "clear": True}, "справа": {"hidden": True},
         "снизу": {"shift": -7, "jump": 200, "clear": True}}
window = {"cls": "illustrator", "x": 0, "y": 0, "w": 1920, "h": 1032, "scale": 125, "admin": False, "hung": False, "title": "Кот.ai"}
full = {"key": "ai", "title": "Illustrator", "version": "30.1.0.0", "exe": "Illustrator.exe", "window": window, "errors": [], "menu":
        {"top": ["Файл", "Правка"], "commands": 412, "with_keys": 187, "sample": ["Файл > Новый (Ctrl+N)"]},
        "tree": {**plain, "ms": 3120, "cut": False}, "hits": {"points": 160, "named": 12}, "place": {"tried": 25, "same": 24},
        "script": {"ms": [210, 31, 29, 44], "state": {"documents": 1}}, "canvas": [{"how": "окно Холст", "edges": edges}],
        "ocr": {"count": 184, "ms": 620, "engine": "ru", "words": []}}
text = scout.compose([full, {"key": "ps", "title": "Photoshop", "why": "Программа не запущена"},
                      {"key": "1c", "title": "1С", "version": "8.3.27.1508", "window": window, "errors": ["чтение окна прервалось"], "tree": {**strict, "ms": 900, "cut": True}}],
                     datetime(2026, 12, 28, 11, 5), "Windows 10.0.26100")
print("\n" + text.split("ДАННЫЕ ДЛЯ РАЗРАБОТКИ")[0])
check("report starts with the short part", text.startswith("Разведка Репетитора, 28.12.2026 11:05"))
check("short part is about every program", all(s in text for s in ("Illustrator 30.1", "1С 8.3.27.1508", "• Программа не запущена", "412 команд",
                                                                  "первый раз за 210 мс, потом за 31 мс", "Место кнопок верное: 24 из 25")))
check("edges are told honestly", "нашёлся с 3 сторон, из них точно там, где посчитано, 2" in text and "снизу -7" in text)
check("failures are told", "Не получилось: чтение окна прервалось" in text and "обошёл не всё" in text)
check("raw data can be read back", [json.loads(s)["key"] for s in text.split("ДАННЫЕ ДЛЯ РАЗРАБОТКИ")[1].split("\n") if s.startswith("{")] == ["ai", "ps", "1c"])
check("no long dashes for the reader", "—" not in text and "—" not in source)

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
