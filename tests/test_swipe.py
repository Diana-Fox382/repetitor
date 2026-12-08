"""Свайпалка, внутренняя часть: обход папки, превью (поворот по EXIF, прозрачность), пометки по
папке (закрыть и продолжить), адрес для видео с докачкой, итог через модуль безопасности.
Этап 2: «сначала мусор» (скриншоты, почти чёрные, серии похожих кадров с лучшим, размытые),
по месяцам, сначала большие; разбор в фоне, запоминается по папке."""
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

from PIL import Image

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import swipe  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


T = Path(tempfile.gettempdir()) / "rep_swipe_test"
shutil.rmtree(T, ignore_errors=True)
F = T / "Фото"
(F / "2024").mkdir(parents=True)
(F / ".hidden").mkdir()
Image.new("RGB", (400, 200), "red").save(F / "b.jpg")
im = Image.new("RGB", (400, 200), "blue")
exif = im.getexif()
exif[0x0112] = 6  # снято боком: повернуть на 90°
im.save(F / "a_rotated.jpg", exif=exif)
Image.new("RGBA", (300, 300), (0, 0, 0, 0)).save(F / "c.png")
Image.new("RGB", (50, 50), "green").save(F / "2024" / "d.jpg")
Image.new("RGB", (50, 50), "green").save(F / ".hidden" / "x.jpg")
(F / "clip.mp4").write_bytes(bytes(range(256)) * 40)
(F / "old.mov").write_bytes(b"m" * 100)
(F / "notes.txt").write_text("не фото")
(F / "broken.jpg").write_bytes(b"not an image")
os.symlink(F / "2024", F / "link_to_2024")

items = swipe.scan(str(F), False)
check("scan: photos and videos of the folder only, by name", [i["rel"] for i in items]
      == ["a_rotated.jpg", "b.jpg", "broken.jpg", "c.png", "clip.mp4", "old.mov"], str([i["rel"] for i in items]))
check("kinds: images, playable video, other video", [i["kind"] for i in items]
      == ["image", "image", "image", "image", "video", "other"])
items = swipe.scan(str(F), True)
check("with subfolders: included, hidden and links skipped", "2024" + os.sep + "d.jpg" in [i["rel"] for i in items]
      and not any(".hidden" in i["rel"] or "link_to" in i["rel"] for i in items))

prog = swipe.Progress(T / "state")
sw = swipe.Swiper(prog, T / "prev")
r = sw.open(str(F), False)
check("open: list with ids, start at the beginning", r["pos"] == 0 and len(r["items"]) == 6 and not r["resumed"])
v = sw.view("0")
pv = Image.open(T / "prev" / v["url"].split("/")[-1])
check("preview turned by EXIF (shot sideways)", v["kind"] == "image" and pv.size == (200, 400), str(pv.size))
v = sw.view("3")
pc = Image.open(T / "prev" / v["url"].split("/")[-1])
check("transparent PNG shown on white", pc.getpixel((10, 10)) == (255, 255, 255))
check("a broken picture is shown as an icon, not an error", sw.view("2")["kind"] == "other")
check("a .mov is shown as an icon with its name", sw.view("5")["kind"] == "other")
big = Image.new("RGB", (5000, 3000), "white")
big.save(F / "huge.jpg")
sw.open(str(F), False)
v = sw.view([i["id"] for i in sw.items if i["name"] == "huge.jpg"][0])
check("big photos are made smaller for the window", max(v["w"], v["h"]) == swipe.PREVIEW_SIDE)

v = sw.view([i["id"] for i in sw.items if i["name"] == "clip.mp4"][0])
data = urllib.request.urlopen(v["url"]).read()
check("video is played from its own address", v["kind"] == "video" and data == (F / "clip.mp4").read_bytes())
req = urllib.request.Request(v["url"], headers={"Range": "bytes=100-199"})
resp = urllib.request.urlopen(req)
check("…with seeking (Range)", resp.status == 206 and resp.read() == (F / "clip.mp4").read_bytes()[100:200])
bad = v["url"].replace(sw.media().token, "wrongtoken")
try:
    urllib.request.urlopen(bad)
    check("without the secret key nothing is given", False)
except Exception:
    check("without the secret key nothing is given", True)
try:
    urllib.request.urlopen(v["url"].rsplit("/", 1)[0] + "/notregistered")
    check("only registered files", False)
except Exception:
    check("only registered files", True)

ids = {i["name"]: i["id"] for i in sw.items}
sw.mark(ids["a_rotated.jpg"], "del")
sw.mark(ids["b.jpg"], "keep")
c = sw.mark(ids["c.png"], "later")
check("counts: seen, to delete (with size), later", c["seen"] == 3 and c["del"] == 1 and c["later"] == 1
      and c["del_size"] == (F / "a_rotated.jpg").stat().st_size)
sw2 = swipe.Swiper(prog, T / "prev")
r = sw2.open(str(F), False)
marks = {i["name"]: i["mark"] for i in r["items"]}
check("closed and opened again: marks kept, continues at the first undecided", r["resumed"]
      and marks["a_rotated.jpg"] == "del" and marks["b.jpg"] == "keep" and marks["c.png"] == "later"
      and r["items"][r["pos"]]["name"] == "broken.jpg")
sw2.mark(ids["b.jpg"], "")
check("undo clears a mark", swipe.Swiper(prog, T / "prev").open(str(F), False)["items"][1]["mark"] == "")
check("only «delete» marks become paths", sw2.paths([ids["a_rotated.jpg"], ids["c.png"]])
      == [str(F / "a_rotated.jpg")])
(F / "a_rotated.jpg").unlink()  # как будто ушло в Корзину
sw2.finished([str(F / "a_rotated.jpg")])
check("after deletion: gone from the list and the marks", all(i["name"] != "a_rotated.jpg" for i in sw2.items)
      and "a_rotated.jpg" not in prog.load(str(F))["marks"] and [i["id"] for i in sw2.items] == [str(n) for n in range(len(sw2.items))])
check("a folder that is gone is explained", "нет" in sw.open(str(T / "nope"), False)["error"])

# ================================================================ этап 2: порядок показа и «сначала мусор»
import random  # noqa: E402
import time  # noqa: E402

from PIL import ImageDraw, ImageEnhance, ImageFilter  # noqa: E402


def scene(seed, w=1200, h=900):
    """Что-то похожее на снимок: фон с переходом, много фигур с резкими краями, лёгкий шум."""
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    top, bottom = [rnd.randint(0, 255) for _ in range(3)], [rnd.randint(0, 255) for _ in range(3)]
    for y in range(h):
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * y / h) for i in range(3)))
    for _ in range(60):
        x, y, s_ = rnd.randint(0, w), rnd.randint(0, h), rnd.randint(20, 220)
        box = [x, y, x + s_, y + rnd.randint(20, 220)]
        col = tuple(rnd.randint(0, 255) for _ in range(3))
        (d.ellipse if rnd.random() < 0.5 else d.rectangle)(box, fill=col)
    return im


def camera(im, path, when, model="nova 14 Pro", fmt="JPEG"):
    ex = Image.new("RGB", (1, 1)).getexif()
    ex[271], ex[272] = "HUAWEI", model
    ex.get_ifd(0x8769)[36867] = when
    im.save(path, fmt, exif=ex, quality=90)


J = T / "Телефон"
J.mkdir(parents=True)
base = scene(1)
camera(base, J / "IMG_20240315_120000.jpg", "2024:03:15 12:00:00")
camera(base.crop((4, 3, 1200, 900)).resize((1200, 900)), J / "IMG_20240315_120002.jpg", "2024:03:15 12:00:02")
camera(ImageEnhance.Brightness(base).enhance(1.06), J / "IMG_20240315_120004.jpg", "2024:03:15 12:00:04")
camera(base.filter(ImageFilter.GaussianBlur(5)), J / "IMG_20240315_120006.jpg", "2024:03:15 12:00:06")  # смазанный в серии
camera(scene(2), J / "IMG_20240315_123000.jpg", "2024:03:15 12:30:00")
camera(scene(3).filter(ImageFilter.GaussianBlur(6)), J / "IMG_20240401_090000.jpg", "2024:04:01 09:00:00")  # просто размытый
camera(Image.new("RGB", (1200, 900), (6, 5, 7)), J / "IMG_20240402_220000.jpg", "2024:04:02 22:00:00")  # в кармане
scene(4, 1080, 2400).save(J / "IMG_7001.PNG")                      # без сведений о камере, размер экрана телефона
scene(5, 1080, 2400).save(J / "Screenshot_20240316-101010_Chrome.jpg", quality=90)
camera(scene(6, 1080, 2400), J / "IMG_20240317_101010.jpg", "2024:03:17 10:10:10")  # снимок камеры такого же размера
camera(base, J / "IMG_20240510_150000.jpg", "2024:05:10 15:00:00")  # та же сцена, но через два месяца и не подряд
(J / "Screen_Recording_20240318.mp4").write_bytes(b"v" * 5000)
(J / "VID_20240101_100000.mp4").write_bytes(b"v" * 900_000)

info = swipe.analyze_file(str(J / "IMG_20240315_120000.jpg"), 1, 1.0)
check("analysis: camera, when shot, size, fingerprint, sharp", info["cam"] and info["w"] == 1200 and info["h"] == 900
      and abs(info["taken"] - time.mktime((2024, 3, 15, 12, 0, 0, 0, 0, -1))) < 1 and len(info["dh"]) == 16
      and info["sharp"] > swipe.BLUR_LIMIT * 2 and not info["dark"], str(info))
blur = swipe.analyze_file(str(J / "IMG_20240401_090000.jpg"), 1, 1.0)
check("a blurred photo: low sharpness", swipe.is_blurry(blur) and not swipe.is_blurry(info), (blur["sharp"], info["sharp"]))
check("a photo from a pocket: almost black", swipe.analyze_file(str(J / "IMG_20240402_220000.jpg"), 1, 1.0)["dark"])
check("near-identical frames: close fingerprints, other scenes far", swipe.ham(info["dh"], swipe.analyze_file(
      str(J / "IMG_20240315_120002.jpg"), 1, 1.0)["dh"]) <= swipe.SIMILAR_NEAR
      and swipe.ham(info["dh"], swipe.analyze_file(str(J / "IMG_20240315_123000.jpg"), 1, 1.0)["dh"]) > swipe.SIMILAR_FIRST)
check("dates: EXIF, names, nonsense", swipe.exif_time("2024:03:15 12:00:00") > 0 and swipe.exif_time("0000:00:00 00:00:00") == 0
      and swipe.name_time("Screenshot_2024-03-16-10-10-10-123_com.app.jpg") == time.mktime((2024, 3, 16, 10, 10, 10, 0, 0, -1))
      and swipe.name_time("IMG_20240315_120000.jpg") > 0 and swipe.name_time("IMG_1234.JPG") == 0
      and swipe.name_time("photo_99999999.jpg") == 0)

P = swipe.Progress(T / "state2")
got = []
SJ = swipe.Swiper(P, T / "prev2", notify=lambda e, d: got.append((e, d)))
r = SJ.open(str(J), False, "junk")
check("«сначала мусор» the first time: analysed in the background", r["analyzing"] and r["total"] == 11 and r["order"] == "junk")
t0 = time.time()
while not any(e == "swipeOrdered" for e, _ in got) and time.time() - t0 < 30:
    time.sleep(0.05)
done = [d for e, d in got if e == "swipeOrdered"][-1]
check("progress was told while analysing", any(e == "swipeAnalyze" and d["total"] == 11 for e, d in got))
name = {it["id"]: it["name"] for it in SJ.items}
seq = [name[i] for i in done["seq"]]
tags = {name[i]: [t[1] for t in v] for i, v in done["tags"].items()}
check("junk first: the pocket photo, then screenshots", seq[0] == "IMG_20240402_220000.jpg"
      and set(seq[1:4]) == {"IMG_7001.PNG", "Screenshot_20240316-101010_Chrome.jpg", "Screen_Recording_20240318.mp4"}, str(seq))
check("screenshots: by name, by a phone screen size without camera, screen recordings; a camera photo of that size is not",
      tags.get("Screenshot_20240316-101010_Chrome.jpg") == ["Скриншот"] and tags.get("IMG_7001.PNG") == ["Похоже на скриншот"]
      and tags.get("Screen_Recording_20240318.mp4") == ["Запись экрана"] and "IMG_20240317_101010.jpg" not in tags, str(tags))
ser = [s_ for s_ in seq[4:8]]
check("then the series of 4 near-identical frames, the sharpest first", set(ser) == {
      "IMG_20240315_120000.jpg", "IMG_20240315_120002.jpg", "IMG_20240315_120004.jpg", "IMG_20240315_120006.jpg"}
      and ser[0] != "IMG_20240315_120006.jpg" and tags[ser[0]][0] == "Лучший из 4 похожих"
      and all(tags[x][0].startswith("Похожий кадр (") for x in ser[1:]), str((ser, tags)))
check("the blurred frame of the series is marked blurred too", "Похоже, размытое" in tags["IMG_20240315_120006.jpg"])
check("then the blurred photo, then the rest by name", seq[8] == "IMG_20240401_090000.jpg"
      and seq[9:] == sorted(seq[9:], key=str.lower), str(seq))
check("the same scene two months later is not part of the series", "IMG_20240510_150000.jpg" not in tags)
check("what was found is counted", done["found"] == {"shot": 3, "dark": 1, "blur": 1, "similar": 3, "series": 1}, str(done["found"]))
check("the analysis is remembered by folder", (T / "state2" / (swipe.folder_key(str(J)) + ".info.json")).exists())
got.clear()
r2 = swipe.Swiper(P, T / "prev2", notify=lambda e, d: got.append((e, d))).open(str(J), False, "junk")
check("opened again: no new analysis, the order is ready at once", not r2["analyzing"] and r2["seq"] == done["seq"])
m = SJ.set_order("months")
mseq = [name[i] for i in m["seq"]]
check("by months: from old to new, a month on each card", not m["analyzing"] and mseq[0] == "VID_20240101_100000.mp4"
      and mseq.index("IMG_20240315_120000.jpg") < mseq.index("IMG_20240401_090000.jpg") < mseq.index("IMG_20240510_150000.jpg")
      and m["months"][[i for i, n in name.items() if n == "IMG_20240315_120000.jpg"][0]] == "Март 2024", str(mseq))
z = SJ.set_order("size")
check("biggest first", name[z["seq"][0]] in ("IMG_7001.PNG",) or SJ.items[int(z["seq"][0])]["size"] == max(i["size"] for i in SJ.items))
check("by name: as before", SJ.set_order("name")["seq"] == [it["id"] for it in SJ.items])
camera(scene(7), J / "IMG_20240315_120000.jpg", "2024:03:15 12:00:00")  # файл поменялся
os.utime(J / "IMG_20240315_120000.jpg", (time.time() + 5, time.time() + 5))
r3 = swipe.Swiper(P, T / "prev2", notify=lambda e, d: None).open(str(J), False, "junk")
check("a changed file is analysed again, only it", r3["analyzing"] and r3["total"] == 1, str(r3.get("total")))

slow_calls = []
real = swipe.analyze_file


def slow(*a, **k):
    slow_calls.append(a[0])
    time.sleep(0.05)
    return real(*a, **k)


swipe.analyze_file = slow
got.clear()
SK = swipe.Swiper(swipe.Progress(T / "state3"), T / "prev3", notify=lambda e, d: got.append((e, d)))
SK.open(str(J), False, "junk")
SK.set_order("name")  # передумала: разбор больше не нужен
time.sleep(1.2)
check("changed her mind: the analysis stops, no junk order arrives later", not any(e == "swipeOrdered" for e, _ in got)
      and len(slow_calls) < 11)
swipe.analyze_file = real
SJ.close()
SK.close()
sw.close()
sw2.close()
shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
