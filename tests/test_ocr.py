"""Чтение текста с экрана (ocr.py): установка по частям с проверкой каждого файла, поиск строк в ответе модели, разрезание по
просветам, перечитывание сомнительного. Интернет, pip и сами модели подделаны. Читающий процесс настоящий, но с поддельным чтением."""
import hashlib
import io
import shutil
import sys
import tempfile
import threading
import time
import types
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import requests  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import ocr  # noqa: E402

fails = 0
WORK = Path(tempfile.gettempdir()) / "rep_ocr_test"
shutil.rmtree(WORK, ignore_errors=True)


def check(name, ok, extra=""):
    global fails
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"   {extra}"))
    fails += 0 if ok else 1


# ---------------------------------------------------------------- установка
real = dict(ocr.MODELS), ocr.WHEEL
files = {n: (n.encode() * 4000)[:60_000] for n in ocr.MODELS}
ocr.MODELS = {n: (len(d), hashlib.sha256(d).hexdigest(), real[0][n][2]) for n, d in files.items()}
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for n in (ocr.FIND, ocr.READ):
        z.writestr(f"rapidocr/models/{n}", files[n])
wheel = buf.getvalue()
ocr.WHEEL = ("https://pypi/wheel.whl", len(wheel), hashlib.sha256(wheel).hexdigest())
net, asked, have = {}, [], {"on": False}


class Resp:
    def __init__(self, data, code=200):
        self.data, self.status_code = data, code

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def iter_content(self, n):
        for i in range(0, len(self.data), n):
            yield self.data[i:i + n]


def get(url, **k):
    asked.append(url)
    what = net.get("*") or net.get(url.rsplit("/", 1)[1])
    if isinstance(what, Exception):
        raise what
    if isinstance(what, int):
        return Resp(b"", what)
    return Resp(what if what is not None else wheel if url.endswith("whl") else files[url.rsplit("/", 1)[1]])


def pip(cmd, **k):
    asked.append("pip")
    have["on"] = net.get("pip") != "bad"
    return types.SimpleNamespace(returncode=0 if have["on"] else 1, stdout="ошибка".encode())


ocr.requests = types.SimpleNamespace(get=get, exceptions=requests.exceptions)
ocr.libraries = lambda: have["on"]


def go(name, stop=lambda: False, **answers):
    """Поставить в чистую папку. Возвращает (папка, ошибка, что показывали)."""
    folder, said = WORK / name, []
    net.clear()
    net.update({k.replace("_dot_", "."): v for k, v in answers.items()})
    asked.clear()
    try:
        ocr.install("py", lambda *a: said.append(a), stop, folder, pip)
        return folder, None, said
    except (ocr.OcrError, ocr.Stopped) as e:
        return folder, e, said


size = ocr.left_to_load(WORK / "one")
f, err, said = go("one")
check("libraries, then the models from the package, then Cyrillic from the store", err is None and asked[0] == "pip" and asked[1].endswith("whl") and len(asked) == 3 and ocr.SLAVIC in asked[2] and ocr.ready(f) and ocr.missing(f) == [], asked)
check("the progress grows up to the end", [a[1] for a in said] == sorted(a[1] for a in said) and said[-1] == ("Готово", size, size) and 30_000_000 < size < 40_000_000, said)
f, err, said = go("one")
check("everything is there: nothing is loaded again", err is None and asked == [] and ocr.left_to_load(f) == 0)
have["on"] = False
f, err, _ = go("two", pip="bad")
check("pip failed: a plain message", isinstance(err, ocr.OcrError) and "Проверь интернет" in str(err) and not ocr.ready(f))
f, err, _ = go("two", wheel_dot_whl=requests.exceptions.ConnectionError())
check("no package on PyPI: the same files from the other address", err is None and [a.rsplit("/", 1)[1] for a in asked[2:]] == [ocr.FIND, ocr.READ, ocr.SLAVIC] and ocr.ready(f), asked)
f, err, _ = go("three", wheel_dot_whl=wheel[:-10] + b"0123456789")
check("a package with other contents is not opened", err is None and len(asked) == 4 and ocr.ready(f), asked)
f, err, _ = go("four", **{"*": requests.exceptions.Timeout()})
check("no internet: said so, nothing half-loaded is left", isinstance(err, ocr.OcrError) and "не скачались" in str(err) and list(f.glob("*")) == [] if f.exists() else True, str(err))
bad = {ocr.SLAVIC.replace(".", "_dot_"): 404}
f, err, _ = go("five", **bad)
check("no Cyrillic model: one can read without it", err is None and ocr.ready(f) and ocr.missing(f) == [ocr.SLAVIC])
f, err, _ = go("six", stop=lambda: len(asked) >= 1)
check("stopped", isinstance(err, ocr.Stopped) and not ocr.ready(f))
(WORK / "one" / ocr.FIND).write_bytes(b"half")
check("a damaged file counts as missing", ocr.missing(WORK / "one") == [ocr.FIND] and not ocr.ready(WORK / "one"))
ocr.MODELS, ocr.WHEEL = real
check("addresses and checksums of the real files are filled in", all(len(v[1]) == 64 and v[0] > 5_000_000 for v in real[0].values()) and real[1][0].startswith("https://files.pythonhosted.org/") and len(real[1][2]) == 64)

try:
    import numpy as np
except ImportError:
    print("\nnumpy нет: чтение не проверяется\nfails:", fails)
    sys.exit(1 if fails else 0)

# ---------------------------------------------------------------- пятна -> места строк
prob = np.zeros((60, 200), np.float32)
prob[10:16, 10:90] = .9
prob[10:16, 120:180] = .7
prob[30:36, 20:60] = .8
prob[36:40, 40:60] = .8                                         # та же строка, ступенькой
prob[50:52, 5:8] = .31
got = sorted((x0, y0, x1, y1, round(s, 2)) for x0, y0, x1, y1, s in ocr._boxes(np, prob > .3, prob))
check("spots of the answer become places", got == [(5, 50, 8, 52, .31), (10, 10, 90, 16, .9), (20, 30, 60, 40, .8), (120, 10, 180, 16, .7)], got)
check("nothing found", ocr._boxes(np, prob > 2, prob) == [])
im = Image.new("L", (420, 60), 30)
d = ImageDraw.Draw(im)
for x in (10, 22, 34, 46, 130, 142, 154, 300, 312):            # три слова с большими просветами
    d.rectangle((x, 20, x + 7, 38), fill=230)
parts = ocr._split(np, np.asarray(im), (6, 14, 326, 44))
check("a line is cut where the gap is wide: columns and menu items", len(parts) == 3 and parts[0][0] == 6 and parts[2][2] == 326 and all(a[2] <= b[0] for a, b in zip(parts, parts[1:])) and 53 < parts[0][2] < 130, parts)
check("ordinary words are not", ocr._split(np, np.asarray(im), (6, 14, 60, 44)) == [(6, 14, 60, 44)])
check("too few letters for such a long line: something was missed", ocr.doubtful("ab", .99, 300, 30) and not ocr.doubtful("Save changes now", .99, 200, 24) and ocr.doubtful("Save changes now", .5, 200, 24))
check("Cyrillic is recognised", ocr.cyrillic("Сохранить как PSD") > .7 and ocr.cyrillic("Save") == 0 and ocr.cyrillic("123") == 0)


# ---------------------------------------------------------------- чтение целиком, вместо моделей заранее известные ответы
class Fake(ocr.Reader):
    """boxes: какие строки «нашлись». says: что прочитает каждая модель, по очереди для каждого места."""

    def __init__(self, boxes, says):
        super().__init__(WORK)
        self._np, self.boxes, self.says, self.calls = np, boxes, says, []

    def _model(self, name):
        return None if name == ocr.SLAVIC and ocr.SLAVIC not in self.says else ("run", [])

    def find(self, img, scale=1.0):
        return list(self.boxes)

    def _read(self, img, boxes, name, stop=lambda: False, wider=1.0):
        self.calls.append((name, len(boxes), wider))
        said = self.says[name]
        return [said[b].pop(0) if isinstance(said.get(b), list) else said.get(b, ("", 0.0)) for b in boxes]


blank = Image.new("RGB", (800, 400), (30, 30, 34))
A, B, C, D = (10, 10, 130, 34), (10, 50, 90, 74), (10, 90, 190, 114), (300, 10, 320, 34)
r = Fake([B, A, D, C], {ocr.READ: {A: ("Save as", .99), B: [("Fill: 10%", .8), ("Fill: 100%", .9), ("Fill: 100%", .9)], C: ("Cxpa", .4), D: ("", .1)}, ocr.SLAVIC: {C: ("Сохранить всё", .97)}})
tight = (B[0], B[1] + 2, B[2], B[3] - 2)
r.says[ocr.READ][tight] = ("Fill: 100%", .9)
lines = r.lines(blank)
check("from top to bottom, small marks that are not text are dropped", [x.box for x in lines] == [A, B, C], [x.box for x in lines])
check("a doubtful number is read three times, the majority is right", lines[1].text == "Fill: 100%", lines[1])
check("letters unknown to the main model are read by the Cyrillic one", lines[2].text == "Сохранить всё" and [c for c in r.calls if c[0] == ocr.SLAVIC] == [(ocr.SLAVIC, 2, 1.0)], (lines[2], r.calls))
r = Fake([C], {ocr.READ: {C: ("???", .3)}})
check("nobody could read it: the line is known, but empty", r.lines(blank) == [ocr.Line(C, "", .3)])
r = Fake([A], {ocr.READ: {A: ("Save", .99)}})
try:
    r.lines(blank, stop=lambda: True)
    check("reading can be stopped", False)
except ocr.Stopped:
    check("reading can be stopped", True)
r = ocr.Reader(WORK / "nope")
r._np = r._ort = np
try:
    r.lines(blank)
    check("no models: an error, not a crash", False)
except ocr.OcrError as e:
    check("no models: an error, not a crash", "не скачаны" in str(e))
r = ocr.Reader(WORK)
sys.modules["onnxruntime"] = None
try:
    r.warm()
    check("no libraries: said so", False)
except ocr.OcrError as e:
    check("no libraries: said so", "не поставлены" in str(e) and not e.link)


class NoDll:
    def __getattr__(self, name):
        raise ImportError("DLL load failed while importing")


class Finder:
    def find_spec(self, name, *a):
        if name == "onnxruntime":
            raise ImportError("DLL load failed while importing onnxruntime_pybind11_state")


del sys.modules["onnxruntime"]
sys.meta_path.insert(0, Finder())
try:
    ocr.Reader(WORK).warm()
    check("a part of Windows is missing: what to install and where", False)
except ocr.OcrError as e:
    check("a part of Windows is missing: what to install and where", "Visual C++" in str(e) and e.link == ocr.REDIST)
sys.meta_path.pop(0)

# ---------------------------------------------------------------- отдельный процесс
PROC = WORK / "proc"
PROC.mkdir()
for name in ("ocr.py", "child.py"):
    shutil.copy2(SRC / name, PROC / name)
(PROC / "fake.py").write_text('''
import os, sys, time
from pathlib import Path
import ocr
MODE = Path(__file__).with_name("mode.txt")
class Fake:
    def warm(self):
        if "nodll" in MODE.read_text(): raise ocr.OcrError("Не хватает части Windows.", ocr.REDIST)
    def lines(self, img, scale=1.0, stop=lambda: False):
        mode = MODE.read_text()
        if mode == "crash": os._exit(3)
        if mode == "bad": raise ValueError("странная картинка")
        self.warm()
        end = time.monotonic() + (20 if mode == "long" else 0)
        while time.monotonic() < end:
            if stop(): print("told to stop", flush=True); raise ocr.Stopped
            time.sleep(.01)
        return [ocr.Line((0, 0, *img.size), f"{img.getpixel((1, 0))} {scale} «Ёж»", .5)]
print("a library prints whatever it likes", flush=True)
ocr.serve(Fake())
''', "utf-8")
MODE = PROC / "mode.txt"
MODE.write_text("")
ocr.child.CONSOLE = PROC / "console.log"
logged = []
ocr.log.addHandler(type("Seen", (__import__("logging").Handler,), {"emit": lambda self, r: logged.append(r.getMessage())})())
dots = Image.new("RGB", (3, 2), (1, 2, 3))
dots.putpixel((1, 0), (250, 0, 7))


def host(**k):
    return ocr.Host(PROC, command=[sys.executable, str(PROC / "fake.py")], **k)


def fails_with(fn):
    try:
        return fn(), None
    except (ocr.OcrError, ocr.Stopped) as e:
        return None, e


def wait_for(fn, sec=10):
    end = time.monotonic() + sec
    while not fn() and time.monotonic() < end:
        time.sleep(.01)
    return bool(fn())


h = host()
check("nothing runs until it is needed", not h.awake)
h.wake()
p = h._link.p
h.wake()
check("woken once", h.awake and h._link.p is p)
check("the picture and its scale get there, the lines come back", h.lines(dots, 1.5) == [ocr.Line((0, 0, 3, 2), "(250, 0, 7) 1.5 «Ёж»", .5)] and h.warm() is None and h._link.p is p)
check("a picture with transparency is fine too", h.lines(dots.convert("RGBA"))[0].text.startswith("(250, 0, 7) 1.0"))
got = []
ts = [threading.Thread(target=lambda k=k: got.append((k, h.lines(dots, k)[0].text))) for k in range(1, 6)]
[t.start() for t in ts], [t.join(10) for t in ts]
check("several at once: everyone gets their own answer", len(got) == 5 and all(f" {k} " in t for k, t in got), got)
MODE.write_text("long")
asked_at = time.monotonic()
_, err = fails_with(lambda: h.lines(dots, stop=lambda: time.monotonic() - asked_at > .4))
MODE.write_text("")
check("stopped at once, and the process gives up that picture", isinstance(err, ocr.Stopped) and time.monotonic() - asked_at < 2 and h.lines(dots)[0].text and time.monotonic() - asked_at < 4
      and h._link.p is p and b"told to stop" in ocr.child.CONSOLE.read_bytes(), time.monotonic() - asked_at)
MODE.write_text("bad")
_, err = fails_with(lambda: h.lines(dots))
check("something unexpected: said so and written to the log, the process lives", isinstance(err, ocr.OcrError) and "странная картинка" in str(err) and wait_for(lambda: any("ValueError" in x for x in logged)) and h._link.p is p, (err, logged))
MODE.write_text("nodll")
_, err = fails_with(h.warm)
check("what is missing and where to get it reaches the window", str(err) == "Не хватает части Windows." and err.link == ocr.REDIST)
MODE.write_text("crash")
_, err = fails_with(lambda: h.lines(dots))
MODE.write_text("")
check("it crashed: a message instead of an endless wait", str(err) == ocr.LOST and not h.awake and any("ended by itself, code 3" in x for x in logged), (err, logged))
check("and the next picture starts it again", h.lines(dots)[0].text.endswith("«Ёж»") and h._link.p is not p)
MODE.write_text("long")
res = []
t = threading.Thread(target=lambda: res.append(fails_with(lambda: h.lines(dots))))
t.start()
time.sleep(.5)
p = h._link.p
h.close()
t.join(5)
check("the program is closing: nobody is left waiting, the process is gone", res and str(res[0][1]) == ocr.LOST and wait_for(lambda: p.poll() is not None) and not h.awake, res)
MODE.write_text("")
h = host(idle=.6)
h.lines(dots)
p = h._link.p
time.sleep(.3)
h.lines(dots)
time.sleep(.4)
check("used again: the time without work starts anew", h.awake and p.poll() is None)
check("some minutes without work: closed, the memory is free", wait_for(lambda: not h.awake, 3) and wait_for(lambda: p.poll() is not None, 5))
MODE.write_text("long")
t = threading.Thread(target=lambda: res.append(fails_with(lambda: h.lines(dots, stop=lambda: time.monotonic() > stop_at))))
stop_at = time.monotonic() + 1.8
t.start()
time.sleep(1.4)
check("still reading a hard picture: not closed under its hands", h.awake and t.is_alive())
t.join(5)
MODE.write_text("")
h.close()
check("libraries stay out of the window", "onnxruntime" not in sys.modules)

print("\nfails:", fails)
sys.exit(1 if fails else 0)
