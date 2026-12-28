"""История разговоров.

Каждый разговор лежит в своей папке history/<номер>/: chat.json с репликами и папка img
с картинками, которые в нём были. Ключи, настройки и голос сюда не попадают. Если вся
история становится больше предела (по умолчанию 1000 МБ), самые старые разговоры
удаляются сами, кроме того, что открыт сейчас.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path

import core

log = logging.getLogger("tutor")
CHAT_FILE = "chat.json"
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
_TITLE_MAX = 60


def new_id(now: float | None = None) -> str:
    """Номер разговора: дата и время начала плюс немного случайного, по нему же сортируется."""
    t = time.localtime(now if now is not None else time.time())
    return time.strftime("%Y%m%d-%H%M%S", t) + "-" + uuid.uuid4().hex[:4]


def _plain(text: str) -> str:
    """Текст без блоков кода, устной части и разметки, одной строкой."""
    t = re.sub(r"```.*?(```|$)", " ", text or "", flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[*_`#>|]+", "", t)
    t = re.sub(r"\[(.*?)\]\([^)]*\)", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


def _cut(text: str, n: int = _TITLE_MAX) -> str:
    text = text.strip()
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0].rstrip(",.;:!?—- ")
    return (cut or text[:n]) + "…"


def make_title(turns: list, default_questions=()) -> str:
    """Название разговора: первый вопрос, а если это был снимок без слов или «Оценить работу»,
    то первая строка ответа."""
    first = next((t for t in turns if t.role == "user"), None)
    if first is None:
        return "Разговор"
    if first.kind == "file":  # разговор о файле: его имя и первый вопрос
        q = next((_plain(t.text) for t in turns if t.role == "user" and not t.kind), "")
        return _cut(str((first.data or {}).get("title") or "Файл") + (": " + q if q else ""))
    q = _plain(first.text)
    if (first.data or {}).get("reply"):  # переводчик: что переводили
        return _cut("Перевод: " + (first.images[0].label if first.images else q))
    generic = (not q or (bool(first.images) and q == core.IMAGE_ONLY_CAPTION)
               or q in {_plain(d) for d in default_questions if d}
               or q.startswith(core.RATE_PHRASE) or "Оцени мою работу" in q)
    if not generic:
        return _cut(q)
    answer = next((t for t in turns if t.role == "assistant"), None)
    if answer is not None:
        for line in re.sub(r"```.*?(```|$)", "\n", answer.text or "", flags=re.S).splitlines():
            line = _plain(line)
            if len(line) >= 3:
                return ("Оценка: " if first.review else "") + _cut(line, _TITLE_MAX - (8 if first.review else 0))
    if first.review:
        return "Оценка работы"
    if first.images:
        return _cut("Снимок: " + first.images[0].label)
    return _cut(q) or "Разговор"


_FILE = re.compile(r"([^\\/:*?\"<>|\[\]@«»]+?\.(?:ai|ait|eps|pdf|svg|psd|psb|psdt|tiff?|png|jpe?g|webp))(?=\*?\s*(?:@|\]|»|$|\s-\s|\s\(|\s\[))",
                   re.I)
_APP_PREFIX = re.compile(r"^\s*Adobe (?:Illustrator|Photoshop)(?:\s+CC)?(?:\s+\d{2,4})?\s+-\s+", re.I)  # «Adobe Illustrator 2025 - Кот.ai»
_TAG = re.compile(r"\s*\[[^\].]*\]")  # «[Восстановлен]», «[Recovered]»: в имя работы не входит
_VERSION = re.compile(r"[\s_\-.]*(?:(?:v|ver|вер|версия)\s*)?\d{1,3}$|[\s_\-.]*(?:copy|копия|final|финал|new|новый)$", re.I)


def work_of(title) -> tuple[str, str]:
    """(ключ, название) работы по заголовку окна или пути файла: имя файла без расширения и номера
    версии, «Кот_002.ai» и «Кот_003.ai» дают одну работу. ("", ""), если имени файла не видно."""
    t = _TAG.sub("", _APP_PREFIX.sub("", str(title or "")))
    m = _FILE.search(t)  # путь до файла в имя не попадает: слэши в имя не входят
    if m is None:
        return "", ""
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", m.group(1).strip(" -")).strip()
    base = stem
    while True:
        b2 = _VERSION.sub("", base).strip(" _-.")
        if b2 == base or not b2:
            break
        base = b2
    key = re.sub(r"[\s_\-.]+", " ", base.lower()).strip()
    return key, re.sub(r"\s+", " ", base.replace("_", " ")).strip()


def is_rating(t: dict) -> bool:
    """Реплика из chat.json: вопрос с кнопки «Оценить работу»."""
    return t.get("role") == "user" and bool(t.get("review")) and str(t.get("text", "")).lstrip().startswith(core.RATE_PHRASE)


def _ext(media_type: str) -> str:
    return "jpg" if media_type == "image/jpeg" else "png"


def turn_to_dict(t) -> dict:
    d = {"id": t.id, "role": t.role, "text": t.text, "at": t.at,
         "images": [{"id": r.id, "file": f"{r.id}.{_ext(r.media_type)}", "media_type": r.media_type,
                     "w": r.w, "h": r.h, "label": r.label} for r in t.images]}
    if t.review:
        d["review"] = t.review
    if getattr(t, "usage", None):
        d["usage"] = t.usage
    if getattr(t, "kind", ""):
        d["kind"] = t.kind
    if getattr(t, "check", None):
        d["check"] = t.check
    if getattr(t, "files", None):
        d["files"] = t.files
    if getattr(t, "data", None):
        d["data"] = t.data
    return d


class History:
    def __init__(self, folder: Path, max_mb: float = 1000):
        self.folder = Path(folder)
        self.max_mb = float(max_mb or 0)

    # ---------- запись
    def save(self, chat_id: str, turns: list, program: str = "illustrator",
             default_questions=(), meta: dict | None = None) -> dict | None:
        """Сохранить разговор целиком. Пустой разговор удаляется из истории. meta: для журналов
        оценок kind, work (название работы) и keys (по каким именам файлов её узнавать).
        Возвращает краткие сведения о нём (как в list) или None."""
        if not _ID.match(str(chat_id or "")):
            raise ValueError("непонятный номер разговора")
        d = self.folder / chat_id
        if not turns:
            self.delete(chat_id)
            return None
        img = d / "img"
        img.mkdir(parents=True, exist_ok=True)
        keep = set()
        for t in turns:
            for r in t.images:
                name = f"{r.id}.{_ext(r.media_type)}"
                keep.add(name)
                p = img / name
                if not p.exists() and r.b64:
                    tmp = p.with_suffix(p.suffix + ".part")
                    tmp.write_bytes(base64.b64decode(r.b64))
                    os.replace(tmp, p)
        for p in img.iterdir():  # картинки удалённых реплик больше не нужны
            if p.is_file() and p.name not in keep:
                p.unlink(missing_ok=True)
        old = self._read(chat_id) or {}
        now = time.time()
        data = {"v": 1, "id": chat_id, "title": make_title(turns, default_questions),
                "created": old.get("created") or min((t.at for t in turns if t.at), default=now),
                "updated": now, "program": old.get("program") or program,
                "turns": [turn_to_dict(t) for t in turns]}
        for k in ("kind", "work", "keys"):  # сведения журнала: новые важнее, иначе прежние
            v = (meta or {}).get(k, old.get(k))
            if v not in (None, "", []):
                data[k] = v
        tmp = d / (CHAT_FILE + ".part")
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        os.replace(tmp, d / CHAT_FILE)
        self.prune(keep=chat_id)
        return self._brief(data, d)

    def set_meta(self, chat_id: str, **meta) -> bool:
        """Поменять сведения разговора (например, название журнала), реплики не трогая."""
        data = self._read(chat_id) if _ID.match(str(chat_id or "")) else None
        if data is None:
            return False
        data.update({k: v for k, v in meta.items() if v is not None})
        d = self.folder / chat_id
        tmp = d / (CHAT_FILE + ".part")
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        os.replace(tmp, d / CHAT_FILE)
        return True

    def delete(self, chat_id: str) -> bool:
        if not _ID.match(str(chat_id or "")):
            return False
        d = self.folder / chat_id
        if not d.exists():
            return False
        shutil.rmtree(d, ignore_errors=True)
        return True

    def clear(self, keep: str | None = None) -> int:
        n = 0
        for item in self.list():
            if item["id"] != keep and self.delete(item["id"]):
                n += 1
        return n

    def prune(self, keep: str | None = None) -> list[str]:
        """Самые старые разговоры уходят, пока вся история не станет меньше предела."""
        if self.max_mb <= 0:
            return []
        items = self.list()
        total = sum(i["size"] for i in items)
        limit = self.max_mb * 1024 * 1024
        gone = []
        for item in reversed(items):  # от старых к новым
            if total <= limit:
                break
            if item["id"] == keep:
                continue
            if self.delete(item["id"]):
                total -= item["size"]
                gone.append(item["id"])
        if gone:
            log.info("history: removed %d old chats to stay under %s MB", len(gone), self.max_mb)
        return gone

    # ---------- чтение
    def _read(self, chat_id: str) -> dict | None:
        p = self.folder / chat_id / CHAT_FILE
        try:
            data = json.loads(p.read_text("utf-8"))
            return data if isinstance(data, dict) and isinstance(data.get("turns"), list) else None
        except (OSError, ValueError):
            return None

    @staticmethod
    def _size(d: Path) -> int:
        return sum(p.stat().st_size for p in d.rglob("*") if p.is_file())

    def _brief(self, data: dict, d: Path) -> dict:
        turns = data.get("turns") or []
        out = {"id": data["id"], "title": data.get("title") or "Разговор",
               "created": float(data.get("created") or 0), "updated": float(data.get("updated") or 0),
               "program": data.get("program") or "illustrator",
               "count": sum(1 for t in turns if t.get("role") in ("user", "assistant") and t.get("kind") not in core.START_KINDS),
               "images": sum(len(t.get("images") or []) for t in turns), "size": self._size(d),
               "evals": sum(1 for t in turns if is_rating(t))}
        for k in ("kind", "work", "keys"):
            if data.get(k):
                out[k] = data[k]
        return out

    def list(self) -> list[dict]:
        """Разговоры, свежие первыми."""
        if not self.folder.is_dir():
            return []
        out = []
        for d in self.folder.iterdir():
            if not d.is_dir() or not _ID.match(d.name):
                continue
            data = self._read(d.name)
            if data and data.get("id") == d.name:
                out.append(self._brief(data, d))
        out.sort(key=lambda i: (i["updated"], i["id"]), reverse=True)
        return out

    def latest(self) -> dict | None:
        items = self.list()
        return items[0] if items else None

    def size(self) -> int:
        return sum(i["size"] for i in self.list())

    def load(self, chat_id: str, tmp_dir: Path) -> tuple[dict, list]:
        """Разговор и его реплики (core.Turn). Картинки кладутся в tmp_dir, чтобы окно их показало."""
        if not _ID.match(str(chat_id or "")):
            raise ValueError("непонятный номер разговора")
        data = self._read(chat_id)
        if data is None:
            raise FileNotFoundError("такого разговора в истории нет")
        img = self.folder / chat_id / "img"
        tmp_dir = Path(tmp_dir)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        turns = []
        for t in data["turns"]:
            if t.get("role") not in ("user", "assistant"):
                continue
            recs = []
            for r in t.get("images") or []:
                name = str(r.get("file") or "")
                p = img / name
                if not re.match(r"^[0-9a-f]{6,32}\.(png|jpg)$", name) or not p.exists():
                    continue  # картинку удалили руками: реплика остаётся, без неё
                raw = p.read_bytes()
                if not (tmp_dir / name).exists():
                    (tmp_dir / name).write_bytes(raw)
                recs.append(core.ImageRec(str(r.get("id") or name.split(".")[0]), f"tmp/{name}",
                                          base64.b64encode(raw).decode("ascii"),
                                          r.get("media_type") or "image/png", int(r.get("w") or 0),
                                          int(r.get("h") or 0), str(r.get("label") or "картинка")))
            turn = core.Turn(t["role"], str(t.get("text") or ""), recs, id=int(t.get("id") or 0),
                             review=core.review_mode(t.get("review")), at=float(t.get("at") or 0))
            if t.get("usage"):
                turn.usage = t["usage"]
            if t.get("kind"):
                turn.kind = str(t["kind"])
            if isinstance(t.get("check"), dict):
                turn.check = t["check"]
            if isinstance(t.get("files"), list):
                turn.files = [f for f in t["files"] if isinstance(f, dict) and f.get("id")]
            if isinstance(t.get("data"), dict):
                turn.data = t["data"]
            turns.append(turn)
        return self._brief(data, self.folder / chat_id), turns

    def thumb(self, chat_id: str, size: tuple[int, int] = (120, 76)) -> str:
        """Маленькая картинка последнего снимка разговора (data:image/jpeg) или ""."""
        data = self._read(chat_id) if _ID.match(str(chat_id or "")) else None
        if not data:
            return ""
        for t in reversed(data["turns"]):
            for r in reversed(t.get("images") or []):
                p = self.folder / chat_id / "img" / str(r.get("file") or "")
                if p.exists() and re.match(r"^[0-9a-f]{6,32}\.(png|jpg)$", p.name):
                    try:
                        from PIL import Image
                        import io
                        with Image.open(p) as im:
                            im = im.convert("RGB")
                            im.thumbnail((size[0] * 2, size[1] * 2))
                            buf = io.BytesIO()
                            im.save(buf, "JPEG", quality=72)
                        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                    except Exception:
                        return ""
        return ""