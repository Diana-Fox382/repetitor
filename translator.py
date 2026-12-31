"""Переводчик: разговор о языках и снимки, которые возвращаются с переводом на том же месте.

Снимок можно вернуть двумя способами. Быстро: слова переводит обычная модель, а рисует их поверх снимка сама программа
(screentext.py). Картинкой: снимок заново рисует модель, которая умеет править картинки (GPT Image, Gemini Image). Модели
для разговора этого не умеют, поэтому для рисования нужна отдельная. Здесь всё, что не зависит от окна: какие модели
рисуют и какие лучше переводят словами, на каком из сохранённых ключей они есть, в каком виде отправить картинку, как
достать из ответа готовую и вернуть ей форму снимка. Сам разговор, история и кнопки в tutor.py.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
import threading
import time
import uuid
from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageChops, ImageFilter, ImageStat

import connections
import core

log = logging.getLogger("tutor")

OWN = "own"                                  # свой ключ переводчика, а не одно из сохранённых подключений
REPLIES = ("fast", "picture", "text")        # чем отвечать на снимок: словами поверх него, новой картинкой или текстом
LANGS = {  # на какой язык переводим: код -> (на какой, на каком)
    "ru": ("русский", "русском"), "en": ("английский", "английском"), "uk": ("украинский", "украинском"), "de": ("немецкий", "немецком"),
    "fr": ("французский", "французском"), "es": ("испанский", "испанском"), "it": ("итальянский", "итальянском"), "pt": ("португальский", "португальском"),
    "pl": ("польский", "польском"), "cs": ("чешский", "чешском"), "tr": ("турецкий", "турецком"), "zh": ("китайский", "китайском"),
    "ja": ("японский", "японском"), "ko": ("корейский", "корейском"),
}
QUALITIES = ("high", "medium", "low", "auto")
CAPTION = "Переведи"                         # вопрос, если прислали только картинку
SCREEN = "Переведи на экране"                # вопрос, если место выбрали прямо на экране
DONE = "Готово: та же картинка с переводом."  # так ответ картинкой выглядит в истории и для модели, которая отвечает текстом
AT_ONCE = 3                                  # столько картинок рисуется одновременно
READ_SECONDS = 600                           # с лучшим качеством одна картинка бывает дольше трёх минут
SIDE, PIXELS = 12_000, 16_000_000            # снимок хранится крупным: по уменьшенному мелкий текст не разобрать, а страницы бывают длинными
TEXT_SIDE, TEXT_PIXELS = 2576, 3_750_000     # а таким его видит модель, которая переводит текстом. Длинный идёт к ней кусками
RETRIES, PAUSE = 2, 4.0                      # перегруженную модель просим ещё раз, с паузами
HEAVY, LIGHT = 4_000_000, 700_000            # каким файлом уходит картинка: обычно и если провайдер счёл его слишком большим
MAX_LIST, MAX_PICTURE = 5_000_000, 60_000_000  # больше этого не читаем: список моделей и готовая картинка


class Stopped(Exception):
    """Нажали «Остановить»."""


class DrawError(core.ApiError):
    """Картинка не получилась. fix: что поможет: "setup" (другой ключ или модель), "text" (перевести текстом) или "".
    again: через сколько секунд стоит повторить. plainer: провайдер не понял запрос, стоит попросить проще."""

    def __init__(self, text: str, fix: str = "", again: float = 0, plainer: bool = False, no_place: bool = False):
        super().__init__(text)
        self.fix, self.again, self.plainer, self.no_place = fix, again, plainer, no_place


# --------------------------------------------------------------------------
# Кто умеет рисовать
# --------------------------------------------------------------------------

_NOT_FOR_THIS = re.compile(r"embed|vision|caption|moderat|upscal|remov|background|vector|svg|video|audio|tts|dall-?e|imagen|rerank", re.I)


def painter_rank(model: str, types=()) -> tuple | None:
    """Место модели в списке: чем меньше, тем лучше она меняет надписи на готовой картинке. None: такая не рисует.
    types: что о модели говорит сам провайдер (supported_endpoint_types)."""
    m = str(model or "").lower().rsplit("/", 1)[-1]
    if _NOT_FOR_THIS.search(m):
        return None
    version = re.search(r"\d+(?:\.\d+)?", m)
    version = -float(version[0]) if version else 0.0
    if "gpt-image" in m or "chatgpt-image" in m:  # Sunburst точнее правит, Flare быстрее
        return 0, version, 0 if "sunburst" in m else 2 if "flare" in m else 3 if "mini" in m else 1, m
    if "banana" in m or ("gemini" in m and "image" in m):
        return 1, 0 if "pro" in m else 2 if "flash" in m or "lite" in m else 1, version, m
    if re.search(r"image|kontext|seedream|seededit|flux", m) or "image-generation" in (types or ()):
        return 2, 0, 0, m
    return None


def api_url(base_url: str, path: str) -> str:
    """Адрес провайдера с нужным концом. Подключение могло быть записано и для формата Anthropic."""
    base = re.sub(r"/(messages|chat/completions)$", "", (base_url or "").strip().rstrip("/"))
    return core.endpoint_url(base, "openai")[:-len("/chat/completions")] + path


def models(conn: dict, words: bool = False) -> list[str]:
    """Модели этого ключа, которые умеют рисовать, лучшие первыми. words: наоборот, те, что переводят словами. Спросить
    список ничего не стоит."""
    key = str(conn.get("api_key") or "")
    if not re.fullmatch(r"[!-~]{1,512}", key):
        raise ValueError("Вставь ключ без пробелов.")
    router = connections.openrouter_url(conn.get("base_url", ""))
    url = connections.OPENROUTER_URL + "/images/models" if router and not words else api_url(conn.get("base_url", ""), "/models")
    try:
        with requests.get(url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"}, timeout=(6, 12),
                          allow_redirects=False, stream=True) as r:
            if r.status_code in (401, 403):
                raise ValueError("Ключ не подошёл.")
            if r.status_code != 200:
                raise ValueError(f"Провайдер не отдал список моделей (ошибка {r.status_code}). ID модели можно вписать вручную.")
            data = json.loads(_read(r, MAX_LIST))
    except requests.exceptions.RequestException:
        raise ValueError("Не получилось подключиться. Проверь адрес и интернет.") from None
    except (ValueError, RecursionError) as e:
        if type(e) is ValueError:
            raise
        raise ValueError("Провайдер прислал непонятный список моделей.") from None
    found = {}
    for it in (data.get("data") if isinstance(data, dict) else None) or []:
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not 0 < len(it["id"]) <= 200:
            continue
        if words:
            score = words_score(it["id"])
            if score:
                found[it["id"]] = -score[0], it["id"]
            continue
        sees = (it.get("architecture") or {}).get("input_modalities") if isinstance(it.get("architecture"), dict) else None
        rank = painter_rank(it["id"], it.get("supported_endpoint_types") or ())
        if rank and (sees is None or "image" in sees):  # рисует, но чужую картинку не видит: переводить нечего
            found[it["id"]] = rank
    return sorted(found, key=found.get)


def host_name(base_url: str) -> str:
    try:
        return urlsplit(base_url).hostname or "свой ключ"
    except ValueError:
        return "свой ключ"


def saved(cfg: dict) -> list[dict]:
    """Сохранённые подключения, которыми можно рисовать: то, что выбрано в чате, первым."""
    items = [{"id": p["id"], "name": p["name"] or host_name(p["base_url"]), "base_url": p["base_url"], "api_key": p["api_key"]}
             for p in cfg.get("connection_profiles") or [] if p.get("base_url") and p.get("api_key")]
    return sorted(items, key=lambda c: c["id"] != cfg.get("active_profile"))


def connection(cfg: dict) -> dict | None:
    """Чьим ключом рисовать. None: ещё не выбрано или такого подключения больше нет."""
    who = cfg.get("translator_connection") or ""
    if who == OWN:
        base, key = str(cfg.get("translator_base_url") or "").strip(), str(cfg.get("translator_api_key") or "").strip()
        return {"id": OWN, "name": host_name(base), "base_url": base, "api_key": key} if base and key else None
    return next((c for c in saved(cfg) if c["id"] == who), None)


def painter(cfg: dict) -> dict | None:
    """Кто рисует: подключение, модель и качество. None: ещё не выбрано."""
    c, model = connection(cfg), str(cfg.get("translator_model") or "").strip()
    quality = cfg.get("translator_quality")
    return c | {"model": model, "quality": quality if quality in QUALITIES else QUALITIES[0]} if c and model else None


# --------------------------------------------------------------------------
# Кто переводит словами
# --------------------------------------------------------------------------

# Оценка семейства для перевода и тонкой работы со словами (игра слов, цитаты, тон), для какой версии она дана, сколько
# прибавляет следующая версия и дорогая ли модель. По сравнениям осени и декабря 2026 года: lingo.dev (русский язык),
# RUVDS (перевод рассказа с каламбуром), литературный тест dev.to, соревнование по игре слов JOKER.
_WORDS = (
    (r"gpt.*\bastra\b", 101, 6.2, True), (r"gpt.*\bsol\b", 100, 6.2, False), (r"gpt.*\bterra\b", 96, 6.2, False),
    (r"gemini.*\b(?:carbon|neon)\b", 93, 4.0, False), (r"gemini.*\bflash\b", 92, 3.8, False), (r"gemini.*\bpro\b", 84, 3.1, False),
    (r"claude.*\bfable\b", 88, 5.2, True), (r"claude.*\bopus\b", 87, 5.5, True), (r"claude.*\bsonnet\b", 84, 5.6, False),
    (r"^gpt-?\d", 86, 5.5, False), (r"\bglm\b", 85, 5.3, False), (r"\bdeepseek\b", 81, 4.0, False), (r"\bqwen", 78, 3.5, False),
)
_NOT_WORDS = re.compile(r"embed|image|imagen|vision-?only|audio|tts|realtime|transcri|whisper|moderat|rerank|video|veo|sora|codex|search|computer|guard|ocr|banana", re.I)


def words_score(model: str) -> tuple[float, bool] | None:
    """Насколько хорошо модель переводит: (оценка, дорогая ли она). None: о такой модели ничего не известно."""
    m = str(model or "").lower().rsplit("/", 1)[-1]
    if _NOT_WORDS.search(m):
        return None
    number = re.search(r"(?<![\d.])(\d{1,2})(?:[.-](\d))?(?![\d])", m)
    version = float(f"{number[1]}.{number[2] or 0}") if number else 0.0
    for pattern, score, known, dear in _WORDS:
        if re.search(pattern, m) and version:
            score += max(-40.0, min(12.0, (version - known) * 10))
            return score - (10 if re.search(r"\b(?:mini|nano|lite|small|tiny)\b", m) else 0), dear
    return None


def speaker(cfg: dict) -> dict:
    """Настройки для модели, которая переводит словами: своя, если она выбрана, иначе та же, что в обычном чате."""
    out, model = dict(cfg), str(cfg.get("translator_words_model") or "").strip()
    who = cfg.get("translator_words_connection") or cfg.get("active_profile")
    p = next((p for p in cfg.get("connection_profiles") or [] if p["id"] == who), None)
    if model and p and p.get("base_url") and p.get("api_key"):
        known = next((m for m in p.get("models") or [] if m.get("model") == model), {})
        out |= {k: p[k] for k in connections.PROVIDER_FIELDS} | {"model": model}
        out |= {k: known.get(k, d) for k, d in (("price_in", 0), ("price_out", 0), ("price_cached", -1.0))}
        out["price_currency"] = known.get("price_currency") or cfg.get("price_currency") or "₽"
    return out


def words_search(cfg: dict, most: int = 12) -> list[dict]:
    """Модели на сохранённых ключах, которые хорошо переводят, лучшие первыми: {connection, name, model, dear}."""
    conns, seen = [], set()
    for c in saved(cfg):
        if (c["base_url"], c["api_key"]) not in seen:
            seen.add((c["base_url"], c["api_key"]))
            conns.append(c)

    def look(c: dict) -> list[str]:
        try:
            return models(c, words=True)
        except ValueError as e:
            log.info("translator words: %s: %s", host_name(c["base_url"]), e)
        except Exception:
            log.exception("translator words")
        return []
    if not conns:
        return []
    with ThreadPoolExecutor(6) as pool:
        lists = list(pool.map(look, conns))
    found = [(-words_score(m)[0], i, m) for i, names in enumerate(lists) for m in names]
    return [{"connection": conns[i]["id"], "name": conns[i]["name"], "model": m, "dear": words_score(m)[1]} for _, i, m in sorted(found)[:most]]


def advice(cfg: dict, found: list[dict]) -> dict | None:
    """Стоит ли предложить другую модель для переводов: лучшая из недорогих, если она заметно сильнее нынешней."""
    best = next((x for x in found if not x["dear"]), None)
    now = words_score(speaker(cfg).get("model", ""))
    return best if best and best["model"] != speaker(cfg).get("model") and words_score(best["model"])[0] >= (now[0] if now else 60) + 4 else None


def search(cfg: dict) -> dict | None:
    """Найти среди сохранённых ключей тот, на котором есть модель для картинок, и лучшую из них."""
    conns, seen = [], set()
    chosen = connection(cfg)  # ключ уже выбран, не хватает только модели
    for c in [chosen] if chosen else saved(cfg):
        if (c["base_url"], c["api_key"]) not in seen:
            seen.add((c["base_url"], c["api_key"]))
            conns.append(c)

    def look(c: dict) -> list[str]:
        try:
            return models(c)
        except ValueError as e:
            log.info("translator: %s: %s", host_name(c["base_url"]), e)
        except Exception:
            log.exception("translator models")
        return []
    if not conns:
        return None
    with ThreadPoolExecutor(6) as pool:
        lists = list(pool.map(look, conns))
    best = min(((painter_rank(m, ("image-generation",)), i, m) for i, found in enumerate(lists) for m in found[:1]), default=None)
    return {"connection": conns[best[1]]["id"], "model": best[2]} if best else None


# --------------------------------------------------------------------------
# О чём просят
# --------------------------------------------------------------------------

def foreign(text: str) -> bool:
    """Чужой текст, который вставили перевести: русских букв в нём почти нет."""
    letters = [c for c in text or "" if c.isalpha()]
    return len(letters) >= 12 and sum("\u0400" <= c <= "\u04ff" for c in letters) < len(letters) * .3


def reply_kind(text: str, fresh: bool, earlier: str, mode: str) -> str:
    """Чем отвечать. Новый снимок (fresh): как выбрано под полем ввода. Без снимка вопрос и вставленный текст ждут слов, а
    просьба вроде «кнопку назови иначе» правит последнюю картинку. earlier: чем была эта картинка (fast, picture или "")."""
    if mode not in ("picture", "fast"):
        return "text"
    if fresh:
        return mode
    return earlier if earlier and edits(text) else "text"


# похоже на просьбу поправить картинку: «кнопку назови Готово», «сделай на ты», «имена не трогай»
_EDIT = re.compile(r"кнопк|надпис|назов|назыв|картинк|снимк|перевед|переводи|перевод|заголов|подпис|меню|шрифт|букв|строк|слов[оа]|имен|названи|сделай|замени|исправь|поправь|убери|оставь|верни|"
                   r"не трогай|мельче|крупнее|короче|на ты\b|на вы\b|вместо", re.I)
# а это уже разговор: другой язык, свой текст после двоеточия, вопрос о слове
_TALK = re.compile(r"\?|:\s*\S.{9,}|\bна (?:русск|англ|немец|франц|испан|итал|япон|китай|корей|польск|украин|турец|чешск|португ|друг)|что значит|как сказать|объясни|расскажи|пример|слово «", re.I | re.S)


def edits(text: str) -> bool:
    """Просьба поправить картинку, которая уже переведена, а не новый вопрос или текст для перевода. Если непонятно, это
    разговор: лишний раз перерисовывать картинку дорого."""
    return len(text) <= 300 and not foreign(text) and bool(_EDIT.search(text)) and not _TALK.search(text)


@dataclass
class Job:
    """Что рисовать: оригиналы, пожелания, чем отвечать (fast, picture), а если это правка, то прошлый перевод каждого
    оригинала: (картинка, сколько было частей)."""
    originals: list
    wishes: list[str]
    before: dict = field(default_factory=dict)
    kind: str = "picture"


def job(turns: list) -> Job | None:
    """Последняя просьба. Правка рисуется снова с оригинала: так картинка не портится от раза к разу."""
    users = [t for t in turns if t.role == "user"]
    first = next((i for i in range(len(users) - 1, -1, -1) if users[i].images), None)
    if first is None:
        return None
    asked = [t for t in users[first:] if (t.data or {}).get("reply") in ("picture", "fast")]
    out = Job(list(users[first].images), [t.text.strip() for t in asked if t.text.strip() not in ("", CAPTION, SCREEN)])
    out.kind = (asked[-1].data or {}).get("reply") if asked else ""
    if first < len(users) - 1:
        for t in turns:
            for p in (t.data or {}).get("pictures") or []:
                rec = next((r for r in t.images if r.id == p.get("id")), None)
                if t.role == "assistant" and rec:
                    out.before[p.get("from")] = rec, int(p.get("parts") or 0)
    return out


def language(cfg: dict) -> str:
    code = cfg.get("translator_lang")
    return code if code in LANGS else "ru"


def worded(sections: dict, code: str) -> dict:
    """Инструкции с выбранным языком."""
    to, on = LANGS[code]
    return {k: v.replace("{язык}", to).replace("{языке}", on) for k, v in sections.items()}


def with_book(base: str, sections: dict, words: str = "", novel: dict | None = None, tail=(), learn: bool = False, remember: bool = False) -> str:
    """Инструкция, к которой приложены словарик и новелла. words: слова строчками (glossary.rules). novel: {name, about}. tail:
    последние реплики с переводом. learn: пусть записывает новые имена. remember: пусть записывает поправленные слова."""
    out = [base]
    if novel:
        about = f"О чём она и кто с кем говорит: {novel['about'].strip()}" if novel.get("about", "").strip() else ""
        out.append(sections.get("novel", "").replace("{имя}", novel["name"]).replace("{рассказ}", about).strip())
    if words:
        out.append(sections.get("words", "").replace("{слова}", words))
    if tail:
        out.append(sections.get("before", "").replace("{реплики}", "\n".join(f"{a} → {b}" for a, b in tail)))
    out += [sections.get(name, "") for name, needed in (("learn", learn), ("remember", remember)) if needed]
    return "\n\n".join(x for x in out if x.strip())


def material(text: str) -> bool:
    """Это текст, который прислали перевести, а не вопрос или просьба."""
    return foreign(text) and len(text) >= 24 or len(text) >= 240


def pairs_text(pairs, most: int = 6000) -> str:
    """Перевод словами: так его видит модель, если потом спросить о нём, и так он лежит в истории."""
    out = "\n".join(f"{p[0].replace(chr(10), ' ')} → {p[1].replace(chr(10), ' ')}" for p in pairs)
    return out if len(out) <= most else out[:most].rsplit("\n", 1)[0] + "\n…"


def instruction(sections: dict, wishes: list[str], again: bool = False, part: bool = False) -> str:
    """Просьба к модели, которая рисует (разделы translator_prompt.txt). Словарик и новелла уже приложены к разделу picture."""
    said = [sections.get(name, "") for name, needed in (("picture", True), ("part", part), ("again", again)) if needed]
    if wishes:
        said.append(sections.get("wishes", "") + "\n" + "\n".join("- " + w for w in wishes))
    return "\n\n".join(x for x in said if x.strip())


# --------------------------------------------------------------------------
# Картинки
# --------------------------------------------------------------------------

def pack(img: Image.Image, limit: int, qualities=(95, 90, 80)) -> tuple[bytes, str]:
    """Картинка файлом: PNG, а если он больше limit, то JPEG, в котором мелкие буквы остаются чёткими."""
    buf = io.BytesIO()
    img.save(buf, "PNG")
    for quality in qualities:
        if buf.tell() <= limit:
            break
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, subsampling=0)
    data = buf.getvalue()
    return data, "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"


def keep(img: Image.Image, label: str, folder: Path) -> core.ImageRec:
    """Картинка переводчика: крупная, для показа, истории и модели, которая рисует."""
    img = core.fit_image(img, SIDE, PIXELS)
    data, kind = pack(img, 2_000_000)
    name = uuid.uuid4().hex[:12]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + (".png" if kind == "image/png" else ".jpg"))
    path.write_bytes(data)
    return core.ImageRec(name, f"tmp/{path.name}", base64.b64encode(data).decode("ascii"), kind, img.width, img.height, label)


def opened(rec: core.ImageRec) -> Image.Image:
    img = Image.open(io.BytesIO(base64.b64decode(rec.b64)))
    img.load()
    return img.convert("RGB")


_LIGHT: dict = {}      # уже уменьшенные картинки: номер -> картинка


def for_words(turns: list, last: int) -> list:
    """Разговор для модели, которая переводит текстом. Картинки, которые к ней уйдут (из последних last вопросов со снимками),
    поменьше: крупную примет не каждая. Длинная страница, на которой от этого пропал бы мелкий текст, идёт частями."""
    def light(r) -> list:
        if max(r.w, r.h) <= TEXT_SIDE and r.w * r.h <= TEXT_PIXELS and len(r.b64) <= core.MAX_IMAGE_BYTES * 4 / 3:
            return [r]
        if r.id not in _LIGHT:
            while len(_LIGHT) >= 8:
                _LIGHT.pop(next(iter(_LIGHT)))
            img = opened(r)
            boxes = parts(img) if min(TEXT_SIDE / max(img.size), math.sqrt(TEXT_PIXELS / (r.w * r.h))) < .6 else []
            pieces = [img.crop(b) for b in boxes] or [img]
            _LIGHT[r.id] = [replace(core.make_image_rec(x, r.label + (f", часть {i} из {len(pieces)}" if boxes else ""), TEXT_SIDE, TEXT_PIXELS), url=r.url)
                            for i, x in enumerate(pieces, 1)]
        return _LIGHT[r.id]
    turns = [replace(t, images=[]) if t.role == "user" and (t.data or {}).get("reply") == "fast" else t for t in turns]  # его слова уже есть в ответе
    turns = core.merge_runs(turns)
    shown = [i for i, t in enumerate(turns) if t.role == "user" and t.images][-last:]
    return [replace(t, images=[x for r in t.images for x in light(r)]) if i in shown else t for i, t in enumerate(turns)]


# Модель рисует не любой лист. GPT Image берёт стороны, кратные 16, не больше 3840 точек и не уже чем 1:3, а у посредников
# бывают только три размера. У Gemini свой список форм. Если снимок другой формы, вокруг него добавляются поля, а в готовой
# картинке они отрезаются.
STANDARD = ((1536, 1024), (1024, 1024), (1024, 1536))
FORMS = ((1, 1), (3, 2), (2, 3), (4, 3), (3, 4), (5, 4), (4, 5), (16, 9), (9, 16), (21, 9))
SMALLEST, LARGEST, LONGEST = 1_000_000, 2560 * 1440, 3840


def free_size(w: int, h: int) -> tuple[int, int]:
    """Размер, близкий к настоящему: мелкому тексту нужны все точки, а маленький кусочек рисуется крупнее."""
    w, h = max(w, h / 3), max(h, w / 3)
    k = min(max(1.0, math.sqrt(SMALLEST / (w * h))), math.sqrt(LARGEST / (w * h)), LONGEST / max(w, h))
    w, h = (max(16, round(x * k / 16) * 16) for x in (w, h))
    while w > 3 * h:
        w -= 16
    while h > 3 * w:
        h -= 16
    return w, h


def nearest(w: int, h: int, forms) -> tuple[int, int]:
    """Форма, для которой полей вокруг картинки меньше всего."""
    return min(forms, key=lambda f: max(w, h * f[0] / f[1]) * max(h, w * f[1] / f[0]))


def sheet(img: Image.Image, form: tuple[int, int]) -> tuple[Image.Image, tuple]:
    """Лист формы form с картинкой посередине и место картинки на нём в долях листа."""
    w, h = img.size
    sw, sh = max(w, round(h * form[0] / form[1])), max(h, round(w * form[1] / form[0]))
    if sw * sh > w * h * 1.015:  # совсем узкие поля не нужны: форма и так почти та же
        edge = Image.new("RGB", (2 * (w + h), 1))
        for x, strip in ((0, img.crop((0, 0, w, 1))), (w, img.crop((0, h - 1, w, h))), (2 * w, img.crop((0, 0, 1, h)).transpose(Image.ROTATE_90)),
                         (2 * w + h, img.crop((w - 1, 0, w, h)).transpose(Image.ROTATE_90))):
            edge.paste(strip, (x, 0))
        out = Image.new("RGB", (sw, sh), tuple(round(v) for v in ImageStat.Stat(edge).median))
        x, y = (sw - w) // 2, (sh - h) // 2
        out.paste(img, (x, y))
        place = (x / sw, y / sh, (x + w) / sw, (y + h) / sh)
    else:
        out, place = img, (0.0, 0.0, 1.0, 1.0)
    k = min(LONGEST / max(out.size), max(1.0, math.sqrt(SMALLEST / (out.width * out.height))))  # буквы крупнее, и разбирать их легче
    return (out if abs(k - 1) < .01 else out.resize((round(out.width * k), round(out.height * k)), Image.LANCZOS)), place


def cut_out(img: Image.Image, form: tuple[int, int], place: tuple) -> tuple[Image.Image, bool]:
    """Готовая картинка без полей. Второе: той ли она формы, что просили (иначе с оригиналом она не совпадёт)."""
    w, h = img.size
    if abs(w * form[1] / (h * form[0]) - 1) > .04:
        return img, False
    return img.crop((round(place[0] * w), round(place[1] * h), round(place[2] * w), round(place[3] * h))), True


# Большая страница. За один раз модель рисует около полутора миллионов точек, и мелкий текст с большого экрана в них не
# помещается. Поэтому страницу можно разрезать, нарисовать каждую часть крупно и собрать обратно в настоящем размере.
PART_SCALE = .92       # часть должна поместиться на лист почти без уменьшения
PART_LEAST = 200       # уже и ниже этого не режем
ALWAYS_CUT = .4        # целиком это вышло бы нечитаемым: режем, не спрашивая
PARTS_MOST = 12


def scale_of(w: int, h: int) -> float:
    """Во сколько раз модель нарисует это мельче (или крупнее), чем на экране."""
    return max(min(sw / w, sh / h) for sw, sh in STANDARD)


def parts(img: Image.Image) -> list[tuple]:
    """Места частей (слева, сверху, справа, снизу). Режем только там, где пусто: между колонками и абзацами. Рамки и полосы
    через разрез идти могут, текст нет. Где пустого места не нашлось, часть остаётся большой. Части без надписей не попадают
    в список: рисовать там нечего. Пустой список: страница и так поместится, или резать её без толку."""
    whole = scale_of(*img.size)
    if whole >= PART_SCALE:
        return []
    g = img.convert("L")

    def changes(dx: int, dy: int) -> Image.Image:  # где соседние точки резко различаются: буквы, рисунки, края
        return ImageChops.difference(g, ImageChops.offset(g, dx, dy)).point(lambda v: 255 if v > 20 else 0).convert("F")
    along, down = changes(1, 0), changes(0, 1)

    def gap(box: tuple, across: bool) -> int | None:
        """Пустая полоса ближе к середине: across: сверху вниз (режем на левую и правую части), иначе слева направо."""
        l, t, r, b = box
        size, other = (r - l, b - t) if across else (b - t, r - l)
        line = (along if across else down).crop(box).resize((size, 1) if across else (1, size), Image.BOX)
        marks = [v * other / 255 for v in array("f", line.tobytes())]  # сколько таких мест на каждой черте
        best, start = None, None
        for i in range(size + 1):
            if i < size and marks[i] <= 1.5:
                start = i if start is None else start
                continue
            if start is not None and i - start >= 10:  # между словами столько не бывает
                room = min((i - start) // 2, 40)       # буквам у края нужен воздух
                at = max(start + room, min(i - room, size // 2))
                if min(at, size - at) >= PART_LEAST and (best is None or abs(at - size / 2) < abs(best - size / 2)):
                    best = at
            start = None
        return best

    def split(box: tuple, scale: float) -> list:
        l, t, r, b = box
        if scale_of(r - l, b - t) >= scale:
            return [box]
        wide = (r - l) / STANDARD[0][0] >= (b - t) / STANDARD[0][1]
        for across in (wide, not wide):  # сначала режем ту сторону, которая мешает больше
            at = gap(box, across)
            if at:
                one, two = ((l, t, l + at, b), (l + at, t, r, b)) if across else ((l, t, r, t + at), (l, t + at, r, b))
                return split(one, scale) + split(two, scale)
        return [box]
    for scale in (PART_SCALE, .7, .5, 0):
        found = [b for b in split((0, 0, *img.size), scale) if sum(ImageStat.Stat(along.crop(b)).sum) / 255 > 60]
        if len(found) <= PARTS_MOST:
            break
    area = lambda boxes: sum((r - l) * (b - t) for l, t, r, b in boxes)
    better = [b for b in found if scale_of(b[2] - b[0], b[3] - b[1]) >= whole * 1.15]
    return found if len(found) > 1 and area(better) >= area(found) * .4 else []


def patch(old: Image.Image, new: Image.Image) -> Image.Image:
    """Часть страницы, где от модели взято только то, что она поменяла. Остальное с оригинала: картинки не дрожат, фон не
    меняет оттенок, а стыков между частями не видно. Если поменялось почти всё, часть берётся целиком."""
    new = new.convert("RGB")
    new = new if new.size == old.size else new.resize(old.size, Image.LANCZOS)
    soft = ImageFilter.GaussianBlur(1)
    r, g, b = ImageChops.difference(old.filter(soft), new.filter(soft)).split()
    spots = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > 16 else 0)
    spots = spots.filter(ImageFilter.BoxBlur(7)).point(lambda v: 255 if v else 0)  # буквы сливаются в пятна вместе с полями вокруг
    if ImageStat.Stat(spots).mean[0] > 255 * .75:
        return new
    same = ImageChops.invert(spots)
    shift = [ImageStat.Stat(ImageChops.subtract(n, o, 1, 128), same).median[0] - 128 for n, o in zip(new.split(), old.split())]
    new = Image.merge("RGB", [c.point(lambda v, d=d: v - d) for c, d in zip(new.split(), shift)])  # оттенок фона как в оригинале
    return Image.composite(new, old, spots.filter(ImageFilter.GaussianBlur(2)))


# --------------------------------------------------------------------------
# Запрос
# --------------------------------------------------------------------------

@dataclass
class Drawn:
    image: Image.Image
    usage: dict
    fits: bool         # той же формы, что и снимок: можно сравнивать и показывать поверх окна
    count: int = 1     # сколько картинок нарисовала модель
    missed: int = 0    # сколько частей страницы не получилось: там остался оригинал
    why: str = ""      # почему


_READY: dict = {}      # какой из способов попросить сработал: (адрес, модель) -> номер


def rough(who: dict) -> bool:
    """Рисует ли она около полутора миллионов точек, какой размер ни попроси: так у посредников с GPT Image. Сама OpenAI,
    OpenRouter и модели Gemini рисуют большие листы по-настоящему, им страницу резать незачем."""
    return styles(who)[0] == "images" and host_name(who["base_url"]) != "api.openai.com"


def styles(who: dict) -> tuple[str, ...]:
    """Как говорить с этой моделью: как с OpenAI (images), как с OpenRouter (router) или обычным сообщением в чат (chat)."""
    if connections.openrouter_url(who["base_url"]):
        return ("router",)
    if re.search(r"gemini|banana", who["model"], re.I):
        return ("chat",)
    return "images", "chat"


def ways(style: str, who: dict, w: int, h: int) -> list[tuple]:
    """Что просить, от лучшего к простому: (форма листа, настройки). Посредники понимают не все настройки."""
    quality = {} if who.get("quality") == "auto" else {"quality": who.get("quality") or QUALITIES[0]}
    free, plain, form = free_size(w, h), nearest(w, h, STANDARD), nearest(w, h, FORMS)
    ratio, size = "%d:%d" % form, lambda s: {"size": "%dx%d" % s}
    tier = "1K" if max(w, h) <= 900 else "2K" if max(w, h) <= 2300 else "4K"
    if style == "images":
        return [(free, size(free) | quality), (plain, size(plain) | quality), (plain, size(plain)), (plain, {})]
    if style == "chat":
        both = {"modalities": ["text", "image"]}
        return [(form, both | {"extra_body": {"google": {"image_config": {"aspect_ratio": ratio, "image_size": tier}}}}), (form, both), (form, {})]
    if "gpt-image" in who["model"]:
        return [(free, size(free) | quality), (form, {"aspect_ratio": ratio} | quality), (form, {})]
    return [(form, {"aspect_ratio": ratio, "resolution": tier}), (form, {"aspect_ratio": ratio}), (form, {})]


def draw(who: dict, images: list, text: str, should_stop=lambda: False, on_retry=None) -> Drawn:
    """Отправить картинку и получить её же с русским текстом. images: снимок и, если это правка, прошлый перевод."""
    plans = [(style, *way) for style in styles(who) for way in ways(style, who, *images[0].size)]
    place, error, refused, no_place, spare = (who["base_url"], who["model"]), None, [], "", None
    own_size = free_size(*images[0].size)
    for n in range(_READY.get(place, 0), len(plans)):
        if plans[n] in refused or plans[n][0] == no_place:  # точно так же уже просили, или такого адреса у провайдера нет
            continue
        style, form, ask = plans[n]
        pages, box = [sheet(x, form)[0] for x in images], sheet(images[0], form)[1]
        started = time.monotonic()
        try:
            data = _send(style, who, pages, text, ask, should_stop, on_retry)
            img = _picture(data)
        except DrawError as e:
            if spare:
                return spare
            if not e.plainer:
                raise
            log.info("translator: %s %s %s refused: %s", who["model"], style, ask, e)
            refused.append(plans[n])
            no_place = style if e.no_place else no_place
            if error is None or style == plans[0][0]:  # самый простой запрос объясняет отказ лучше всего
                error = e
            continue
        _READY[place] = n
        out, fits = cut_out(img, form, box)
        log.info("translator: %s %s %s sent %s got %s fits=%s in %.0f s", who["model"], style, ask, pages[0].size, img.size, fits, time.monotonic() - started)
        usage = core.norm_usage(data.get("usage"))
        if spare:
            return Drawn(out, {k: usage.get(k, 0) + spare.usage.get(k, 0) for k in ("in", "out", "cached")}, fits, 2)
        if fits or form != own_size or form in STANDARD or n + 1 == len(plans):
            return Drawn(out, usage, fits)
        # посредник молча не понял наш размер и нарисовал свой: просим обычный. Так бывает один раз, дальше начнём с него
        _READY[place], spare = n + 1, Drawn(out, usage, fits)
    if spare:
        return spare
    raise error


def _send(style: str, who: dict, pages: list, text: str, ask: dict, should_stop, on_retry) -> dict:
    def request(limit: int, *qualities) -> tuple[str, dict]:
        files = [pack(p.convert("RGB"), limit // len(pages), *qualities) for p in pages]
        if style == "images":
            return api_url(who["base_url"], "/images/edits"), {
                "data": {"model": who["model"], "prompt": text} | ask,
                "files": [("image" if len(files) == 1 else "image[]", (f"{i}.{'png' if kind == 'image/png' else 'jpg'}", data, kind))
                          for i, (data, kind) in enumerate(files, 1)]}
        links = [{"type": "image_url", "image_url": {"url": f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"}} for data, kind in files]
        if style == "router":
            return connections.OPENROUTER_URL + "/images", {"json": {"model": who["model"], "prompt": text, "input_references": links} | ask}
        return api_url(who["base_url"], "/chat/completions"), {"json": {
            "model": who["model"], "stream": False, "messages": [{"role": "user", "content": [{"type": "text", "text": text}, *links]}]} | ask}
    head = {"Authorization": f"Bearer {who['api_key']}", "Accept": "application/json"}
    (url, more), left, light = request(HEAVY), RETRIES, False
    while True:
        r = _wait(lambda: _post(url, head, more), should_stop)
        data = _data(r)
        error = _problem(r, data, who)
        if error is None:
            return data
        log.info("translator: %s %s answered %s: %s", who["model"], url, r.status_code, _short(r.text, who["api_key"]))
        if r.status_code == 413 and not light:  # файл великоват для этого посредника
            (url, more), light = request(LIGHT, (90, 75, 60)), True
            continue
        if not error.again or not left:
            raise error
        left -= 1
        if on_retry:
            on_retry(RETRIES - left, RETRIES)
        _wait(lambda: time.sleep(error.again * (RETRIES - left)), should_stop)


def _wait(what, should_stop):
    """Дождаться what, но не дольше, чем этого хотят: рисование идёт минутами, а «Остановить» должно сработать сразу."""
    box, done = {}, threading.Event()

    def run():
        try:
            box["value"] = what()
        except BaseException as e:
            box["error"] = e
        done.set()
    threading.Thread(target=run, daemon=True).start()
    while not done.wait(.1):
        if should_stop():
            raise Stopped
    if "error" in box:
        raise box["error"]
    return box["value"]


def _post(url: str, head: dict, more: dict) -> requests.Response:
    try:
        return requests.post(url, headers=head, timeout=(20, READ_SECONDS), **more)
    except requests.exceptions.ConnectTimeout:
        raise DrawError(f"Не получилось подключиться к {host_name(url)}. Проверь интернет и попробуй ещё раз.") from None
    except requests.exceptions.Timeout:
        raise DrawError("Провайдер рисует слишком долго, ответ так и не пришёл. Попробуй ещё раз или выбери модель побыстрее.", "text") from None
    except requests.exceptions.ConnectionError:
        raise DrawError(f"Соединение с {host_name(url)} оборвалось. Проверь интернет и попробуй ещё раз.") from None
    except requests.exceptions.RequestException as e:
        raise DrawError(f"Ошибка сети: {e}") from None


def _short(text: str, key: str = "") -> str:
    """Ответ сервера для журнала: без картинок внутри и без ключа. По нему видно, что провайдеру не понравилось."""
    text = re.sub(r"[A-Za-z0-9+/=]{200,}", "…", (text.replace(key, "…") if key else text)[:2_000_000])
    return " ".join(text.split())[:600]


def _data(r: requests.Response) -> dict:
    """Ответ сервера. Бывает, что он приходит потоком, хотя его не просили: тогда собираем его в обычный."""
    raw = r.content.decode("utf-8", "replace")
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except ValueError:
        pass
    said, out = [], {"data": [], "choices": [{"message": {"images": []}}]}
    for line in core.iter_sse_data(iter(raw.splitlines())):
        try:
            piece = json.loads(line)
        except ValueError:
            continue
        if not isinstance(piece, dict):
            continue
        if piece.get("error"):
            return {"error": piece["error"]}
        out["usage"] = piece.get("usage") or out.get("usage")
        if piece.get("b64_json") and "partial" not in str(piece.get("type")):
            out["data"].append({"b64_json": piece["b64_json"]})
        for ch in piece.get("choices") or []:
            d = ch.get("delta") or ch.get("message") or {}
            said.append(d["content"] if isinstance(d.get("content"), str) else "")
            out["choices"][0]["message"]["images"] += d.get("images") or []
    out["choices"][0]["message"]["content"] = "".join(said)
    return out if said or out["data"] else {}


_CANNOT = re.compile(r"not.?implement|convert_request|unsupported|not support|不支持", re.I)
_REFUSED = re.compile(r"moderation|safety|content.?policy|policy.?violat|prohibited|sensitive.?word|内容审核|违规|敏感", re.I)
_NO_MONEY = re.compile(r"quota|balance|billing|insufficient|credits|余额|额度|欠费", re.I)
_NO_MODEL = re.compile(r"no available channel|model.?not.?found|model.{0,80}(?:does not exist|not have access|not available)|无可用渠道", re.I)


def _problem(r: requests.Response, data: dict, who: dict) -> DrawError | None:
    """Что не так с ответом и что с этим делать. None: всё хорошо."""
    status = r.status_code
    if status == 200 and not data.get("error"):
        return None
    said = json.dumps(data["error"], ensure_ascii=False) if data.get("error") else r.text[:2000]
    if _REFUSED.search(said):
        return DrawError("Модель отказалась рисовать эту картинку: ей не понравилось что-то на снимке. Возьми кусочек поменьше или переведи текстом.", "text")
    if _NO_MODEL.search(said):
        return DrawError(f"На этом ключе нет модели «{who['model']}». Выбери в настройках переводчика другую модель или ключ, на котором она есть.", "setup")
    if status == 402 or _NO_MONEY.search(said):
        return DrawError("Похоже, у провайдера закончились деньги на счёте или лимит этого ключа.", "setup")
    if status in (401, 403):
        return DrawError("Ключ не подошёл к этой модели. Проверь его в настройках переводчика.", "setup")
    if status in (408, 504, 524):
        return DrawError("Провайдер не дождался картинки от модели. Попробуй ещё раз, а если повторится, выбери в настройках переводчика качество попроще или модель побыстрее.", "setup")
    if status == 413:
        return DrawError("Для этого провайдера картинка слишком большая. Возьми кусочек поменьше или переведи текстом.", "text")
    text = core._error_text(r) if status != 200 else "Модель вернула ошибку: " + core._err_message(data["error"])[:400]
    if status in (400, 404, 405, 422) or _CANNOT.search(said):  # такого запроса он не умеет: попросим проще или через чат
        return DrawError(text, "setup", plainer=True, no_place=status in (404, 405, 500, 501))
    return DrawError(text, "text" if status >= 500 or status == 429 else "setup", again=PAUSE if status in (429, 500, 502, 503, 529) else 0)


_LINK = re.compile(r"!\[[^\]]*\]\((data:image/[^)\s]+|https?://[^)\s]+)\)")
_LOOSE = re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]+|https?://[^\s\"'<>)]+\.(?:png|jpe?g|webp)[^\s\"'<>)]*", re.I)


def found_pictures(data: dict) -> tuple[list[str], str]:
    """Картинки из ответа (base64 или адреса) и слова рядом с ними. У каждого посредника они лежат по-своему."""
    out, words = [], []

    def link(x) -> None:
        x = x.get("url") if isinstance(x, dict) else x
        if isinstance(x, str) and x:
            out.append(x)
    for d in data.get("data") or []:
        if isinstance(d, dict):
            link(d.get("b64_json") or d.get("url"))
    for ch in data.get("choices") or []:
        m = (ch.get("message") if isinstance(ch, dict) else None) or {}
        for p in m.get("images") or []:
            link((p.get("image_url") or p.get("b64_json") or p.get("url")) if isinstance(p, dict) else p)
        parts = m.get("content") if isinstance(m.get("content"), list) else [{"text": m.get("content")}]
        for p in parts:
            if not isinstance(p, dict):
                continue
            link(p.get("image_url"))
            said = p.get("text") if isinstance(p.get("text"), str) else ""
            links = _LINK.findall(said) or _LOOSE.findall(said)
            out += links
            words.append(said if not links else "")
    return out, " ".join(" ".join(words).split())


def _picture(data: dict) -> Image.Image:
    links, words = found_pictures(data)
    if not links:
        log.info("translator: no picture in the answer: %s", _short(json.dumps(data, ensure_ascii=False)))
        raise DrawError(f"Модель ответила словами, а не картинкой: «{words[:300]}»" if words else
                        "Модель не прислала картинку. Попробуй ещё раз или выбери другую модель.", "setup" if not words else "text")
    link = links[-1]  # у моделей с черновиками готовая картинка последняя
    try:
        if link.startswith(("http://", "https://")):
            with requests.get(link, timeout=(20, 120), stream=True) as r:
                r.raise_for_status()
                raw = _read(r, MAX_PICTURE)
        else:
            raw = base64.b64decode(link.split(",", 1)[-1])
        img = Image.open(io.BytesIO(raw))
        img.load()
        return core.fit_image(img, SIDE, PIXELS)
    except requests.exceptions.RequestException:
        raise DrawError("Картинка готова, но скачать её у провайдера не получилось. Попробуй ещё раз.") from None
    except Exception:
        log.exception("translator picture")
        raise DrawError("Картинка пришла испорченной. Попробуй ещё раз.") from None


def _read(r: requests.Response, limit: int) -> bytes:
    data = bytearray()
    for chunk in r.iter_content(65536):
        data += chunk
        if len(data) > limit:
            raise ValueError("Ответ провайдера слишком большой.")
    return bytes(data)


# --------------------------------------------------------------------------
# Перевод снимков: целиком или по частям
# --------------------------------------------------------------------------

@dataclass
class Page:
    img: Image.Image
    before: Image.Image | None = None            # прошлый перевод, если это правка
    boxes: list = field(default_factory=list)    # места частей. Пусто: рисуем целиком


def translate(who: dict, pages: list[Page], sections: dict, wishes: list[str], should_stop=lambda: False, on_retry=None,
              on_ready=lambda n, total: None) -> list:
    """Перевести снимки, по нескольку картинок сразу. На каждый снимок Drawn или DrawError. on_ready: сколько картинок готово."""
    tasks = [(page, box) for page in pages for box in page.boxes or [None]]
    lock, ready = threading.Lock(), [0]

    def one(task):
        page, box = task
        if should_stop():
            raise Stopped
        before = page.before if box is None or page.before is None or page.before.size == page.img.size else None
        images = [x if box is None else x.crop(box) for x in (page.img, before) if x is not None]
        try:
            return draw(who, images, instruction(sections, wishes, len(images) > 1, box is not None), should_stop, on_retry)
        except DrawError as e:
            return e
        finally:
            with lock:
                ready[0] += 1
                on_ready(ready[0], len(tasks))
    with ThreadPoolExecutor(AT_ONCE) as pool:
        got = list(pool.map(one, tasks))
    return [_whole(page, [g for (p, _), g in zip(tasks, got) if p is page]) for page in pages]


def _whole(page: Page, got: list):
    """Готовый снимок из того, что нарисовала модель."""
    good = [g for g in got if isinstance(g, Drawn)]
    if not good:
        return got[0]
    usage = {k: sum(g.usage.get(k, 0) for g in good) for k in ("in", "out", "cached")}
    if not page.boxes:
        d = good[0]
        # маленький кусочек модель рисует крупнее, чем он был: его берём как есть
        img = patch(page.img, d.image) if d.fits and d.image.width <= page.img.width * 1.15 else d.image
        return Drawn(img, usage, d.fits, d.count)
    img, missed = page.img.copy(), [str(g) for g in got if not isinstance(g, Drawn)]
    for box, g in zip(page.boxes, got):
        if isinstance(g, Drawn) and g.fits:
            img.paste(patch(page.img.crop(box), g.image), box[:2])
        elif isinstance(g, Drawn):
            missed.append("Модель вернула часть другой формы.")
    if len(missed) == len(got):
        return DrawError("Части страницы пришли другой формы, собрать из них картинку не получилось. Попробуй другую модель.", "setup")
    return Drawn(img, usage, True, sum(g.count for g in good), len(missed), missed[0] if missed else "")
