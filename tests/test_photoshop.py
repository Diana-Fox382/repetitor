"""Планы Photoshop: строгая схема, COM на подмене, сам JSX в node с подделкой документа."""
import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import photoshop as ps  # noqa: E402

fails = 0


def check(name, cond):
    global fails
    print(("OK   " if cond else "FAIL ") + name)
    if not cond:
        fails += 1


text = 'Лиса ); "}]); app.danger = true; // \u2028 #include'
plan = [{"op": "layer", "name": "Эскиз"}, {"op": "duplicate"},
        {"op": "rect", "x": 20, "y": 30, "w": 240, "h": 100, "color": "#C9709F"},
        {"op": "text", "x": 32, "y": 92, "text": text, "size": 24, "color": "#ffffff"}]
code = json.dumps(plan, ensure_ascii=False)
target = ("Кот.psd", 20, "Набросок – /5", 99)
prompt = (Path(__file__).resolve().parents[1] / "prompt_photoshop.txt").read_text("utf-8")
example = re.search(r"```photoshop\n(.*?)```", prompt, re.S).group(1)
check("the actual tutoring example passes validation", not ps.file_danger(example))
check("four types of new layers", not ps.file_danger(code) and "прямоугольник" in ps.describe(code))
check("duplicate operations counted", "× 2" in ps.describe(json.dumps([plan[0]] * 2)))
bad = ['app.activeDocument.save()', '{}', '[]', 'null', '[null]', '[{"op": []}]',
       '[{"op":"delete","op":"layer"}]', '[{"op":"save"}]', '[{"op":"layer","path":"x"}]',
       '[{"op":"layer","name":"\\ud800"}]', '[' * 1200 + ']' * 1200, json.dumps([plan[0]] * 21)]
bad.extend(json.dumps([dict(plan[-1], **override)]) for override in
           ({"x": True}, {"size": -1}, {"color": "fff"}, {"text": " \n"}, {"x": float("inf")},
            {"size": 1.5}, {"size": 1297}, {"name": "a" * 101}, {"op": "__proto__"}))
with patch.object(ps, "IS_WINDOWS", True), patch.object(ps, "_call") as call:
    check("untrusted scripts and malformed actions rejected even on direct run",
          all(ps.file_danger(s) and ps.describe(s) and not ps.run(s, target=target)[0] for s in bad) and not call.called)
with patch.object(ps, "IS_WINDOWS", False):
    check("no calls outside Windows",
          "Windows" in ps.run(code, target=target)[1] and not ps.document_name() and not ps.document_target())

with patch.object(ps, "IS_WINDOWS", True), patch.object(ps, "_call") as call:
    check("nothing runs without an explicit, valid target",
          all(not ps.run(code, target=t)[0] for t in (None, ("Name", 1), ("x", True, "", 0),
                                                     ("C:\\file.psd", 1, "", 0))) and not call.called)

with patch.object(ps, "IS_WINDOWS", True), patch.object(ps.subprocess, "run") as run:
    def reply(value):
        run.return_value = subprocess.CompletedProcess([], 0, value.encode("utf-8") + b"\r\n")

    reply("NAME:Кот.psd")
    check("read only document name", ps.document_name() == "Кот.psd" and run.call_args.kwargs["input"] == b"")
    reply(f"TARGET:20:99:{quote(target[0], safe='')}:{quote(target[2], safe='')}")
    check("read-only preview returns basename, document ID, layer name and layer ID",
          ps.document_target() == target and base64.b64decode(run.call_args.kwargs["input"]).decode() == ps._JSX_TARGET)
    reply(f"TARGET:20:0:{quote(target[0], safe='')}:")
    check("a document without a readable layer can still be named",
          ps.document_target() == (target[0], 20, "", 0))
    for malformed in ("NOID", "TARGET:0:0:test.psd:", "TARGET:42:0:%80:",
                      "TARGET:42:0:C%3A%5Ctest.psd:", "TARGET:1:0:test%0Afoo.psd:"):
        reply(malformed)
        check("do not use an unconfirmed document: " + malformed, ps.document_target() is None)
    reply("OK")
    check("explicit confirmation of success", ps.run(code, target=target)[0])
    args, kwargs = run.call_args
    check("only an existing Photoshop process, no data on the command line",
          "GetActiveObject('Photoshop.Application')" in args[0][-1] and "Illustrator" not in args[0][-1]
          and all("Лиса" not in a for a in args[0]) and base64.b64decode(kwargs["input"]).decode() == ps.build_script(code, target=target))
    reply("NOAPP")
    check("unavailable app", "не запущен" in ps.run(code, target=target)[1] and not ps.document_name())
    reply("OK other")
    check("no success on unexpected response", not ps.run(code, target=target)[0])
    run.side_effect = subprocess.TimeoutExpired("powershell", 8)
    check("timeout", not ps.document_name() and "вовремя" in ps.run(code, target=target)[1])
    run.side_effect = FileNotFoundError()
    check("no PowerShell", not ps.document_name() and "PowerShell" in ps.run(code, target=target)[1])


MOCK = r"""
const vm = require("vm"), fs = require("fs"), mode = process.argv[1];
let items = [], groups = 0, removed = false, polygon, fill, deselected = false;
const group = {artLayers:{add() {
    const layer = {textItem: {}, name:""};
    items.push(layer);
    return layer;
}}, remove(){removed=true;}};
const src = Object.freeze({
    name:mode === "layer_renamed" ? "Другой слой" : "Набросок – /5",
    id:mode === "layer_changed" ? 98 : mode === "old" ? undefined : 99,
    typename:mode === "group" ? "LayerSet" : "ArtLayer",
    duplicate(g, placement) {
        if (g !== group || placement !== "inside") throw Error("wrong destination");
        const layer = {copy:true}; items.push(layer); return layer;
    }});
const channels = [{kind:"component"}, {kind:"component"}, {kind:"component"}];
const doc = {activeLayer:src, quickMaskMode:mode === "mask",
    activeChannels: mode === "alpha" ? [{kind:"alpha"}] : mode === "masked" ?
        [{kind:"component"}, {kind:"component"}, {kind:"mask"}] : channels,
    id:mode === "doc_changed" ? 21 : ["old", "noid"].includes(mode) ? undefined : 20,
    name:mode === "doc_renamed" ? "Лисёнок.psd" : "Кот.psd",
    width:{as:()=>mode==="small"?50:1200}, height:{as:()=>600}, componentChannels:channels,
    layerSets:{add(){groups++; return group;}}, selection: {
        get bounds(){ if (mode === "selected") return [0,0,5,5]; throw Error("empty"); },
        select(points) {polygon = points;}, deselect(){deselected=true;},
        fill(color){
            if (mode === "error" || doc.activeLayer === src || !items.includes(doc.activeLayer)) throw Error("no");
            fill = color.rgb.hexValue;
        }
    }};
const app = {activeDocument:doc, documents:{length:mode==="none"?0:1}, preferences:{rulerUnits:"cm"}};
const result = vm.runInNewContext(fs.readFileSync(0, "utf8"), {app, Units:{PIXELS:"px"},
    UnitValue:function(n,unit){this.n=n; this.unit=unit;}, SolidColor:function(){this.rgb={};},
    SelectionType:{REPLACE:0}, ColorBlendMode:{NORMAL:0}, LayerKind:{TEXT:"text"},
    ElementPlacement:{INSIDE:"inside"}, ChannelType:{COMPONENT:"component"},
    stringIDToTypeID:s=>s, ActionReference: function(){
        this.putProperty=(prop,key)=>this.key=key;
        this.putEnumerated=(klass,ordinal,value)=>{ this.klass=klass; this.value=value; };
    }, executeActionGet(ref){return {getInteger(key){
        if (mode === "old" && ref.value === "targetEnum" && ref.key === key) {
            if (ref.klass === "document" && key === "documentID") return 20;
            if (ref.klass === "layer" && key === "layerID") return 99;
        }
        throw Error("wrong or missing identifier");
    }};}});
console.log(JSON.stringify({result, items, groups, groupName:group.name, removed, polygon, fill, deselected,
    danger:!!app.danger, units:app.preferences.rulerUnits, original:doc.activeLayer===src}));
"""


def mock(mode, body=code, *, preview=False):
    script = ps._JSX_TARGET if preview else ps.build_script(body, target=target)
    result = subprocess.run(["node", "-e", MOCK, mode], input=script.encode(),
                            capture_output=True, timeout=10, check=True)
    return json.loads(result.stdout)


if shutil.which("node"):
    check("the prompt example runs", mock("doc", example)["result"] == "OK")
    out = mock("doc")
    check("one group, four new layers, copy of original",
          out["result"] == "OK" and out["groups"] == 1 and out["groupName"].startswith("Репетитор ")
          and len(out["items"]) == 4 and out["items"][0]["name"] == "Эскиз" and out["items"][1]["copy"])
    check("filled only the new rectangle, reset selection and units", out["fill"] == "C9709F"
          and out["polygon"] == [[20, 30], [260, 30], [260, 130], [20, 130]]
          and out["deselected"] and out["units"] == "cm")
    item = out["items"][3]["textItem"]
    check("literal text, not code; explicit units", item["contents"] == text and not out["danger"]
          and item["size"] == {"n": 24, "unit": "pt"} and item["position"][0] == {"n": 32, "unit": "px"})
    for case, why in (("none", "NODOC"), ("small", "BOUNDS"), ("selected", "SELECTION"),
                      ("mask", "MASK"), ("alpha", "CHANNELS"), ("masked", "CHANNELS"),
                      ("group", "WRONGLAYER"), ("doc_changed", "WRONGDOC"),
                      ("doc_renamed", "WRONGDOC"), ("noid", "WRONGDOC"), ("layer_changed", "WRONGLAYER"),
                      ("layer_renamed", "WRONGLAYER")):
        out = mock(case)
        check(case + ": preflight before changes", out["result"] == why and out["groups"] == 0
              and not out["deselected"] and out["original"] and out["units"] == "cm")
    expected = f"TARGET:20:99:{quote(target[0], safe='')}:{quote(target[2], safe='')}"
    for mode in ("doc", "old"):
        out = mock(mode, preview=True)
        check(mode + ": preview only reads IDs and names, no mutations",
              out["result"] == expected and not out["groups"] and out["original"] and out["units"] == "cm")
    check("Action Manager fallback checks matching IDs before writes", mock("old")["result"] == "OK")
    check("group preview keeps the document without reporting it as a duplicable layer",
          mock("group", preview=True)["result"] == f"TARGET:20:0:{quote(target[0], safe='')}:")
    check("an unknown active document ID blocks the preview", mock("noid", preview=True)["result"] == "NOID")
    check("new layer need not match currently selected layer", mock("layer_changed", '[{"op":"layer"}]')["result"] == "OK")
    out = mock("error")
    check("on fill error, clean up only the new group", out["result"] == "FAILED" and out["removed"]
          and out["deselected"] and out["original"] and out["units"] == "cm")
else:
    print("SKIP node is not installed")

print("fails:", fails)
sys.exit(bool(fails))
