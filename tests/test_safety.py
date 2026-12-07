"""Общий модуль безопасности уборки: запретные зоны (по настоящему пути), перепроверка перед
действием, Корзина только когда Windows точно не сотрёт мимо неё, Карантин с возвратом,
журнал с отменой (в том числе из Корзины), напоминание о карантине."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))

import safety  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


T = Path(tempfile.gettempdir()) / "rep_safety_test"
shutil.rmtree(T, ignore_errors=True)
C, D = T / "C", T / "D"


def mk(path: Path, text: str = "x", size: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size if size is not None else text.encode("utf-8"))
    return path


# ------------------------------------------------------------------ два «диска»: C (системный) и D
PROFILE = C / "Users" / "diana"
LOCAL = PROFILE / "AppData" / "Local"
mk(C / "Windows" / "System32" / "kernel32.dll")
mk(C / "Windows.old" / "old.dll")
mk(C / "Program Files" / "App" / "app.exe")
mk(C / "ProgramData" / "x.dat")
mk(C / "pagefile.sys")
mk(C / "rootfile.txt")
mk(C / "Users" / "other" / "secret.txt")
mk(C / "Users" / "Default" / "ntuser.dat")
mk(C / "Users" / "Public" / "shared.txt")
setup = mk(PROFILE / "Downloads" / "Setup.EXE", size=3000)
big = mk(PROFILE / "Downloads" / "big.iso", size=900_000)
mk(PROFILE / "Downloads" / "folder" / "inner.txt", "inner")
mk(PROFILE / "Downloads" / "folder" / "deeper" / "a.bin", size=500)
mk(PROFILE / "Desktop" / "note.txt")
mk(PROFILE / "OneDrive" / "doc.txt")
mk(PROFILE / "AppData" / "Roaming" / "1C" / "1cestart" / "ibases.v8i")
mk(LOCAL / "Temp" / "junk.tmp")
QHOME = LOCAL / "Репетитор" / "Карантин"
mk(D / "old.iso", size=5000)
mk(D / ".hidden_root")
mk(D / "Фото" / "a.jpg", size=1200)
mk(D / "Фото" / "b.jpg", size=1300)
mk(D / "Базы" / "ЗУП" / "1Cv8.1CD", size=100)
mk(D / "Базы" / "ЗУП" / "1Cv8Log" / "20261207.lgp")
mk(D / "Выгрузка.dt")
APP = D / "repetitor"
mk(APP / "tutor.py")
(PROFILE / "Downloads" / "to_windows").symlink_to(C / "Windows", target_is_directory=True)
mk(PROFILE / "Downloads" / "withlink" / "real.txt", size=10)
(PROFILE / "Downloads" / "withlink" / "sys").symlink_to(C / "Windows", target_is_directory=True)


class FakeBackend:
    """Как Windows, только на временных папках: своя Корзина ($I и $R), кто держит файл,
    скрытые файлы, тип диска."""

    def __init__(self):
        self.kinds = {}
        self.hidden = {str(D / ".hidden_root")}
        self.cloud_only = set()
        self.locks = {}
        self.bin_on = {str(C): True, str(D): True}
        self.cap = {str(C): 10_000_000, str(D): 10_000_000}
        self.used = {}
        self.hidden_made = []
        self.recycled = []
        self.ask_nuke = False

    def drive_kind(self, root):
        return self.kinds.get(str(root).rstrip("/"), "fixed")

    def attrs(self, path):
        a = 0
        if str(path) in self.hidden:
            a |= safety.FILE_ATTRIBUTE_HIDDEN
        if str(path) in self.cloud_only:
            a |= safety.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
        return a

    def hide(self, path):
        self.hidden_made.append(str(path))

    def locked_by(self, files):
        out = []
        for f in files:
            for name in self.locks.get(str(f), []):
                if name not in out:
                    out.append(name)
        return out

    def bin_limits(self, root):
        r = str(root).rstrip("/")
        return self.bin_on.get(r, False), self.cap.get(r), self.used.get(r, 0)

    def _bindir(self, path):
        root = C if str(path).startswith(str(C)) else D
        d = root / "$Recycle.Bin" / "S-1-5-21-test"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def recycle(self, path, hwnd=None):
        if self.ask_nuke:  # Windows спросила «удалить безвозвратно?», ответ «нет»
            return False, True, "Windows предложила удалить безвозвратно, и это отменено: файл на месте."
        d = self._bindir(path)
        n = len(self.recycled) + 1
        tag = f"ABC{n:03d}" + os.path.splitext(path)[1]
        size = os.path.getsize(path) if os.path.isfile(path) else 0
        (d / ("$I" + tag)).write_bytes(safety.make_bin_info(str(path), size, time.time()))
        os.rename(path, d / ("$R" + tag))
        self.recycled.append(str(path))
        return True, False, ""

    def bin_find(self, original, since):
        root = C if str(original).startswith(str(C)) else D
        return safety.scan_bin(str(root / "$Recycle.Bin"), original, since)

    def bin_restore(self, found, target):
        safety.restore_from_bin(found, target)


(C / "Documents and Settings").symlink_to(C / "Users", target_is_directory=True)  # как в настоящей Windows
zones = safety.Zones(
    roots=[str(C), str(D)], system_root=str(C),
    windows=[str(C / "Windows"), str(C / "Windows.old"), str(C / "Documents and Settings")],
    programs=[str(C / "Program Files"), str(C / "Program Files (x86)")], program_data=[str(C / "ProgramData")],
    users=str(C / "Users"), profile=str(PROFILE),
    containers=[str(PROFILE), str(PROFILE / "AppData"), str(LOCAL), str(PROFILE / "AppData" / "Roaming"),
                str(PROFILE / "Downloads"), str(PROFILE / "Desktop"), str(LOCAL / "Temp"), str(C / "Users"),
                str(PROFILE / "OneDrive")],
    own=[str(APP)], quarantine_home=str(QHOME),
    one_c=[str(PROFILE / "AppData" / "Roaming" / "1C"), str(LOCAL / "1C")], cloud=[str(PROFILE / "OneDrive")])
fb = FakeBackend()
now = [time.time()]
cl = safety.Cleaner(zones, T / "cleanup_log.jsonl", backend=fb, clock=lambda: now[0])


def kind(p):
    return cl.check(str(p))["kind"]


# ------------------------------------------------------------------ запретные зоны
forbidden = {
    "Windows": (C / "Windows" / "System32" / "kernel32.dll", "system"),
    "previous Windows": (C / "Windows.old" / "old.dll", "system"),
    "Program Files": (C / "Program Files" / "App" / "app.exe", "program"),
    "ProgramData": (C / "ProgramData" / "x.dat", "programdata"),
    "pagefile.sys": (C / "pagefile.sys", "special"),
    "a file right in the system drive root": (C / "rootfile.txt", "root"),
    "the system drive root": (C, "root"),
    "another drive root": (D, "root"),
    "a hidden file in another drive root": (D / ".hidden_root", "root"),
    "another user's profile": (C / "Users" / "other" / "secret.txt", "other_user"),
    "Windows service profile": (C / "Users" / "Default" / "ntuser.dat", "other_user"),
    "the profile itself": (PROFILE, "container"),
    "Downloads itself": (PROFILE / "Downloads", "container"),
    "AppData\\Local itself": (LOCAL, "container"),
    "Users itself": (C / "Users", "root"),
    "the tutor's own folder": (APP / "tutor.py", "own"),
    "1С settings in the profile": (PROFILE / "AppData" / "Roaming" / "1C" / "1cestart" / "ibases.v8i", "1c"),
    "a 1С base file": (D / "Базы" / "ЗУП" / "1Cv8.1CD", "1c"),
    "a file next to a 1С base": (D / "Базы" / "ЗУП" / "1Cv8Log" / "20261207.lgp", "1c"),
    "a folder with a 1С base somewhere inside": (D / "Базы", "1c"),
    "a 1С dump (.dt)": (D / "Выгрузка.dt", "1c"),
    "a link that leads to Windows": (PROFILE / "Downloads" / "to_windows", "link"),
    "a file reached through a link into Windows": (PROFILE / "Downloads" / "to_windows" / "System32" / "kernel32.dll",
                                                   "system"),
    "a missing file": (PROFILE / "Downloads" / "nope.txt", "missing"),
}
for name, (path, want) in forbidden.items():
    c = cl.check(str(path))
    check(f"forbidden: {name}", not c["ok"] and c["kind"] == want and c["reason"], f"{c['kind']}: {c['reason']}")
c = cl.check(str(C / "Program Files" / "App" / "app.exe"))
check("program: the card says how to remove it properly", "Параметры → Приложения" in c["advice"])
c = cl.check(str(C / "Windows.old" / "old.dll"))
check("previous Windows: the card says where to clean it", "Временные файлы" in c["advice"])
mk(QHOME / "x" / "y.txt")
check("the quarantine itself is not something to clean", kind(QHOME / "x" / "y.txt") == "quarantine")
check("a folder holding the quarantine cannot go as a whole", kind(LOCAL / "Репетитор") == "contains")
shutil.rmtree(QHOME / "x")
check("a network path is not touched", kind("\\\\server\\share\\file.txt") in ("network", "bad"))
fb.kinds[str(D)] = "network"
check("a network drive is not touched", kind(D / "old.iso") == "network")
fb.kinds[str(D)] = "cdrom"
check("a CD or other odd drive is not touched", kind(D / "old.iso") == "drive")
fb.kinds.pop(str(D))

allowed = {
    "a download": PROFILE / "Downloads" / "Setup.EXE",
    "a folder in Downloads": PROFILE / "Downloads" / "folder",
    "an ordinary file in another drive root": D / "old.iso",
    "a shared file in Public": C / "Users" / "Public" / "shared.txt",
    "a photo on D": D / "Фото" / "a.jpg",
    "a temporary file in Temp": LOCAL / "Temp" / "junk.tmp",
}
for name, path in allowed.items():
    c = cl.check(str(path))
    check(f"allowed: {name}", c["ok"] and c["can_quarantine"], f"{c['kind']}: {c['reason']}")
c = cl.check(str(PROFILE / "Downloads" / "folder"))
check("a folder: size and files counted", c["is_dir"] and c["size"] == 505 and c["files"] == 2, str(c["size"]))
c = cl.check(str(PROFILE / "Downloads" / "withlink"))
check("a folder with a link inside: the link is not followed when counting", c["ok"] and c["files"] == 1
      and c["size"] == 10, str((c["files"], c["size"])))
c = cl.check(str(PROFILE / "OneDrive" / "doc.txt"))
check("a cloud folder gets a warning", c["ok"] and c["cloud"] and any("облако" in w for w in c["warnings"]))
fb.cloud_only.add(str(PROFILE / "OneDrive" / "doc.txt"))
c = cl.check(str(PROFILE / "OneDrive" / "doc.txt"))
check("a cloud-only file: says it takes no space", c["cloud_only"] and any("только в облаке" in w for w in c["warnings"]))

# ------------------------------------------------------------------ можно ли в Корзину
c = cl.check(str(setup))
check("a small file on a fixed drive may go to the Recycle Bin", c["can_trash"] and not c["trash_reason"])
fb.cap[str(C)] = 900_000
c = cl.check(str(big))
check("bigger than the Recycle Bin limit: only quarantine", not c["can_trash"] and "предела Корзины" in c["trash_reason"]
      and c["can_quarantine"])
fb.cap[str(C)] = 10_000_000
fb.used[str(C)] = 9_500_000
c = cl.check(str(big))
check("an almost full Recycle Bin: a warning about old files", c["can_trash"] and "самые старые" in c["trash_warn"])
fb.used[str(C)] = 0
fb.bin_on[str(C)] = False
c = cl.check(str(setup))
check("Recycle Bin switched off: only quarantine", not c["can_trash"] and "выключена" in c["trash_reason"])
fb.bin_on[str(C)] = True
fb.kinds[str(D)] = "removable"
c = cl.check(str(D / "old.iso"))
check("a flash drive has no Recycle Bin: only quarantine", c["ok"] and not c["can_trash"] and "нет Корзины" in c["trash_reason"])
fb.kinds.pop(str(D))

# ------------------------------------------------------------------ план и перепроверка
plan = cl.plan([str(PROFILE / "Downloads" / "folder"), str(PROFILE / "Downloads" / "folder" / "inner.txt"),
                str(setup), str(setup), str(C / "Windows" / "System32" / "kernel32.dll")])
names = [(i["name"], i["ok"]) for i in plan["items"]]
check("plan: a file inside a chosen folder and repeats are dropped, forbidden stays visible",
      names == [("folder", True), ("Setup.EXE", True), ("kernel32.dll", False)], str(names))
ids = [i["id"] for i in plan["items"]]
r = cl.execute(plan["token"], ids, "quarantine")
check("quarantine: allowed items moved, the forbidden one refused", r["done"] == 2 and r["failed"] == 1
      and not setup.exists() and not (PROFILE / "Downloads" / "folder").exists()
      and (C / "Windows" / "System32" / "kernel32.dll").exists(), str(r)[:300])
q = cl.quarantine()
check("quarantine list: two items with where they came from", len(q) == 2
      and {x["name"] for x in q} == {"folder", "Setup.EXE"} and all(x["qroot"] == str(QHOME) for x in q)
      and any(x["original"] == str(setup) for x in q), str(q)[:300])
setup_item = [x for x in q if x["name"] == "Setup.EXE"][0]
check("the original name and letters are kept", os.path.basename(setup_item["path"]) == "Setup.EXE"
      and (Path(setup_item["cell"]) / safety.INFO_NAME).exists())
r = cl.execute(plan["token"], ids, "quarantine")
check("the same confirmation works only once", "устарело" in r.get("error", ""))

f = mk(PROFILE / "Downloads" / "changing.txt", "one")
plan = cl.plan([str(f)])
mk(f, "two, longer")
r = cl.execute(plan["token"], ["0"], "quarantine")
check("changed since the check: nothing done", r["done"] == 0 and "изменился" in r["results"][0]["error"] and f.exists())
plan = cl.plan([str(f)])
f.unlink()
r = cl.execute(plan["token"], ["0"], "quarantine")
check("gone since the check: explained", r["done"] == 0 and "нет на этом месте" in r["results"][0]["error"])
f = mk(PROFILE / "Downloads" / "open.psd", size=100)
fb.locks[str(f)] = ["Adobe Photoshop"]
plan = cl.plan([str(f)])
check("a file held by a program is shown as such in the check", plan["items"][0]["locked"] == ["Adobe Photoshop"])
r = cl.execute(plan["token"], ["0"], "quarantine")
check("a busy file is not moved, and the program is named", r["done"] == 0 and "Adobe Photoshop" in r["results"][0]["error"]
      and f.exists())
fb.locks.clear()
plan = cl.plan([str(f)])
now[0] += safety.PLAN_TTL + 5
r = cl.execute(plan["token"], ["0"], "quarantine")
check("an old confirmation expires", "устарело" in r.get("error", "") and f.exists())
now[0] = time.time()

# ------------------------------------------------------------------ возврат из карантина
r = cl.restore(setup_item["id"])
check("restore: back to the same place with the same name", r.get("ok") and setup.exists() and not r["renamed"]
      and not Path(setup_item["cell"]).exists())
plan = cl.plan([str(setup)])
cl.execute(plan["token"], ["0"], "quarantine")
mk(setup, "a new file with the same name")
item = [x for x in cl.quarantine() if x["name"] == "Setup.EXE"][0]
r = cl.restore(item["id"])
check("restore when the place is taken: a new name, nothing overwritten", r.get("ok") and r["renamed"]
      and r["path"].endswith("Setup (из карантина).EXE") and setup.read_text() == "a new file with the same name")
os.remove(r["path"])
folder_item = [x for x in cl.quarantine() if x["name"] == "folder"][0]
r = cl.restore(folder_item["id"])
check("restore a folder with everything inside", r.get("ok") and (PROFILE / "Downloads" / "folder" / "deeper" / "a.bin").exists())
check("restore of something already gone", "уже нет" in cl.restore("nope")["error"])

# ------------------------------------------------------------------ Корзина и отмена из журнала
plan = cl.plan([str(big)])
r = cl.execute(plan["token"], ["0"], "trash")
check("to the Recycle Bin: done, and found there afterwards", r["done"] == 1 and not big.exists()
      and r["results"][0]["in_bin"] and r["to_bin"] and r["freed"] == 900_000, str(r)[:300])
log = cl.log()
check("journal: the newest action first, it can be undone", log[0]["action"] == "trash" and log[0]["undoable"]
      and log[0]["path"] == str(big))
r = cl.undo(log[0]["id"])
check("undo: back from the Recycle Bin to its place", r.get("ok") and big.exists() and big.stat().st_size == 900_000)
check("undo twice is refused", "уже отменено" in cl.undo(log[0]["id"])["error"])
check("the journal marks it undone", cl.log()[1]["undone"] and not cl.log()[1]["undoable"])
fb.ask_nuke = True
plan = cl.plan([str(big)])
r = cl.execute(plan["token"], ["0"], "trash")
check("Windows asked «delete for good?» and it was declined: the file stays", r["done"] == 0 and big.exists()
      and "безвозвратно" in r["results"][0]["error"])
fb.ask_nuke = False
fb.cap[str(C)] = 900_000
plan = cl.plan([str(big)])
r = cl.execute(plan["token"], ["0"], "trash")
check("too big for the Recycle Bin: refused even if asked", r["done"] == 0 and big.exists()
      and "карантин" in r["results"][0]["error"])
fb.cap[str(C)] = 10_000_000

# ------------------------------------------------------------------ карантин на другом диске
plan = cl.plan([str(D / "Фото" / "a.jpg"), str(D / "Фото" / "b.jpg")])
r = cl.execute(plan["token"], ["0", "1"], "quarantine")
dq = D / safety.QUARANTINE_DIR_NAME
check("on another drive the quarantine is a hidden folder in its root", r["done"] == 2 and dq.is_dir()
      and str(dq) in fb.hidden_made and len([x for x in cl.quarantine() if x["qroot"] == str(dq)]) == 2)
check("that folder is never offered for cleaning", kind(dq) == "quarantine")
log = cl.log()
r = cl.undo([e for e in log if e["action"] == "quarantine" and e["name"] == "a.jpg"][0]["id"])
check("undo a quarantine from the journal: the photo is back", r.get("ok") and (D / "Фото" / "a.jpg").exists())

# ------------------------------------------------------------------ из карантина в Корзину
b_item = [x for x in cl.quarantine() if x["name"] == "b.jpg"][0]
r = cl.purge([b_item["id"]])
check("quarantine to the Recycle Bin: from its old place, so Windows shows where it was from",
      r["done"] == 1 and fb.recycled[-1] == str(D / "Фото" / "b.jpg") and not Path(b_item["cell"]).exists(), str(r)[:300])
e = cl.log()[0]
check("journal: purge recorded and undoable", e["action"] == "purge" and e["undoable"] and not e["from_quarantine"])
r = cl.undo(e["id"])
check("undo the purge: the photo is back where it was", r.get("ok") and (D / "Фото" / "b.jpg").exists())
plan = cl.plan([str(D / "Фото" / "b.jpg")])
cl.execute(plan["token"], ["0"], "quarantine")
mk(D / "Фото" / "b.jpg", "someone put a new b.jpg there")
b_item = [x for x in cl.quarantine() if x["name"] == "b.jpg"][0]
r = cl.purge([b_item["id"]])
e = cl.log()[0]
check("the old place is taken: straight from the quarantine to the Recycle Bin", r["done"] == 1
      and e["from_quarantine"] and (D / "Фото" / "b.jpg").read_text() == "someone put a new b.jpg there")
r = cl.undo(e["id"])
check("undo that: back into the quarantine, listed again", r.get("ok")
      and any(x["name"] == "b.jpg" for x in cl.quarantine()))

# ------------------------------------------------------------------ напоминание
now[0] = time.time()
check("nothing to remind about right after putting it in", cl.due(7, now=now[0]) == [])
later = now[0] + 10 * 86400  # прошло десять дней
due = cl.due(7, now=later)
check("reminder: what has waited a week or more", {x["name"] for x in due} >= {"b.jpg"}, str([x["name"] for x in due]))
cl.snooze([x["id"] for x in due], now=later)
check("after «later» no reminder for another week", cl.due(7, now=later + 86400) == []
      and len(cl.due(7, now=later + 8 * 86400)) == len(due))
now[0] = later + 86400
fresh = mk(PROFILE / "Downloads" / "fresh.txt")
plan = cl.plan([str(fresh)])
cl.execute(plan["token"], ["0"], "quarantine")
check("something put in today is not reminded about", all(x["name"] != "fresh.txt" for x in cl.due(7, now=now[0])))
check("the reminder period comes from the settings", len(cl.due(30, now=later + 86400)) == 0
      and len(cl.due(30, now=now[0] + 31 * 86400)) >= 1)

# ------------------------------------------------------------------ мелочи
info = safety.parse_bin_info(safety.make_bin_info("C:\\Users\\Диана\\Загрузки\\файл.exe", 12345, 1765000000.0))
check("Recycle Bin records ($I) are read right", info["path"] == "C:\\Users\\Диана\\Загрузки\\файл.exe"
      and info["size"] == 12345 and abs(info["time"] - 1765000000.0) < 1)
check("sizes in words", (safety.human(512), safety.human(2048), safety.human(85 * 1024 ** 2),
                         safety.human(1.25 * 1024 ** 3)) == ("512 Б", "2,0 КБ", "85 МБ", "1,2 ГБ"))
check("quarantine for C is in the profile, for D in its root", zones.quarantine_for(str(setup)) == str(QHOME)
      and zones.quarantine_for(str(D / "old.iso")) == str(D / safety.QUARANTINE_DIR_NAME))
check("failed actions are in the journal too", any(not e.get("ok") for e in cl.log()))
check("the journal survives a broken line", True)
with open(T / "cleanup_log.jsonl", "a", encoding="utf-8") as fh:
    fh.write("{broken\n")
check("…and still reads", len(cl.log()) > 5)

shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
