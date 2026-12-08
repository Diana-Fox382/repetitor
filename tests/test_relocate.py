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

# ================================================================ этап 5в: Program Files и диск C:
norm = relocate.norm
CROOT = T / "C"
PF = CROOT / "Program Files"
WIN = CROOT / "Windows"


def make_dir(p, files=None):
    p.mkdir(parents=True, exist_ok=True)
    for rel, data in (files or {"app.exe": b"A" * 4000, "bin/core.dll": b"B" * 2500, "res/pic.png": b"C" * 9}).items():
        (p / rel).parent.mkdir(parents=True, exist_ok=True)
        (p / rel).write_bytes(data)
    return p


BLENDER = make_dir(PF / "Blender Foundation" / "Blender")
SVC = make_dir(PF / "Vendor" / "WithService")
OPEN = make_dir(PF / "OpenApp")
ONEC = make_dir(PF / "1cv8" / "8.3")
OLDGAME = make_dir(CROOT / "Games" / "OldGame")
LOCKED = make_dir(CROOT / "Games" / "Locked")
for x in (PF / "Common Files" / "x", PF / "WindowsApps" / "x", WIN / "x", PF / "Random"):
    make_dir(x)
installed = [str(BLENDER), str(SVC), str(OPEN), str(ONEC), str(OLDGAME), str(LOCKED), str(PF / "Common Files" / "x"),
             str(PF / "WindowsApps" / "x"), str(WIN / "x")]
unprotected = [str(OPEN), str(OLDGAME)]
prot = lambda p: (inside(p, PF) and not any(inside(p, u) for u in unprotected)) or inside(p, LOCKED) or inside(p, WIN)
inside = relocate.inside
scope = relocate.Scope(str(PROF), str(OWN), [str(PROF / "Downloads")], pf=[str(PF)], root=str(CROOT), installed=installed,
                       services=[str(SVC / "svc.exe")], protected=prot, windir=str(WIN))
m = lambda p: scope.mode(str(p))
check("Program Files: a protected program folder goes through the admin helper", m(BLENDER) == ("admin", ""), m(BLENDER))
check("profile programs: still by herself", m(PROF / "AppData" / "Local" / "CapCut")[0] == "direct")
check("disk C: outside Program Files: by herself where she can change the folder", m(OLDGAME) == ("direct", ""))
check("disk C: a folder only admins can change: refused (somebody could take its place midway)",
      m(LOCKED)[0] == "" and "защищена правами администратора" in m(LOCKED)[1])
check("Common Files, Windows parts, Windows itself: never", all(m(x)[0] == "" for x in (PF / "Common Files" / "x",
                                                                                   PF / "WindowsApps" / "x", WIN / "x")))
check("a folder with a service or a driver: never", m(SVC)[0] == "" and "служба" in m(SVC)[1])
check("an unregistered folder: only whole installed programs", m(PF / "Random")[0] == "" and "целиком" in m(PF / "Random")[1])
check("a program that let everybody write into its Program Files folder: refused", m(OPEN)[0] == ""
      and "не только администраторам" in m(OPEN)[1])
check("1C: never", m(ONEC)[0] == "" and "1С" in m(ONEC)[1])
check("other disks and the user's own folders: as before", m(T / "D" / "Prog")[0] == "" and m(PROF / "Downloads" / "x")[0] == ""
      and m(OWN / "x")[0] == "")

ip = relocate.image_path
W = "C:\\Windows"
check("service paths read like Windows does", ip('"C:\\Program Files\\X\\svc.exe" -k run', W) == "C:\\Program Files\\X\\svc.exe"
      and ip("C:\\Program Files\\X\\svc.exe -k arg", W) == "C:\\Program Files\\X\\svc.exe"
      and ip("\\SystemRoot\\System32\\drivers\\x.sys", W) == "C:\\Windows\\System32\\drivers\\x.sys"
      and ip("System32\\drivers\\y.sys", W) == "C:\\Windows\\System32\\drivers\\y.sys"
      and ip("\\??\\C:\\Program Files\\V\\drv.sys", W) == "C:\\Program Files\\V\\drv.sys"
      and ip("%SystemRoot%\\system32\\svchost.exe -k netsvcs", W) == "C:\\Windows\\system32\\svchost.exe"
      and ip("%ProgramFiles%\\Z\\z.exe", W, {"ProgramFiles": "C:\\Program Files"}) == "C:\\Program Files\\Z\\z.exe")


class FakeUAC:
    """Как Elevator, только без окна Windows: задание в файле, помощник helper_main в этом же процессе."""

    def __init__(self, scope):
        self.scope, self.calls, self.decline, self.fail_delete, self.stop_now = scope, [], set(), False, False

    def __call__(self, op, args, progress=None, stop=None):
        self.calls.append(op)
        if op in self.decline:
            raise relocate.Declined("Права администратора не дали (окно Windows закрыли или нажали «Нет»): ничего не изменилось.")
        if op == "delete_old" and self.fail_delete:
            progress("delete", 0, 0, 0)
            raise relocate.RelocError("Отказано в доступе")
        d = tempfile.mkdtemp(prefix="rep-uac-test-")
        try:
            job = os.path.join(d, "job.json")
            relocate._write_json(job, {"op": op, "args": args})
            if self.stop_now:
                open(os.path.join(d, "stop"), "w").close()
            relocate.helper_main([job], scope=self.scope, linker=relocate.PosixLinker())
            pr = relocate._read_json(os.path.join(d, "progress.json"))
            if pr and progress:
                progress(pr["step"], pr["done"], pr["total"], pr["files"])
            res = relocate._read_json(os.path.join(d, "result.json")) or {}
            if res.get("cancelled"):
                raise relocate.Cancelled()
            if not res.get("ok"):
                raise relocate.RelocError(res.get("error") or "помощник не справился")
        finally:
            shutil.rmtree(d, ignore_errors=True)


uac = FakeUAC(scope)
RA = relocate.Relocator(T / "reloc_admin.json", relocate.PosixLinker(), procs=lambda p: [], free=lambda p: 10 ** 12,
                        elevate=uac)
bl_before = tree(BLENDER)
bdst = HDD / "Программы" / "Blender"
steps = []
ra = RA.start(str(BLENDER), str(bdst), "Blender", admin=True)
RA.run(ra["id"], lambda step, d, t, f: steps.append(step))
check("Program Files: copied by the program, renamed and linked by the helper (after the Windows window)",
      ra["state"] == "linked" and os.path.islink(BLENDER) and tree(BLENDER) == bl_before and uac.calls == ["link"]
      and "admin" in steps and Path(ra["old"]).is_dir(), (ra.get("error"), uac.calls))
RA.confirm(ra["id"])
check("«works»: the helper deletes the old copy", ra["state"] == "done" and not Path(ra["old"]).exists()
      and uac.calls[-1] == "delete_old" and ra["freed"] == ra["size"])
steps.clear()
RA.give_back(ra["id"], lambda step, d, t, f: steps.append(step))
check("back to the SSD: the helper copies, checks and puts the folder back; the program drops the HDD copy",
      ra["state"] == "returned" and not os.path.islink(BLENDER) and tree(BLENDER) == bl_before and not bdst.exists()
      and uac.calls[-1] == "return" and "admin" in steps, ra.get("error"))
rb2 = RA.start(str(BLENDER), str(bdst), "Blender", admin=True)
RA.run(rb2["id"])
RA.rollback(rb2["id"])
check("«doesn't work»: the helper puts the original back", rb2["state"] == "rolled_back" and uac.calls[-1] == "unlink"
      and not os.path.islink(BLENDER) and tree(BLENDER) == bl_before and not bdst.exists())

uac.decline = {"link"}
rd = RA.start(str(BLENDER), str(bdst), "Blender", admin=True)
RA.run(rd["id"])
check("Windows window closed: nothing changed, the copy removed, said why", rd["state"] == "failed"
      and "не дали" in rd["error"] and not os.path.islink(BLENDER) and not bdst.exists() and tree(BLENDER) == bl_before)
uac.decline = set()
rc = RA.start(str(BLENDER), str(bdst), "Blender", admin=True)
RA.run(rc["id"])
uac.decline = {"delete_old"}
try:
    RA.confirm(rc["id"])
    check("window closed on «works»: still waits for her, nothing deleted", False)
except relocate.RelocError:
    check("window closed on «works»: still waits for her, nothing deleted", rc["state"] == "linked" and Path(rc["old"]).is_dir())
uac.decline = set()
uac.fail_delete = True
RA.confirm(rc["id"])
check("deleting stopped halfway: the program works from the HDD, «Починить» finishes it", rc["state"] == "done"
      and rc["fix"] == "delete_old" and "Починить" in rc["error"] and rc["freed"] == 0)
uac.fail_delete = False
RA.fix(rc["id"])
check("«Починить»: the old copy deleted by the helper, space counted", rc["state"] == "done" and not rc["fix"]
      and not Path(rc["old"]).exists() and rc["freed"] == rc["size"] and uac.calls[-1] == "delete_old")
uac.stop_now = True
RA.give_back(rc["id"])
check("back to the SSD stopped in the helper: stays on the HDD, nothing left behind", rc["state"] == "done"
      and "Остановлено" in rc["error"] and os.path.islink(BLENDER) and not os.path.exists(BLENDER.parent / ("Blender" + relocate.BACK_SUFFIX + rc["id"][:6])))
uac.stop_now = False
RA.give_back(rc["id"])
check("and then back for real", rc["state"] == "returned" and tree(BLENDER) == bl_before)

# помощник проверяет сам и не верит заданию
scope_noreg = relocate.Scope(str(PROF), str(OWN), [], pf=[str(PF)], root=str(CROOT), installed=[], services=[],
                             protected=prot, windir=str(WIN))
RN = relocate.Relocator(T / "reloc_noreg.json", relocate.PosixLinker(), procs=lambda p: [], free=lambda p: 10 ** 12,
                        elevate=FakeUAC(scope_noreg))
rn = RN.start(str(BLENDER), str(bdst), "Blender", admin=True)
RN.run(rn["id"])
check("helper: not an installed program, refused by itself, nothing changed", rn["state"] == "failed"
      and "установленной программы" in rn["error"] and not os.path.islink(BLENDER) and not bdst.exists())


def helper(op, args, sc=scope):
    d = tempfile.mkdtemp(prefix="rep-uac-test-")
    job = os.path.join(d, "job.json")
    relocate._write_json(job, {"op": op, "args": args})
    code = relocate.helper_main([job], scope=sc, linker=relocate.PosixLinker())
    res = relocate._read_json(os.path.join(d, "result.json"))
    shutil.rmtree(d, ignore_errors=True)
    return code, res


victim = make_dir(PF / "Victim")
code, res = helper("delete_old", {"src": str(BLENDER), "old": str(victim), "dst": str(HDD)})
check("helper: won't delete a folder that is not the old copy of a move", code == 1 and victim.exists() and res["error"])
code, res = helper("delete_old", {"src": str(BLENDER), "old": str(BLENDER) + relocate.OLD_SUFFIX + "abc123", "dst": str(HDD)})
check("helper: won't delete while the program folder is not a link to the copy", code == 1 and "Ссылка" in res["error"])
code, res = helper("unlink", {"src": str(PROF / "AppData" / "Local" / "X"), "old": str(PROF / "AppData" / "Local" / "X.перенос-1")})
check("helper: outside Program Files it does nothing", code == 1 and "Program Files" in res["error"])
code, res = helper("link", {"src": str(OPEN), "old": str(OPEN) + relocate.OLD_SUFFIX + "abc123", "dst": str(HDD)})
check("helper: a folder others can change: refused", code == 1 and "не только администратор" in res["error"])
fake_copy = make_dir(HDD / "fake", {"app.exe": b"EVIL"})
code, res = helper("link", {"src": str(BLENDER), "old": str(BLENDER) + relocate.OLD_SUFFIX + "abc123", "dst": str(fake_copy)})
check("helper: links only to a copy that matches the program", code == 1 and "не совпадает" in res["error"]
      and not os.path.islink(BLENDER))
code, res = helper("link", {"src": str(BLENDER), "old": str(BLENDER) + relocate.OLD_SUFFIX + "abc123", "dst": str(PF / "Random")})
check("helper: the copy can't be inside Program Files", code == 1 and not os.path.islink(BLENDER))
elsewhere = make_dir(T / "elsewhere" / "App")
os.symlink(str(T / "elsewhere"), str(PF / "LinkVendor"))
scope_link = relocate.Scope(str(PROF), str(OWN), [], pf=[str(PF)], root=str(CROOT), installed=[str(PF / "LinkVendor" / "App")],
                            services=[], protected=prot, windir=str(WIN))
code, res = helper("link", {"src": str(PF / "LinkVendor" / "App"), "old": str(PF / "LinkVendor" / "App") + relocate.OLD_SUFFIX + "abc123",
                            "dst": str(HDD)}, scope_link)
check("helper: a path through a link is refused (it could lead anywhere)", code == 1 and "через ссылку" in res["error"]
      and elsewhere.is_dir())
os.unlink(PF / "LinkVendor")
got = []
d = tempfile.mkdtemp()
relocate._write_json(os.path.join(d, "job.json"), {"op": "drop_back", "args": {"src": str(BLENDER),
                                                                              "back": str(BLENDER) + relocate.BACK_SUFFIX + "zz"}})
code = relocate.helper_main([os.path.join(d, "job.json")], scope=scope, linker=relocate.PosixLinker(), send=got.append)
check("helper: the result goes through the channel, files beside the job are not written", code == 0 and got[-1]["result"]
      and got[-1]["ok"] and not os.path.exists(os.path.join(d, "result.json")))
shutil.rmtree(d, ignore_errors=True)
msgs, rest = relocate.split_lines(b'{"step": "copy", "done": 5}\n{"result": true, "ok"')
msgs2, rest2 = relocate.split_lines(rest + b': true}\nnot json\n')
check("messages over the channel: one JSON per line, halves are joined", msgs == [{"step": "copy", "done": 5}]
      and msgs2 == [{"result": True, "ok": True}] and rest2 == b"")
check("the channel name is checked", relocate.PIPE_RE.fullmatch("\\\\.\\pipe\\repetitor-uac-" + "0f" * 16)
      and not relocate.PIPE_RE.fullmatch("C:\\Windows\\System32\\x.dll"))
code, res = helper("format_c", {"src": str(BLENDER)})
check("helper: unknown actions refused", code == 1 and "Неизвестное" in res["error"])
d = tempfile.mkdtemp()
(Path(d) / "job.json").write_text("{broken", "utf-8")
check("helper: a broken job is an error, not a crash", relocate.helper_main([str(Path(d) / "job.json")], scope=scope) == 1)
shutil.rmtree(d, ignore_errors=True)
try:
    relocate.Elevator("relohelper.py")("link", {"src": "a", "old": "b", "dst": "c"})
    check("outside Windows there are no admin rights", False)
except relocate.RelocError:
    check("outside Windows there are no admin rights", True)

# после сбоя у переноса с правами администратора окно Windows само не появляется: «Починить»
RF = relocate.Relocator(T / "reloc_fix.json", relocate.PosixLinker(), procs=lambda p: [], free=lambda p: 10 ** 12,
                        elevate=uac)
bold = str(BLENDER) + relocate.OLD_SUFFIX + "f1"


def admin_fake(state, **kw):
    r = {"id": "a" + state, "title": "Blender", "kind": "program", "src": str(BLENDER), "dst": str(bdst), "old": bold,
         "state": state, "created": 1, "size": 9, "admin": True}
    r.update(kw)
    RF.records.append(r)
    return r


def moved_state():
    os.rename(BLENDER, bold)
    shutil.copytree(bold, bdst)
    os.symlink(str(bdst), str(BLENDER))


moved_state()
uac.calls.clear()
a1 = admin_fake("deleting")
notes = RF.recover()
check("crash while deleting (Program Files): no window by itself, «Починить» left", a1["state"] == "done"
      and a1["fix"] == "delete_old" and not uac.calls and notes and "права администратора" in notes[0])
RF.fix(a1["id"])
check("«Починить» finishes the deletion", a1["state"] == "done" and not a1["fix"] and not os.path.exists(bold)
      and a1["freed"] == 9)
RF.records.clear()
os.unlink(BLENDER)
shutil.copytree(bdst, bold)
shutil.rmtree(bdst)
shutil.copytree(bold, bdst)
a2 = admin_fake("linking")
RF.recover()
check("crash between rename and link: the program folder is missing, «Починить» brings it back",
      a2["state"] == "repair" and a2["fix"] == "unlink" and not BLENDER.exists() and not bdst.exists())
RF.fix(a2["id"])
check("«Починить» puts the folder back", a2["state"] == "failed" and BLENDER.is_dir() and not os.path.islink(BLENDER)
      and tree(BLENDER) == bl_before and not os.path.exists(bold))
RF.records.clear()
moved_state()
os.rename(bold, str(bold) + "-gone")  # для простоты: старая копия уже удалена
shutil.rmtree(str(bold) + "-gone")
bback = str(BLENDER) + relocate.BACK_SUFFIX + "b1"
shutil.copytree(bdst, bback)
a3 = admin_fake("returning", back=bback)
RF.recover()
check("crash while copying back: stays on the HDD, the half copy waits for «Починить»", a3["state"] == "done"
      and a3["fix"] == "drop_back" and os.path.islink(BLENDER))
RF.fix(a3["id"])
check("«Починить» removes the half copy", not os.path.exists(bback) and a3["state"] == "done" and not a3["fix"])
RF.records.clear()
shutil.copytree(bdst, bback)
os.unlink(BLENDER)
a4 = admin_fake("swapping", back=bback)
RF.recover()
check("crash while swapping back: the program folder is missing, «Починить» finishes", a4["state"] == "repair"
      and a4["fix"] == "swap_finish")
RF.fix(a4["id"])
check("«Починить» puts the checked copy in place and drops the HDD copy", a4["state"] == "returned" and BLENDER.is_dir()
      and not os.path.islink(BLENDER) and tree(BLENDER) == bl_before and not bdst.exists())
RF.records.clear()
moved_state()
a5 = admin_fake("unlinking")
n5 = RF.recover()
check("crash while rolling back (Program Files): nothing changed, she can press it again", a5["state"] == "linked"
      and os.path.islink(BLENDER) and n5 and "ещё раз" in n5[0])
RF.rollback(a5["id"])
check("and the rollback works", a5["state"] == "rolled_back" and tree(BLENDER) == bl_before)

# снова на SSD, программы нет, HDD не подключён
RS = relocate.Relocator(T / "reloc_stale.json", relocate.PosixLinker(), procs=lambda p: [], free=lambda p: 10 ** 12)
src = make_app("Krita") if not (PROF / "AppData" / "Local" / "Krita").exists() else PROF / "AppData" / "Local" / "Krita"
kdst = HDD / "Программы" / "Krita"
rs = RS.start(str(src), str(kdst), "Krita")
RS.run(rs["id"])
RS.confirm(rs["id"])
notes, issues = RS.audit()
check("audit: a moved program in place says nothing", rs["state"] == "done" and not notes and not issues)
os.rename(kdst, str(kdst) + "-unplugged")
notes, issues = RS.audit()
check("HDD folder missing: a warning, the record stays", rs["state"] == "done" and rs["id"] in issues and not notes)
os.rename(str(kdst) + "-unplugged", kdst)
os.unlink(src)
make_dir(src)  # программа обновилась и создала папку заново
notes, issues = RS.audit()
check("the program made its folder again on the SSD: «снова на SSD», the HDD copy is not needed",
      rs["state"] == "stale" and rs["stale"] == "ssd" and notes and "снова на SSD" in notes[0] and rs["freed"] == 0)
rs2 = RS.start(str(src), str(HDD / "Программы" / "Krita (2)"), "Krita")
check("it can be moved again", rs2["state"] == "planned")
RS.records.remove(rs2)
check("a stale record can be cleared from the list", RS.forget(rs["id"]))
rs3 = RS.start(str(src), str(HDD / "Программы" / "Krita3"), "Krita")
RS.run(rs3["id"])
RS.confirm(rs3["id"])
os.unlink(src)
notes, _ = RS.audit()
check("the program folder is gone: said so", rs3["state"] == "stale" and rs3["stale"] == "gone" and notes)

# 1С
onec_dir = make_dir(PROF / "AppData" / "Local" / "Bases", {"base/1Cv8.1CD": b"1C", "x.txt": b"x"})
chk = R.check(str(onec_dir), str(HDD / "Bases"))
check("a folder with 1C files: never moved", not chk["ok"] and "1С" in chk["reason"])
check("1C platform folder names", relocate.one_c_name("C:\\Program Files\\1cv8\\8.3") and relocate.one_c_name("/x/1C/y")
      and not relocate.one_c_name("/x/Blender"))
check("1C extensions the same as in the cleanup module",
      relocate.ONE_C_EXT == __import__("safety").ONE_C_EXT and relocate.ONE_C_NAMES == __import__("safety").ONE_C_NAMES)

shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
