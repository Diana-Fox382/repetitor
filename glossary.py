"""Словарик и новеллы переводчика: какие слова как переводить и что было раньше.

У слова в словарике есть перевод, которого надо держаться, или его нет, и тогда слово не переводится вовсе: Unity остаётся
Unity, а имя Молочко передаётся по звучанию, а не как «молоко». Заметка подсказывает, кто или что это: по ней модель выбирает
род и форму.

Слова лежат в книжках. Общая действует всегда. А у новеллы (игры, книги, комикса, своей истории) книжка своя, и вместе со
словами в ней лежит короткий рассказ, о чём она, и последние переведённые реплики: по ним модель помнит, кто говорит, на «ты»
он или на «вы» и как шутит. Новые имена новелла собирает сама, а исправленное человеком модель уже не меняет.

Всё хранится в glossary.json рядом с программой. От окна этот модуль не зависит.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("tutor")

COMMON = "common"
WORD, NOTE, NAME, ABOUT = 160, 200, 80, 2000      # сколько знаков помещается в слово, заметку, название и рассказ
WORDS_MOST = 1000                                 # слов в одной книжке
SHOWN_MOST = 80                                   # столько слов уходит модели, если нельзя отобрать по тексту
TAIL_LINES, TAIL_CHARS = 60, 4000                 # сколько реплик помнит новелла
ME, FOUND = "me", "found"                         # слово записал человек или модель нашла его сама
CYRILLIC = ("ru", "uk")                           # языки перевода, которые пишутся кириллицей


@dataclass(frozen=True)
class Word:
    source: str
    target: str = ""        # пусто: не переводить
    note: str = ""          # кто или что это
    by: str = ME
    lang: str = ""          # для какого языка этот перевод, пусто: для любого


def clean(text, most: int) -> str:
    """Одна строка без лишних пробелов: слова и названия вписывают руками и приносит модель."""
    return re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(text or ""))).strip()[:most].strip()


def key(source: str) -> str:
    return clean(source, WORD).casefold()


def cyrillic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum("\u0400" <= c <= "\u052f" for c in letters) * 2 > len(letters)


def _asian(c: str) -> bool:
    return "\u2e80" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7af"


def pattern(source: str) -> re.Pattern:
    """Как найти слово в тексте: в любой форме (Молочко, Молочка) и даже если его перенесли на другую строку."""
    out = []
    for p in re.findall(r"\w+|[^\w\s]", source):
        if p.isalpha() and len(p) >= 3 and cyrillic(p):       # у русских слов меняется окончание
            stem = p[:len(p) - 2] if len(p) >= 6 else p[:-1] if p[-1].casefold() in "аеёийоуыьэюя" else p
            out.append(re.escape(stem) + (r"\w{0,4}" if len(p) >= 5 else r"\w{0,3}"))
        elif p.isalpha() and len(p) >= 3 and not any(map(_asian, p)):
            out.append(re.escape(p) + r"(?:['’]?e?s)?")
        else:
            out.append(re.escape(p))
    body = r"[\s/-]*".join(out)
    if any(map(_asian, source)):                              # в иероглифах слова не разделяются
        return re.compile(body, re.I)
    return re.compile(r"(?<!\w)" + body + r"(?!\w)", re.I)


def occurs(word: str, text: str) -> bool:
    return bool(word) and bool(pattern(word).search(text or ""))


def among(words: list[Word], text: str | None) -> list[Word]:
    """Слова, которые есть в этом тексте. Текст неизвестен (его ещё не прочитали): все, свои первыми."""
    if text is None:
        return sorted(words, key=lambda w: w.by != ME)[:SHOWN_MOST]
    return [w for w in words if occurs(w.source, text)]


def rules(words: list[Word], langs: dict | None = None) -> str:
    """Словарик строчками для модели. langs: как называются языки, если в разговоре их может быть несколько."""
    def row(w):
        about = [x for x in ("на " + langs[w.lang] if langs and w.lang in langs and w.target else "", w.note) if x]
        return f"- {w.source}" + (f" → {w.target}" if w.target else ": не переводить") + (f" ({'; '.join(about)})" if about else "")
    return "\n".join(map(row, words))


def fits(text: str, lang: str) -> bool:
    """Подходит ли алфавит этого слова языку."""
    return cyrillic(text) == (lang in CYRILLIC)


def language_of(target: str, lang: str) -> str:
    """Для какого языка записать этот перевод: для выбранного, если он похож на него, иначе для любого подходящего."""
    return lang if target and fits(target, lang) else ""


# согласные, по которым узнаётся имя, записанное другим алфавитом: Kaede и «Каэдэ», Молочко и Molochko
_SOUNDS = (("sch", "ш"), ("sh", "ш"), ("ch", "ч"), ("zh", "ж"), ("ts", "ц"), ("tz", "ц"), ("kh", ""), ("ph", "ф"), ("th", "т"), ("ck", "к"), ("x", "кс"), ("j", "ж"),
           ("дж", "ж"), ("тс", "ц"), ("щ", "ш"), ("з", "с"), ("х", ""), ("b", "б"), ("c", "к"), ("d", "д"), ("f", "ф"), ("g", "г"), ("k", "к"), ("l", "л"), ("m", "м"),
           ("n", "н"), ("p", "п"), ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("v", "в"), ("w", "в"), ("z", "с"))


def sound(word: str) -> str:
    """Согласные слова русскими буквами, без повторов подряд."""
    word = word.casefold()
    for a, b in _SOUNDS:
        word = word.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^бвгджклмнпрстфцчш]", "", word))


def _by_sound(source: str, said: str) -> bool:
    """Записано ли слово в переводе буквами другого алфавита, а не переведено."""
    heard = [sound(w) for w in re.findall(r"\w+", said)]
    want = [sound(w) for w in re.findall(r"\w+", source) if len(w) >= 3]
    return all(any(h == s or s and h.startswith(s) and len(h) == len(s) + 1 for h in heard) for s in want)


def broken(source: str, said: str, words: list[Word]) -> list[Word]:
    """Каких правил перевод не соблюдает."""
    out = []
    for w in among(words, source):
        if occurs(w.target or w.source, said):
            continue
        if not w.target and (any(map(_asian, w.source + said)) or cyrillic(w.source) != cyrillic(said) and _by_sound(w.source, said)):
            continue                                          # имя записали буквами нужного языка
        out.append(w)
    return out


# строчка от модели «запиши это в словарик»: «[+] Kaede = Каэдэ | одноклассница, она». Плюс: так просил человек, звёздочка:
# модель нашла новое имя сама
_ADD = re.compile(r"^[ \t]*[-*]?[ \t]*\[([+*])\][ \t]*(.+?)[ \t]*(?:=|→|->)[ \t]*([^|\n]*?)[ \t]*(?:\|[ \t]*([^\n]*?))?[ \t]*$")
_SAME = re.compile(r"^(?:=|-|не переводить|без перевода|оставить как есть)?$", re.I)


def new_word(line: str) -> tuple[str, str, str, str] | None:
    """(слово, перевод, заметка, кто записал) или None, если это обычная строка."""
    m = _ADD.match(line)
    if not m:
        return None
    source, target, note = (clean((x or "").strip("*«»\"“”`"), n) for x, n in zip(m.groups()[1:], (WORD, WORD, NOTE)))
    if not source or not re.search(r"\w", source):
        return None
    return source, "" if _SAME.match(target) or target.casefold() == source.casefold() else target, note, ME if m[1] == "+" else FOUND


def take(text: str) -> tuple[str, list[tuple[str, str, str, str]]]:
    """Ответ без строчек для словарика и сами эти строчки."""
    keep, found = [], []
    for line in (text or "").split("\n"):
        w = new_word(line)
        if w:
            found.append(w)
        else:
            keep.append(line)
    return ("\n".join(keep).rstrip() if found else text), found


def suggest(source: str, was: str, now: str) -> dict | None:
    """Что записать в словарик, когда человек поправил перевод надписи. Короткую надпись записываем целиком: {source, target}. В
    длинной поменяли слово или два: {target, options}, а из каких слов оригинала оно вышло, человек покажет сам."""
    source, was, now = (" ".join(x.replace(" / ", " ").split()) for x in (source, was, now))
    if now.casefold() == was.casefold():
        return None
    if len(source) <= 40 and len(re.findall(r"\w+", source)) <= 3 and not re.search(r"[.!?…,;:]$", source):
        return {"source": source, "target": now}
    a, b = (re.findall(r"\w+(?:[-’']\w+)*", x) for x in (was, now))
    ops = [o for o in difflib.SequenceMatcher(None, [x.casefold() for x in a], [x.casefold() for x in b], False).get_opcodes() if o[0] != "equal"]
    if len(ops) != 1 or not 0 < ops[0][4] - ops[0][3] <= 3:
        return None
    return {"target": " ".join(b[ops[0][3]:ops[0][4]]), "options": list(dict.fromkeys(w for w in re.findall(r"\w+(?:[-’']\w+)*", source) if any(c.isalpha() for c in w)))[:40]}


class Glossary:
    """Книжки со словами. Методы можно звать из любых потоков, каждая перемена сразу записывается."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._books: list[dict] = [self._blank(COMMON, "")]
        try:
            if self.path.exists():
                self._load(json.loads(self.path.read_text("utf-8")))
        except Exception:                                     # испорченный файл не должен мешать переводить
            log.exception("glossary.json")
            try:
                os.replace(self.path, self.path.with_suffix(".broken.json"))
            except OSError:
                pass

    @staticmethod
    def _blank(ident: str, name: str) -> dict:
        return {"id": ident, "name": name, "about": "", "learn": ident != COMMON, "words": [], "tail": [], "at": time.time()}

    def _load(self, data: dict) -> None:
        books = [self._book_of(b) for b in data.get("books") or [] if isinstance(b, dict) and b.get("id")]
        if not any(b["id"] == COMMON for b in books):
            books.insert(0, self._blank(COMMON, ""))
        self._books = sorted(books, key=lambda b: b["id"] != COMMON)

    def _book_of(self, raw: dict) -> dict:
        b = self._blank(str(raw["id"]), clean(raw.get("name"), NAME))
        b["about"], b["learn"] = str(raw.get("about") or "")[:ABOUT], raw.get("learn") is not False and b["id"] != COMMON
        b["at"] = float(raw.get("at") or 0)
        seen = set()
        for w in raw.get("words") or []:
            if isinstance(w, dict) and key(w.get("source")) and key(w["source"]) not in seen:
                seen.add(key(w["source"]))
                b["words"].append(self._word(w["source"], w.get("target"), w.get("note"), w.get("by"), w.get("lang")))
        b["tail"] = [[str(x)[:600] for x in p[:2]] for p in raw.get("tail") or [] if isinstance(p, (list, tuple)) and len(p) >= 2][-TAIL_LINES:]
        return b

    @staticmethod
    def _word(source, target, note, by, lang) -> dict:
        source, target = clean(source, WORD), clean(target, WORD)
        target = "" if target.casefold() == source.casefold() else target
        return {"source": source, "target": target, "note": clean(note, NOTE), "by": FOUND if by == FOUND else ME, "lang": str(lang or "")[:8] if target else ""}

    def _save(self) -> None:
        tmp = self.path.with_name(self.path.name + ".part")
        try:
            tmp.write_text(json.dumps({"v": 1, "books": self._books}, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("glossary.json")

    def _find(self, ident) -> dict | None:
        return next((b for b in self._books if b["id"] == ident), None)

    # ---------------------------------------------------------------- книжки

    def has(self, ident) -> bool:
        return self._find(ident) is not None

    def books(self) -> list[dict]:
        """Для окна: общая книжка и новеллы, недавние первыми."""
        with self._lock:
            novels = sorted((b for b in self._books if b["id"] != COMMON), key=lambda b: -b["at"])
            return [{"id": b["id"], "name": b["name"], "words": len(b["words"]), "tail": len(b["tail"])} for b in [self._find(COMMON)] + novels]

    def book(self, ident) -> dict | None:
        """Книжка целиком: слова человека первыми, потом найденные."""
        with self._lock:
            b = self._find(ident)
            return None if b is None else {k: b[k] for k in ("id", "name", "about", "learn")} | {
                "words": [dict(w) for w in sorted(b["words"], key=lambda w: w["by"] != ME)], "tail": len(b["tail"])}

    def add(self, name: str) -> str:
        """Новая новелла. Такая уже есть: берём её."""
        name = clean(name, NAME) or "Новелла"
        with self._lock:
            old = next((b for b in self._books if b["id"] != COMMON and b["name"].casefold() == name.casefold()), None)
            if old:
                return old["id"]
            b = self._blank("n" + uuid.uuid4().hex[:10], name)
            self._books.append(b)
            self._save()
            return b["id"]

    def edit(self, ident, name=None, about=None, learn=None) -> bool:
        with self._lock:
            b = self._find(ident)
            if b is None or ident == COMMON:
                return False
            if name is not None:
                b["name"] = clean(name, NAME) or b["name"]
            if about is not None:
                b["about"] = str(about).strip()[:ABOUT]
            if learn is not None:
                b["learn"] = bool(learn)
            self._save()
            return True

    def drop(self, ident) -> bool:
        with self._lock:
            if ident == COMMON or not self.has(ident):
                return False
            self._books = [b for b in self._books if b["id"] != ident]
            self._save()
            return True

    def forget(self, ident) -> None:
        """Забыть последние реплики, слова остаются."""
        with self._lock:
            b = self._find(ident)
            if b and b["tail"]:
                b["tail"] = []
                self._save()

    # ---------------------------------------------------------------- слова

    def put(self, ident, source: str, target: str = "", note: str = "", by: str = ME, lang: str = "", old: str = "") -> dict | None:
        """Записать или исправить слово. old: как оно называлось раньше, если меняют само слово. Найденное моделью не заменяет
        того, что записал человек. Возвращает запись или None."""
        w = self._word(source, target, note, by, lang)
        with self._lock:
            b = self._find(ident)
            if b is None or not key(w["source"]):
                return None
            at = next((i for i, x in enumerate(b["words"]) if key(x["source"]) == key(old or w["source"])), None)
            twin = next((i for i, x in enumerate(b["words"]) if key(x["source"]) == key(w["source"]) and i != at), None)
            if by == FOUND and (at is not None or twin is not None or ident != COMMON and self._knows(COMMON, w["source"])):
                return None
            if at is None and len(b["words"]) >= WORDS_MOST:
                return None
            if at is None:
                b["words"].append(w)
            else:
                b["words"][at] = w
                if twin is not None:                          # слово переименовали в уже записанное
                    del b["words"][twin]
            b["at"] = time.time()
            self._save()
            return dict(w)

    def _knows(self, ident, source: str) -> bool:
        b = self._find(ident)
        return bool(b) and any(key(x["source"]) == key(source) for x in b["words"])

    def remove(self, ident, source: str) -> bool:
        with self._lock:
            b = self._find(ident)
            left = [x for x in b["words"] if key(x["source"]) != key(source)] if b else []
            if b is None or len(left) == len(b["words"]):
                return False
            b["words"] = left
            self._save()
            return True

    def words(self, ident, lang: str | None) -> list[Word]:
        """Что действует сейчас: общие слова и слова новеллы, одинаковые берём из новеллы. lang: на какой язык переводим. Перевод,
        записанный для другого языка, не подходит, зато «Молочко → Molochko» работает и обратно, когда переводят на русский.
        На другие языки назад не переводим: латинскими буквами слово записано, скорее всего, по-английски. None: язык решится в
        разговоре, берём всё как записано."""
        with self._lock:
            out: dict[str, Word] = {}
            for b in (self._find(COMMON), self._find(ident) if ident and ident != COMMON else None):
                for x in b["words"] if b else ():
                    w = Word(x["source"], x["target"], x["note"], x["by"], x["lang"])
                    if w.target and lang and w.lang != lang:
                        if (lang == "en" or lang in CYRILLIC) and fits(w.source, lang) and not fits(w.target, lang):
                            w = Word(w.target, w.source, w.note, w.by, lang)
                        elif w.lang or not fits(w.target, lang):
                            continue
                    out[key(w.source)] = w
            return list(out.values())

    # ---------------------------------------------------------------- что было раньше

    def remember(self, ident, pairs) -> None:
        """Реплики новеллы и их перевод. Кнопки и меню игры контекста не дают."""
        with self._lock:
            b = self._find(ident)
            if b is None or ident == COMMON:
                return
            fresh = [[re.sub(r"\s*/\s*|\s+", " ", str(x)).strip()[:600] for x in p] for p in pairs]
            fresh = [p for p in fresh if p[0] and p[1] and _speech(p[0])]
            if not fresh:
                return
            again = {p[0].casefold() for p in fresh}          # то же место перевели ещё раз
            b["tail"] = ([p for p in b["tail"] if p[0].casefold() not in again] + fresh)[-TAIL_LINES:]
            b["at"] = time.time()
            self._save()

    def tail(self, ident, most: int = TAIL_CHARS) -> list[tuple[str, str]]:
        """Последние реплики, сколько поместится."""
        with self._lock:
            b, out = self._find(ident), []
            for a, z in reversed(b["tail"] if b else []):
                most -= len(a) + len(z)
                if most < 0:
                    break
                out.append((a, z))
            return out[::-1]


def _speech(text: str) -> bool:
    """Похоже на реплику или фразу, а не на надпись на кнопке."""
    if any(map(_asian, text)):
        return len(text) >= 6
    return len(text.split()) >= 3 or bool(re.search(r"[.!?…»”\"]\s*$", text)) and len(text) >= 4
