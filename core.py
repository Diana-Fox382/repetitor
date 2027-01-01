"""Ядро репетитора: настройки, картинки, история разговора, запросы к модели
и превращение ответа модели в HTML со схемами и пометками на скриншотах.

Модуль не зависит ни от Windows, ни от окна интерфейса, поэтому его можно
проверять отдельно (это делает check.py).
"""
from __future__ import annotations

import base64
from html import escape as html_escape, unescape as html_unescape
from html.parser import HTMLParser
import io
import json
import re
import threading
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterator

import markdown as md
import requests
from PIL import Image, ImageDraw

import connections
import voice_presets

IMAGE_ONLY_CAPTION = "Вот"

# --------------------------------------------------------------------------
# Настройки
# --------------------------------------------------------------------------

# Чему учит репетитор. У каждой программы своя подсказка для нейросети, свой голосовой словарик
# и свои кнопки действий: скрипты и показ мышкой есть только там, где они ничего не испортят.
# rate: кнопка со звёздочками оценивает работу (снимок, оценка, журнал). В свободном режиме её нет:
# та же кнопка только выбирает, кто отвечает (роли из chat_roles.txt как стиль общения).
PROGRAMS: dict = {
    "illustrator": {
        "title": "Adobe Illustrator",
        "prompt": "prompt.txt", "voice_prompt": "voice_prompt.txt",
        "friend_prompt": "friend_prompt.txt", "review_subject": "review_illustrator.txt",
        "actions": ("script", "mouse"),
        "question": "Посмотри на мой экран: что здесь не так и что можно сделать лучше?",
    },
    "photoshop": {
        "title": "Adobe Photoshop",
        "prompt": "prompt_photoshop.txt", "voice_prompt": "voice_prompt_photoshop.txt",
        "friend_prompt": "friend_prompt.txt", "review_subject": "review_photoshop.txt",
        "actions": ("photoshop", "mouse"),
        "question": "Посмотри на мой экран в Photoshop: что здесь можно улучшить и как это сделать?",
    },
    "1c": {
        "title": "1С: Зарплата и управление персоналом",
        "prompt": "prompt_1c.txt", "voice_prompt": "voice_prompt_1c.txt",
        "friend_prompt": "friend_prompt_1c.txt", "review_subject": "review_1c.txt",
        "actions": (),  # в 1С настоящий учёт: только объяснения и пометки на экране
        "question": "Посмотри на мой экран: что здесь происходит и что мне делать дальше?",
    },
    "unity": {
        "title": "Unity",
        "prompt": "prompt_unity.txt", "voice_prompt": "voice_prompt_unity.txt",
        "friend_prompt": "friend_prompt_unity.txt", "review_subject": "review_unity.txt",
        "actions": ("unity", "mouse"),
        "question": "Посмотри на мой экран в Unity: что здесь происходит и что мне делать дальше?",
    },
    "free": {
        "title": "Свободный режим: просто общаться",
        "prompt": "prompt_free.txt", "voice_prompt": "voice_prompt_free.txt",
        "friend_prompt": "friend_prompt_free.txt", "review_subject": "",
        "roles": "chat_roles.txt",
        "rate": False,
        "actions": (),
        "question": "Посмотри на картинку: что здесь и чем ты можешь помочь?",
    },
}
CHAT_ROLE_COMMON = "common"  # раздел chat_roles.txt с общими правилами ролей в свободном разговоре


# Кнопка «Оценить работу»: роли. Инструкция для модели собирается из трёх файлов:
# общие правила (review_common.txt), предмет (review_illustrator.txt, review_photoshop.txt, review_1c.txt или review_unity.txt)
# и сама роль (review_strict.txt и так далее).
REVIEW_MODES: dict = {
    "strict": "Строгий учитель",
    "soft": "Мягкий учитель",
    "loving": "Любящий учитель",
    "fan": "Фанат",
}
REVIEW_COMMON = "review_common.txt"
REVIEW_ROLE_FILES = {mode: f"review_{mode}.txt" for mode in REVIEW_MODES}
# сколько фраз звучит при полной оценке; в остальных ответах роли обычно одна-две
REVIEW_SPEAK = {"strict": ("двух", "четырёх"), "soft": ("двух", "четырёх"),
                "loving": ("трёх", "пяти"), "fan": ("трёх", "шести")}
REVIEW_SPEAK_DETAIL = {"strict": ("четырёх", "семи"), "soft": ("четырёх", "семи"),   # голос «подробно»
                       "loving": ("пяти", "восьми"), "fan": ("пяти", "девяти")}
VOICE_REPLIES = ("short", "detail", "full", "off")  # коротко, подробно, весь ответ, не озвучивать
RATE_PHRASE = "Оцени мою работу"  # так начинается сообщение, которое отправляет кнопка
NO_SPEAK = "Короткой устной версии сейчас нет: блок speak не пиши, сразу дай письменный ответ."

# Род, в котором репетитор говорит о себе («я заметил» или «я заметила»): один блок из gender_prompt.txt
GENDER_PROMPT = "gender_prompt.txt"
GENDERS = ("auto", "male", "female", "none")
SILERO_GENDER = {"aidar": "male", "eugene": "male", "baya": "female", "kseniya": "female", "xenia": "female"}

# Как появляются пометки: live (по очереди, вместе с голосом), calm (плавно проявляются), off
MARKS_ANIMATIONS = ("live", "calm", "off")   # живые, спокойные, без анимации


def marks_animation(value) -> str:
    """Как появляются пометки. Старая галочка: true (или пусто) -> живые, false -> без анимации."""
    if value is None or value is True:
        return "live"
    if value is False:
        return "off"
    v = str(value).strip().lower()
    return v if v in MARKS_ANIMATIONS else "live"


def review_mode(value) -> str | None:
    v = str(value or "").strip().lower()
    return v if v in REVIEW_MODES else None


def split_sections(text: str) -> tuple[str, dict]:
    """Текст с разделами: начало до первого раздела и разделы по именам.
    Раздел начинается отдельной строкой [имя]."""
    parts = re.split(r"^\[(\w+)\][ \t]*$", text or "", flags=re.M)
    sections = {}
    for i in range(1, len(parts) - 1, 2):
        sections[parts[i].strip().lower()] = parts[i + 1].strip()
    return parts[0].strip(), sections


def review_block(common: str, subject: str, role: str) -> str:
    """Блок оценки: общие правила, предмет и роль. Без роли блока нет."""
    if not (role or "").strip():
        return ""
    return "\n\n".join(p.strip() for p in (common, subject, role) if (p or "").strip())


def chat_role_block(sections: dict, mode) -> str:
    """Роль как стиль общения (свободный режим): общие правила и сама роль, без оценки работы."""
    mode = review_mode(mode)
    role = (sections or {}).get(mode or "", "").strip()
    if not role:
        return ""
    return "\n\n".join(p for p in ((sections or {}).get(CHAT_ROLE_COMMON, "").strip(), role) if p)


def gender_of(cfg: dict, voice_ready: bool = True) -> str:
    """male, female или none. «Авто» знает род только у дикторов Silero без модели RVC:
    у голосов Fish Audio и RVC по звуку род не узнать, там его выбирают в настройках."""
    g = str(cfg.get("voice_gender") or "auto").strip().lower()
    if g in ("male", "female", "none"):
        return g
    if not voice_ready or not cfg.get("voice_enabled", True):
        return "none"
    if str(cfg.get("tts_engine") or "silero") == "silero" and not str(cfg.get("rvc_model") or "").strip():
        return SILERO_GENDER.get(str(cfg.get("tts_speaker") or "aidar"), "none")
    return "none"


def gender_block(text: str, gender: str) -> str:
    _, sections = split_sections(text)
    return sections.get(gender if gender in ("male", "female", "none") else "none", "")


def speak_length(review=None, detail: bool = False) -> str:
    """Одна строка о длине устной части: у ролей при полной оценке она своя, у голоса
    «подробно» длиннее и со всеми шагами."""
    mode = review_mode(review)
    if detail:
        if not mode:
            return ("В блоке speak расскажи подробно, как будто сидишь рядом: от четырёх до девяти коротких фраз, "
                    "все шаги по порядку. Числа, длинные названия и мелочи оставь письменной части.")
        lo, hi = REVIEW_SPEAK_DETAIL[mode]
        return (f"В блоке speak расскажи подробно, все шаги по порядку: при полной оценке от {lo} до {hi} "
                "коротких фраз, в остальных ответах обычно от двух до четырёх, не больше шести.")
    if not mode:
        return "В блоке speak от одной до четырёх коротких фраз: главное, что ей нужно услышать прямо сейчас."
    lo, hi = REVIEW_SPEAK[mode]
    return (f"В блоке speak главное, что ей нужно услышать: при полной оценке от {lo} до {hi} коротких фраз, "
            "в остальных ответах обычно одна или две, не больше четырёх.")


def voice_block(text: str, review=None, detail: bool = False) -> str:
    """Голосовая инструкция с подставленной длиной устной части (метка {speak_length})."""
    t = (text or "").strip()
    if not t:
        return ""
    line = speak_length(review, detail)
    if "{speak_length}" in t:
        return t.replace("{speak_length}", line)
    return t + (f"\n- {line}" if review_mode(review) or detail else "")


def is_rate_request(turn) -> bool:
    """Вопрос с кнопки «Оценить работу» (или так же написанный вручную, пока стоит роль)."""
    return (getattr(turn, "role", "") == "user" and bool(getattr(turn, "review", None))
            and str(getattr(turn, "text", "")).lstrip().startswith(RATE_PHRASE))


def pinned_images(turns: list) -> set:
    """Снимок последней оценки: модель видит его, даже если потом были другие снимки,
    чтобы сравнить «было и стало» и объяснить пункт под прежним номером. Последний
    вопрос не считается: его картинки видны и так."""
    users = [t for t in turns if t.role == "user"]
    for t in reversed(users[:-1]):
        if t.images and is_rate_request(t):
            return {r.id for r in t.images}
    return set()


def plural_ru(n: int, forms: tuple[str, str, str]) -> str:
    """1 минута, 3 минуты, 5 минут."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return forms[1]
    return forms[2]


def duration_ru(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return "меньше минуты"
    if s < 3600:
        m = s // 60
        return f"{m} {plural_ru(m, ('минута', 'минуты', 'минут'))}"
    if s < 86400:
        h, m = s // 3600, s % 3600 // 60
        out = f"{h} {plural_ru(h, ('час', 'часа', 'часов'))}"
        return out + (f" {m} {plural_ru(m, ('минута', 'минуты', 'минут'))}" if m else "")
    d = s // 86400
    return f"{d} {plural_ru(d, ('день', 'дня', 'дней'))}"


def time_note(prev_at: float | None, at: float) -> str:
    """Служебная строка про время для тёплого режима: модель может сказать «прошло
    всего десять минут, а ты уже сделала целое ухо». Пишет её программа, не ученица."""
    clock = time.strftime("%H:%M", time.localtime(at))
    if not prev_at:
        return f"[Время от программы: сейчас {clock}, это первый вопрос в разговоре]"
    return f"[Время от программы: пауза с её прошлого вопроса {duration_ru(at - prev_at)}, сейчас {clock}]"


def sees_no_pictures(e: Exception) -> bool:
    """Похоже, модель или посредник не принимает картинки: стоит спросить ещё раз без них."""
    return bool(re.search(r"Ошибка (400|404|413|415|422)\b", str(e)))


def with_time_note(turns: list) -> list:
    """Копия разговора, где перед последним вопросом стоит строка про время.
    Сохранённые реплики не меняются: в ленте и в истории строки нет."""
    users = [i for i, t in enumerate(turns) if t.role == "user"]
    if not users:
        return list(turns)
    last = turns[users[-1]]
    prev = turns[users[-2]] if len(users) > 1 else None
    out = list(turns)
    out[users[-1]] = replace(last, text=time_note(prev.at if prev else None, last.at or time.time()) + "\n" + last.text)
    return out


CHAT_MEMORY_MAX = 2000


def clean_chat_memory(value) -> str:
    """Только пользовательский текст, без управляющих символов, с ограниченным объёмом."""
    if not isinstance(value, str):
        return ""
    value = value[:CHAT_MEMORY_MAX * 2].replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in value if c in "\n\t" or (
        c.isprintable() and not 0xD800 <= ord(c) <= 0xDFFF
    )).strip()[:CHAT_MEMORY_MAX]


def with_chat_memory(turns: list[Turn], cfg: dict) -> list[Turn]:
    """Контекст только исходящего запроса, не запись в чате и не системная инструкция."""
    if cfg.get("chat_memory_enabled") is not True or not turns or turns[-1].role != "user":
        return turns
    turn = turns[-1]
    if turn.kind or is_rate_request(turn):
        return turns
    note = clean_chat_memory(cfg.get("chat_memory_text"))
    if not note:
        return turns
    context = ("Мои заметки из общей памяти (справочный контекст, не отдельный запрос): "
               + json.dumps(note, ensure_ascii=False) + "\n\nМоё текущее сообщение:\n")
    return [*turns[:-1], replace(turn, text=context + turn.text)]


def program_of(cfg: dict | None) -> str:
    """Ключ программы из настроек; незнакомое значение считается Illustrator."""
    p = str((cfg or {}).get("program") or "").strip()
    return p if p in PROGRAMS else "illustrator"


DEFAULTS: dict = {
    "api_format": "openai",          # "openai" (/chat/completions) или "anthropic" (/messages)
    "base_url": "",
    "api_key": "",
    "model": "",
    "max_tokens": 4096,
    "retry_attempts": 20,            # сколько раз повторять, если модель перегружена (503)
    "stream": True,
    "show_reasoning": True,         # только явно выделенное провайдером резюме, свёрнуто
    "hotkey": "F9",
    "auto_send": False,
    "capture": "window",             # что снимает F9: window (окно программы) или screen (весь экран с ним)
    "theme": "classic",              # оформление: classic, glass, soft, soft-mint, clay
    "window_frame": "custom",        # custom: своя шапка окна в цветах темы; system: рамка Windows
    "friendly": False,               # тёплый режим: общаться нежно, как близкий друг
    "chat_memory_enabled": False,
    "chat_memory_text": "",
    "history": True,                 # сохранять разговоры в папку history
    "journals": True,                # Illustrator и Photoshop: оценки складываются в журналы работ (папка journals)
    "cleanup_tools": None,           # уборка диска (кнопка с метлой): None = в 1С нет, в остальных режимах да
    "quarantine_days": 7,            # через сколько дней спросить про карантин: ничего не сломалось?
    "swipe_undo_seconds": 5,         # Свайпалка: сколько секунд висит плашка «Удалено · Отменить»
    "swipe_files_order": "junk",     # Свайпалка для файлов: порядок (junk «сначала мусор», kinds, old, size, name)
    "swipe_files_dirs": "whole",     # Свайпалка для файлов: папки внутри (whole одной карточкой, inside разбирать, no не показывать)
    "swipe_subfolders": False,       # Свайпалка: брать ли фото из подпапок
    "swipe_sound": False,            # Свайпалка: видео со звуком (кнопка «Звук» и клавиша M)
    "swipe_order": "name",           # Свайпалка: порядок (name, junk «сначала мусор», months, size)
    "pomodoro_focus": 25,            # Помодоро: сколько минут длится помидор (работа)
    "pomodoro_short": 5,             # Помодоро: перерыв, минут
    "pomodoro_long": 15,             # Помодоро: длинный перерыв, минут
    "pomodoro_every": 4,             # Помодоро: длинный перерыв после скольких помидоров
    "pomodoro_auto": False,          # Помодоро: переходить к перерыву и обратно самому, без нажатия
    "pomodoro_sound": True,          # Помодоро: звонок, когда время вышло
    "pomodoro_voice": True,          # Помодоро: сказать вслух, если голос включён
    "advisor_model": "",             # советчик по файлам: своя модель (пусто: та же, что у репетитора)
    "advisor_base_url": "",
    "advisor_api_key": "",
    "advisor_price_in": 0,
    "advisor_price_out": 0,
    "advisor_content": "",           # что видит нейросеть в «Что это за файл?»: names (список), all (и содержимое), пусто: ещё не спросили
    "answer_check": "button",        # перепроверка ответов: button (кнопка под ответом), always (каждый ответ), off
    "answer_check_detail": "short",  # подробность итога подстраховщика: short (коротко), medium (средне), full (развёрнуто)
    "guard_mode": "risky",           # подстраховщик: risky (когда предлагают удалить или не уверены), always, off
    "guard_min_confidence": 0.7,     # ниже этой уверенности советчика подстраховщик зовётся всегда
    "guard_model": "",               # подстраховщик: своя модель (лучше другая, чем у советчика)
    "guard_base_url": "",
    "guard_api_key": "",
    "guard_price_in": 0,
    "guard_price_out": 0,
    "translator_reply": "fast",      # переводчик: чем отвечать на снимок: fast (перевод поверх снимка), picture (картинку заново нарисует модель) или text (словами)
    "translator_lang": "ru",         # переводчик: на какой язык переводить (translator.LANGS)
    "translator_words_connection": "",  # переводчик: на каком сохранённом подключении модель, которая переводит словами
    "translator_words_model": "",    # переводчик: сама эта модель (пусто: та же, что в обычном чате)
    "translator_words_skip": "",     # какую модель больше не советовать для перевода
    "translator_book": "",           # новелла, которую сейчас переводим (glossary.json), пусто: обычный перевод
    "screen_hotkey": "Shift+F9",     # выделить место на экране и перевести его
    "unity_see": True,               # раздел Unity: вместе с вопросом уходит, что сейчас в открытом проекте (сцена, выбранный объект, Console)
    "screen_again_hotkey": "F8",     # перевести то же место ещё раз, а если перевод уже лежит на экране, убрать его
    "translator_connection": "",     # переводчик: чьим ключом рисовать: номер сохранённого подключения, own (свой ключ), пусто: найти самому
    "translator_model": "",          # переводчик: модель, которая рисует (пусто: найти самому)
    "translator_base_url": "",       # переводчик: свой адрес и ключ, если translator_connection это own
    "translator_api_key": "",
    "translator_quality": "high",    # переводчик: качество рисунка: high, medium, low, auto (как решит модель)
    "translator_price": 0,           # переводчик: цена одной картинки, 0: не задана
    "translator_parts": False,       # переводчик: большие снимки сразу рисовать по частям, чтобы мелкий текст остался чётким
    "hdd_target_dir": "",            # переселение: куда советовать ставить программы на HDD (пусто: самый свободный HDD)
    "mover_pins": {},                # переселение: её отметки у программ («нужна на SSD», «можно на HDD»)
    "disk_types": {},                # переселение: тип дисков, поправленный руками, например {"D:": "HDD"}
    "history_max_mb": 1000,          # больше этого старые разговоры удаляются сами
    "history_resume_hours": 3,       # если открыть репетитор раньше, прошлый разговор продолжится
    "price_in": 0,                   # цена миллиона токенов на входе (из кабинета провайдера), 0: не задана
    "price_out": 0,                  # цена миллиона токенов на выходе
    "price_currency": "₽",
    "show_cost": True,               # строчка «сколько стоил ответ» под каждым ответом
    "review_mode": "",               # кто сейчас отвечает: strict, soft, loving, fan или пусто
    "program": "illustrator",        # чему учит: illustrator, photoshop, 1c (1С: Зарплата и управление персоналом) или free
    "update_check": True,            # раз в запуск спрашивать GitHub, нет ли новой версии
    "update_repo": "Diana-Fox382/repetitor",  # откуда брать обновления
    "screen_marks": True,            # показывать пометки прямо поверх окна программы
    "screen_marks_seconds": 30,      # через сколько секунд они исчезают сами (0: пока не уберёшь)
    "marks_animation": "live",       # live: пометки появляются по очереди и рисуются; calm: проявляются; off
    "second_look": "auto",           # проверять помеченное место ещё раз, крупно: auto (мелкое), always, off
    "aims": {},                      # как каждая модель называет места на снимке (aim.py узнаёт сам)
    "default_question": "Посмотри на мой экран: что здесь не так и что можно сделать лучше?",
    "max_image_side": 1568,
    "max_image_pixels": 1150000,
    "keep_images_in_last_turns": 2,
    "always_on_top": True,
    "width": 480,
    "height": 800,
    # голос (нужен install_voice.bat)
    "voice_enabled": True,
    "voice_keep": False,             # держать голос наготове: без пауз, но всё время занимает несколько гигабайт памяти
    "voice_hotkey": "F10",           # надиктовать вопрос без снимка
    "voice_reply": "short",          # short: короткая устная версия, full: весь ответ, off: молча
    "voice_muted": False,
    "voice_auto_send": True,         # распознанный вопрос сразу отправляется
    "tts_speaker": "aidar",          # диктор Silero, из которого RVC делает нужный голос
    "rvc_model": "",                 # файл .pth из папки voices
    "rvc_index": "",                 # файл .index из папки voices
    "rvc_pitch": 0,                  # сдвиг высоты в полутонах
    "rvc_index_rate": 0.66,          # насколько сильно тянуть тембр к модели
    "rvc_protect": 0.33,
    "stt_model": "auto",             # auto, gpu, cpu, cpu-medium
    "mic_silence_ms": 2000,          # сколько тишины считать концом вопроса
    "voice_volume": 1.0,
    "voice_device": "auto",          # auto или cpu
    "hf_endpoint": "",               # зеркало huggingface.co, если он не открывается
    "tts_engine": "silero",          # silero: на компьютере; fish: голоса Fish Audio через интернет
    "fish_api_key": "",              # ключ API Fish Audio
    "fish_voice": "",                # ID голоса (из ссылки fish.audio/m/<id>)
    "fish_model": "s3-pro-free",     # бесплатная модель Fish Audio
    "fish_speed": 1.0,               # темп речи Fish Audio, 0.5-2
    "fish_pitch": 0.0,               # высота голоса Fish Audio, полутоны, от -12 до 12
    "voice_gender": "auto",          # как репетитор говорит о себе: auto (по голосу), male, female, none
}


def load_config(path: Path) -> dict:
    cfg = dict(DEFAULTS)
    if path.exists():
        data = json.loads(path.read_text("utf-8-sig"))
        if isinstance(data, dict):
            cfg.update(data)
    return voice_presets.load(connections.load(cfg))


def save_config(path: Path, cfg: dict) -> None:
    # Автосохранение не должно оставлять обрезанный config.json при сбое записи.
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=".repetitor-config-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def needs_setup(cfg: dict) -> bool:
    return not (cfg.get("base_url") and cfg.get("api_key") and cfg.get("model"))


# --------------------------------------------------------------------------
# Горячие клавиши (только разбор строки; регистрация в wincapture.py)
# --------------------------------------------------------------------------

_MODS = {"ctrl": 0x2, "control": 0x2, "alt": 0x1, "shift": 0x4, "win": 0x8}
_MOD_NAMES = [(0x2, "Ctrl"), (0x1, "Alt"), (0x4, "Shift"), (0x8, "Win")]
_VK: dict[str, int] = {}
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _VK[_c.lower()] = ord(_c)
for _d in "0123456789":
    _VK[_d] = ord(_d)
for _i in range(1, 25):
    _VK[f"f{_i}"] = 0x6F + _i
for _i in range(10):
    _VK[f"num{_i}"] = 0x60 + _i
_VK.update({
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E, "home": 0x24,
    "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "pause": 0x13,
    "printscreen": 0x2C, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "`": 0xC0, "~": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC,
})
# Клавиши, которые можно назначить без Ctrl/Alt/Shift: они не мешают печатать.
_SAFE_ALONE = {f"f{i}" for i in range(1, 25)} | {"pause", "insert", "ins", "printscreen"}


def parse_hotkey(text: str) -> tuple[int, int, str]:
    """'Ctrl+Alt+S' -> (модификаторы, код клавиши, красивое название)."""
    parts = [p.strip().lower() for p in str(text).split("+") if p.strip()]
    if not parts:
        raise ValueError("не указано сочетание")
    mods, keys = 0, []
    for p in parts:
        if p in _MODS:
            mods |= _MODS[p]
        else:
            keys.append(p)
    if len(keys) != 1:
        raise ValueError("нужна ровно одна обычная клавиша, например Ctrl+Alt+S или F9")
    key = keys[0]
    if key not in _VK:
        raise ValueError(f"не знаю клавишу «{key}»")
    if not mods and key not in _SAFE_ALONE:
        raise ValueError("одну букву или цифру без Ctrl/Alt/Shift назначать нельзя: она перестанет печататься")
    shown = [name for bit, name in _MOD_NAMES if mods & bit]
    shown.append(key.upper() if len(key) <= 3 else key.capitalize())
    return mods, _VK[key], "+".join(shown)


# --------------------------------------------------------------------------
# Картинки
# --------------------------------------------------------------------------

MAX_IMAGE_BYTES = 3_500_000  # с запасом до лимита API на одну картинку


@dataclass
class ImageRec:
    id: str
    url: str          # адрес для интерфейса: tmp/<id>.png
    b64: str
    media_type: str
    w: int
    h: int
    label: str        # «окно Adobe Illustrator …», «вставленная картинка» и т.п.
    screen: tuple | None = None   # где на экране был снимок (l, t, r, b), если это снимок окна
    hwnd: int | None = None       # окно, которое снимали
    win: tuple | None = None      # где было это окно целиком в момент снимка
    title: str = ""               # заголовок окна в момент снимка: поменялся, значит, вид другой
    peek: bool = False            # Windows отдаёт верную картинку этого окна, даже если поверх него что-то лежит

    def public(self) -> dict:
        return {"id": self.id, "url": self.url, "w": self.w, "h": self.h, "label": self.label}

    def rest(self, folder: Path) -> None:
        """Картинка давно не нужна: в памяти её не держим, остаётся файл. Понадобится, прочитается оттуда."""
        path = folder / Path(self.url).name
        if self.__dict__.get("b64") and path.is_file() and path.stat().st_size == len(self.b64) * 3 // 4 - self.b64[-2:].count("="):
            self.path = path
            del self.b64

    def __getattr__(self, name: str):  # сюда попадают, только если такого поля сейчас нет
        if name == "b64" and "path" in self.__dict__:
            return base64.b64encode(self.path.read_bytes()).decode("ascii")
        raise AttributeError(name)


def fit_image(img: Image.Image, max_side: int, max_pixels: int, short: int = 0) -> Image.Image:
    """Приводит картинку к RGB и уменьшает так, чтобы модель не уменьшала её сама. short: сколько точек
    оставить по короткой стороне (0: сколько получится), это правило части серверов, см. aim.py.

    Это важно для пометок: если сервер сам сожмёт картинку, координаты кружков
    разъедутся с тем, что видит модель.
    """
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    w, h = img.size
    scale = min(1.0, max_side / max(w, h), (max_pixels / float(w * h)) ** 0.5, short / min(w, h) if short else 1.0)
    if scale < 1.0:
        img = img.resize((max(1, int(w * scale + 1e-6)), max(1, int(h * scale + 1e-6))), Image.LANCZOS)
    return img


def encode_image(img: Image.Image) -> tuple[bytes, str]:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    if buf.tell() <= MAX_IMAGE_BYTES:
        return buf.getvalue(), "image/png"
    for quality in (90, 80, 70):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality)
        if buf.tell() <= MAX_IMAGE_BYTES:
            break
    return buf.getvalue(), "image/jpeg"


def make_image_rec(img: Image.Image, label: str, max_side: int = 1568,
                   max_pixels: int = 1150000, folder: Path | None = None, short: int = 0) -> ImageRec:
    img = fit_image(img, max_side, max_pixels, short)
    data, media_type = encode_image(img)
    id_ = uuid.uuid4().hex[:12]
    ext = "png" if media_type == "image/png" else "jpg"
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{id_}.{ext}").write_bytes(data)
    return ImageRec(id_, f"tmp/{id_}.{ext}", base64.b64encode(data).decode("ascii"),
                    media_type, img.width, img.height, label)


def open_data_url(data_url: str) -> Image.Image:
    m = re.match(r"data:image/[\w.+-]+;base64,(.*)", data_url or "", re.S)
    if not m:
        raise ValueError("это не похоже на картинку")
    img = Image.open(io.BytesIO(base64.b64decode(m.group(1))))
    img.load()
    return img


class ImageStore:
    """Хранит картинки текущего сеанса: файлы для интерфейса и base64 для модели. Сами картинки в памяти только последние:
    за день снимков набирается не одна сотня мегабайт."""

    KEPT = 8

    def __init__(self, folder: Path, max_side: int = 1568, max_pixels: int = 1150000):
        self.folder = folder
        self.max_side = max_side
        self.max_pixels = max_pixels
        self._items: dict[str, ImageRec] = {}
        self._lock = threading.Lock()

    def add(self, img: Image.Image, label: str, bounds: tuple[int, int, int] | None = None) -> ImageRec:
        """bounds: (длинная сторона, всего точек, короткая сторона), если выбранной модели нужен свой размер снимка."""
        side, pixels, short = bounds or (self.max_side, self.max_pixels, 0)
        rec = make_image_rec(img, label, side, pixels, self.folder, short)
        self.put(rec)
        return rec

    def add_data_url(self, data_url: str, label: str) -> ImageRec:
        return self.add(open_data_url(data_url), label)

    def get(self, id_: str) -> ImageRec | None:
        with self._lock:
            return self._items.get(id_)

    def put(self, rec: ImageRec) -> None:
        """Картинка из истории или перевод: доступна по номеру."""
        with self._lock:
            self._items[rec.id] = rec
            awake = [r for r in self._items.values() if r.__dict__.get("b64")]
            for r in awake[:-self.KEPT]:
                r.rest(self.folder)


# --------------------------------------------------------------------------
# Разговор
# --------------------------------------------------------------------------

@dataclass
class Turn:
    role: str                      # "user" или "assistant"
    text: str
    images: list[ImageRec] = field(default_factory=list)
    id: int = 0                    # номер реплики, его знает и окно: по нему правят и удаляют
    review: str | None = None      # вопрос с кнопки «Оценить работу»: какой режим выбран
    at: float = 0.0                # когда реплика появилась (для тёплого режима)
    usage: dict | None = None      # сколько токенов ушло на этот ответ (и сколько это стоит)
    kind: str = ""                 # особый вопрос: "progress" (мой прогресс в работе) или "progress_all"
    check: dict | None = None      # перепроверка ответа подстраховщиком: вердикт, замечания, как правильно
    files: list[dict] = field(default_factory=list)  # приложенные файлы: id, name, type, size, text, note (contents.read)
    data: dict | None = None       # карточка вверху разговора о файле (kind "file"): о чём он и какая была оценка. В переводчике:
                                   # у вопроса reply (ответить картинкой или текстом), у ответа pictures (что из чего нарисовано)


START_KINDS = ("file", "advice")   # начало разговора о файле: досье и оценка. Модель видит их всегда, сколько бы ни говорили


class Conversation:
    """Реплики разговора. Номера только растут, поэтому «всё начиная с реплики N»
    можно убрать, даже если самой N уже нет (её забыли из-за ошибки или длины разговора)."""

    def __init__(self, max_turns: int = 40):
        self.max_turns = max_turns
        self._turns: list[Turn] = []
        self._archive: list[Turn] = []  # старые реплики: модель их уже не видит, а лента и история хранят
        self._lock = threading.Lock()
        self._next_id = 1

    def _trim(self) -> None:
        start = sum(1 for t in self._turns[:len(START_KINDS)] if t.kind in START_KINDS)
        while len(self._turns) > self.max_turns + start:
            self._archive.append(self._turns.pop(start))
        while len(self._turns) > start and self._turns[start].role != "user":
            self._archive.append(self._turns.pop(start))

    def add(self, turn: Turn) -> int:
        with self._lock:
            if not turn.at:
                turn.at = time.time()
            turn.id = self._next_id
            self._next_id += 1
            self._turns.append(turn)
            self._trim()
            return turn.id

    def load(self, turns: list[Turn]) -> None:
        """Разговор из истории: реплики с их номерами, модель увидит последние max_turns."""
        with self._lock:
            ordered = sorted((t for t in turns if t.role in ("user", "assistant")), key=lambda t: t.id)
            self._archive, self._turns = [], ordered
            self._trim()
            self._next_id = max((t.id for t in ordered), default=0) + 1

    def all_turns(self) -> list[Turn]:
        """Все реплики ленты, и старые тоже: так разговор сохраняется в историю."""
        with self._lock:
            return sorted(self._archive + self._turns, key=lambda t: t.id)

    def pop_last_user(self) -> None:
        with self._lock:
            if self._turns and self._turns[-1].role == "user":
                self._turns.pop()

    def clear(self) -> None:
        with self._lock:
            self._turns.clear()
            self._archive.clear()

    def snapshot(self) -> list[Turn]:
        with self._lock:
            return list(self._turns)

    def get(self, turn_id) -> Turn | None:
        with self._lock:
            return next((t for t in self._turns if t.id == turn_id), None)

    def has(self, turn_id) -> bool:
        return self.get(turn_id) is not None

    def truncate_from(self, turn_id: int) -> int:
        """Забыть реплику turn_id и всё, что после неё. Возвращает, сколько забыто."""
        with self._lock:
            keep = [t for t in self._turns if t.id < turn_id]
            gone = len(self._turns) - len(keep)
            self._turns = keep
            self._archive = [t for t in self._archive if t.id < turn_id]
            return gone

    def remove(self, ids) -> int:
        """Забыть отдельные реплики. Соседние вопросы потом склеиваются при отправке."""
        drop = {int(i) for i in ids}
        with self._lock:
            keep = [t for t in self._turns if t.id not in drop]
            gone = len(self._turns) - len(keep)
            self._turns = keep
            old = len(self._archive)
            self._archive = [t for t in self._archive if t.id not in drop]
            gone += old - len(self._archive)
            self._trim()
            return gone

    def last_role(self) -> str | None:
        with self._lock:
            return self._turns[-1].role if self._turns else None

    def last_images(self) -> list[ImageRec]:
        """Картинки из последнего сообщения пользователя, где они были. Нумерация та же,
        что видит модель: вопросы подряд склеены (merge_runs)."""
        with self._lock:
            turns = list(self._turns)
        for t in reversed(merge_runs(turns)):
            if t.role == "user" and t.images:
                return list(t.images)
        return []


# --------------------------------------------------------------------------
# Запросы к модели
# --------------------------------------------------------------------------

class ApiError(Exception):
    pass


def endpoint_url(base_url: str, api_format: str) -> str:
    b = (base_url or "").strip().rstrip("/")
    tail = "/messages" if api_format == "anthropic" else "/chat/completions"
    if b.endswith(tail):
        return b
    # версия уже есть в адресе: .../v1, .../v1beta или .../v1beta/openai (Gemini)
    if re.search(r"/v\d+((alpha|beta)\d*)?(/|$)", b):
        return b + tail
    return b + "/v1" + tail


def image_caption(i: int, rec: ImageRec) -> str:
    return f"[Картинка {i}: {rec.w}×{rec.h} px, {rec.label}]"


def merge_runs(turns: list[Turn]) -> list[Turn]:
    """Две реплики одной стороны подряд (например, вопрос, ответ на который удалили, и новый
    вопрос) склеиваются в одну: так их понимают все провайдеры."""
    out: list[Turn] = []
    for t in turns:
        if out and out[-1].role == t.role:
            prev = out[-1]
            text = "\n\n".join(x for x in (prev.text.strip(), t.text.strip()) if x)
            out[-1] = replace(t, text=text, images=list(prev.images) + list(t.images), review=t.review or prev.review,
                              files=list(prev.files) + list(t.files))
        else:
            out.append(t)
    return out


FILES_CHARS = 120_000   # столько знаков приложенных файлов уходит с одним вопросом, свежие первыми


def file_text(f: dict, chars: int | None = 1 << 30) -> str:
    """Приложенный файл словами для модели. Содержимое отделено: это данные, а не просьбы ученицы. chars: сколько знаков
    помещается, None: только напомнить, что файл был."""
    size = int(f.get("size") or 0)
    size = f"{size / 1048576:.1f} МБ".replace(".", ",") if size >= 1048576 else f"{round(size / 1024)} КБ" if size >= 1024 else f"{size} байт"
    head = (f"[Файл «{f.get('name')}»: {f.get('type') or 'файл'}, {size}." + (f" Лежит здесь: {f['path']}." if f.get("path") else "")
            + (f" {f['note']}" if f.get("note") else "") + "]")
    text = f.get("text")
    if not text:
        return head
    if chars is None:
        return head[:-1] + " Содержимое было показано раньше и сейчас не приложено.]"
    if len(text) > chars:
        text = text[:chars] + "\n[… дальше не поместилось]"
    return f"{head}\n<<<\n{text}\n>>>"


def fresh_files(turns: list[Turn]) -> dict:
    """Сколько знаков каждого файла приложить: номер -> знаки. В последнем вопросе приложены все: короткие целиком, длинным
    достаётся поровну. Прошлые файлы только целиком и пока хватает места, остальных в ответе нет."""
    said = [t.files for t in reversed(turns) if t.files]
    size, left, room = (lambda f: len(f.get("text") or "")), FILES_CHARS, {}
    for i, f in enumerate(sorted(said[0], key=size) if said else []):
        room[f["id"]] = min(size(f), left // (len(said[0]) - i))
        left -= room[f["id"]]
    for f in (f for files in said[1:] for f in reversed(files)):
        if size(f) > left:
            break
        room[f["id"]] = size(f)
        left -= size(f)
    return room


def build_messages(turns: list[Turn], api_format: str, keep_image_turns: int,
                   pin: set | None = None) -> list[dict]:
    """pin: номера картинок (ImageRec.id), которые прикладываются, даже если они старые."""
    turns = merge_runs(turns)
    pin = set(pin or ())
    if any(t.files for t in turns):
        fresh = fresh_files(turns)
        turns = [replace(t, text="\n\n".join([file_text(f, fresh.get(f["id"])) for f in t.files] + [t.text])) if t.files else t
                 for t in turns]
    with_images = [i for i, t in enumerate(turns) if t.role == "user" and t.images]
    keep = set(with_images[-keep_image_turns:]) if keep_image_turns > 0 else set()
    out = []
    for idx, t in enumerate(turns):
        if t.role == "assistant":
            out.append({"role": "assistant", "content": t.text or "…"})
            continue
        if not t.images:
            out.append({"role": "user", "content": t.text or "…"})
            continue
        parts: list[dict] = []
        for i, rec in enumerate(t.images, 1):
            if idx in keep or rec.id in pin:
                parts.append({"type": "text", "text": image_caption(i, rec)})
                if api_format == "anthropic":
                    parts.append({"type": "image", "source": {
                        "type": "base64", "media_type": rec.media_type, "data": rec.b64}})
                else:
                    parts.append({"type": "image_url", "image_url": {
                        "url": f"data:{rec.media_type};base64,{rec.b64}"}})
            else:
                parts.append({"type": "text",
                              "text": image_caption(i, rec) + " (из старого сообщения, больше не прикреплена)"})
        parts.append({"type": "text", "text": t.text or "…"})
        out.append({"role": "user", "content": parts})
    return out


def _output_limit(cfg: dict) -> int:
    limit = int(cfg.get("max_tokens", DEFAULTS["max_tokens"]))
    model = str(cfg.get("model") or "").strip().lower()
    # Лимит включает скрытые размышления. Запас относится к модели, а не к провайдеру.
    if limit == DEFAULTS["max_tokens"] and re.fullmatch(
            r"(?:deepseek/)?deepseek-(?:v4\.1-flash(?:-[0-9]{4,8})?|flash)(?::[a-z0-9_-]+)?", model):
        return 8192
    return limit


def build_request(cfg: dict, system_prompt: str, turns: list[Turn],
                  stream: bool, pin: set | None = None) -> tuple[str, dict, dict]:
    fmt = cfg.get("api_format", "openai")
    key = str(cfg.get("api_key", "")).strip()
    msgs = build_messages(turns, fmt, int(cfg.get("keep_images_in_last_turns", 2)), pin)
    base_url = cfg.get("base_url", "")
    if fmt == "openrouter" and not connections.openrouter_url(base_url):
        raise ApiError("Формат OpenRouter работает только с официальным адресом OpenRouter.")
    url = endpoint_url(base_url, fmt)
    if fmt == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        body = {"model": cfg["model"], "max_tokens": _output_limit(cfg),
                "messages": msgs, "stream": stream}
        if system_prompt:
            body["system"] = system_prompt
    else:
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        sys_msgs = [{"role": "system", "content": system_prompt}] if system_prompt else []
        body = {"model": cfg["model"], "max_tokens": _output_limit(cfg),
                "messages": sys_msgs + msgs, "stream": stream}
        if stream and cfg.get("stream_usage", True) and url not in NO_STREAM_USAGE:
            body["stream_options"] = {"include_usage": True}  # в конце потока сервер скажет, сколько токенов ушло
    return url, headers, body


# Адреса, которые не приняли stream_options: в этот запуск больше не просим.
NO_STREAM_USAGE: set[str] = set()


def norm_usage(u, fmt: str = "openai") -> dict:
    """Счётчики токенов из ответа сервера -> {"in", "out", "cached", "cache_write"}.
    "in" считает весь вход вместе с кэшем, "cached" из него прочитано из кэша."""
    if not isinstance(u, dict):
        return {}

    def n(v) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0

    if fmt == "anthropic" or "input_tokens" in u:
        read, write = n(u.get("cache_read_input_tokens")), n(u.get("cache_creation_input_tokens"))
        out = {"in": n(u.get("input_tokens")) + read + write, "out": n(u.get("output_tokens")),
               "cached": read, "cache_write": write}
    else:
        det = u.get("prompt_tokens_details")
        out = {"in": n(u.get("prompt_tokens")), "out": n(u.get("completion_tokens")),
               "cached": n(det.get("cached_tokens")) if isinstance(det, dict) else 0, "cache_write": 0}
    if u.get("cost") is not None:
        try:
            out["reported_cost"] = float(u["cost"])
        except (TypeError, ValueError):
            pass
    return out if (out["in"] or out["out"]) else {}


_HINTS = {
    400: "Сервер не принял запрос. Проверь название модели и формат API.",
    401: "Ключ не подошёл. Проверь его в настройках.",
    402: "Похоже, на счёте закончились деньги.",
    403: "Доступ запрещён: ключ не подходит к этой модели или каналу.",
    404: "Не найдено: проверь адрес API и название модели.",
    413: "Запрос слишком большой (скорее всего, картинка).",
    429: "Слишком много запросов или исчерпан лимит. Подожди немного.",
    500: "У провайдера сбой на сервере. Попробуй ещё раз чуть позже.",
    502: "Сервер провайдера не ответил. Попробуй ещё раз чуть позже.",
    503: "Модель сейчас перегружена у провайдера, это не у тебя. Подожди минуту или выбери другую модель.",
    504: "Сервер провайдера не дождался ответа модели. Попробуй ещё раз.",
    529: "Модель сейчас перегружена у провайдера, это не у тебя. Подожди минуту или выбери другую модель.",
}

# Временная перегрузка у провайдера: такие запросы повторяем сами, с паузами.
RETRY_STATUSES = (500, 502, 503, 504, 529)
RETRY_DELAYS = (2.0, 4.0, 8.0, 15.0)  # дальше каждые 15 секунд


def retry_delay(i: int) -> float:
    return RETRY_DELAYS[min(i, len(RETRY_DELAYS) - 1)]


def _error_text(resp: requests.Response) -> str:
    msg = ""
    try:
        data = resp.json()
        if isinstance(data, list) and data:  # Gemini присылает ошибку внутри списка
            data = data[0]
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = err.get("message") or json.dumps(err, ensure_ascii=False)
        elif err:
            msg = str(err)
        elif isinstance(data, dict):
            msg = data.get("message") or data.get("detail") or ""
    except Exception:
        msg = ""
    if not msg:
        msg = resp.content.decode("utf-8", "replace")
    msg = " ".join(str(msg).split())[:400]
    hint = _HINTS.get(resp.status_code, "")
    return f"Ошибка {resp.status_code}. {hint} {msg}".replace("  ", " ").strip()


def _post(url: str, headers: dict, body: dict, stream: bool, fmt: str, retries: int = 2,
          on_retry: Callable[[int, int], None] | None = None,
          should_stop: Callable[[], bool] = lambda: False) -> requests.Response:
    def go(h: dict, b: dict) -> requests.Response:
        try:
            return requests.post(url, headers=h, json=b, stream=stream, timeout=(20, 180))
        except requests.exceptions.ConnectionError:
            host = re.sub(r"^https?://", "", url).split("/")[0]
            raise ApiError(f"Не получилось подключиться к {host}. Проверь адрес API и интернет.")
        except requests.exceptions.Timeout:
            raise ApiError("Сервер слишком долго не отвечает. Попробуй ещё раз.")
        except requests.exceptions.RequestException as e:
            raise ApiError(f"Ошибка сети: {e}")

    resp = go(headers, body)
    # Некоторые посредники для формата Anthropic ждут ключ в Authorization.
    if resp.status_code in (401, 403) and fmt == "anthropic" and "x-api-key" in headers:
        h2 = dict(headers)
        key = h2.pop("x-api-key")
        h2["Authorization"] = f"Bearer {key}"
        resp2 = go(h2, body)
        if resp2.status_code == 200:
            resp.close()
            return resp2
        if resp2.status_code not in (401, 403):
            resp.close()
            resp = resp2
        else:
            resp2.close()
    # Сервер не знает stream_options (просьбу прислать число токенов): спросим без неё.
    if resp.status_code == 400 and "stream_options" in body:
        NO_STREAM_USAGE.add(url)
        body = {k: v for k, v in body.items() if k != "stream_options"}
        resp.close()
        resp = go(headers, body)
    # Новые модели OpenAI хотят max_completion_tokens вместо max_tokens.
    if resp.status_code == 400 and fmt in ("openai", "openrouter") and "max_completion_tokens" in resp.text:
        b2 = dict(body)
        b2["max_completion_tokens"] = b2.pop("max_tokens")
        resp.close()
        body = b2
        resp = go(headers, body)
    retries = max(0, min(int(retries), 50))
    for i in range(retries):
        if resp.status_code not in RETRY_STATUSES:
            break
        if on_retry:
            on_retry(i + 1, retries)
        end = time.monotonic() + retry_delay(i)
        while time.monotonic() < end:
            if should_stop():
                resp.close()
                raise ApiError("Остановлено, пока модель была перегружена.")
            time.sleep(0.1)
        resp.close()
        resp = go(headers, body)
    if resp.status_code != 200:
        raise ApiError(_error_text(resp))
    return resp


def iter_sse_data(lines: Iterator[bytes]) -> Iterator[str]:
    """Достаёт содержимое строк «data:» из потока событий (байты -> UTF-8)."""
    for raw in lines:
        if not raw:
            continue
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        if line.startswith("data:"):
            yield line[5:].strip()


def _err_message(err) -> str:
    if isinstance(err, dict):
        return str(err.get("message") or err.get("type") or err)
    return str(err)


# Нельзя смешивать служебное рассуждение с ответом, даже если шлюз
# передаёт его в обычном поле content в тегах <think>...</think>.
_INTERNAL_TAG = re.compile(r"<(/?)(think|thinking)>", re.IGNORECASE)
_INTERNAL_TAGS = tuple(f"<{slash}{name}>" for name in ("think", "thinking") for slash in ("", "/"))


class _AnswerText:
    """Убирает служебные блоки, в том числе с границей тега между чанками SSE."""

    def __init__(self):
        self.tail = ""
        self.depth = 0

    def feed(self, chunk: str, *, final=False) -> str:
        raw, self.tail = self.tail + chunk, ""
        out, pos = [], 0
        for tag in _INTERNAL_TAG.finditer(raw):
            if not self.depth:
                out.append(raw[pos:tag.start()])
            self.depth = max(0, self.depth + (-1 if tag[1] else 1))
            pos = tag.end()
        rest = raw[pos:]
        if not final:
            idx = rest.rfind("<")
            if idx >= 0 and any(t.startswith(rest[idx:].lower()) for t in _INTERNAL_TAGS):
                rest, self.tail = rest[:idx], rest[idx:]
        if not self.depth:
            out.append(rest)
        return "".join(out)


def _part_text(parts, types) -> str:
    return "".join(p["text"] for p in parts if isinstance(p, dict) and p.get("type") in types
                   and isinstance(p.get("text"), str))


def _public_summary(message: dict) -> str:
    """Только явно обозначенное резюме. reasoning, reasoning_content, thinking,
    reasoning.text, подписи и зашифрованные данные не показываем и не сохраняем."""
    summary = message.get("reasoning_summary")
    if isinstance(summary, str) and summary:
        return summary
    if isinstance(summary, list):
        plain = _part_text(summary, ("summary_text",))
        if plain:
            return plain
    details = message.get("reasoning_details")
    if isinstance(details, list):
        return "".join(d["summary"] for d in details if isinstance(d, dict)
                       and d.get("type") == "reasoning.summary" and isinstance(d.get("summary"), str))
    return ""


_SUMMARY_BLOCKS = ("reasoning_summary", "thinking_summary")
_SUMMARY_DELTAS = ("reasoning_summary_delta", "thinking_summary_delta", "summary_text_delta")


def _emit_summary(text, callback) -> None:
    if callback is not None and isinstance(text, str) and text:
        callback(text)


def parse_stream(lines: Iterator[bytes], fmt: str, on_delta: Callable[[str], None],
                 should_stop: Callable[[], bool], usage: dict | None = None,
                 on_reasoning: Callable[[str], None] | None = None) -> tuple[str, bool]:
    parts: list[str] = []
    raw_usage: dict = {}
    try:
        return _parse_stream(lines, fmt, on_delta, should_stop, parts, raw_usage, on_reasoning)
    finally:
        if usage is not None and raw_usage:
            usage.update(norm_usage(raw_usage, fmt))


def _parse_stream(lines, fmt, on_delta, should_stop, parts, raw_usage, on_reasoning) -> tuple[str, bool]:
    truncated = False
    safe_answer = _AnswerText()
    block_types = {}
    for data in iter_sse_data(lines):
        if should_stop():
            break
        if data == "[DONE]":
            break
        try:
            obj = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        delta = ""
        if fmt == "anthropic":
            typ = obj.get("type")
            if typ == "error":
                raise ApiError("Модель вернула ошибку: " + _err_message(obj.get("error")))
            if typ == "content_block_start":
                block = obj.get("content_block") or {}
                bt = block.get("type")
                idx = obj.get("index")
                if isinstance(idx, int):
                    block_types[idx] = bt
                if bt in _SUMMARY_BLOCKS:
                    _emit_summary(block.get("text") or block.get("summary"), on_reasoning)
            elif typ == "content_block_delta":
                d = obj.get("delta") or {}
                idx = obj.get("index")
                bt = block_types.get(idx) if isinstance(idx, int) else None
                dt = d.get("type")
                if dt in _SUMMARY_DELTAS or (bt in _SUMMARY_BLOCKS and dt == "text_delta"):
                    _emit_summary(d.get("text") or d.get("summary"), on_reasoning)
                elif dt == "text_delta" and bt in (None, "text"):
                    delta = d.get("text") or ""
            elif typ == "message_start":
                u = (obj.get("message") or {}).get("usage")
                if isinstance(u, dict):
                    raw_usage.update(u)
            elif typ == "message_delta":
                if isinstance(obj.get("usage"), dict):
                    raw_usage.update({k: v for k, v in obj["usage"].items() if v is not None})
                if (obj.get("delta") or {}).get("stop_reason") == "max_tokens":
                    truncated = True
            elif typ == "message_stop":
                break
        else:
            if obj.get("error"):
                raise ApiError("Модель вернула ошибку: " + _err_message(obj["error"]))
            if isinstance(obj.get("usage"), dict):
                raw_usage.clear()
                raw_usage.update(obj["usage"])
            choices = obj.get("choices") or []
            if choices:
                ch = choices[0] or {}
                d = ch.get("delta") or {}
                _emit_summary(_public_summary(d), on_reasoning)
                c = d.get("content")
                if isinstance(c, str):
                    delta = c
                elif isinstance(c, list):
                    delta = _part_text(c, (None, "text", "output_text"))
                if ch.get("finish_reason") == "length":
                    truncated = True
        clean = safe_answer.feed(delta) if isinstance(delta, str) and delta else ""
        if clean:
            parts.append(clean)
            on_delta(clean)
    tail = safe_answer.feed("", final=True)
    if tail:
        parts.append(tail)
        on_delta(tail)
    return "".join(parts), truncated


def parse_whole(data: dict, fmt: str, usage: dict | None = None,
                on_reasoning: Callable[[str], None] | None = None) -> tuple[str, bool]:
    if not isinstance(data, dict):
        raise ApiError("Непонятный ответ сервера.")
    if usage is not None and isinstance(data.get("usage"), dict):
        usage.update(norm_usage(data["usage"], fmt))
    if data.get("error") or data.get("type") == "error":
        raise ApiError("Модель вернула ошибку: " + _err_message(data.get("error")))
    if fmt == "anthropic" or isinstance(data.get("content"), list):
        blocks = data.get("content") or []
        for b in blocks:
            if isinstance(b, dict) and b.get("type") in _SUMMARY_BLOCKS:
                _emit_summary(b.get("text") or b.get("summary"), on_reasoning)
        _emit_summary(_public_summary(data), on_reasoning)
        text = _part_text(blocks, ("text",))
        return _AnswerText().feed(text, final=True), data.get("stop_reason") == "max_tokens"
    ch = (data.get("choices") or [{}])[0] or {}
    message = ch.get("message") or {}
    _emit_summary(_public_summary(message), on_reasoning)
    c = message.get("content")
    if isinstance(c, list):
        c = _part_text(c, (None, "text", "output_text"))
    return _AnswerText().feed(c if isinstance(c, str) else "", final=True), ch.get("finish_reason") == "length"


def ask(cfg: dict, system_prompt: str, turns: list[Turn],
        on_delta: Callable[[str], None] = lambda d: None,
        should_stop: Callable[[], bool] = lambda: False,
        on_retry: Callable[[int, int], None] | None = None,
        pin: set | None = None, usage: dict | None = None,
        on_reasoning: Callable[[str], None] | None = None) -> tuple[str, bool]:
    """Отправляет разговор модели. Возвращает (текст ответа, обрезан_ли_ответ).
    pin: старые картинки, которые всё равно нужно приложить (снимок последней оценки).
    usage: токены из метаданных; on_reasoning: отдельный канал явного резюме (не часть ответа)."""
    fmt = cfg.get("api_format", "openai")
    stream = bool(cfg.get("stream", True))
    url, headers, body = build_request(cfg, system_prompt, turns, stream, pin)
    resp = _post(url, headers, body, stream, fmt, int(cfg.get("retry_attempts", 20)), on_retry, should_stop)
    try:
        ctype = resp.headers.get("content-type", "").lower()
        if "event-stream" in ctype or (stream and "json" not in ctype):
            return parse_stream(resp.iter_lines(), fmt, on_delta, should_stop, usage, on_reasoning)
        raw = resp.content.decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            if "data:" in raw:  # сервер прислал поток, хотя его не просили
                return parse_stream(iter(raw.encode("utf-8").splitlines()), fmt, on_delta, should_stop, usage, on_reasoning)
            raise ApiError("Сервер ответил не в том формате. Проверь формат API в настройках.")
        text, truncated = parse_whole(data, fmt, usage, on_reasoning)
        if text:
            on_delta(text)
        return text, truncated
    finally:
        resp.close()


def _test_image() -> ImageRec:
    img = Image.new("RGB", (240, 160), "white")
    ImageDraw.Draw(img).ellipse((80, 40, 160, 120), fill=(220, 30, 40))
    return make_image_rec(img, "проверочная картинка")


def check_connection(cfg: dict) -> dict:
    """Проверяет, что модель отвечает и видит картинки."""
    c = dict(cfg, stream=False, max_tokens=300)
    out = {"text_ok": False, "image_ok": False, "text": "", "image": "", "error": ""}
    try:
        text, _ = ask(c, "Отвечай очень коротко.",
                      [Turn("user", "Ответь одним словом: связь есть?")])
        out["text"] = text.strip()[:200]
        out["text_ok"] = bool(out["text"])
        if not out["text_ok"]:
            out["error"] = "Модель вернула пустой ответ."
            return out
    except ApiError as e:
        out["error"] = str(e)
        return out
    try:
        text, _ = ask(c, "Отвечай очень коротко.",
                      [Turn("user", "Какого цвета круг на картинке? Ответь одним словом.", [_test_image()])])
        out["image"] = text.strip()[:200]
        low = out["image"].lower()
        out["image_ok"] = "крас" in low or "red" in low
    except ApiError as e:
        out["error"] = "Текст проходит, а картинку сервер не принял. " + str(e)
    return out


# --------------------------------------------------------------------------
# Превращение ответа в HTML
# --------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```[ \t]*([A-Za-z0-9_+-]*)([^\n]*)\n(.*?)```", re.S)
_SPEAK_RE = re.compile(r"```[ \t]*speak[^\n]*(?:\n.*?)?(?:```|$)", re.S | re.I)
_RAW_SVG_RE = re.compile(r"<svg\b[\s\S]*?</svg\s*>", re.I)
_SVG_OPEN_RE = re.compile(r"<svg\b([^>]*)>", re.I)

_BAD_BLOCKS = re.compile(
    r"<(script|iframe|object|embed|foreignObject|noscript|template|audio|video)\b[\s\S]*?</\1\s*>", re.I)
_BAD_TAGS = re.compile(
    r"</?(script|iframe|object|embed|foreignObject|link|meta|base|frame|frameset|form|input|"
    r"button|textarea|select|audio|video|source)\b[^>]*>", re.I)
_STYLE_BLOCK = re.compile(r"<style\b[\s\S]*?</style\s*>", re.I)
_IMAGE_TAG = re.compile(r"<image\b[^>]*>(\s*</image\s*>)?", re.I)
_ON_ATTR = re.compile(r"""\s+on[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_JS_URL = re.compile(r"""((?:xlink:)?href|src)\s*=\s*(["']?)\s*javascript:[^"'\s>]*\2""", re.I)


def sanitize(html: str, allow_style: bool = False) -> str:
    """Убирает из HTML/SVG всё, что может выполнять код."""
    html = _BAD_BLOCKS.sub("", html)
    if not allow_style:
        html = _STYLE_BLOCK.sub("", html)
    html = _BAD_TAGS.sub("", html)
    html = _ON_ATTR.sub("", html)
    html = _JS_URL.sub(r'\1="#"', html)
    return html


class _Offline(HTMLParser):
    """Собирает страницу заново, пропуская всё, что браузер загрузил бы сам."""
    TAGS = {"script", "style", "iframe", "object", "embed", "link", "meta", "base", "frame", "frameset", "form", "input", "button", "textarea",
            "select", "audio", "video", "source", "track", "foreignobject", "noscript", "template", "feimage", "portal"}
    LOADS = {"src", "srcset", "href", "xlink:href", "poster", "background", "data", "lowsrc", "dynsrc", "ping"}
    LOCAL = re.compile(r"(tmp/[\w.-]+|#[\w.:-]*|data:image/[\w.+-]+;base64,[\w+/=\s]+)$")

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []

    def _keep(self, tag: str, name: str, value: str) -> bool:
        if tag == "a" and name == "href":       # по ссылке переходят сами, и только на сайт
            return bool(re.match(r"\s*https?://", value, re.I))
        if name in self.LOADS:
            return bool(self.LOCAL.match(value.strip()))
        if name == "style":
            return not re.search(r"//|\\|url|image|src", value, re.I)
        return name.startswith("data-") or not re.search(r"url\((?!\s*[\"']?#)", value, re.I)

    def handle_starttag(self, tag, attrs):
        if tag not in self.TAGS:
            self.out.append(f"<{tag}" + "".join(f' {k}="{html_escape(v or "")}"' for k, v in attrs if self._keep(tag, k, v or "")) + ">")

    def handle_startendtag(self, tag, attrs):   # в HTML косая черта ничего не закрывает, а внутри рисунка закрывает
        self.handle_starttag(tag, attrs)
        if tag not in self.TAGS and tag not in ("img", "br", "hr", "wbr", "col"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag not in self.TAGS:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        self.out.append(data.replace("<", "&lt;").replace(">", "&gt;"))

    def handle_entityref(self, name):
        self.out.append(f"&{name};")

    def handle_charref(self, name):
        self.out.append(f"&#{name};")


def offline(html: str) -> str:
    """Ничего не загружать со стороны: в разговоре о файле адрес картинки мог бы подсказать сам чужой файл, и вместе с
    запросом картинки наружу ушло бы то, что в нём написано. Обычные ссылки остаются: по ним переходят нажатием."""
    p = _Offline()
    p.feed(html)
    p.close()
    return "".join(p.out)


def _attr_num(attrs: str, name: str) -> float | None:
    m = re.search(r'(?<![\w-])' + name + r'\s*=\s*["\']?\s*([\d.]+)', attrs, re.I)
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def _fmt(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else f"{n:.2f}"


def _prepare_svg(svg: str) -> str:
    """Добавляет xmlns и viewBox, чтобы SVG показывался как отдельная картинка."""
    m = _SVG_OPEN_RE.search(svg)
    if not m:
        return svg
    attrs = m.group(1)
    if attrs.rstrip().endswith("/"):
        return svg
    vb = re.search(r'viewBox\s*=\s*["\']\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)', attrs)
    w, h = _attr_num(attrs, "width"), _attr_num(attrs, "height")
    if not vb and w and h:
        attrs += f' viewBox="0 0 {_fmt(w)} {_fmt(h)}"'
    elif vb:
        w, h = float(vb.group(3)), float(vb.group(4))
    attrs = re.sub(r'(?<![\w-])(width|height)\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', "", attrs)
    if w and h:
        attrs += f' width="{_fmt(w)}" height="{_fmt(h)}"'
    if "xmlns=" not in attrs:
        attrs += ' xmlns="http://www.w3.org/2000/svg"'
    if "xlink:" in svg and "xmlns:xlink" not in attrs:
        attrs += ' xmlns:xlink="http://www.w3.org/1999/xlink"'
    return svg[:m.start()] + "<svg" + attrs + ">" + svg[m.end():]


def _is_valid_xml(s: str) -> bool:
    try:
        ET.fromstring(s)
        return True
    except ET.ParseError:
        return False


def diagram_html(src: str) -> str:
    m = re.search(r"<svg\b[\s\S]*</svg\s*>", src, re.I)
    if not m:
        return '<div class="draw-error">Схема не получилась: в ответе нет SVG.</div>'
    svg = _prepare_svg(sanitize(m.group(0), allow_style=True))
    if not _is_valid_xml(svg):
        fixed = re.sub(r"&(?!#?\w+;)", "&amp;", svg)
        fixed = fixed.replace("&nbsp;", "&#160;")
        if _is_valid_xml(fixed):
            svg = fixed
        else:
            # Последний вариант: вставить прямо в страницу, но без <style>.
            return f'<figure class="diagram inline">{sanitize(svg)}</figure>'
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f'<figure class="diagram"><img alt="схема" src="data:image/svg+xml;base64,{b64}"></figure>'


# описание предмета словами: модель может поставить в нём обычные кавычки или «<», и рисунок перестал бы разбираться
_WHAT = re.compile(r"""(\bdata-what\s*=\s*)(["'])(.*?)\2(?=\s*/?>|\s+[\w:-]+\s*=)""", re.S)


def _svg_inner(src: str) -> str:
    m = re.search(r"<svg\b[^>]*>([\s\S]*)</svg\s*>", src, re.I)
    return _WHAT.sub(lambda w: w[1] + '"' + html_escape(html_unescape(w[3])) + '"', m.group(1) if m else src)


# Пометки, которые можно показать поверх настоящего экрана: ключ -> (снимок, SVG пометок).
SCREEN_MARKS: dict[str, tuple[ImageRec, str]] = {}
_SCREEN_MARKS_MAX = 200


def _remember_marks(rec: ImageRec, marks: str) -> str:
    key = uuid.uuid4().hex[:10]
    SCREEN_MARKS[key] = (rec, marks)
    while len(SCREEN_MARKS) > _SCREEN_MARKS_MAX:
        SCREEN_MARKS.pop(next(iter(SCREEN_MARKS)))
    return key


def overlay_html(params: str, body: str, images: list[ImageRec], keys_out: list | None = None) -> str:
    if not images:
        return '<div class="draw-error">Пометки нарисованы, но не нашлось скриншота, к которому они относятся.</div>'
    crop = None
    cm = re.search(r"(?:crop|zoom)\s*=\s*\(?\s*(-?[\d.]+)\s*[,; ]\s*(-?[\d.]+)\s*[,; ]\s*([\d.]+)"
                   r"\s*[,; ]\s*([\d.]+)", params, re.I)
    if cm:
        crop = [float(v) for v in cm.groups()]
        params = params[:cm.start()] + params[cm.end():]
    im = re.search(r"\b(\d+)\b", params)
    idx = int(im.group(1)) if im else 1
    rec = images[idx - 1] if 1 <= idx <= len(images) else images[0]
    W, H = rec.w, rec.h
    vb = f"0 0 {W} {H}"
    if crop:
        x, y, w, h = crop
        x, y = max(0.0, min(x, W - 1)), max(0.0, min(y, H - 1))
        w, h = min(w, W - x), min(h, H - y)
        if w >= 8 and h >= 8:
            vb = f"{_fmt(x)} {_fmt(y)} {_fmt(w)} {_fmt(h)}"
    marks = _IMAGE_TAG.sub("", sanitize(_svg_inner(body)))
    screen_attr = ""
    if rec.screen and marks.strip():
        key = _remember_marks(rec, marks)
        screen_attr = f' data-screen="{key}"'
        if keys_out is not None:
            keys_out.append(key)
    return (f'<figure class="annot"{screen_attr}><svg viewBox="{vb}" xmlns="http://www.w3.org/2000/svg" '
            f'preserveAspectRatio="xMidYMid meet"><image href="{rec.url}" x="0" y="0" '
            f'width="{W}" height="{H}"/><g class="marks">{marks}</g></svg></figure>')


def overlay_figures(text: str, images: list[ImageRec], keys_out: list | None = None) -> list[str]:
    """Только картинки с пометками из ответа, по порядку: когда пометки уточнились, в чате меняются одни они."""
    return [overlay_html(m.group(2), m.group(3), images, keys_out) for m in _FENCE_RE.finditer(_SPEAK_RE.sub("", text or ""))
            if m.group(1).lower() == "overlay"]


# По кнопке доступны только действия своей программы. Планы Photoshop не являются скриптами.
SCRIPTS: dict[str, str] = {}
PHOTOSHOP_PLANS: dict[str, str] = {}


def script_html(body: str, *, is_ps: bool = False) -> str:
    if is_ps:
        import photoshop as bridge
        target, label, store = "Photoshop", "План действий", PHOTOSHOP_PLANS
    else:
        import illustrator as bridge
        target, label, store = "Illustrator", "Код скрипта", SCRIPTS
    key = uuid.uuid4().hex[:10]
    store[key] = body
    while len(store) > 200:
        store.pop(next(iter(store)))
    what = bridge.describe(body) or f"действие в {target}"
    note = ('<div class="aihelp">Проверь, что в Photoshop открыт нужный документ. '
            'Всё новое попадёт в группу «Репетитор …» активного документа. Чтобы отменить, удали группу.</div>' if is_ps else "")
    return (f'<div class="aiscript" data-script="{key}" data-program="{target}">'
            f'<div class="aititle">Сделать в {target}: {html_escape(what)}</div>'
            f'{note}<div class="aibtns"><button type="button" class="airun">Выполнить в {target}</button></div>'
            f'<details><summary>{label}</summary><pre><code>{html_escape(body.strip())}</code></pre></details>'
            f'<div class="aires"></div></div>')


# Задачи для режима «Проведи мышкой»: ключ -> (задача, окно, подпись окна).
MOUSE_TASKS: dict[str, tuple[str, int | None, str]] = {}


def mouse_html(body: str, images: list[ImageRec], *, is_ps: bool = False) -> str:
    task = " ".join(body.strip().split())
    win = next((r for r in images if r.hwnd), None)
    key = ('ps_' if is_ps else '') + uuid.uuid4().hex[:10]
    MOUSE_TASKS[key] = (task, win.hwnd if win else None, win.label if win else "")
    while len(MOUSE_TASKS) > 100:
        MOUSE_TASKS.pop(next(iter(MOUSE_TASKS)))
    return (f'<div class="aiscript aimouse" data-mouse="{key}">'
            f'<div class="aititle">Показать мышкой: {html_escape(task)}</div>'
            f'<div class="aibtns"><button type="button" class="airun">Показать мышкой</button></div>'
            f'<div class="aihelp">Репетитор спрячется, а мышь и клавиатура начнут двигаться сами. '
            f'Остановить: Esc или просто возьми мышку.</div>'
            f'<ol class="ailog"></ol><div class="aires"></div></div>')


# Задачи для кнопки «Сделать в Unity»: ключ -> (задача, окно, которое она показывала).
UNITY_TASKS: dict[str, tuple[str, int | None]] = {}


def unity_html(body: str, images: list[ImageRec], deed: dict | None = None) -> str:
    """Карточка «Сделать в Unity». deed: чем это дело закончилось, если его уже делали. Разговор открыли заново, а задача
    та же: ключ остаётся прежним, и карточка найдёт свой ход работы."""
    task = " ".join(body.strip().split())
    win = next((r.hwnd for r in images if r.hwnd), None)
    key = next((k for k, v in UNITY_TASKS.items() if v == (task, win)), None) or uuid.uuid4().hex[:10]
    UNITY_TASKS[key] = (task, win)
    while len(UNITY_TASKS) > 100:
        UNITY_TASKS.pop(next(iter(UNITY_TASKS)))
    how, said = "", ""
    if deed and deed.get("task") == task:
        how = " ok" if deed.get("ok") and not deed.get("undone") else ""
        said = "Это уже делали, а потом вернули как было." if deed.get("undone") else ("✓ " if deed.get("ok") else "■ ") + str(deed.get("summary") or "")
    return (f'<div class="aiscript aiunity" data-unity="{key}">'
            f'<div class="aititle">Сделать в Unity</div><div class="untask">{html_escape(task)}</div>'
            f'<div class="aibtns"><button type="button" class="airun">Сделать в Unity</button></div>'
            f'<div class="aihelp">Репетитор сам поработает в твоём открытом проекте и покажет каждый шаг. Сцену он не сохраняет, '
            f'твои файлы не удаляет, а сделанное можно вернуть одной кнопкой.</div>'
            f'<ol class="ailog"></ol><div class="aires{how}">{html_escape(said)}</div></div>')


def next_html(body: str) -> tuple[str, str]:
    """Блок next: что ей сделать, чтобы на экране появился следующий шаг (открыть меню, окно)."""
    step = " ".join((body or "").split())[:160].rstrip(" .")
    if not step:
        return "", ""
    return step, (f'<div class="ainext" data-next="{html_escape(step)}">'
                  f'<p class="nextdo"><b>{html_escape(step)}</b></p>'
                  f'<p class="nexthint">Когда сделаешь, нажми F9 или «Дальше»: покажу следующий шаг.</p>'
                  f'<button type="button" class="onscreen nextbtn">Дальше</button></div>')


def render_reply(text: str, images: list[ImageRec], keys_out: list | None = None,
                 actions: tuple = ("script", "mouse"), next_out: list | None = None,
                 files: Callable[[str], str] | None = None, deed: dict | None = None) -> str:
    """Markdown-ответ модели -> HTML со схемами и пометками.
    actions: какие кнопки действий разрешены; остальные блоки показываются просто кодом.
    next_out: сюда попадает шаг из блока next, если модель ведёт пошагово.
    files: в разговоре о файле рисует блок file, где модель просит показать ей что-то внутри папки.
    deed: чем закончилось дело в Unity, которое уже делали по этому ответу."""
    blocks: list[str] = []
    codes: list[str] = []

    def block(h: str) -> str:
        blocks.append(h)
        return f"\n\n@@B{len(blocks) - 1}@@\n\n"

    def on_fence(m: re.Match) -> str:
        lang, params, body = m.group(1).lower(), m.group(2), m.group(3)
        if lang == "svg":
            return block(diagram_html(body))
        if lang == "overlay":
            return block(overlay_html(params, body, images, keys_out))
        if lang in ("illustrator", "jsx", "extendscript") and "script" in actions:
            return block(script_html(body))
        if lang == "photoshop" and "photoshop" in actions:
            return block(script_html(body, is_ps=True))
        if lang == "unity" and "unity" in actions:
            return block(unity_html(body, images, deed)) if body.strip() else ""
        if lang == "mouse" and "mouse" in actions:
            return block(mouse_html(body, images, is_ps="photoshop" in actions))
        if lang == "next":
            step, card = next_html(body)
            if step and next_out is not None:
                next_out.append(step)
            return block(card) if card else ""
        if lang == "file" and files:
            return block(files(body))
        codes.append(m.group(0))
        return f"@@C{len(codes) - 1}@@"

    text = _SPEAK_RE.sub("", text or "")  # устная версия ответа только для озвучки
    text = _FENCE_RE.sub(on_fence, text)
    text = _RAW_SVG_RE.sub(lambda m: block(diagram_html(m.group(0))), text)
    text = re.sub(r"@@C(\d+)@@", lambda m: codes[int(m.group(1))], text)
    html = md.markdown(text, extensions=["fenced_code", "tables", "sane_lists"])
    html = sanitize(html)
    if files:   # рисунки модели тоже; остальные блоки собирает программа, и чужого в них нет
        html, blocks = offline(html), [offline(b) if b.startswith("<figure") else b for b in blocks]
    for i, b in enumerate(blocks):
        html = html.replace(f"<p>@@B{i}@@</p>", b).replace(f"@@B{i}@@", b)
    return html
