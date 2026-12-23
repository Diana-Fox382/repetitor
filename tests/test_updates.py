"""Проверка обновлений без интернета: поддельный GitHub, настоящие архивы и папки во временном каталоге."""
import io
import json
import shutil
import sys
import tempfile
import types
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import updates  # noqa: E402
import updater  # noqa: E402

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + ("" if cond else f"  [{extra}]"))
    if not cond:
        fails += 1


WORK = Path(tempfile.gettempdir()) / "rep_updates_test"
shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir(parents=True)

# ------------------------------------------------------------------ номера версий
check("1.0 equals 1.0.0", not updates.is_newer("1.0", "1.0.0") and not updates.is_newer("1.0.0", "1.0"))
check("1.0.10 newer than 1.0.9", updates.is_newer("1.0.10", "1.0.9"))
check("preview fourth component and later stable compare numerically",
      updates.is_newer("1.5.3.1", "1.5.3") and updates.is_newer("1.5.4", "1.5.3.12"))
check("version parser refuses arbitrary or unbounded components",
      updates.parse_version("99beta.2") == (0, 0, 0, 0) and updates.parse_version("1." + "9" * 5000) == (0, 0, 0, 0))
check("v prefix ok", updates.parse_version("v1.2") == (1, 2, 0, 0))
check("garbage is 0", updates.parse_version(None) == (0, 0, 0, 0))
check("repo default and custom", updates.repo_of({}) == updates.DEFAULT_REPO and updates.repo_of({"update_repo": "a/b"}) == "a/b")
check("bad repo ignored", updates.repo_of({"update_repo": "a/b/../c"}) == updates.DEFAULT_REPO)
try:
    updates.clean_manifest({"version": "latest"})
    check("bad manifest refused", False)
except updates.UpdateError:
    check("bad manifest refused", True)
m = updates.clean_manifest({"version": "1.2.0", "notes": ["  первое  ", "", "x" * 500] + ["n"] * 30})
check("notes trimmed and limited", m["notes"][0] == "первое" and len(m["notes"][1]) == 300 and len(m["notes"]) == 20)
check("own version.json is valid", updates.local_info(ROOT)["version"] != "0.0.0")


# ------------------------------------------------------------------ поддельный GitHub
class Resp:
    def __init__(self, status=200, body=b"", headers=None, chunks=None):
        self.status_code, self.content, self.headers = status, body, headers or {}
        self._chunks = chunks if chunks is not None else [body]

    def iter_content(self, n):
        yield from self._chunks

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_get(table):
    seen = []

    def get(url, headers=None, timeout=None, stream=False):
        seen.append((url, headers))
        for prefix, resp in table:
            if url.startswith(prefix):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return Resp(404)
    get.seen = seen
    return get


manifest = json.dumps({"version": "1.0.1", "notes": ["Новое"]}).encode()
get = fake_get([("https://api.github.com/", Resp(403)), ("https://raw.githubusercontent.com/", Resp(200, manifest))])
m = updates.fetch_manifest("me/rep", get=get)
check("falls back to raw when api is rate-limited", m["version"] == "1.0.1" and len(get.seen) == 2)
check("asks api for the raw file", get.seen[0][1]["Accept"] == "application/vnd.github.raw+json" and "ref=main" in get.seen[0][0])
get = fake_get([("https://api.github.com/", updates.requests.ConnectionError("нет сети"))])
try:
    updates.fetch_manifest("me/rep", get=get)
    check("no network explained", False)
except updates.UpdateError as e:
    check("no network explained", "GitHub не ответил" in str(e), str(e))

app = WORK / "app"
app.mkdir()
(app / "version.json").write_text(json.dumps({"version": "1.0.0"}), "utf-8")
get = fake_get([("https://api.github.com/", Resp(200, b"\xef\xbb\xbf" + manifest))])
info = updates.check({"update_repo": "me/rep"}, app_dir=app, get=get)
check("update available", info["available"] and info["current"] == "1.0.0" and info["version"] == "1.0.1", str(info))
(app / "version.json").write_text(json.dumps({"version": "1.0.1"}), "utf-8")
check("same version: nothing to do", not updates.check({}, app_dir=app, get=get)["available"])
check("no version file means 0.0.0", updates.local_info(WORK / "nowhere")["version"] == "0.0.0")
urls = updates.archive_urls("me/rep", "0123abc")
check("archive by release commit", urls[0] == "https://codeload.github.com/me/rep/zip/0123abc" and urls[1] == "https://github.com/me/rep/archive/0123abc.zip")
check("no commit: main", updates.archive_urls("me/rep")[0].endswith("/zip/refs/heads/main")
      and updates.archive_urls("me/rep", "not a sha;rm")[1].endswith("/archive/refs/heads/main.zip"))
check("commit kept from manifest", updates.clean_manifest({"version": "1.0.1", "commit": "ABCDEF1"})["commit"] == "abcdef1"
      and updates.clean_manifest({"version": "1.0.1", "commit": "../x"})["commit"] == "")


# ------------------------------------------------------------------ отдельный канал
preview = {"version": "1.5.3.1", "channel": "preview", "commit": "a1" * 20}
app_preview = WORK / "preview"
app_preview.mkdir()
(app_preview / "version.json").write_text('{"version":"1.5.3"}', "utf-8")
(app_preview / "config.json").write_text('{"update_channel":"preview","api_key":"test"}', "utf-8")
check("default stable even if config.json copied from elsewhere", updates.channel_of(app_preview) == "stable")
updates.save_channel(app_preview, "preview")
check("preview is remembered only for this folder",
      updates.channel_of(app_preview) == "preview" and updates.channel_of(app) == "stable")
check("copies have distinct staging", updates.staging_for(app_preview) != updates.staging_for(app))
get = fake_get([("https://api.github.com/", Resp(403)), ("https://raw.githubusercontent.com/", Resp(200, json.dumps(preview).encode()))])
info = updates.check({"update_repo": "someone/else"}, app_dir=app_preview, get=get)
check("preview attempts only the official preview branch", info["available"] and info["repo"] == updates.DEFAULT_REPO
      and info["channel"] == "preview" and get.seen[0][0].endswith("ref=preview")
      and get.seen[1][0].endswith("/preview/version.json"), str(get.seen))
check("preview archive URLs both use immutable full SHA",
      all(u.endswith(preview["commit"]) or u.endswith(preview["commit"] + ".zip")
          for u in updates.archive_urls(info["repo"], info["commit"], channel="preview")))
for label, action in [
    ("no cross-channel manifest in stable", lambda: updates.clean_manifest(preview)),
    ("no stable manifest offered as preview", lambda: updates.clean_manifest({"version": "1.5.4"}, "preview")),
    ("short SHA refused in preview manifest", lambda: updates.clean_manifest(preview | {"commit": "abc1234"}, "preview")),
    ("no mutable preview archive fallback", lambda: updates.archive_urls(updates.DEFAULT_REPO, channel="preview")),
    ("missing preview explained without going to main",
     lambda: updates.check({}, app_dir=app_preview, get=fake_get([]))),
]:
    try:
        action()
        check(label, False)
    except updates.UpdateError:
        check(label, True)

# ------------------------------------------------------------------ архив
def make_zip(path, files, top="repetitor-1.0.1/"):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(top + name, data)
    return path


good = {"tutor.py": "print('new')", "core.py": "# core", "updater.py": "# upd", "ui/index.html": "<html>",
        "version.json": json.dumps({"version": "1.0.1"}), "requirements.txt": "requests\nnewpkg\n",
        "tests/test_x.py": "x", ".gitignore": "x", "config.json": "{}", "voices/README.txt": "voices",
        "voices/someone.pth": "nope", "new_module.py": "# new", "history/x1/chat.json": "{}",
        "journals/x1/chat.json": "{}"}
zip_bytes = make_zip(WORK / "src.zip", good).read_bytes()
progress = []
get = fake_get([("https://codeload.github.com/", Resp(200, zip_bytes, {"content-length": str(len(zip_bytes))},
                                                       chunks=[zip_bytes[:100], zip_bytes[100:]]))])
dl = updates.download(urls, WORK / "dl" / "update.zip", on_progress=lambda d, t: progress.append((d, t)), get=get)
check("downloaded whole archive", dl.read_bytes() == zip_bytes and not (WORK / "dl" / "update.part").exists())
check("progress reported", progress[-1] == (len(zip_bytes), len(zip_bytes)) and len(progress) == 2, str(progress))
try:
    updates.download(urls, WORK / "dl" / "u2.zip", get=fake_get([]))
    check("missing tag explained", False)
except updates.UpdateError as e:
    check("missing tag explained", "не нашлось архива" in str(e), str(e))
try:
    updates.download(urls, WORK / "dl" / "u3.zip", should_stop=lambda: True,
                     get=fake_get([("https://codeload.github.com/", Resp(200, zip_bytes))]))
    check("stop during download", False)
except updates.UpdateError as e:
    check("stop during download", "остановлено" in str(e) and not (WORK / "dl" / "u3.part").exists())

root = updates.unpack(dl, WORK / "staging" / "unpacked", expect_version="1.0.1")
check("unpacked root is the program folder", root.name == "repetitor-1.0.1" and (root / "tutor.py").exists())
try:
    updates.unpack(dl, WORK / "staging" / "unpacked", expect_version="1.0.2")
    check("older archive than promised refused", False)
except updates.UpdateError as e:
    check("older archive than promised refused", "1.0.2" in str(e) and "старая" in str(e))
check("newer archive than promised is fine", updates.unpack(dl, WORK / "staging" / "newer", expect_version="1.0.0").exists())
prevzip = make_zip(WORK / "preview.zip", dict(good, **{
    "version.json": json.dumps({"version": "1.5.3.1", "channel": "preview"}),
    "update_channel.json": '{"channel":"stable"}'}))
prevroot = updates.unpack(prevzip, WORK / "staging" / "preview", expect_version="1.5.3.1", channel="preview")
check("preview verifies exact channel and version",
      updates.local_info(prevroot)["version"] == "1.5.3.1" and Path("update_channel.json") not in updater.plan(prevroot))
for label, path, expected, channel in [
    ("stable refuses a preview archive", prevzip, "1.5.3", "stable"),
    ("preview refuses a stable archive", dl, "1.0.1", "preview"),
    ("preview refuses even a newer but wrong version", prevzip, "1.5.3", "preview"),
]:
    try:
        updates.unpack(path, WORK / "staging" / "reject", expect_version=expected, channel=channel)
        check(label, False)
    except updates.UpdateError:
        check(label, True)
evil = make_zip(WORK / "evil.zip", dict(good, **{"../../evil.py": "boom"}))
try:
    updates.unpack(evil, WORK / "staging" / "evil")
    check("zip slip refused", False)
except updates.UpdateError as e:
    check("zip slip refused", "странные пути" in str(e) and not (WORK / "evil.py").exists())
partial = make_zip(WORK / "partial.zip", {"tutor.py": "x", "version.json": "{}"})
try:
    updates.unpack(partial, WORK / "staging" / "partial")
    check("incomplete archive refused", False)
except updates.UpdateError as e:
    check("incomplete archive refused", "не хватает" in str(e), str(e))
(WORK / "broken.zip").write_bytes(b"not a zip")
try:
    updates.unpack(WORK / "broken.zip", WORK / "staging" / "broken")
    check("broken archive explained", False)
except updates.UpdateError as e:
    check("broken archive explained", "битым" in str(e))

calls = []
updates.launch_installer(root, app_dir=app, pid=4242, executable=sys.executable,
                         popen=lambda args, **kw: calls.append((args, kw)))
args = calls[0][0]
check("installer runs from the new archive", args[1] == str(root / "updater.py") and args[args.index("--dst") + 1] == str(app))
check("installer waits for this window", args[args.index("--pid") + 1] == "4242")

(app / "update_result.json").write_text(json.dumps({"ok": True, "to": "1.0.1"}), "utf-8")
check("result read once", updates.take_result(app / "update_result.json")["to"] == "1.0.1"
      and updates.take_result(app / "update_result.json") is None)

# ------------------------------------------------------------------ установщик
plan = [p.as_posix() for p in updater.plan(root)]
check("plan skips tests, git files, settings and other voices",
      "tests/test_x.py" not in plan and ".gitignore" not in plan and "config.json" not in plan
      and "voices/someone.pth" not in plan and "voices/README.txt" in plan and "tutor.py" in plan, str(plan))
check("plan never touches the history and the evaluation journals", not any(x.startswith(("history/", "journals/")) for x in plan))

dst = WORK / "installed"
(dst / "ui").mkdir(parents=True)
(dst / "voices").mkdir()
(dst / ".venv").mkdir()
(dst / "tutor.py").write_text("print('old')", "utf-8")
(dst / "ui" / "index.html").write_text("<old>", "utf-8")
(dst / "requirements.txt").write_text("requests\n", "utf-8")
(dst / "config.json").write_text('{"api_key": "secret"}', "utf-8")
(dst / "voices" / "my.pth").write_text("my voice", "utf-8")
(dst / "version.json").write_text(json.dumps({"version": "1.0.0"}), "utf-8")
ran, started = [], []
updater.LOG = dst / "update.log"
ok = updater.update(root, dst, 0, "py", "pyw", run=lambda a, cwd=None: ran.append(a) or types.SimpleNamespace(returncode=0),
                    popen=lambda a, **kw: started.append(a), wait=lambda pid, t=60: True)
check("update finished", ok and (dst / "tutor.py").read_text("utf-8") == "print('new')" and (dst / "new_module.py").exists())
check("settings, voices and venv untouched", (dst / "config.json").read_text("utf-8") == '{"api_key": "secret"}'
      and (dst / "voices" / "my.pth").exists() and (dst / ".venv").is_dir())
check("old files kept in backup", (dst / ".update_backup" / "tutor.py").read_text("utf-8") == "print('old')")
check("new libraries installed", ran and ran[0][:4] == ["py", "-m", "pip", "install"] and "requirements.txt" in ran[0])
check("tutor restarted", started and started[0] == ["pyw", str(dst / "tutor.py")])
res = json.loads((dst / "update_result.json").read_text("utf-8"))
check("result for the window", res["ok"] and res["from"] == "1.0.0" and res["to"] == "1.0.1", str(res))
check("log written", "Копирую новые файлы" in (dst / "update.log").read_text("utf-8"))

# библиотеки не встали: всё возвращается как было
(dst / "tutor.py").write_text("print('old')", "utf-8")
(dst / "requirements.txt").write_text("requests\n", "utf-8")
(dst / "new_module.py").unlink()
(dst / "version.json").write_text(json.dumps({"version": "1.0.0"}), "utf-8")
try:
    updater.update(root, dst, 0, "py", "pyw", run=lambda a, cwd=None: types.SimpleNamespace(returncode=1),
                   popen=lambda a, **kw: None, wait=lambda pid, t=60: True)
    check("pip failure rolls back", False)
except RuntimeError:
    check("pip failure rolls back", (dst / "tutor.py").read_text("utf-8") == "print('old')"
          and not (dst / "new_module.py").exists() and json.loads((dst / "version.json").read_text("utf-8"))["version"] == "1.0.0")

# файл не копируется посреди установки: откат
(dst / "new_module.py").mkdir()  # на месте файла папка, копирование упадёт
(dst / "requirements.txt").write_text("requests\nnewpkg\n", "utf-8")
try:
    updater.update(root, dst, 0, "py", "pyw", run=lambda a, cwd=None: types.SimpleNamespace(returncode=0),
                   popen=lambda a, **kw: None, wait=lambda pid, t=60: True)
    check("copy failure rolls back", False)
except Exception:
    check("copy failure rolls back", (dst / "tutor.py").read_text("utf-8") == "print('old')")

# main: при ошибке запускает ту версию, что есть, и не ждёт Enter с --no-pause
restarted = []
orig_restart = updater.restart
updater.restart = lambda pythonw, d, popen=None: restarted.append(pythonw)
orig_pip = updater.pip_install
updater.pip_install = lambda *a, **k: (_ for _ in ()).throw(AssertionError("pip must not run"))
code = updater.main(["--src", str(WORK / "nope"), "--dst", str(dst), "--pythonw", "pyw", "--no-pause"])
updater.pip_install = orig_pip
updater.restart = orig_restart
check("main reports failure and restarts the old version", code == 1 and restarted == ["pyw"])

# ------------------------------------------------------------------ выпуск версии (tools/release.py) на временном git
sys.path.insert(0, str(ROOT / "tools"))
import release  # noqa: E402
import subprocess  # noqa: E402
repo = WORK / "repo"
repo.mkdir()
for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
    subprocess.run(["git", *args], cwd=repo, check=True)
(repo / "version.json").write_text(json.dumps({"version": "1.0.0"}), "utf-8")
(repo / "tutor.py").write_text("x", "utf-8")
subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
subprocess.run(["git", "commit", "-q", "-m", "start"], cwd=repo, check=True)
release.ROOT, release.VERSION = repo, repo / "version.json"
check("release refuses same version", release.main(["1.0.0", "x"]) == 1)
(repo / "tutor.py").write_text("y", "utf-8")
check("release refuses dirty tree", release.main(["1.0.1", "x"]) == 1)
subprocess.run(["git", "commit", "-qam", "change"], cwd=repo, check=True)
check("release done", release.main(["1.0.1", "Новое"]) == 0)
log_lines = release.git("log", "--format=%s").splitlines()
final = json.loads((repo / "version.json").read_text("utf-8"))
snapshot = json.loads(release.git("show", final["commit"] + ":version.json"))
check("two commits: snapshot and pointer", log_lines[0].startswith("Выпуск 1.0.1") and log_lines[1] == "Версия 1.0.1", str(log_lines))
check("pointer names the snapshot with the same version", snapshot["version"] == "1.0.1" and "commit" not in snapshot
      and final["releases"][0]["notes"] == ["Новое"] and release.git("rev-parse", "HEAD~1") == final["commit"])

# The new reader must exclude installed, older, future and foreign-channel entries.
history = [{"version": "1.5.11", "notes": ["История"]}, {"version": "1.5.10", "notes": ["DeepSeek"]},
           {"version": "1.5.9", "notes": ["DDTokens"]}, {"version": "1.5.8", "notes": ["Уже установлена"]},
           {"version": "1.5.9.1", "channel": "preview", "notes": ["Не этот канал"]},
           {"version": "1.5.10.0", "notes": ["Дубль"]}, {"version": "1.5.12", "notes": ["Будущая"]}]
folder = WORK / "history_check"
folder.mkdir()
(folder / "version.json").write_text('{"version":"1.5.8"}')
class ManifestResponse:
    status_code = 200
    content = json.dumps({"version":"1.5.11","notes":["Совместимость"],"releases":history}).encode()
offer = updates.check({}, folder, get=lambda *a, **k: ManifestResponse(), channel="stable")
check("only missed releases, version order and no duplicate", [r["version"] for r in offer["releases"]] == ["1.5.11","1.5.10","1.5.9"])
(folder / "version.json").write_text('{"version":"1.5.11"}')
offer = updates.check({}, folder, get=lambda *a, **k: ManifestResponse(), channel="stable")
check("nothing newer means no release notes", not offer["available"] and not offer["releases"])
check("legacy manifest without history remains readable", updates.clean_manifest({"version":"1.5.11","notes":["Текст"]})["notes"] == ["Текст"])

(folder / "version.json").write_text(json.dumps({"version":"1.5.11","releases":history}))
check("after one version only that release is displayed",
      [r["version"] for r in updates.installed_release_notes({"ok":True,"from":"1.5.10","to":"1.5.11"},folder)] == ["1.5.11"])
check("after bigger jump exact missed releases",
      [r["version"] for r in updates.installed_release_notes({"ok":True,"from":"1.5.8","to":"1.5.11"},folder)] ==
      ["1.5.11","1.5.10","1.5.9"])
check("stale installer result cannot show notes",
      not updates.installed_release_notes({"ok":True,"from":"1.5.8","to":"1.5.10"},folder))
legacy = release.build_manifest({"releases":history[:4]}, "1.5.12", "2026-12-18", ["Лишь 1.5.12"])
check("legacy input stays restricted to the latest notes", legacy["notes"] == ["Лишь 1.5.12"]
      and len(legacy["releases"]) == 5)

shutil.rmtree(WORK, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
