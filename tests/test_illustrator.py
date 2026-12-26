"""«Сделай за меня»: скрипты для Illustrator. Скрипт гоняется в node на подделке Illustrator,
а запуск через PowerShell проверяется на подменённом subprocess."""
import re
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / "rep_ai_test"
shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("__pycache__", "config.json", "state.json", "*.log",
                                                         ".git", ".venv", "models", "tests"))
sys.path.insert(0, str(WORK))

import core  # noqa: E402
import illustrator as il  # noqa: E402
import tutor  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


MOCK = r"""
const fs = require('fs'), vm = require('vm');
const log = [];
function item(kind, a){ return {typename: kind, args: a, position: [a[1], a[0]], filled: true, stroked: false}; }
const layer = {name: '', pathItems: {
  rectangle: (t,l,w,h) => (log.push(['rect',t,l,w,h]), item('PathItem',[t,l,w,h])),
  roundedRectangle: (t,l,w,h,r1,r2) => (log.push(['rrect',t,l,w,h,r1]), item('PathItem',[t,l,w,h])),
  ellipse: (t,l,w,h) => (log.push(['ellipse',t,l,w,h]), item('PathItem',[t,l,w,h])),
  add: () => { const it = item('PathItem',[0,0]); it.setEntirePath = p => log.push(['path', p]); return it; } },
  textFrames: {add: () => { const t = {typename:'TextFrame', textRange:{characterAttributes:{}}};
    Object.defineProperty(t, 'position', {set(p){ log.push(['text', p]); }}); return t; }}};
let layers = 0;
const cs = process.argv[3] || 'RGB';
const doc = {documentColorSpace: cs, artboards: Object.assign([{artboardRect: [100, -50, 900, -650]}],
  {getActiveArtboardIndex: () => 0}), layers: {add: () => (layers++, layer)}, selection: []};
const ndocs = process.argv[4] === 'nodoc' ? 0 : 1;
const ctx = {app: {documents: {length: ndocs}, activeDocument: doc, redraw(){}},
  RGBColor: function(){}, CMYKColor: function(){}, NoColor: function(){ this.none = true; },
  DocumentColorSpace: {CMYK: 'CMYK'}};
const r = vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8').replace(/^﻿/, ''), ctx);
console.log(JSON.stringify({result: r, log, layers, layerName: layer.name}));
"""


def run_mock(code, cs="RGB", nodoc=False):
    import json
    full, first = il.build_script(code)
    d = Path(tempfile.gettempdir()) / "rep_ai_mock"
    d.mkdir(exist_ok=True)
    (d / "s.js").write_text(full, encoding="utf-8-sig")
    (d / "mock.js").write_text(MOCK, encoding="utf-8")
    p = subprocess.run(["node", str(d / "mock.js"), str(d / "s.js"), cs, "nodoc" if nodoc else "doc"],
                       capture_output=True, text=True, timeout=30)
    if p.returncode:
        return {"error": p.stderr}, first
    return json.loads(p.stdout), first


HAS_NODE = shutil.which("node") is not None

# ------------------------------------------------------------------ скрипт и помощник REP
prompt = (SRC / "prompt.txt").read_text("utf-8")
example = re.search(r"```illustrator\n(.*?)```", prompt, re.S).group(1)
check("describe takes the first comment", il.describe(example) == "Нарисую три круга по центру монтажной области")
check("no comment -> empty description", il.describe("var a = 1;") == "")
if HAS_NODE:
    out, first = run_mock(example)
    check("prompt example runs", out.get("result", "").startswith("OK Готово: три круга"), str(out)[:300])
    ell = [e for e in out["log"] if e[0] == "ellipse"]
    # монтажная область 800x600 с левым верхним углом в (100, -50); первый круг: центр (280, 300), r=40
    check("coordinates: from artboard top-left, y down", ell and ell[0][1:] == [-50 - 260, 100 + 240, 80, 80], str(ell[:1]))
    check("everything goes to one new layer named Репетитор", out["layers"] == 1 and out["layerName"].startswith("Репетитор "))
    out, _ = run_mock('// всё сразу\nREP.rect(0,0,10,20,{fill:"none",stroke:"#000",strokeWidth:2});\n'
                      'REP.roundRect(5,5,10,10,3);REP.line(0,0,10,10);REP.path([[0,0],[10,0],[5,8]],true,{fill:"#0a0"});\n'
                      'REP.text(1,2,"Привет",{size:20});')
    kinds = [e[0] for e in out.get("log", [])]
    check("all helpers work", kinds == ["rect", "rrect", "path", "path", "text"] and out["result"].strip() == "OK", str(out)[:300])
    check("path points converted", out["log"][3][1] == [[100, -50], [110, -50], [105, -58]], str(out["log"][3:4]))
    out, _ = run_mock('// cmyk\nREP.rect(0,0,10,10,{fill:"#ff0000"});', cs="CMYK")
    check("CMYK document also works", out.get("result", "").strip() == "OK", str(out)[:200])
    out, first = run_mock("// ломаюсь\nvar a = 1;\nnoSuchThing.go();")
    ok, msg = il.parse_result(out["result"], first)
    check("script error comes back as a message", not ok and "noSuchThing" in msg, msg)
    out, _ = run_mock("// x\nREP.rect(0,0,1,1);", nodoc=True)
    check("no open document explained", "нет открытого документа" in out.get("result", ""), str(out))
else:
    print("SKIP node is not installed, scripts are not executed")

ok, msg = il.parse_result("ERROR: oops @@LINE" + str(50 + 2) + "@@", 50)
check("error line counted from the model's code", not ok and msg == "oops (строка 3 скрипта)", msg)
check("ok without report", il.parse_result("OK ", 1) == (True, "Готово."))

# ------------------------------------------------------------------ карточка в ответе
keys = []
html = core.render_reply("Сделаю:\n```illustrator\n// Нарисую <круг> & квадрат\nREP.circle(1,2,3);\n```\nГотово.", [], keys)
m = re.search(r'data-script="(\w+)"', html)
check("reply has a script card", m and "Выполнить в Illustrator" in html)
check("card title from the comment, escaped", "Сделать в Illustrator: Нарисую &lt;круг&gt; &amp; квадрат" in html)
check("code is shown escaped, not executed by the page", "&lt;круг&gt;" in html and "<круг>" not in html)
check("script remembered by key", m and core.SCRIPTS[m.group(1)].startswith("// Нарисую <круг>"))
check("jsx fence works too", 'class="aiscript"' in core.render_reply("```jsx\nvar a=1;\n```", []))

# ------------------------------------------------------------------ запуск через PowerShell (подделка)
check("not Windows: explained", il.run("var a;") == (False, "Запуск скриптов в Illustrator работает только в Windows."))
il.IS_WINDOWS = True
seen = {}


def fake_run(args, capture_output, timeout, creationflags):
    ps1 = Path(args[-1])
    seen["ps"] = ps1.read_text("utf-8-sig")
    jsx = Path(re.search(r"DoJavaScriptFile\('(.*)'\)", seen["ps"]).group(1).replace("''", "'"))
    seen["jsx_bytes"] = jsx.read_bytes()
    seen["args"] = args
    return types.SimpleNamespace(returncode=0, stdout=seen["reply"].encode("utf-8"), stderr=b"")


il.subprocess = types.SimpleNamespace(run=fake_run, TimeoutExpired=subprocess.TimeoutExpired)
seen["reply"] = "RESULT:OK Готово: круг\n"
ok, msg = il.run("// круг\nREP.circle(1,1,1);")
check("runs PowerShell without a window, hidden profile", seen["args"][:4] == ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"])
check("jsx saved with BOM so Cyrillic survives", seen["jsx_bytes"].startswith(b"\xef\xbb\xbf") and "круг".encode() in seen["jsx_bytes"])
check("uses the running Illustrator, never starts a new one", "GetActiveObject('Illustrator.Application')" in seen["ps"])
check("ok result", ok and msg == "Готово: круг", msg)
check("temp files removed", not list((Path(tempfile.gettempdir()) / "repetitor_scripts").glob("*")))
seen["reply"] = "NOAPP"
check("Illustrator not running explained", "не запущен" in il.run("var a;")[1])
seen["reply"] = "COMERR:Exception from HRESULT"
check("COM error explained", il.run("var a;")[1].startswith("Illustrator не принял скрипт"))


def slow(*a, **k):
    raise subprocess.TimeoutExpired("powershell", 1)


il.subprocess = types.SimpleNamespace(run=slow, TimeoutExpired=subprocess.TimeoutExpired)
check("hang explained (open dialog)", "диалог" in il.run("var a;")[1])
check("document name: a hang gives no name, not an error", il.document_name() == "")

# ------------------------------------------------------------------ сценарии, которые трогают файлы на диске
danger = {
    "REP.circle(1, 2, 3, {});": False,
    "var s = REP.selection(); for (var i = 0; i < s.length; i++) s[i].remove();": False,
    # объектов File и Folder нет совсем, даже для чтения: у любого из них есть remove() и execute()
    "var f = new File('~/a.txt'); f.open('r'); var t = f.read(); REP.say(t);": True,
    "var f = new File('~/a.txt'); f.remove();": True,
    "var d = Folder('~/Downloads'); var fs = d.getFiles(); for (var i = 0; i < fs.length; i++) fs[i].remove();": True,
    "var f = new File('~/a.txt'); f.open('w'); f.write('x'); f.close();": True,
    "File('~/a.txt').rename('b.txt');": True,
    "File('~/x.bat').execute();": True,
    "REP.doc.saveAs(new File('~/Desktop/old.ai'));": True,
    "system.callSystem('del x');": True,
    "$.evalFile('~/other.jsx');": True,
    # раньше проходили: в них нет слов File и Folder
    "app.activeDocument.fullName.remove();": True,
    "var fs = REP.doc.path.getFiles(); for (var i = 0; i < fs.length; i++) fs[i].remove();": True,
    "REP.doc.save();": True,
    "app.activeDocument.close(SaveOptions.SAVECHANGES);": True,
    "app.activeDocument.close(SaveOptions.DONOTSAVECHANGES);": True,
    "app.quit();": True,
    "REP.doc.exportFile(x, ExportType.PNG24);": True,
    "REP.doc.saved = true;": True,
    "app.executeMenuCommand('save');": True,
    "app.executeMenuCommand('Adobe Illustrator Cloud Save');": True,
    "app.executeMenuCommand('unembed');": True,
    "var c = 'group'; app.executeMenuCommand(c);": True,
    "app.executeMenuCommand('sa' + 've');": True,
    "app.executeMenuCommand('sa\\x76e');": True,
    "var m = app.executeMenuCommand; m('save');": True,
    "app.doScript('Действие', 'Набор');": True,
    "app.sendScriptMessage('plugin', 'run', 'x');": True,
    "var t = new BridgeTalk(); t.target = 'photoshop'; t.body = 'app.system(\"x\")'; t.send();": True,
    "var s = new Socket(); s.open('example.com:80');": True,
    "eval('1');": True,
    "var f = Function('return 1');": True,
    "var g = (function () {}).constructor;": True,
    "var x = {}.__proto__;": True,
    "with (REP.doc) { REP.say(name); }": True,
    "app.preferences.setBooleanPreference('x', true);": True,
    "var p = REP.doc.placedItems[0].file;": True,
    "// всё в порядке\n//@include 'other.jsx'": True,
    "#include 'other.jsx'": True,
    "var a = \\u0046ile;": True,
    "<!-- /*\nREP.say(1);\n// */": True,
    "REP = app.activeDocument; REP.path.remove();": True,
    "function f(REP) { return REP.path; }": True,
    "var r = REP; r.path;": True,
    "var w = new Window('dialog');": True,
    "var f = function () {}['x'];": True,
    "var o = {} / 2;": True,
    "var a = [1, 2]; a[0, 1];": True,
    # места, где ExtendScript прочёл бы текст не так, как проверка: в XML-записи кавычка не строка,
    # старый ES3 заканчивает /[/]/ на первой /, а невидимые знаки (Cf) вырезает до разбора
    "var x = <a>'</a>; app.activeDocument.close(); //'": True,
    "var r = /[/]/; REP.say(1);": True,
    "var x = 'Fi\u200ble';": True,
    "var r = /[\\/]/; REP.say(r.test('/'));": False,
    # обычные скрипты проходят
    "REP.path([[0, 0], [10, 0], [5, 8]], true, {fill: '#0a0'});": False,
    "app.executeMenuCommand('group');": False,
    "app.executeMenuCommand('Live Pathfinder Add'); app.executeMenuCommand('expandStyle');": False,
    "var path = REP.doc.pathItems.add(); path.stroked = true;": False,
    "// Сохранять и закрывать File не буду\nREP.say('File, Folder, save и eval в тексте ничему не мешают');": False,
    "var r = /a\\/b[\\/]c/g; var x = 6 / 2 / 1; if (x) /q/.test('q');": False,
    "var sw = REP.doc.swatches.getByName('Black'); REP.say(sw.name);": False,
}
got = {k: bool(il.file_danger(k)) for k in danger}
check("scripts that touch files, save, close, run code from strings or other programs are refused, drawing ones are not",
      got == danger, str({k: v for k, v in got.items() if v != danger[k]}))
check("the refusal explains where files are cleaned instead", "уборк" in il.file_danger("File('a').remove()"))
msg = il.file_danger("// x\nREP.circle(1, 1, 1);\napp.activeDocument.fullName.remove();")
check("the refusal names the line and the thing, so the model can fix it",
      "строке 3" in msg and "fullName" in msg and "файлам на диске" in msg, msg)

# обычные скрипты, какие модель пишет на просьбы «нарисуй», «расставь», «поменяй у выделенного»
usual = [
    "// Сетка кругов 4 на 3\nvar w = REP.width(), h = REP.height();\nfor (var r = 0; r < 3; r++) {\n"
    "    for (var c = 0; c < 4; c++) {\n        REP.circle(60 + c * 90, 60 + r * 90, 30, {fill: '#ffcc00', stroke: 'none'});\n"
    "    }\n}\nREP.say('Готово: 12 кругов.');",
    "// Обводка 3 pt у выделенного\nvar s = REP.selection();\nif (s.length === 0) { REP.say('Сначала выдели объекты.'); return; }\n"
    "for (var i = 0; i < s.length; i++) {\n    if (s[i].typename === 'PathItem') { s[i].stroked = true; s[i].strokeWidth = 3;"
    " s[i].strokeColor = REP.color('#333'); }\n}\nREP.say('Обводка у ' + s.length + ' объектов.');",
    "// Подписи с номерами\nvar names = ['Глаз', 'Ухо', 'Нос'];\nfor (var i = 0; i < names.length; i++) {\n"
    "    REP.text(20, 40 + i * 30, (i + 1) + '. ' + names[i], {size: 18, fill: '#222'});\n}",
    "// Звезда из линий\nfunction ray(a) { return [200 + Math.cos(a) * 100, 200 + Math.sin(a) * 100]; }\nvar pts = [];\n"
    "for (var k = 0; k < 10; k++) { var p = ray(k * Math.PI / 5); pts.push(p); }\nREP.path(pts, true, {fill: 'none', stroke: '#e33', strokeWidth: 2});",
    "// Повернуть выделенное на 15 градусов и сдвинуть\nvar s = REP.selection();\ntry {\n"
    "    for (var i = 0; i < s.length; i++) { s[i].rotate(15); s[i].translate(10, -10); }\n} catch (e) { REP.say('Не вышло: ' + e.message); }",
    "// Объединить выделенное\napp.executeMenuCommand('Live Pathfinder Add');\napp.executeMenuCommand('expandStyle');",
    "// Цвет по имени образца\nvar black = REP.doc.swatches.getByName('Black');\nvar s = REP.selection();\n"
    "for (var i = 0; i < s.length; i++) { s[i].fillColor = black.color; }",
    "// Размер по самой широкой\nvar s = REP.selection(), max = 0, b;\nfor (var i = 0; i < s.length; i++) {"
    " b = s[i].geometricBounds; if (b[2] - b[0] > max) { max = b[2] - b[0]; } }\nREP.say('Самая широкая: ' + max.toFixed(1) + ' pt');",
]
bad_usual = [u[:40] for u in usual if il.file_danger(u)]
check("ordinary drawing scripts pass the check", not bad_usual, str(bad_usual) + " " + str([il.file_danger(u) for u in usual]))
check("prompt example passes the check", not il.file_danger(example))

# ------------------------------------------------------------------ квадратные скобки: проверка во время работы
guarded, _ = il.build_script("var a = [1, 2];\nREP.say(a[1] + a[a.length - 1]);\nvar m = [[1, 2], [3, 4]];\nREP.say(m[1][0]);")
check("every obj[...] in the model's code goes through the index check",
      "a[__REP_index(1, 2)]" in guarded and "a[__REP_index(a.length - 1, 2)]" in guarded
      and "m[__REP_index(1, 4)][__REP_index(0, 4)]" in guarded, guarded[-300:])
check("new arrays are not touched", "var a = [1, 2];" in guarded and "var m = [[1, 2], [3, 4]];" in guarded)
check("helper REP itself is not rewritten", il.HELPERS in guarded)
try:
    il.build_script("REP.doc.save();")
    check("build_script refuses what the check refuses", False)
except ValueError as e:
    check("build_script refuses what the check refuses", ".save" in str(e), str(e))
if HAS_NODE:
    out, first = run_mock("var a = [10, 20, 30];\nvar m = [[1, 2], [3, 4]];\nREP.say(a[1] + a[a.length - 1] + m[1][0]);")
    check("numbers in [] work as before", il.parse_result(out["result"], first) == (True, "53"), str(out)[:300])
    out, first = run_mock("// имя из кусочков\nvar F = this['Fi' + 'le'];\nREP.say(typeof F);")
    ok, msg = il.parse_result(out["result"], first)
    check("a name built at run time is stopped before it reaches anything", not ok and "строке 2" in msg
          and "getByName" in msg, msg)
    out, first = run_mock("var k = 'full' + 'Name';\nvar x = 1;\nREP.say(REP.doc[k]);")
    ok, msg = il.parse_result(out["result"], first)
    check("REP.doc[k] with a string is stopped too", not ok and "строке 3" in msg, msg)
    out, first = run_mock("var o = {};\no.if = function () { return [7]; };\nREP.say(o.if()[0]);")
    check("obj.if(...)[0] is an index, not a new array", il.parse_result(out["result"], first) == (True, "7"), str(out)[:300])
    out, first = run_mock("// ломаюсь\nvar a = [1];\nnoSuchThing.go(a[0]);")
    ok, msg = il.parse_result(out["result"], first)
    check("ordinary errors still come back as they were", not ok and "noSuchThing" in msg, msg)
    for u in usual[:4]:
        out, first = run_mock(u)
        check("usual script runs: " + il.describe(u), out.get("result", "").startswith("OK"), str(out)[:300])
    # инструкция велит: ничего не выделено -> REP.say с объяснением и return. Раньше return выходил из всей
    # обёртки, и вместо объяснения было «Illustrator ничего не ответил»
    out, first = run_mock(usual[1])
    check("return in the model's code still brings REP.say to the window",
          il.parse_result(out.get("result"), first) == (True, "Сначала выдели объекты."), str(out)[:300])

# запуск сам проверяет скрипт ещё раз, даже если вызывающий забыл: PowerShell не зовётся
il.IS_WINDOWS = True
calls = []
il.subprocess = types.SimpleNamespace(run=lambda *a, **k: calls.append(a), TimeoutExpired=subprocess.TimeoutExpired)
ok, msg = il.run("app.activeDocument.fullName.remove();")
check("run refuses on its own, Illustrator is never called", not ok and "fullName" in msg and not calls, msg)

# ------------------------------------------------------------------ имя открытого файла (для журналов оценок)
doc = {}


def doc_run(args, capture_output, timeout, creationflags):
    doc["ps"] = Path(args[-1]).read_text("utf-8-sig")
    return types.SimpleNamespace(returncode=0, stdout=doc["reply"].encode("utf-8"), stderr=b"")


il.subprocess = types.SimpleNamespace(run=doc_run, TimeoutExpired=subprocess.TimeoutExpired)
doc["reply"] = "NAME:C:\\Users\\Диана\\Desktop\\Кот-принц_002.ai\n"
check("document name read from the running Illustrator, path and all",
      il.document_name() == "C:\\Users\\Диана\\Desktop\\Кот-принц_002.ai" and "ActiveDocument.FullName" in doc["ps"]
      and "GetActiveObject('Illustrator.Application')" in doc["ps"])
check("the path gives the work", tutor.history.work_of(il.document_name()) == ("кот принц", "Кот-принц"))
doc["reply"] = ""
check("no Illustrator or no document: no name", il.document_name() == "")
check("temp files removed after the name too", not list((Path(tempfile.gettempdir()) / "repetitor_scripts").glob("docname_*")))

# ------------------------------------------------------------------ из окна репетитора
api = types.SimpleNamespace(_overlay=types.SimpleNamespace(visible=False), _js=lambda *a: None,
                            _actions=lambda: ("script", "mouse"))
tutor.illustrator.run = lambda code: (True, "сделано: " + code[:5])
key = m.group(1)
check("run_script by key", tutor.Api.run_script(api, key) == {"ok": True, "message": "сделано: // На"})
check("old key explained", not tutor.Api.run_script(api, "nope")["ok"])
api._actions = lambda: ()  # 1С: скрипты выключены
r = tutor.Api.run_script(api, key)
check("scripts refused when the program has none", not r["ok"] and "выключены" in r["message"], str(r))

print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
