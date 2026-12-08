"""Перенос со ссылкой (этап 5б): где можно, проверка (ссылки внутри, запущенная программа, место),
копия со сверкой, ссылка на старом месте, «Работает» (старая копия удаляется), «Не работает» (всё как было),
«Вернуть на SSD», остановка, порча копии, восстановление после сбоя на каждом шаге, журнал на диске."""
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import relocate  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


T = Path(tempfile.gettempdir()) / "rep_reloc_test"
shutil.rmtree(T, ignore_errors=True)
PROF = T / "Users" / "Diana"
HDD = T / "HDD"
HDD.mkdir(parents=True)
OWN = T / "repetitor"
OWN.mkdir()


def make_app(name="CapCut", files=None):
    src = PROF / "AppData" / "Local" / name
    (src / "Apps" / "deep").mkdir(parents=True)
    for rel, data in (files or {"CapCut.exe": b"x" * 5000, "Apps/a.dll": b"y" * 3000, "Apps/deep/z.dat": b"z" * 7,
                                "readme.txt": b"hello"}).items():
        (src / rel).write_bytes(data)
    (src / "empty").mkdir()
    os.chmod(src / "readme.txt", stat.S_IREAD)  # только чтение: такие тоже должны удаляться
    return src


def tree(p):
    out = {}
    for root, dirs, files in os.walk(p):
        for f in files:
            full = Path(root) / f
            out[str(full.relative_to(p))] = full.read_bytes()
        for d in dirs:
            out[str((Path(root) / d).relative_to(p)) + "/"] = b""
    return out


# ---------------------------------------------------------------- где можно
ok = lambda p: relocate.place_ok(str(p), str(PROF), str(OWN), [str(PROF / "Downloads")])
check("a program in AppData can move", ok(PROF / "AppData" / "Local" / "CapCut")[0]
      and ok(PROF / ".cache" / "huggingface")[0])
check("user folders, Temp, Microsoft, Store data: not by link", not ok(PROF / "Downloads" / "x")[0]
      and not ok(PROF / "AppData" / "Local" / "Temp" / "x")[0] and not ok(PROF / "AppData" / "Local" / "Microsoft" / "x")[0]
      and not ok(PROF / "AppData" / "Local" / "Packages" / "x")[0] and not ok(PROF / "Desktop")[0])
check("outside the profile and the profile itself: not in this stage", not ok(T / "Program Files" / "x")[0] and not ok(PROF)[0])
check("Repetitor's own folder: never", not relocate.place_ok(str(OWN / "sub"), str(T), str(OWN))[0]
      and not relocate.place_ok(str(T), str(T / "x"), str(T / "x" / "own"))[0])

# ---------------------------------------------------------------- перенос: работает
running = []
free_space = [10 ** 12]
R = relocate.Relocator(T / "relocations.json", relocate.PosixLinker(), procs=lambda p: list(running),
                       free=lambda p: free_space[0])
src = make_app()
before = tree(src)
dst = HDD / "Программы" / "CapCut"
steps = []
rec = R.start(str(src), str(dst), "CapCut")
R.run(rec["id"], lambda step, d, t, f: steps.append(step))
check("moved: the old place is a link to the HDD copy, the program sees the same files",
      rec["state"] == "linked" and os.path.islink(src) and os.readlink(src) == str(dst) and tree(src) == before
      and tree(dst) == before and Path(rec["old"]).is_dir(), rec.get("error"))
check("steps shown: copy, verify, link", steps[0] == "copy" and "verify" in steps and steps[-1] == "link")
check("size and files counted", rec["size"] == 5000 + 3000 + 7 + 5 and rec["files"] == 4)
check("the journal is on disk at every step", json.loads((T / "relocations.json").read_text("utf-8"))["records"][0]["state"]
      == "linked")
try:
    R.start(str(src), str(HDD / "again"))
    check("the same folder twice: refused", False)
except relocate.RelocError:
    check("the same folder twice: refused", True)
R.confirm(rec["id"])
check("«works»: the old copy on the SSD is gone, space freed, the link stays", rec["state"] == "done"
      and not Path(rec["old"]).exists() and os.path.islink(src) and rec["freed"] == rec["size"] and tree(src) == before)

# ---------------------------------------------------------------- вернуть на SSD
R.give_back(rec["id"])
check("back to the SSD: a real folder again with the same files, the HDD copy removed", rec["state"] == "returned"
      and src.is_dir() and not os.path.islink(src) and tree(src) == before and not dst.exists(), rec.get("error"))

# ---------------------------------------------------------------- не работает: как было
rec2 = R.start(str(src), str(dst), "CapCut")
R.run(rec2["id"])
R.rollback(rec2["id"])
check("«doesn't work»: link removed, the original back, the copy gone", rec2["state"] == "rolled_back"
      and src.is_dir() and not os.path.islink(src) and tree(src) == before and not dst.exists()
      and not Path(rec2["old"]).exists())

# ---------------------------------------------------------------- отказы
running[:] = ["CapCut.exe"]
rec3 = R.start(str(src), str(dst))
R.run(rec3["id"])
check("program running: refused, nothing touched", rec3["state"] == "failed" and "CapCut.exe" in rec3["error"]
      and not dst.exists() and not os.path.islink(src))
running[:] = []
free_space[0] = 100
rec4 = R.start(str(src), str(dst))
R.run(rec4["id"])
check("not enough space on the HDD: refused", rec4["state"] == "failed" and "не хватает места" in rec4["error"])
free_space[0] = 10 ** 12
os.symlink(str(T), str(src / "link"))
rec5 = R.start(str(src), str(dst))
R.run(rec5["id"])
check("links inside: refused", rec5["state"] == "failed" and "ссылки" in rec5["error"] and src.is_dir())
os.unlink(src / "link")
dst.mkdir(parents=True)
check("the HDD folder already exists: refused", not R.check(str(src), str(dst))["ok"])
dst.rmdir()
check("the HDD folder inside the moved one: refused", not R.check(str(src), str(src / "x"))["ok"])


# ---------------------------------------------------------------- порча копии и остановка
def corrupt(r):
    (Path(r["dst"]) / "Apps" / "a.dll").write_bytes(b"BROKEN")


rec6 = R.start(str(src), str(dst))
R.run(rec6["id"], after_copy=corrupt)
check("a broken copy: the check catches it, the copy removed, the original untouched", rec6["state"] == "failed"
      and "Сверка не прошла" in rec6["error"] and not dst.exists() and tree(src) == before and not os.path.islink(src))
rec7 = R.start(str(src), str(dst))
R.run(rec7["id"], lambda step, d, t, f: R.stop.set())
check("stopped: the copy removed, nothing changed", rec7["state"] == "cancelled" and not dst.exists() and tree(src) == before)
try:
    R.records.append({"id": "busy", "title": "x", "state": "copying", "src": "a", "dst": "b", "created": 0})
    R.start(str(src), str(dst))
    check("one move at a time", False)
except relocate.RelocError:
    check("one move at a time", True)
R.records.remove(R.get("busy"))
check("finished records can be cleared, a moved program cannot", R.forget(rec7["id"]) and not R.get(rec7["id"]))

# ---------------------------------------------------------------- после сбоя
def fake(state, **kw):
    r = {"id": "r" + state, "title": state, "kind": "program", "src": str(src), "dst": str(dst),
         "old": str(src) + relocate.OLD_SUFFIX + "x", "state": state, "created": 1, "size": 10}
    r.update(kw)
    R.records.append(r)
    return r


dst.mkdir(parents=True)
(dst / "partial.bin").write_bytes(b"1")
f1 = fake("copying")
notes = R.recover()
check("crash while copying: the partial copy removed, nothing changed", f1["state"] == "failed" and not dst.exists()
      and src.is_dir() and notes)
R.records.clear()
# ссылка уже сделана, оригинал переименован
os.rename(src, str(src) + relocate.OLD_SUFFIX + "x")
shutil.copytree(str(src) + relocate.OLD_SUFFIX + "x", dst)
os.symlink(str(dst), str(src))
f2 = fake("linking")
R.recover()
check("crash right after the link: waits for her check", f2["state"] == "linked")
R.records.clear()
# ссылки нет, оригинал переименован: вернуть имя
os.unlink(src)
f3 = fake("linking")
R.recover()
check("crash before the link: the original renamed back, the copy removed", f3["state"] == "failed" and src.is_dir()
      and not os.path.islink(src) and not dst.exists() and tree(src) == before)
R.records.clear()
# оборванное удаление старой копии
os.rename(src, str(src) + relocate.OLD_SUFFIX + "x")
shutil.copytree(str(src) + relocate.OLD_SUFFIX + "x", dst)
os.symlink(str(dst), str(src))
f4 = fake("deleting")
R.recover()
check("crash while deleting the old copy: finished", f4["state"] == "done" and not Path(f4["old"]).exists()
      and os.path.islink(src))
R.records.clear()
# оборванный возврат: временная копия убирается, программа остаётся на HDD
back = str(src) + relocate.BACK_SUFFIX + "x"
shutil.copytree(dst, back)
f5 = fake("returning", back=back)
R.recover()
check("crash while copying back: stays on the HDD, the temporary copy removed", f5["state"] == "done"
      and not os.path.exists(back) and os.path.islink(src))
R.records.clear()
# оборванная подмена: ссылку уже убрали, временную папку ещё не переименовали
shutil.copytree(dst, back)
os.unlink(src)
f6 = fake("swapping", back=back)
R.recover()
check("crash while swapping back: finished, the HDD copy removed", f6["state"] == "returned" and src.is_dir()
      and not os.path.islink(src) and not dst.exists() and tree(src) == before)
R.records.clear()
# оборванный откат
os.rename(src, str(src) + relocate.OLD_SUFFIX + "x")
shutil.copytree(str(src) + relocate.OLD_SUFFIX + "x", dst)
os.symlink(str(dst), str(src))
f7 = fake("unlinking")
R.recover()
check("crash while rolling back: finished", f7["state"] == "rolled_back" and src.is_dir() and not os.path.islink(src)
      and not dst.exists() and tree(src) == before)

R2 = relocate.Relocator(T / "relocations.json", relocate.PosixLinker())
check("the journal survives a restart", [r["state"] for r in R2.records] == ["rolled_back"])
check("public view has no internal paths of the old copy", "old" not in R2.public()[0])

shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
