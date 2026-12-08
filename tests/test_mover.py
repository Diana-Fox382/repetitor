"""Переселение на HDD (этап 4): разбор файлов Steam (libraryfolders.vdf, appmanifest, localconfig),
Epic, UserAssist, путей служб; сборка списка (размеры, дубликаты, последний запуск, службы и
драйверы, античит, что уже на HDD); итог по программе (самый осторожный вердикт, служба или
драйвер: всегда «не трогать», способ по источнику); пачки, подстраховщик и его отказ; ComfyUI."""
import json
import os
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import advisor  # noqa: E402
import core  # noqa: E402
import mover  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    if not cond:
        fails += 1


T = Path(tempfile.gettempdir()) / "rep_mover_test"
shutil.rmtree(T, ignore_errors=True)
T.mkdir()

# ---------------------------------------------------------------- форматы
vdf = mover.parse_vdf('''"libraryfolders"
{
	"0"	{ "path"	"C:\\\\Program Files (x86)\\\\Steam" "apps" { "570" "123" } }
	"1"	{ "path"	"D:\\\\SteamLibrary" }
}''')
check("vdf: nested blocks and escaped backslashes", vdf["libraryfolders"]["1"]["path"] == "D:\\SteamLibrary"
      and vdf["libraryfolders"]["0"]["apps"]["570"] == "123")
check("rot13", mover.rot13("P:\\Cebtenz Svyrf\\Xevgn\\xevgn.rkr") == "C:\\Program Files\\Krita\\krita.exe")
env = {"ProgramFiles": "C:\\Program Files", "ProgramFiles(x86)": "C:\\Program Files (x86)", "SystemRoot": "C:\\Windows",
       "ProgramW6432": "C:\\Program Files"}
check("UserAssist: known folder GUID", mover.userassist_path("{6D809377-6AF0-444B-8957-A3773F02200E}\\Krita\\krita.exe", env)
      == "C:\\Program Files\\Krita\\krita.exe")
check("UserAssist: plain path and unknown GUID", mover.userassist_path("D:\\Games\\g.exe", env) == "D:\\Games\\g.exe"
      and mover.userassist_path("{00000000-0000-0000-0000-000000000000}\\x.exe", env) == ""
      and mover.userassist_path("Microsoft.Windows.Explorer", env) == "")
t = 1_700_000_000
data = bytearray(72)
struct.pack_into("<Q", data, 60, int(t * 10_000_000) + 116444736000000000)
check("UserAssist: last run from the record", abs(mover.parse_userassist_value(bytes(data)) - t) < 1
      and mover.parse_userassist_value(b"\0" * 16) == 0)
check("service paths", mover.service_path('"C:\\Program Files\\NVIDIA\\nv.exe" -k') == "C:\\Program Files\\NVIDIA\\nv.exe"
      and mover.service_path("C:\\Program Files\\Razer\\svc.exe /run").endswith("svc.exe")
      and mover.service_path("\\SystemRoot\\System32\\drivers\\x.sys").lower().endswith("system32\\drivers\\x.sys")
      and mover.service_path("") == "")

# ---------------------------------------------------------------- Steam и Epic на диске
st = T / "Steam"
lib2 = T / "Lib2"
for d in (st / "steamapps" / "common" / "Dota", lib2 / "steamapps" / "common" / "Witcher", st / "userdata" / "42" / "config"):
    d.mkdir(parents=True)
(st / "steamapps" / "libraryfolders.vdf").write_text('"libraryfolders" { "0" { "path" "%s" } "1" { "path" "%s" } }'
                                                     % (str(st).replace("\\", "\\\\"), str(lib2).replace("\\", "\\\\")), "utf-8")
(st / "steamapps" / "appmanifest_570.acf").write_text('"AppState" { "appid" "570" "name" "Dota 2" "installdir" "Dota" '
                                                      '"SizeOnDisk" "40000000000" "LastPlayed" "1700000000" }', "utf-8")
(st / "steamapps" / "appmanifest_228980.acf").write_text('"AppState" { "appid" "228980" "name" "Steamworks Common" }', "utf-8")
(lib2 / "steamapps" / "appmanifest_292030.acf").write_text('"AppState" { "appid" "292030" "name" "The Witcher 3" '
                                                           '"installdir" "Witcher" "SizeOnDisk" "50000000000" }', "utf-8")
(st / "userdata" / "42" / "config" / "localconfig.vdf").write_text(
    '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { "292030" { "LastPlayed" "1600000000" } } } } } }', "utf-8")
games = {g["name"]: g for g in mover.steam_games(str(st))}
check("Steam: all libraries, redistributables skipped", set(games) == {"Dota 2", "The Witcher 3"})
check("Steam: size and last played (manifest, then localconfig)", games["Dota 2"]["size"] == 40_000_000_000
      and games["Dota 2"]["last_used"] == 1_700_000_000 and games["The Witcher 3"]["last_used"] == 1_600_000_000
      and games["The Witcher 3"]["location"].endswith("Witcher"))
ep = T / "ProgramData" / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
ep.mkdir(parents=True)
(ep / "a.item").write_text(json.dumps({"DisplayName": "Fortnite", "InstallLocation": "C:\\Epic\\Fortnite",
                                       "InstallSize": 30_000_000_000}), "utf-8")
(ep / "bad.item").write_text("{", "utf-8")
eg = mover.epic_games({"ProgramData": str(T / "ProgramData")})
check("Epic: manifests read, broken skipped", len(eg) == 1 and eg[0]["size"] == 30_000_000_000)

# ---------------------------------------------------------------- сборка
prog = T / "C" / "Program Files"
for d in ("Blender", "Blender\\sub".replace("\\", os.sep), "NVIDIA", "OldGame", "Krita"):
    (prog / d).mkdir(parents=True, exist_ok=True)
(prog / "Blender" / "b.bin").write_bytes(b"x" * 5000)
(prog / "Blender" / "sub" / "c.bin").write_bytes(b"x" * 3000)
(prog / "OldGame" / "EasyAntiCheat").mkdir()
items = [
    {"kind": "program", "name": "Blender", "publisher": "Blender", "location": str(prog / "Blender"), "est_size": 1},
    {"kind": "program", "name": "Blender", "publisher": "Blender", "location": str(prog / "Blender")},  # дубликат
    {"kind": "program", "name": "NVIDIA App", "publisher": "NVIDIA", "location": str(prog / "NVIDIA")},
    {"kind": "program", "name": "Old Game", "publisher": "X", "location": str(prog / "OldGame")},
    {"kind": "program", "name": "Krita", "publisher": "KDE", "location": str(prog / "Krita")},
    {"kind": "program", "name": "Ghost", "publisher": "", "location": ""},
    {"kind": "steam", "name": "Witcher", "location": "D:\\SteamLibrary\\steamapps\\common\\Witcher", "size": 5 * 1024 ** 3,
     "last_used": 1.0},
]
svc = [{"name": "NVIDIA Display", "kind": "service", "path": str(prog / "NVIDIA" / "nvsvc.exe")},
       {"name": "nvlddmkm", "kind": "driver", "path": str(prog / "NVIDIA" / "nv.sys")}]
ua = {os.path.normcase(str(prog / "Krita" / "krita.exe")): 1_750_000_000.0}
drive = mover.drive_of(str(prog))
ds = [{"letter": drive or "C:", "kind": "SSD", "free": 10, "total": 100}, {"letter": "D:", "kind": "HDD", "free": 900, "total": 1000}]
data = mover.finish(items, ds, {d["letter"]: d["kind"] for d in ds}, svc, ua)
by = {it["name"]: it for it in data["items"]}
check("duplicates merged", len(data["items"]) == 6)
check("size counted by the folder", by["Blender"]["size"] == 8000)
check("services and drivers tied by folder", by["NVIDIA App"]["services"] == ["NVIDIA Display"]
      and by["NVIDIA App"]["drivers"] == ["nvlddmkm"] and not by["Blender"]["services"])
check("last run from UserAssist; none means 0 («неизвестно»)", by["Krita"]["last_used"] == 1_750_000_000
      and by["Blender"]["last_used"] == 0 and mover.fmt_date(0) == "неизвестно")
check("anti-cheat noticed", by["Old Game"]["anticheat"] and not by["Blender"]["anticheat"])
check("disk type: on HDD it is not a candidate", by["Witcher"]["media"] == "HDD"
      and "Witcher" not in [c["name"] for c in mover.candidates(data["items"])] and data["has_hdd"])
fm = mover.for_model(by["NVIDIA App"])
check("for the model: services listed, empty fields dropped", fm["services"] == ["NVIDIA Display"] and "anticheat" not in fm
      and fm["last_used"] == "неизвестно")
check("default target: the freest HDD", mover.default_target(ds) == "D:\\Программы" and mover.default_target(ds[:1]) == "")

# ---------------------------------------------------------------- итог
it_svc = by["NVIDIA App"]
m = mover.merge(it_svc, {"verdict": "move_hdd", "method": "junction", "risk": "low", "reason": "r"}, None, False, False)
check("service or driver: always «don't touch»", m["verdict"] == "dont_touch" and m["method"] == "none" and m["notes"]
      and m["freed"] == 0)
blender = by["Blender"]
m = mover.merge(blender, {"verdict": "move_hdd", "method": "steam_move", "risk": "low", "reason": "r"},
                {"verdict": "move_hdd", "reason": ""}, True, False)
check("ordinary program: method fixed to reinstall, space counted", m["verdict"] == "move_hdd" and m["method"] == "reinstall"
      and m["freed"] == 8000)
m = mover.merge(blender, {"verdict": "move_hdd", "method": "reinstall", "risk": "low", "reason": "r"},
                {"verdict": "keep_ssd", "reason": "часто нужен"}, True, False)
check("guard more cautious: its verdict wins", m["verdict"] == "keep_ssd" and m["freed"] == 0 and m["guard"]["reason"])
m = mover.merge(blender, {"verdict": "keep_ssd", "method": "none", "risk": "low", "reason": "r"},
                {"verdict": "move_hdd", "reason": ""}, True, False)
check("guard bolder: the advisor's caution stays", m["verdict"] == "keep_ssd")
m = mover.merge(blender, {"verdict": "move_hdd", "method": "reinstall", "risk": "low", "reason": "r"}, None, True, True)
check("guard failed: nothing to move", m["verdict"] == "keep_ssd" and m["notes"])
check("method by source", mover.fixed_method({"kind": "steam"}, "reinstall") == "steam_move"
      and mover.fixed_method({"kind": "store"}, "none") == "store_move" and mover.fixed_method({"kind": "epic"}, "") == "epic_move"
      and mover.fixed_method({"kind": "comfyui"}, "") == "comfy_models")
m = mover.merge(by["Old Game"], {"verdict": "move_hdd", "method": "junction", "risk": "low", "reason": "r"}, None, False, False)
check("anti-cheat: no junction, reinstall instead", m["method"] == "reinstall")
check("nothing from the advisor: keep on SSD", mover.merge(blender, None, None, False, False)["verdict"] == "keep_ssd")

# ---------------------------------------------------------------- пачки с поддельной моделью
calls = []
plan = []


def fake_ask(cfg_, system, turns, on_delta=None, should_stop=None, on_retry=None, pin=None, usage=None):
    calls.append((system, turns[0].text))
    if usage is not None:
        usage.update({"in": 10, "out": 5})
    answer = plan.pop(0)(turns[0].text)
    if isinstance(answer, Exception):
        raise answer
    if on_delta:
        on_delta(answer)
    return answer, False


core.ask = fake_ask
many = [{"id": str(i), "name": f"P{i}", "kind": "program", "size": 1, "location": f"C:\\P{i}", "services": [], "drivers": []}
        for i in range(mover.BATCH + 5)]


def ids_in(text):
    return [x["id"] for x in json.loads(text.split("Программы:\n", 1)[1].split("\n\nМнение", 1)[0])]


adv_ans = lambda text: json.dumps({"items": [{"id": i, "verdict": "move_hdd", "method": "reinstall", "risk": "low",
                                              "reason": "редкая"} for i in ids_in(text)]})
grd_ans = lambda text: json.dumps({"items": [{"id": i, "verdict": "keep_ssd" if i == "3" else "move_hdd", "reason": "нужна"}
                                             for i in ids_in(text)]})
plan[:] = [adv_ans, grd_ans, adv_ans, lambda t: "не JSON", lambda t: "опять"]
prompts = {"mover": "MV", "mover_guard": "MG"}
cfg = dict(core.DEFAULTS) | {"base_url": "x", "api_key": "k", "model": "m", "_disks": [{"letter": "D:", "kind": "HDD"}],
                             "_target": "D:\\Программы"}
res = mover.advise(cfg, prompts, many)
r = res["results"]
check("two batches, each checked by the guard", [c[0] for c in calls] == ["MV", "MG", "MV", "MG", "MG"]
      and len(ids_in(calls[0][1])) == mover.BATCH, str([c[0] for c in calls]))
check("disks and target go with the list", "D:\\\\Программы" in calls[0][1] or "D:\\Программы" in calls[0][1])
check("first batch: guard objection respected", r["3"]["verdict"] == "keep_ssd" and r["0"]["verdict"] == "move_hdd")
check("second batch: guard failed, so nothing moves and it is said", r[str(mover.BATCH + 1)]["verdict"] == "keep_ssd"
      and any("подстраховщик ответил не по формату" in e for e in res["errors"]), str(res["errors"]))
check("usage counted by role", len(res["usage"]["advisor"]) == 2 and len(res["usage"]["guard"]) == 3)
calls.clear()
plan[:] = [lambda t: json.dumps({"items": [{"id": "0", "verdict": "keep_ssd", "method": "none", "risk": "low", "reason": "x"}]})]
res = mover.advise(cfg | {"guard_mode": "risky"}, prompts, many[:2])
check("risky: nothing bold, no guard; a skipped item stays on SSD", len(calls) == 1 and res["results"]["1"]["verdict"] == "keep_ssd"
      and res["results"]["1"]["reason"].startswith("Советчик"))

# ошибки: таймаут одной части не роняет остальные, ключ советчика останавливает, ключ подстраховщика выключает его
AUTH = core.ApiError("Ошибка 401. Ключ не подошёл. Проверь его в настройках. 无效的令牌")
SLOW = core.ApiError("Сервер слишком долго не отвечает. Попробуй ещё раз.")
seen_progress = []
calls.clear()
plan[:] = [lambda t: SLOW, adv_ans, grd_ans]
res = mover.advise(cfg, prompts, many, progress=seen_progress.append)
check("a slow part is skipped with a reason, the next part goes on", [c[0] for c in calls] == ["MV", "MV", "MG"]
      and res["results"][str(mover.BATCH)]["verdict"] == "move_hdd" and res["results"]["0"]["verdict"] == "keep_ssd"
      and any(e.startswith("Часть 1: Советчик (модель m): Сервер слишком долго") for e in res["errors"]), str(res["errors"]))
check("progress shows the answer is being written", any("уже" in p_ and "знаков" in p_ for p_ in seen_progress), str(seen_progress[:5]))
calls.clear()
plan[:] = [lambda t: AUTH]
try:
    mover.advise(cfg, prompts, many)
    check("advisor key rejected: the run stops", False)
except core.ApiError as e:
    check("advisor key rejected: the run stops at once, the error says whose key", len(calls) == 1
          and str(e).startswith("Советчик (модель m): Ошибка 401"), str(e))
calls.clear()
plan[:] = [adv_ans, lambda t: AUTH, adv_ans]
res = mover.advise(cfg, prompts, many)
check("guard key rejected: the guard is not asked again, nothing is suggested to move",
      [c[0] for c in calls] == ["MV", "MG", "MV"] and all(x["verdict"] == "keep_ssd" for x in res["results"].values())
      and any(e.startswith("Подстраховщик (модель m): Ошибка 401") and "переносить ничего не советую" in e
              for e in res["errors"]), str([c[0] for c in calls]) + str(res["errors"]))

# ---------------------------------------------------------------- диски: SSD или HDD
check("seek penalty decides: spinning is HDD, none is SSD", mover.classify(True, "SATA", "Kingston SNV3S1000G") == "HDD"
      and mover.classify(False, "SATA", "WDC WD40EZAX") == "SSD")
check("no penalty answer: NVMe bus or the model name", mover.classify(None, "NVMe", "") == "SSD"
      and mover.classify(None, "SATA", "WDC WD40EZAX-00C8UB0") == "HDD" and mover.classify(None, "", "WD30EFRX") == "HDD"
      and mover.classify(None, "USB", "Kingston SNV3S1000G") == "SSD" and mover.classify(None, "SATA", "ADATA SX6000LNP") == "SSD"
      and mover.classify(None, "USB", "Generic Mass Storage") == "?")
check("a volume over several disks: any HDD makes it HDD", mover.combine(["SSD", "HDD"]) == "HDD"
      and mover.combine(["SSD", "SSD"]) == "SSD" and mover.combine(["SSD", "?"]) == "?" and mover.combine([]) == "?")
ext = struct.pack("<I4x", 2) + struct.pack("<I4xqq", 3, 1048576, 10 ** 12) + struct.pack("<I4xqq", 1, 0, 10 ** 11)
check("volume extents: disk numbers", mover.parse_extents(ext) == [3, 1] and mover.parse_extents(b"") == []
      and mover.parse_extents(struct.pack("<I4x", 5) + struct.pack("<I4xqq", 2, 0, 1)) == [2])
desc = bytearray(1024)
struct.pack_into("<IIBBBBIIIIII", desc, 0, 1, 200, 0, 0, 0, 1, 100, 120, 0, 0, 11, 0)
desc[100:104] = b"WDC\0"
desc[120:132] = b"WD40EZAX-00\0"
check("device descriptor: bus and model", mover.parse_device(bytes(desc)) == ("SATA", "WDC WD40EZAX-00"))
struct.pack_into("<IIBBBBIIIIII", desc, 0, 1, 200, 0, 0, 0, 1, 0, 120, 0, 0, 17, 0)
desc[120:140] = b"KINGSTON SNV3S1000G\0"
check("device descriptor: NVMe without a vendor", mover.parse_device(bytes(desc)) == ("NVMe", "KINGSTON SNV3S1000G"))
check("seek penalty descriptor", mover.parse_penalty(struct.pack("<IIB3x", 12, 12, 1)) is True
      and mover.parse_penalty(struct.pack("<IIB3x", 12, 12, 0)) is False and mover.parse_penalty(None) is None)
check("PowerShell answer: spindle speed, media type, model", mover.ps_kind({"media": "Unspecified", "spindle": "7200"}) == "HDD"
      and mover.ps_kind({"media": "SSD", "spindle": "0"}) == "SSD" and mover.ps_kind({"media": "HDD"}) == "HDD"
      and mover.ps_kind({"media": "Unspecified", "spindle": "4294967295", "model": "WDC WD30EFRX"}) == "HDD")
data2 = {"disks": [{"letter": "C:", "kind": "SSD"}, {"letter": "D:", "kind": "SSD"}],
         "items": [{"drive": "D:", "media": "SSD"}, {"drive": "C:", "media": "SSD"}, {"drive": "", "media": "?"}]}
mover.apply_kinds(data2, {"d:": "HDD", "E:": "HDD", "C:": "flash"})
check("hand fix: the disk and its programs become HDD", [d["kind"] for d in data2["disks"]] == ["SSD", "HDD"]
      and data2["disks"][1]["manual"] and data2["disks"][1]["auto"] == "SSD" and not data2["disks"][0]["manual"]
      and [i["media"] for i in data2["items"]] == ["HDD", "SSD", "?"] and data2["has_hdd"])
mover.apply_kinds(data2, {})
check("hand fix removed: back to what was found", [d["kind"] for d in data2["disks"]] == ["SSD", "SSD"]
      and not data2["has_hdd"] and data2["items"][0]["media"] == "SSD")

# порядок способов: прямой вопрос Windows, для «?» PowerShell, без ответа хотя бы буквы
import collections  # noqa: E402
Usage = collections.namedtuple("Usage", "total used free")
saved = (mover.IS_WINDOWS, mover.disks_native, mover.disks_ps, mover.shutil.disk_usage)
mover.IS_WINDOWS = True
mover.shutil.disk_usage = lambda root: Usage(100, 60, 40)
mover.disks_native = lambda: [{"letter": "C:", "kind": "SSD", "model": "ADATA SX6000LNP", "bus": "NVMe", "disks": [0]},
                              {"letter": "D:", "kind": "?", "model": "", "bus": "RAID", "disks": [2]}]
mover.disks_ps = lambda: [{"letter": "D:", "kind": "HDD", "model": "WDC WD40EZAX", "bus": "SATA", "disks": []}]
dd = mover.disks()
check("disks: the direct way first, PowerShell only for the unknown one",
      [(d["letter"], d["kind"], d["model"], d["free"]) for d in dd] == [("C:", "SSD", "ADATA SX6000LNP", 40),
                                                                         ("D:", "HDD", "WDC WD40EZAX", 40)], str(dd))


def broken():
    raise OSError("no ioctl")


mover.disks_native = broken
check("disks: the direct way broken, PowerShell answers", [d["kind"] for d in mover.disks()] == ["HDD"])
mover.disks_ps = lambda: []
check("disks: nothing answers, nothing invented", mover.disks() == [])
mover.IS_WINDOWS, mover.disks_native, mover.disks_ps, mover.shutil.disk_usage = saved

# ---------------------------------------------------------------- размеры и приложения Store
check("a folder that cannot be opened has no size, not zero", mover.tree_size(str(T / "нет такой"), time.monotonic() + 5)
      == mover.NO_SIZE)
st_items = [{"kind": "store", "name": "WindowsStore", "publisher": "Microsoft", "location": "", "size": 30 * 1024 ** 2},
            {"kind": "store", "name": "HEIFImageExtension", "publisher": "Microsoft", "location": ""},
            {"kind": "store", "name": "SunriseBaseGame", "publisher": "Microsoft", "location": "", "size": 60 * 1024 ** 3},
            {"kind": "store", "name": "Spotify", "publisher": "SpotifyAB", "location": "", "size": 300 * 1024 ** 2}]
st_data = mover.finish([dict(x) for x in st_items], [], {}, [], {})
check("Store: small system apps of Microsoft dropped, big games and others kept",
      [i["name"] for i in st_data["items"]] == ["SunriseBaseGame", "Spotify"] and [i["id"] for i in st_data["items"]] == ["0", "1"])

# ---------------------------------------------------------------- мелкие программы и неверная папка
check("small programs: the easy way is allowed", mover.fixed_method({"kind": "program"}, "update_to_hdd") == "update_to_hdd")
m = mover.merge({"id": "9", "kind": "program", "size": 20 * 1024 ** 2, "services": [], "drivers": []},
                {"verdict": "move_hdd", "method": "update_to_hdd", "risk": "low", "reason": "редко"}, None, False, False)
check("a small program can go to HDD, its space counted", m["verdict"] == "move_hdd" and m["method"] == "update_to_hdd"
      and m["freed"] == 20 * 1024 ** 2)
check("installer cache is not a program folder", mover.cache_place(r"C:\ProgramData\Package Cache\{f372a8dc}")
      and mover.cache_place(r"C:\Windows\Installer\{x}") and not mover.cache_place(r"C:\Program Files\WinRAR"))
tiny = T / "tiny"
tiny.mkdir()
(tiny / "a.exe").write_bytes(b"x" * 1000)
fd = mover.finish([{"kind": "program", "name": "ABBYY", "location": str(tiny), "est_size": 900 * 1024 ** 2},
                   {"kind": "program", "name": "Same", "location": str(tiny / "."), "est_size": 1500}], [], {}, [], {})
check("folder far smaller than the installer says: the installer's size is used",
      fd["items"][0]["size"] == 900 * 1024 ** 2, str(fd["items"][0]["size"]))
ROOTP = Path(__file__).resolve().parents[1]
mp, gp = (ROOTP / "mover_prompt.txt").read_text("utf-8"), (ROOTP / "mover_guard_prompt.txt").read_text("utf-8")
check("prompts: small size is no reason to keep on SSD", "почти нет смысла" not in mp and "НЕ причина" in mp
      and "update_to_hdd" in mp and "не причина возражать" in gp and "—" not in mp + gp)

# ---------------------------------------------------------------- дата запуска: BAM и папки настроек
devmap = {"\\device\\harddiskvolume3": "C:", "\\device\\harddiskvolume12": "D:"}
check("device path to a letter, longest volume first", mover.device_path("\\Device\\HarddiskVolume12\\Games\\g.exe", devmap)
      == "D:\\Games\\g.exe" and mover.device_path("\\Device\\HarddiskVolume1\\x.exe", devmap) == "")
ft = lambda t: struct.pack("<Q", int(t * 10_000_000) + 116444736000000000) + b"\0" * 16
bam = mover.parse_bam([("\\Device\\HarddiskVolume3\\Program Files\\Adobe\\Acrobat DC\\Acrobat.exe", ft(1_760_000_000)),
                       ("Version", 1), ("SequenceNumber", b"\x01\x00\x00\x00\x00\x00\x00\x00"),
                       ("Microsoft.Windows.Explorer", ft(1_700_000_000))], devmap)
check("BAM: only .exe paths with their time", list(bam) == [os.path.normcase("C:\\Program Files\\Adobe\\Acrobat DC\\Acrobat.exe")]
      and abs(list(bam.values())[0] - 1_760_000_000) < 1)
check("distinctive words of a name", mover.name_words("Adobe Animate 2019", "Adobe Inc.") == ["animate"]
      and mover.name_words("Krita (x64) 5.3.1 (git 9069dbc)", "Krita Foundation") == []
      and mover.name_words("Adobe Acrobat (64-bit)", "Adobe") == ["acrobat"]
      and mover.name_words("Clip Studio Paint 4.0.3", "CELSYS") == ["clip", "paint"])
env2 = {"APPDATA": str(T / "Roaming"), "LOCALAPPDATA": str(T / "Local")}
(T / "Roaming" / "Adobe" / "Animate" / "2019").mkdir(parents=True)
(T / "Roaming" / "Adobe" / "Acrobat" / "DC").mkdir(parents=True)
(T / "Local" / "Temp" / "animate").mkdir(parents=True)
recent = T / "Roaming" / "Adobe" / "Animate" / "2019" / "prefs.xml"
recent.write_text("x")
os.utime(recent, (1_765_000_000, 1_765_000_000))
for d in (T / "Roaming" / "Adobe" / "Animate" / "2019", T / "Roaming" / "Adobe" / "Animate"):
    os.utime(d, (1_700_000_000, 1_700_000_000))
old = T / "Roaming" / "Adobe" / "Acrobat" / "DC" / "a.dat"
old.write_text("x")
os.utime(old, (1_600_000_000, 1_600_000_000))
for d in (T / "Roaming" / "Adobe" / "Acrobat" / "DC", T / "Roaming" / "Adobe" / "Acrobat", T / "Roaming" / "Adobe"):
    os.utime(d, (1_600_000_000, 1_600_000_000))
folders = mover.data_folders(env2)
check("settings folders: two levels, temp skipped", any(p_.endswith("Animate") for _, p_ in folders)
      and not any("Temp" in p_ for _, p_ in folders))
anim = {"kind": "program", "name": "Adobe Animate 2019", "publisher": "Adobe Inc.", "location": ""}
check("approximate last run from the program's settings folder", abs(mover.approx_last_used(anim, folders) - 1_765_000_000) < 2)
check("no match by the publisher alone", mover.approx_last_used({"kind": "program", "name": "Adobe Bridge", "publisher": "Adobe"},
                                                                folders) == 0)
fin = mover.finish([dict(anim), {"kind": "program", "name": "Acrobat Reader", "publisher": "Adobe", "location": str(T / "C" / "Program Files" / "Krita")}],
                   [], {}, [], {os.path.normcase(str(T / "C" / "Program Files" / "Krita" / "r.exe")): 1_766_000_000.0}, folders=folders)
a_, b_ = fin["items"]
check("exact date from Windows wins, approximate only without it", a_["last_src"] == "approx" and b_["last_src"] == "windows"
      and b_["last_used"] == 1_766_000_000.0)
check("approximate date is marked for her and for the model", mover.last_text(a_).startswith("≈ ")
      and "примерно" in mover.for_model(a_)["last_used"] and "примерно" not in mover.for_model(b_)["last_used"]
      and mover.last_text({"last_used": 0}) == "неизвестно")
# ---------------------------------------------------------------- её отметки
check("pin key: source and name", mover.pin_key({"kind": "program", "name": " Adobe Animate 2019 "}) == "program:adobe animate 2019")
pk = mover.pinned({"kind": "program", "size": 5 * 1024 ** 3, "services": [], "drivers": []}, "keep_ssd")
check("pinned to SSD: her word, nothing freed", pk["verdict"] == "keep_ssd" and pk["pinned"] == "keep_ssd"
      and pk["freed"] == 0 and "Ты отметила сама" in pk["reason"])
pm = mover.pinned({"kind": "steam", "size": 9, "services": [], "drivers": []}, "move_hdd")
check("pinned to HDD: method by source, space counted", pm["verdict"] == "move_hdd" and pm["method"] == "steam_move" and pm["freed"] == 9)
ps_ = mover.pinned({"kind": "program", "size": 9, "services": ["X"], "drivers": []}, "move_hdd")
check("pinned to HDD with a service: still «don't touch»", ps_["verdict"] == "dont_touch")
mp2 = (Path(__file__).resolve().parents[1] / "mover_prompt.txt").read_text("utf-8")
check("prompt: work tools with an unknown date stay on SSD, old versions are kept on purpose",
      "при неизвестной дате запуска keep_ssd" in mp2 and "старые версии часто держат нарочно" in mp2 and "—" not in mp2)

# ---------------------------------------------------------------- папки пользователя, кэши, гибернация
prof = T / "prof"
for d in ("Downloads", "OneDrive/Документы", ".cache/huggingface/hub", "AppData/Local/pip/Cache", "AppData/Local/npm-cache",
          "sys/pinokio/cache"):
    (prof / d).mkdir(parents=True, exist_ok=True)
(prof / "Downloads" / "big.iso").write_bytes(b"x" * 3000)
(prof / ".cache" / "huggingface" / "hub" / "model.bin").write_bytes(b"x" * 9000)
(prof / "AppData" / "Local" / "pip" / "Cache" / "w.whl").write_bytes(b"x" * 10)
(prof / "sys" / "hiberfil.sys").write_bytes(b"x" * 777)
envx = {"USERPROFILE": str(prof), "LOCALAPPDATA": str(prof / "AppData" / "Local"), "APPDATA": str(prof / "AppData" / "Roaming"),
        "SystemDrive": str(prof / "sys")}
knownx = {"downloads": str(prof / "Downloads"), "documents": str(prof / "OneDrive" / "Документы"), "videos": str(prof / "нет")}
old_min = mover.CACHE_MIN
mover.CACHE_MIN = 100
ex = mover.extras(env=envx, known=knownx)
mover.CACHE_MIN = old_min
check("user folders: sizes, missing skipped, OneDrive noticed", [(f["key"], f["size"], f["onedrive"]) for f in ex["folders"]]
      == [("downloads", 3000, False), ("documents", 0, True)], str(ex["folders"]))
check("caches: found by their usual places, tiny ones hidden, biggest first", [c["key"] for c in ex["caches"]] == ["huggingface"]
      and ex["caches"][0]["size"] == 9000 and "HF_HOME" in ex["caches"][0]["tip"], str(ex["caches"]))
check("hibernation file size read from the folder list", ex["hiberfil"] == 777)
envx["HF_HOME"] = str(prof / "Downloads")
mover.CACHE_MIN = 100
ex2 = mover.extras(env=envx, known={})
mover.CACHE_MIN = old_min
hf = [c for c in ex2["caches"] if c["key"] == "huggingface"]
check("a cache variable is shown, and the old cache in the usual place too", len(hf) == 2
      and [c["path"] for c in hf if c["by_var"]] == [str(prof / "Downloads")])
check("expand: missing variable gives nothing, the system drive gets its root", mover.expand(("NOPE", "x"), {}) == ""
      and mover.expand(("SystemDrive", "pinokio"), {"SystemDrive": "C:"}) == os.path.join("C:" + os.sep, "pinokio"))
check("measure: out of time counts as partial", mover.measure_dir(str(prof), time.monotonic() - 1)[1] is False)

# ---------------------------------------------------------------- ComfyUI
(T / "AI" / "ComfyUI_windows_portable" / "ComfyUI" / "models").mkdir(parents=True)
(T / "Other" / "ComfyUI").mkdir(parents=True)  # без папки models: не она
found = mover.find_comfyui({}, [str(T)])
check("ComfyUI found two levels deep, only with models", len(found) == 1 and found[0].endswith("ComfyUI"))

shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
