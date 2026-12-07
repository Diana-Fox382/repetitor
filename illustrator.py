"""Режим «Сделай за меня»: модель пишет скрипт для Illustrator, репетитор его запускает.

Скрипт пишется на ExtendScript (это старый JavaScript, ES3) и запускается в уже
открытом Illustrator через COM. Связь с COM берёт на себя PowerShell, он есть в
любой Windows, так что дополнительных библиотек не нужно.

К коду модели спереди добавляется помощник REP: в нём координаты считаются от
левого верхнего угла активной монтажной области, y растёт вниз, как на экране.
Всё новое рисуется на отдельном слое «Репетитор …», чтобы это было легко найти
и удалить целиком.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

log = logging.getLogger("tutor")
IS_WINDOWS = sys.platform == "win32"
TIMEOUT = 120

HELPERS = r"""
var REP = (function () {
    var doc = app.activeDocument;
    var said = [];
    var layer = null;
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    function stamp() {
        var d = new Date();
        return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
    }
    function artboard() {
        return doc.artboards[doc.artboards.getActiveArtboardIndex()].artboardRect;
    }
    function P(x, y) {
        var r = artboard();
        return [r[0] + x, r[1] - y];
    }
    function L() {
        if (!layer) {
            layer = doc.layers.add();
            layer.name = "Репетитор " + stamp();
        }
        return layer;
    }
    function color(hex) {
        if (hex === null || hex === undefined || hex === "none") { return new NoColor(); }
        hex = String(hex).replace("#", "");
        if (hex.length === 3) { hex = hex.charAt(0) + hex.charAt(0) + hex.charAt(1) + hex.charAt(1) + hex.charAt(2) + hex.charAt(2); }
        var r = parseInt(hex.substr(0, 2), 16), g = parseInt(hex.substr(2, 2), 16), b = parseInt(hex.substr(4, 2), 16);
        if (doc.documentColorSpace == DocumentColorSpace.CMYK) {
            var k = 1 - Math.max(r, g, b) / 255, c = new CMYKColor();
            if (k >= 1) { c.cyan = 0; c.magenta = 0; c.yellow = 0; c.black = 100; return c; }
            c.cyan = Math.round((1 - r / 255 - k) / (1 - k) * 100);
            c.magenta = Math.round((1 - g / 255 - k) / (1 - k) * 100);
            c.yellow = Math.round((1 - b / 255 - k) / (1 - k) * 100);
            c.black = Math.round(k * 100);
            return c;
        }
        var rgb = new RGBColor();
        rgb.red = r; rgb.green = g; rgb.blue = b;
        return rgb;
    }
    function style(item, o) {
        o = o || {};
        if (item.typename === "TextFrame") { return item; }
        if (o.fill !== undefined) {
            if (o.fill === "none" || o.fill === null) { item.filled = false; } else { item.filled = true; item.fillColor = color(o.fill); }
        }
        if (o.stroke !== undefined) {
            if (o.stroke === "none" || o.stroke === null) { item.stroked = false; } else { item.stroked = true; item.strokeColor = color(o.stroke); }
        }
        if (o.strokeWidth !== undefined) { item.stroked = true; item.strokeWidth = o.strokeWidth; }
        if (o.opacity !== undefined) { item.opacity = o.opacity; }
        if (o.name) { item.name = o.name; }
        return item;
    }
    function target(o) { return (o && o.layer) ? o.layer : L(); }
    return {
        doc: doc,
        P: P,
        artboard: artboard,
        width: function () { var r = artboard(); return r[2] - r[0]; },
        height: function () { var r = artboard(); return r[1] - r[3]; },
        layer: L,
        color: color,
        style: style,
        selection: function () { return doc.selection; },
        say: function (msg) { said.push(String(msg)); },
        said: function () { return said.join("\n"); },
        rect: function (x, y, w, h, o) {
            var p = P(x, y), it = target(o).pathItems.rectangle(p[1], p[0], w, h);
            return style(it, o);
        },
        roundRect: function (x, y, w, h, r, o) {
            var p = P(x, y), it = target(o).pathItems.roundedRectangle(p[1], p[0], w, h, r, r);
            return style(it, o);
        },
        ellipse: function (cx, cy, rx, ry, o) {
            var p = P(cx - rx, cy - ry), it = target(o).pathItems.ellipse(p[1], p[0], rx * 2, ry * 2);
            return style(it, o);
        },
        circle: function (cx, cy, r, o) { return this.ellipse(cx, cy, r, r, o); },
        line: function (x1, y1, x2, y2, o) {
            var it = target(o).pathItems.add();
            it.setEntirePath([P(x1, y1), P(x2, y2)]);
            it.filled = false; it.stroked = true;
            return style(it, o);
        },
        path: function (points, closed, o) {
            var pts = [], i;
            for (i = 0; i < points.length; i++) { pts.push(P(points[i][0], points[i][1])); }
            var it = target(o).pathItems.add();
            it.setEntirePath(pts);
            it.closed = !!closed;
            return style(it, o);
        },
        text: function (x, y, str, o) {
            o = o || {};
            var t = target(o).textFrames.add();
            t.contents = String(str);
            t.position = P(x, y);
            if (o.size) { t.textRange.characterAttributes.size = o.size; }
            if (o.fill) { t.textRange.characterAttributes.fillColor = color(o.fill); }
            if (o.name) { t.name = o.name; }
            return t;
        }
    };
})();
"""

WRAP_HEAD = """(function () {
if (app.documents.length === 0) { return "ERROR: В Illustrator нет открытого документа."; }
"""
WRAP_TRY = "try {\n"
WRAP_TAIL = """
} catch (e) {
    return "ERROR: " + e.message + (e.line ? " @@LINE" + e.line + "@@" : "");
}
app.redraw();
return "OK " + REP.said();
})();
"""


def build_script(code: str) -> tuple[str, int]:
    """Код модели -> полный скрипт и номер строки, с которой начинается код модели."""
    head = WRAP_HEAD + HELPERS + WRAP_TRY
    first_line = head.count("\n") + 1
    return head + code.strip() + "\n" + WRAP_TAIL, first_line


def describe(code: str) -> str:
    """Первая строка-комментарий кода: что сделает скрипт."""
    for line in code.strip().splitlines():
        s = line.strip()
        if s.startswith("//"):
            return s.lstrip("/ ").strip()
        if s:
            break
    return ""


def parse_result(raw: str, first_line: int) -> tuple[bool, str]:
    raw = (raw or "").strip()
    if raw.startswith("OK"):
        msg = raw[2:].strip()
        return True, msg or "Готово."
    if raw.startswith("ERROR:"):
        msg = raw[6:].strip()

        def line_fix(m):
            n = int(m.group(1)) - first_line + 1
            return f"(строка {n} скрипта)" if n > 0 else ""
        import re
        msg = re.sub(r"@@LINE(\d+)@@", line_fix, msg).strip()
        return False, msg
    return False, raw or "Illustrator ничего не ответил."


PS_TEMPLATE = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    $app = [System.Runtime.InteropServices.Marshal]::GetActiveObject('Illustrator.Application')
} catch {
    Write-Output 'NOAPP'
    exit 3
}
try {
    $r = $app.DoJavaScriptFile('__PATH__')
    Write-Output ('RESULT:' + $r)
} catch {
    Write-Output ('COMERR:' + $_.Exception.Message)
    exit 4
}
"""


# Сценарий Illustrator умеет удалять, переименовывать, перезаписывать и запускать файлы на
# диске (объекты File и Folder). Такие сценарии кнопка «Сделай за меня» не запускает: файлы
# на диске трогает только уборка, через свой модуль безопасности и с подтверждением.
_FILE_OBJ = re.compile(r"\b(?:File|Folder)\b")
_FILE_HARM = re.compile(r"\.(?:remove|rename|execute|changePath|copy|saveAs|exportFile)\s*\("
                        r"|\.open\s*\(\s*[\"'][wae]", re.I)
_ALWAYS_HARM = re.compile(r"\b(?:callSystem|evalFile)\b|\bapp\.system\s*\(")


def file_danger(code: str) -> str:
    """Почему этот сценарий нельзя запускать (он трогает файлы на диске), или пусто."""
    code = str(code or "")
    if _ALWAYS_HARM.search(code) or (_FILE_OBJ.search(code) and _FILE_HARM.search(code)):
        return ("Этот скрипт трогает файлы на диске (удаляет, переименовывает, перезаписывает, сохраняет поверх "
                "или запускает их). "
                "Такие скрипты репетитор не запускает: файлы на диске убираются только через уборку, "
                "с проверками и подтверждением.")
    return ""


def run(code: str, timeout: float = TIMEOUT) -> tuple[bool, str]:
    """Запускает код в открытом Illustrator. Возвращает (получилось ли, сообщение)."""
    if not IS_WINDOWS:
        return False, "Запуск скриптов в Illustrator работает только в Windows."
    full, first_line = build_script(code)
    tmp = Path(tempfile.gettempdir()) / "repetitor_scripts"
    tmp.mkdir(exist_ok=True)
    name = uuid.uuid4().hex[:8]
    jsx, ps1 = tmp / f"{name}.jsx", tmp / f"{name}.ps1"
    jsx.write_text(full, encoding="utf-8-sig")       # с BOM ExtendScript понимает кириллицу
    ps1.write_text(PS_TEMPLATE.replace("__PATH__", str(jsx).replace("'", "''")), encoding="utf-8-sig")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                           capture_output=True, timeout=timeout, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return False, ("Illustrator не ответил за две минуты. Возможно, в нём открыто какое-то окно или "
                       "диалог: закрой его и попробуй ещё раз.")
    except OSError as e:
        return False, f"Не получилось запустить PowerShell: {e}"
    finally:
        for f in (jsx, ps1):
            try:
                f.unlink()
            except OSError:
                pass
    out = p.stdout.decode("utf-8", "replace").strip()
    log.info("illustrator script: exit %s, %s", p.returncode, out[:300])
    if out.startswith("NOAPP"):
        return False, "Illustrator не запущен. Открой его и документ, потом нажми ещё раз."
    if out.startswith("COMERR:"):
        msg = out[7:].strip()
        return False, f"Illustrator не принял скрипт: {msg}"
    if "RESULT:" in out:
        return parse_result(out.split("RESULT:", 1)[1], first_line)
    err = p.stderr.decode("utf-8", "replace").strip()
    return False, (err or out or "Illustrator ничего не ответил.")[:500]


PS_DOC_NAME = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    $app = [System.Runtime.InteropServices.Marshal]::GetActiveObject('Illustrator.Application')
} catch { exit 3 }
try { Write-Output ('NAME:' + $app.ActiveDocument.FullName) } catch {
    try { Write-Output ('NAME:' + $app.ActiveDocument.Name) } catch { exit 4 }
}
"""


def document_name(timeout: float = 8.0) -> str:
    """Имя файла, открытого в Illustrator сейчас (путь или просто имя), или "". Нужно журналу
    оценок, когда в заголовке окна имени файла не видно. Ничего в документе не меняет."""
    if not IS_WINDOWS:
        return ""
    tmp = Path(tempfile.gettempdir()) / "repetitor_scripts"
    tmp.mkdir(exist_ok=True)
    ps1 = tmp / f"docname_{uuid.uuid4().hex[:8]}.ps1"
    ps1.write_text(PS_DOC_NAME, encoding="utf-8-sig")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                           capture_output=True, timeout=timeout, creationflags=0x08000000)
        out = p.stdout.decode("utf-8", "replace").strip()
    except (subprocess.TimeoutExpired, OSError) as e:
        log.info("illustrator document name: %s", e)
        return ""
    finally:
        try:
            ps1.unlink()
        except OSError:
            pass
    return out.split("NAME:", 1)[1].strip() if "NAME:" in out else ""
