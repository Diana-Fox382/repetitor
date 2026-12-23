"""Разговор о файле или папке после оценки советчика («Что это за файл?»).

Это обычный чат, только у него есть начало: первую реплику пишет программа (досье, обзор папки, содержимое, если оно
разрешено), вторая это уже данная оценка словами. Дальше она спрашивает что угодно, и нейросеть помнит всё это без новой
инструкции и без ответа по форме. В разговор можно приложить файл, а нейросеть может попросить показать ей файл из папки:
под ответом появится кнопка, и без нажатия ничего никуда не уходит.

Здесь то, что не зависит ни от окна, ни от Windows: из чего собрать начало разговора, какой путь разрешён и как всё это
выглядит словами. Читает файлы contents.py.
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from html import escape

import advisor
import contents
import core
import safety

FILE, ADVICE = core.START_KINDS
ASK_MAX = 5                 # сколько файлов нейросеть просит показать за один раз
ONE_CHARS = 16_000          # сколько знаков содержимого файла уходит на оценку: для разговора его читают целиком
ALL_CHARS = 42_000          # начало разговора о нескольких файлах сразу
LOOK_ONE, LOOK_MANY = "Посмотри, что в этом файле.", "Посмотри, что в этих файлах."  # если приложили файл без слов
# куда можно смотреть, когда само место трогать нельзя: в чужой профиль, по ссылке и в пустоту не ходим совсем,
# в системных, служебных и 1С видим только список, без содержимого
NEVER_LOOK = {"other_user", "link", "missing", "bad"}
ONLY_NAMES = {"system", "special", "quarantine", "own", "1c", "network", "drive"}


# ------------------------------------------------------------------ что внутри
def look(d: dict, content: bool, avoid=lambda path: False) -> dict:
    """Что показать нейросети, кроме досье. d: досье (dossier.build), content: разрешено ли содержимое.
    {"text", "pictures": [(картинка, подпись)], "overview"}; overview у папки: обзор как есть (contents.overview)."""
    kind, path = (d.get("safety") or {}).get("kind") or "ok", d["path"]
    out = {"text": "", "pictures": [], "overview": None}
    if kind in NEVER_LOOK:
        return out
    content = content and kind not in ONLY_NAMES and not avoid(path)
    if d.get("is_dir"):
        o = contents.overview(path, content, avoid=avoid)
        return out | {"text": "Что внутри папки:\n" + contents.overview_text(o), "overview": o,
                      "pictures": [(o["sheet"], f"картинки из папки «{d['name']}»")] if o["sheet"] else []}
    if not content or contents.secret(d["name"]):
        return out
    r = contents.read(path, ONE_CHARS)
    if r.get("error"):
        return out
    text = "Содержимое файла (она разрешила показать)." + (" " + r["note"] if r["note"] else "")
    return out | {"text": text + (f"\n<<<\n{r['text']}\n>>>" if r["text"] else ""), "pictures": r["pictures"]}


# ------------------------------------------------------------------ начало разговора
def said(name: str, r: dict) -> str:
    """Оценка словами: так нейросеть помнит её в разговоре."""
    a, g, f = r.get("advice"), r.get("guard"), r.get("final")
    if not a or not f:
        return f"«{name}»: оценить не получилось, но досье у меня есть, спрашивай."
    out = [f"«{name}». " + " ".join(x for x in (a["what_is_it"], a["why_here"], a["if_deleted"]) if x)]
    if a.get("inside"):
        out.append("Внутри: " + "; ".join(a["inside"]) + ".")
    if a.get("save_first"):
        out.append("Сначала сохранить: " + "; ".join(a["save_first"]) + ".")
    out.append(f"Мой вывод: {advisor.TITLES[a['verdict']].lower()}, уверенность {round(a['confidence'] * 100)} %.")
    if g:
        same = g["agree"] and g["verdict"] == a["verdict"]
        out.append("Подстраховщик согласен." if same else f"Подстраховщик думает иначе: {advisor.TITLES[g['verdict']].lower()}."
                   + (" " + " ".join(g["issues"]) if g["issues"] else ""))
    return "\n".join([*out, f"Итог: {f['title'].lower()}."])


def title_of(subjects: list[dict]) -> str:
    """«📁 Кот» или «📄 a.txt и ещё 3»."""
    first = subjects[0]
    more = f" и ещё {len(subjects) - 1}" if len(subjects) > 1 else ""
    return ("📁 " if first["is_dir"] else "📄 ") + first["name"] + more


def begin(subjects: list[dict], dossiers: list[dict], looks: list[dict], images: list) -> list[core.Turn]:
    """Первые две реплики. subjects: что нужно карточке (name, path, is_dir, item, result), images: core.ImageRec листов."""
    head = "[Это сообщение написала программа, а не ученица.]"
    if len(subjects) == 1:
        body = advisor.dossier_text(dossiers[0], looks[0]["text"])
    else:           # несколько сразу: каждому поровну места, список короче, а начала файлов она приложит сама
        part, texts = ALL_CHARS // len(subjects), []
        for n, (d, k) in enumerate(zip(dossiers, looks), 1):
            inside = ("Что внутри папки:\n" + contents.overview_text(k["overview"], max(800, part - 2500))) if k["overview"] else k["text"][:part]
            texts.append(f"=== {n}. {d['name']} ===\n" + advisor.dossier_text(d, inside))
        body = "\n\n".join(texts)
    data = {"title": title_of(subjects), "subjects": subjects}
    return [core.Turn("user", f"{head}\n\n{body}", list(images), kind=FILE, data=data),
            core.Turn("assistant", "\n\n".join(said(s["name"], s["result"]) for s in subjects), kind=ADVICE)]


def start_of(turns: list) -> core.Turn | None:
    """Реплика с досье, если это разговор о файле."""
    return turns[0] if turns and turns[0].kind == FILE else None


def without_pictures(turns: list) -> list:
    """Тот же разговор для модели, которая не принимает картинки: без листов из начала и страниц приложенных файлов.
    Снимки, которые она прислала сама, остаются: про них провайдер ответит, что не умеет."""
    out = []
    for t in turns:
        drop = {i for f in t.files for i in f.get("images") or []}
        out.append(core.replace(t, images=[r for r in t.images if t.kind != FILE and r.id not in drop]) if t.images else t)
    return out


# ------------------------------------------------------------------ что нейросеть просит показать
def resolve(data: dict | None, rel: str) -> tuple[str, str] | None:
    """Путь, который попросила нейросеть: (полный путь, как показать). Только внутри этой папки, а для файла рядом с ним.
    Ссылки раскрываются до проверки, поэтому увести за пределы папки не выйдет."""
    line = str(rel or "").strip()
    names = [x.strip().strip("`\"'«»").strip().replace("\\", "/") for x in (line, re.sub(r"^([-*•]|\d+[.)])\s+", "", line))]
    if not names[0] or "\0" in line:
        return None
    for s in (data or {}).get("subjects") or []:
        root = s["path"] if s["is_dir"] else os.path.dirname(s["path"])
        mine = s["name"].lower() + "/"                  # модель любит начать путь с имени самой папки
        for n in dict.fromkeys(names + [x[len(mine):] for x in names if x.lower().startswith(mine)]):
            path = n if re.match(r"([A-Za-z]:)?/", n) else os.path.join(root, *n.strip("/").split("/"))
            path = os.path.normpath(path)
            inner = safety.norm(path)
            if not os.path.exists(path) or not safety.inside(inner, safety.norm(root)):
                continue
            if not s["is_dir"] and os.path.dirname(inner) != safety.norm(root):
                continue                                # у файла соседи, но не папки глубже
            return path, os.path.relpath(path, root).replace(os.sep, "/")
    return None


def ask_html(body: str, data: dict | None, avoid=lambda path: False) -> str:
    """Блок file в ответе: кнопка «Показать нейросети». Пароли, запретные места и то, чего уже нет, по кнопке не уходят."""
    want, no = [], []
    for line in [x for x in (body or "").splitlines() if x.strip()][:ASK_MAX * 2]:
        got = resolve(data, line)
        if not got:
            no.append((line.strip(), "такого здесь нет"))
        elif contents.secret(got[1]):
            no.append((got[1], "похоже на личное: если нужно, приложи сама"))
        elif avoid(got[0]):
            no.append((got[1], "из этого места содержимое не показываю"))
        elif got[1] not in want and len(want) < ASK_MAX:
            want.append(got[1])
    if not want and not no:
        return ""
    names = "".join(f"<li>{escape(n)}</li>" for n in want) + "".join(f'<li class="no">{escape(n)} <small>{escape(why)}</small></li>' for n, why in no[:ASK_MAX])
    button = '<div class="aibtns"><button type="button" class="airun">Показать</button></div>' if want else ""
    return (f'<div class="aiscript aifile" data-files="{escape(json.dumps(want, ensure_ascii=False))}">'
            f'<div class="aititle">Показать нейросети, что внутри?</div><ul class="aifiles">{names}</ul>{button}<div class="aires"></div></div>')


# ------------------------------------------------------------------ приложенные файлы
class Shelf:
    """Файлы, приложенные к вопросам этого сеанса: окно знает только их номера, как у картинок."""

    def __init__(self, most: int = 200):
        self.most = most
        self._items: dict[str, dict] = {}
        self._lock = threading.Lock()

    def add(self, r: dict, images: list) -> dict:
        """r: contents.read, images: core.ImageRec его страниц и рисунков."""
        rec = {k: r[k] for k in ("name", "path", "type", "icon", "size", "text", "note", "warn")} | {
            "id": uuid.uuid4().hex[:12], "images": [i.id for i in images]}
        self.put(rec)
        return rec

    def put(self, rec: dict) -> None:
        with self._lock:
            self._items[rec["id"]] = rec
            while len(self._items) > self.most:
                self._items.pop(next(iter(self._items)))

    def get(self, ident) -> dict | None:
        with self._lock:
            return self._items.get(str(ident))


def public(rec: dict, images: dict) -> dict:
    """Приложенный файл для окна: без содержимого, но сколько его уйдёт. images: номер -> картинка для окна."""
    return {k: rec.get(k) for k in ("id", "name", "path", "type", "icon", "size", "note", "warn")} | {
        "chars": len(rec.get("text") or ""), "pics": [images[i] for i in rec.get("images") or [] if i in images]}
