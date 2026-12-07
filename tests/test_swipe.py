"""Свайпалка, внутренняя часть: обход папки, превью (поворот по EXIF, прозрачность), пометки по
папке (закрыть и продолжить), адрес для видео с докачкой, итог через модуль безопасности."""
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
sw.close()
sw2.close()
shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
