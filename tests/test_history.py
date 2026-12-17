"""История разговоров: запись, чтение, названия, картинки, предел размера, старые реплики."""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402
import history  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="rep_hist_"))
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


def pic(color, w=320, h=200):
    return core.make_image_rec(Image.new("RGB", (w, h), color), "окно «Adobe Illustrator»", folder=WORK / "tmp_src")


h = history.History(WORK / "history", max_mb=1000)
check("empty history: no chats, no latest", h.list() == [] and h.latest() is None)

conv = core.Conversation()
img1 = pic("red")
conv.add(core.Turn("user", "Почему кончик круглый?", [img1]))
conv.add(core.Turn("assistant", "```speak\nВижу, стык скруглённый.\n```\n\n**Стык скруглённый.** Переключи на острый."))
cid = history.new_id()
brief = h.save(cid, conv.all_turns(), "illustrator")
check("chat id: date, time and a random tail", history._ID.match(cid) is not None, cid)
check("saved: title from the first question, counts", brief and brief["title"] == "Почему кончик круглый?"
      and brief["count"] == 2 and brief["images"] == 1, str(brief))
d = WORK / "history" / cid
check("picture stored once next to chat.json", (d / "img" / f"{img1.id}.png").exists()
      and (d / "chat.json").exists() and not list(d.glob("*.part")))
data = json.loads((d / "chat.json").read_text("utf-8"))
check("chat.json keeps text, roles, time, picture info, no base64 inside",
      [t["role"] for t in data["turns"]] == ["user", "assistant"] and data["turns"][0]["images"][0]["w"] == 320
      and "b64" not in json.dumps(data) and data["turns"][0]["at"] > 0)

tmp = WORK / "ui_tmp"
b, turns = h.load(cid, tmp)
check("load gives the same turns back", [t.text for t in turns] == [t.text for t in conv.all_turns()]
      and [t.id for t in turns] == [1, 2] and b["title"] == "Почему кончик круглый?")
r = turns[0].images[0]
check("picture comes back: same data for the model, a file for the window, no screen binding",
      r.b64 == img1.b64 and r.url == f"tmp/{img1.id}.png" and (tmp / f"{img1.id}.png").exists()
      and r.screen is None and r.hwnd is None and r.w == 320)

# итог перепроверки подстраховщиком хранится вместе с ответом
ck = core.Conversation()
ck.add(core.Turn("user", "Как?"))
at = core.Turn("assistant", "Так.")
at.check = {"verdict": "issues", "issues": ["не тот пункт"], "fix": "Окно → Обводка", "confidence": 0.8}
ck.add(at)
ckid = history.new_id()
h.save(ckid, ck.all_turns(), "illustrator")
_, ct = h.load(ckid, WORK / "ui_tmp_ck")
check("the guard's check is saved with the answer and comes back", ct[1].check == at.check and ct[0].check is None)
h.delete(ckid)

# реплику с картинкой удалили: картинка тоже уходит
conv.add(core.Turn("user", "А так?", [pic("blue")]))
conv.add(core.Turn("assistant", "Так лучше."))
h.save(cid, conv.all_turns(), "illustrator")
check("two pictures after a new question", len(list((d / "img").iterdir())) == 2)
conv.remove([3, 4])
h.save(cid, conv.all_turns(), "illustrator")
check("deleted question takes its picture with it", [p.name for p in (d / "img").iterdir()] == [f"{img1.id}.png"])
created = json.loads((d / "chat.json").read_text("utf-8"))["created"]
time.sleep(0.01)
h.save(cid, conv.all_turns(), "illustrator")
check("created stays, updated moves", json.loads((d / "chat.json").read_text("utf-8"))["created"] == created)

# названия
T = core.Turn
DQ = [core.PROGRAMS["illustrator"]["question"]]
check("title: snapshot without words -> first line of the answer",
      history.make_title([T("user", DQ[0], [img1]), T("assistant", "```speak\nА.\n```\n**Рог симметричный.** Возьми ширину.")], DQ)
      == "Рог симметричный. Возьми ширину.")
check("title: rate request -> «Оценка: …»", history.make_title(
    [T("user", "🤩 Оцени мою работу (режим «Фанат»).", review="fan"), T("assistant", "Это шедевр, я в восторге!")])
      .startswith("Оценка: Это шедевр"))
check("title: long question cut at a word with …", history.make_title(
    [T("user", "Как сделать так, чтобы обводка у рога сужалась к кончику, но не становилась совсем острой и тонкой")])
      .endswith("…") and len(history.make_title([T("user", "слово " * 40)])) <= 61)
check("title: picture only, no answer yet -> label", history.make_title([T("user", "", [img1])]).startswith("Снимок:"))

# список, удаление, безопасность номеров
cid2 = history.new_id(time.time() + 5)
c2 = core.Conversation()
c2.add(core.Turn("user", "Второй разговор"))
c2.add(core.Turn("assistant", "Ответ"))
h.save(cid2, c2.all_turns(), "1c")
items = h.list()
check("list: fresh first, program kept", [i["id"] for i in items] == [cid2, cid] and items[0]["program"] == "1c")
check("latest is the fresh one", h.latest()["id"] == cid2)
(WORK / "history" / "20260101-000000-dead").mkdir()
(WORK / "history" / "20260101-000000-dead" / "chat.json").write_text("{не json", "utf-8")
(WORK / "history" / "junk").mkdir()
check("broken or foreign folders are skipped", len(h.list()) == 2)
check("strange ids are refused", not h.delete("../history") and not h.delete("") and h.delete("20260101-000000-dead"))
try:
    h.load("../../etc", tmp)
    bad = False
except ValueError:
    bad = True
check("loading a strange id is refused", bad)
try:
    h.load("20200101-000000-abcd", tmp)
    missing = False
except FileNotFoundError:
    missing = True
check("missing chat explained", missing)
h.save(cid2, [], "1c")
check("saving an empty chat removes it", [i["id"] for i in h.list()] == [cid])

# предел размера: старые уходят, открытый остаётся
small = history.History(WORK / "small", max_mb=0.05)  # около 52 КБ
ids = []
for k in range(4):
    c = core.Conversation()
    noise = Image.effect_noise((160, 120), 90).convert("RGB")
    c.add(core.Turn("user", f"шум {k}", [core.make_image_rec(noise, "шум")]))
    c.add(core.Turn("assistant", "ок"))
    cid_k = history.new_id(time.time() + k)
    ids.append(cid_k)
    small.save(cid_k, c.all_turns(), "illustrator")
left = [i["id"] for i in small.list()]
check("size limit: the oldest chats go, the one just saved stays", ids[-1] in left and ids[0] not in left
      and small.size() <= 0.05 * 1024 * 1024 + 60_000, str((left, small.size())))
check("prune never removes the open chat", small.prune(keep=ids[-1]) == [] or ids[-1] in [i["id"] for i in small.list()])

# старые реплики: модель их уже не видит, а история хранит
cv = core.Conversation(max_turns=4)
for k in range(5):
    cv.add(core.Turn("user", f"q{k}"))
    cv.add(core.Turn("assistant", f"a{k}"))
check("model sees the last turns, the archive keeps the rest", [t.text for t in cv.snapshot()] == ["q3", "a3", "q4", "a4"]
      and len(cv.all_turns()) == 10)
cv.remove([1, 2])
check("deleting an old message works through the archive", [t.text for t in cv.all_turns()][:2] == ["q1", "a1"])
cv.truncate_from(7)
check("editing an old question cuts both lists", [t.text for t in cv.all_turns()] == ["q1", "a1", "q2", "a2"])
cl = core.Conversation(max_turns=4)
cl.load(cv.all_turns())
nid = cl.add(core.Turn("user", "новый"))
check("loaded chat: model sees its tail, new turns get the next number", [t.text for t in cl.snapshot()][-1] == "новый"
      and nid == 7 and cl.snapshot()[0].role == "user")
cl.clear()
check("clear empties the archive too", cl.all_turns() == [])

# журналы оценок: работа по имени файла, сведения журнала, картинка для списка
cases = {
    "Кот-принц_001.ai @ 66,67 % (RGB/Preview)": ("кот принц", "Кот-принц"),
    "Adobe Illustrator 2025 - Кот_002.ai* @ 50 % (CMYK/Preview)": ("кот", "Кот"),
    r"C:\Users\Диана\Desktop\Лиса в снегу v3.ai": ("лиса в снегу", "Лиса в снегу"),
    "окно «Кот final.ai @ 100 %»": ("кот", "Кот"),
    "Персонаж_копия.ai [Восстановлен] @ 25 %": ("персонаж", "Персонаж"),
    "Персонаж [Recovered].ai @ 25 %": ("персонаж", "Персонаж"),
    "Adobe Illustrator CC 2019 - [Лиса_v2.ai @ 33,33 % (RGB/Preview)]": ("лиса", "Лиса"),
    "Кот - финал.ai @ 100 %": ("кот", "Кот"),
    "Adobe Illustrator 2025 - Кот - эскиз.ai @ 100 %": ("кот эскиз", "Кот - эскиз"),
    "Adobe Photoshop 2025 - Лиса_v2.psd @ 50% (Слой 1, RGB/8) *": ("лиса", "Лиса"),
    "Кот_002.PSB* @ 50 %": ("кот", "Кот"),
    "окно «Коллаж_03.tiff @ 20 %»": ("коллаж", "Коллаж"),
    "Adobe Photoshop 2026": ("", ""),
    "Adobe Illustrator 2025": ("", ""),
    "": ("", ""),
}
got = {k: history.work_of(k) for k in cases}
check("work by the file name: versions, copies, paths and the zoom part are dropped", got == cases,
      str({k: v for k, v in got.items() if v != cases[k]}))
check("two versions of one file are one work", history.work_of("Кот_001.ai")[0] == history.work_of("Кот-003.ai @ 12 %")[0])

jh = history.History(WORK / "journals", max_mb=0)
jc = core.Conversation()
ji = pic("orange")
jc.add(core.Turn("user", core.RATE_PHRASE + " Особенно уши.", [ji], review="strict"))
jc.add(core.Turn("assistant", "1. Уши разной высоты."))
jc.add(core.Turn("user", "📈 Мой прогресс в этой работе", [ji], review="strict", kind="progress"))
jc.add(core.Turn("assistant", "Пока одна оценка."))
jid = history.new_id()
jb = jh.save(jid, jc.all_turns(), "illustrator", meta={"kind": "journal", "work": "Кот-принц", "keys": ["кот принц"]})
check("journal saved with its work, keys and evaluation count", jb["work"] == "Кот-принц" and jb["keys"] == ["кот принц"]
      and jb["kind"] == "journal" and jb["evals"] == 1, str(jb))
jb2 = jh.save(jid, jc.all_turns(), "illustrator")
check("a later save without meta keeps it", jb2["work"] == "Кот-принц" and jb2["keys"] == ["кот принц"])
check("rename without touching the turns", jh.set_meta(jid, work="Котик") and jh.list()[0]["work"] == "Котик"
      and jh.list()[0]["count"] == 4 and not jh.set_meta("2000-01-01_000000_zzzz", work="x"))
lb, lt = jh.load(jid, WORK / "tmp_j")
check("the progress question keeps its kind after loading", [t.kind for t in lt] == ["", "", "progress", ""] and lb["work"] == "Котик")
th = jh.thumb(jid)
check("a small picture of the last snapshot for the list", th.startswith("data:image/jpeg;base64,") and len(th) < 20000, str(len(th)))
check("no snapshot: no picture", jh.thumb("2000-01-01_000000_zzzz") == "")
check("a journal is never cut by size", jh.prune() == [])
check("a typed question is not an evaluation without a role", not history.is_rating({"role": "user", "text": core.RATE_PHRASE})
      and history.is_rating({"role": "user", "text": core.RATE_PHRASE, "review": "fan"}))

shutil.rmtree(WORK, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
