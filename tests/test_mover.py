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
    return plan.pop(0)(turns[0].text), False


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
      and any("подстраховщик не ответил" in e for e in res["errors"]))
check("usage counted by role", len(res["usage"]["advisor"]) == 2 and len(res["usage"]["guard"]) == 3)
calls.clear()
plan[:] = [lambda t: json.dumps({"items": [{"id": "0", "verdict": "keep_ssd", "method": "none", "risk": "low", "reason": "x"}]})]
res = mover.advise(cfg | {"guard_mode": "risky"}, prompts, many[:2])
check("risky: nothing bold, no guard; a skipped item stays on SSD", len(calls) == 1 and res["results"]["1"]["verdict"] == "keep_ssd"
      and res["results"]["1"]["reason"].startswith("Советчик"))

# ---------------------------------------------------------------- ComfyUI
(T / "AI" / "ComfyUI_windows_portable" / "ComfyUI" / "models").mkdir(parents=True)
(T / "Other" / "ComfyUI").mkdir(parents=True)  # без папки models: не она
found = mover.find_comfyui({}, [str(T)])
check("ComfyUI found two levels deep, only with models", len(found) == 1 and found[0].endswith("ComfyUI"))

shutil.rmtree(T, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
