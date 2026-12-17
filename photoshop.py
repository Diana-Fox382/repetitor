"""«Сделай за меня» в открытом Photoshop: данные модели, не код.

Из ответа принимаем только JSON с четырьмя известными операциями. Код для
Photoshop и команда PowerShell фиксированы; нет произвольного JSX, файлов
скриптов, вызова других программ из Photoshop или сохранения документа.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

IS_WINDOWS = sys.platform == "win32"
Target = tuple[str, int, str, int]
_FIELDS = {
    "layer": set(),
    "duplicate": set(),
    "rect": {"x", "y", "w", "h", "color"},
    "text": {"x", "y", "text", "size", "color"},
}
_LABELS = {"layer": "пустой слой", "duplicate": "копия активного слоя",
           "rect": "прямоугольник", "text": "текст"}
_INVALID = ("Нужен JSON-план для Photoshop из 1–20 действий: layer, duplicate, rect или text. "
            "Проверь поля. Произвольные скрипты не запускаются.")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _string(s, limit):
    return (isinstance(s, str) and 0 < len(s) <= limit and s.strip()
            and not re.search(r"[\x00-\x1f\ud800-\udfff]", s))


def _plan(code: str) -> list[dict]:
    if not isinstance(code, str) or len(code) > 32000:
        raise ValueError
    try:
        plan = json.loads(code, object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError from None
    if not isinstance(plan, list) or not 1 <= len(plan) <= 20:
        raise ValueError
    for step in plan:
        op = step.get("op") if isinstance(step, dict) else None
        if not isinstance(op, str) or op not in _FIELDS or step.keys() - {"op", "name"} != _FIELDS[op]:
            raise ValueError
        if "name" in step and not _string(step["name"], 100):
            raise ValueError
        if op in ("rect", "text"):
            if not isinstance(step["color"], str) or not re.fullmatch("#[0-9a-fA-F]{6}", step["color"]):
                raise ValueError
            for field in ("x", "y", "w", "h") if op == "rect" else ("x", "y", "size"):
                value = step[field]
                lo = 0 if field in ("x", "y") else 1
                if type(value) is not int or not lo <= value <= (1296 if field == "size" else 300000):
                    raise ValueError
            if op == "text" and not _string(step["text"], 500):
                raise ValueError
    return plan


def file_danger(code: str) -> str:
    """Как и в Illustrator, пустая строка разрешает запуск. Здесь действует белый список."""
    try:
        _plan(code)
    except ValueError:
        return _INVALID
    return ""


def describe(code: str) -> str:
    try:
        ops = [step["op"] for step in _plan(code)]
    except ValueError:
        return "некорректный план"
    return ", ".join(_LABELS[op] + (f" × {ops.count(op)}" if ops.count(op) > 1 else "")
                     for op in dict.fromkeys(ops))


def _name_valid(name) -> bool:
    return bool(_string(name, 512)) and "/" not in name and "\\" not in name


def _id_valid(id_) -> bool:
    return type(id_) is int and 0 < id_ <= 2147483647


def _target_valid(target) -> bool:
    return (isinstance(target, tuple) and len(target) == 4
            and _name_valid(target[0]) and _id_valid(target[1])
            and ((target[2] == "" and type(target[3]) is int and target[3] == 0)
                 or (_string(target[2], 512) and _id_valid(target[3]))))


# Считываем ID активных документа и слоя. Старые выпуски не показывают id
# через DOM; для них Action Manager читает только нужное свойство.
_JSX_ID = r"""
    function validId(id) {
        return typeof id === "number" && id > 0 && id <= 2147483647 && Math.floor(id) === id;
    }
    function activeId(obj, cls, prop) {
        var id = null;
        try { id = obj.id; } catch (noDomId) {}
        if (validId(id)) { return id; }
        try {
            var s = stringIDToTypeID, key = s(prop), ref = new ActionReference();
            ref.putProperty(s("property"), key);
            ref.putEnumerated(s(cls), s("ordinal"), s("targetEnum"));
            id = executeActionGet(ref).getInteger(key);
        } catch (noAmId) {}
        return validId(id) ? id : null;
    }
"""
_JSX_TARGET = r"""
(function () {
""" + _JSX_ID + r"""
    if (!app.documents.length) { return "NODOC"; }
    var doc = app.activeDocument, id = activeId(doc, "document", "documentID");
    if (id === null) { return "NOID"; }
    var layerId = 0, layerName = "";
    try {
        var layer = doc.activeLayer;
        if (layer.typename === "ArtLayer") {
            var i = activeId(layer, "layer", "layerID");
            if (i !== null && layer.name) {
                layerName = encodeURIComponent(layer.name);
                layerId = i;
            }
        }
    } catch (noLayer) {}
    return "TARGET:" + id + ":" + layerId + ":" + encodeURIComponent(doc.name) + ":" + layerName;
})();
"""


# ExtendScript (ES3). Заливка работает через выделение, поэтому при уже
# выделенных пикселях отказываемся заранее, не сбрасывая выделение художницы.
_JSX = r"""
(function (request) {
""" + _JSX_ID + r"""
    if (!app.documents.length) { return "NODOC"; }
    var plan = request[0], target = request[1], doc = app.activeDocument;
    if (doc.name !== target[0] || activeId(doc, "document", "documentID") !== target[1]) { return "WRONGDOC"; }
    var source = doc.activeLayer;
    var group = null, layer, i, p, drawing = false, rect = false, selected = false;
    var oldUnits = app.preferences.rulerUnits;
    function colour(hex) {
        var c = new SolidColor();
        c.rgb.hexValue = hex.substring(1);
        return c;
    }
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    function compositeChannels() {
        try {
            var channels = doc.activeChannels, j;
            if (!channels.length || channels.length !== doc.componentChannels.length) { return false; }
            for (j = 0; j < channels.length; j++) {
                if (channels[j].kind !== ChannelType.COMPONENT) { return false; }
            }
            return true;
        } catch (noChannels) { return false; }
    }
    if (doc.quickMaskMode) { return "MASK"; }
    for (i = 0; i < plan.length; i++) {
        p = plan[i];
        if (p.op === "duplicate" &&
            (!target[3] || source.typename !== "ArtLayer" || source.name !== target[2] ||
             activeId(source, "layer", "layerID") !== target[3])) { return "WRONGLAYER"; }
        if (p.op === "rect" || p.op === "text") {
            drawing = true;
            if (p.op === "rect") { rect = true; }
        }
    }
    if (rect) {
        if (!compositeChannels()) { return "CHANNELS"; }
        var bounds = null;
        try { bounds = doc.selection.bounds; } catch (empty) {}
        if (bounds) { return "SELECTION"; }
    }
    try {
        if (drawing) {
            app.preferences.rulerUnits = Units.PIXELS;
            var width = doc.width.as("px"), height = doc.height.as("px");
            for (i = 0; i < plan.length; i++) {
                p = plan[i];
                if ((p.op === "rect" || p.op === "text") &&
                    (p.x + (p.w || 1) > width || p.y + (p.h || 1) > height)) { return "BOUNDS"; }
            }
        }
        var d = new Date();
        group = doc.layerSets.add();
        group.name = "Репетитор " + pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
        for (i = 0; i < plan.length; i++) {
            p = plan[i];
            layer = p.op === "duplicate" ? source.duplicate(group, ElementPlacement.INSIDE) : group.artLayers.add();
            if (p.op === "rect") {
                doc.activeLayer = layer;
                if (!compositeChannels()) { throw new Error("CHANNELS"); }
                var x = p.x, y = p.y, r = x + p.w, b = y + p.h;
                doc.selection.select([[x,y], [r,y], [r,b], [x,b]], SelectionType.REPLACE, 0, false);
                selected = true;
                doc.selection.fill(colour(p.color), ColorBlendMode.NORMAL, 100, false);
                doc.selection.deselect();
                selected = false;
            } else if (p.op === "text") {
                layer.kind = LayerKind.TEXT;
                layer.textItem.contents = p.text;
                layer.textItem.size = new UnitValue(p.size, "pt");
                layer.textItem.position = [new UnitValue(p.x, "px"), new UnitValue(p.y, "px")];
                layer.textItem.color = colour(p.color);
            }
            if (p.name) { layer.name = p.name; }
        }
        return "OK";
    } catch (error) {
        try {
            if (selected) { doc.selection.deselect(); }
            if (group) { group.remove(); }
            doc.activeLayer = source;
        } catch (cleanup) { return "PARTIAL"; }
        return "FAILED";
    } finally {
        if (drawing) { app.preferences.rulerUnits = oldUnits; }
    }
})(__REQUEST__);
"""


def build_script(code: str, *, target: Target) -> str:
    # Вставляем ровно один литерал с проверенными данными. Исходный блок
    # модели и пользовательские имена никогда не становятся командой.
    plan = _plan(code)
    if not _target_valid(target):
        raise ValueError
    data = json.dumps([plan, target], ensure_ascii=True, separators=(",", ":"))
    return _JSX.replace("__REQUEST__", data.replace("#", r"\u0023").replace("/", r"\u002f"))


# Windows PowerShell получает данные по stdin, не из аргументов и не из
# временных файлов. Пустой ввод — только чтение имени для журнала работ.
_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
try {
    $app = [System.Runtime.InteropServices.Marshal]::GetActiveObject('Photoshop.Application')
} catch { Write-Output 'NOAPP'; exit 0 }
try {
    $input64 = [Console]::In.ReadToEnd()
    if ($input64.Length -eq 0) {
        Write-Output ('NAME:' + $app.ActiveDocument.Name)
    } else {
        $jsx = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($input64))
        Write-Output ($app.DoJavaScript($jsx))
    }
} catch { Write-Output 'COMERR'; exit 0 }
"""


def _call(script: str, timeout: float) -> str:
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        p = subprocess.run([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _PS],
                           input=base64.b64encode(script.encode("utf-8")), capture_output=True,
                           timeout=timeout, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    except OSError:
        return "NOPOWERSHELL"
    return p.stdout.decode("utf-8-sig", "replace").strip() if p.returncode == 0 else "COMERR"


def document_name(timeout: float = 8.0) -> str:
    """Имя активного файла Photoshop; не открывает приложение и не читает содержимое."""
    result = _call("", timeout) if IS_WINDOWS else ""
    name = result[5:] if result.startswith("NAME:") else ""
    return name if _name_valid(name) else ""


def document_target(timeout: float = 8.0) -> Target | None:
    """Имя (без пути) и ID документа, имя и ID активного слоя для экрана подтверждения."""
    result = _call(_JSX_TARGET, timeout) if IS_WINDOWS else ""
    match = re.fullmatch(r"TARGET:([0-9]{1,10}):([0-9]{1,10}):([^:\r\n]+):([^:\r\n]*)", result)
    if not match:
        return None
    try:
        name, layer_name = (unquote(raw, encoding="utf-8", errors="strict") for raw in match.groups()[2:])
    except UnicodeError:
        return None
    target = (name, int(match[1]), layer_name, int(match[2]))
    if not _target_valid(target) and layer_name:
        # Неизвестный слой запрещает только дублирование, не рисование нового.
        target = (name, int(match[1]), "", 0)
    return target if _target_valid(target) else None


_ERRORS = {
    "NOAPP": "Photoshop не запущен или недоступен. Открой Photoshop и нужный документ.",
    "NODOC": "В Photoshop нет открытого документа.",
    "WRONGDOC": "Активный документ изменился или не удалось его проверить. Выбери нужный документ и подтверди заново.",
    "WRONGLAYER": "Активный слой изменился или недоступен. Выбери слой для копирования и подтверди заново.",
    "MASK": "Сначала выйди из режима быстрой маски.",
    "CHANNELS": "Для прямоугольника нужно обычное изображение, а не маска или отдельный канал.",
    "SELECTION": "Для прямоугольника нужен холст без выделения. Текущее выделение оставлено на месте.",
    "BOUNDS": "Координаты выходят за границы холста. Проверь размеры документа в пикселях.",
    "FAILED": "Photoshop не смог создать слои. Проверь режим изображения и блокировки.",
    "PARTIAL": "План выполнен не полностью. Проверь группу «Репетитор …» в Photoshop и удали её при необходимости.",
    "TIMEOUT": "Photoshop не ответил вовремя. Перед повтором проверь диалоги и новые группы в Photoshop.",
    "NOPOWERSHELL": "Не удалось запустить Windows PowerShell.",
}


def run(code: str, timeout: float = 120.0, *, target: Target | None = None) -> tuple[bool, str]:
    """Выполнить проверенный план только в подтверждённом активном документе."""
    if not _target_valid(target):
        return False, "Сначала подтверди документ Photoshop, в котором нужно выполнить план."
    try:
        script = build_script(code, target=target)
    except ValueError:
        return False, _INVALID
    if not IS_WINDOWS:
        return False, "Выполнение действий в Photoshop доступно только в Windows."
    result = _call(script, timeout)
    if result == "OK":
        return True, "Готово. Чтобы отменить, удали новую группу «Репетитор …» в Photoshop."
    return False, _ERRORS.get(result, "Нет подтверждения от Photoshop. Проверь документ перед повтором.")
