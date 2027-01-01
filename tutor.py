"""Репетитор: окно-помощник для Illustrator, Photoshop и других программ.

Горячая клавиша делает снимок активного окна, ты пишешь вопрос, а модель
отвечает текстом, схемами и пометками прямо на твоём скриншоте.
Голосовая клавиша слушает вопрос без нового снимка, а ответ звучит вслух
выбранным голосом (нужен install_voice.bat).

Запуск: run.bat (или python tutor.py).
"""
from __future__ import annotations

import copy
import json
import logging
import os
import random
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
UI_DIR = APP_DIR / "ui"
TMP_DIR = UI_DIR / "tmp"
BG_DIR = UI_DIR / "bg"  # картинка за чатом (тема «Special for sis»): своя копия, в git не попадает
BG_RE = re.compile(r"bg/chat-[0-9a-f]{12}\.(?:jpg|png)")
CONFIG_PATH = APP_DIR / "config.json"
PROMPT_PATH = APP_DIR / "prompt.txt"
VOICE_PROMPT_PATH = APP_DIR / "voice_prompt.txt"
STATE_PATH = APP_DIR / "state.json"
HISTORY_DIR = APP_DIR / "history"
JOURNALS_DIR = APP_DIR / "journals"
USAGE_PATH = APP_DIR / "usage.json"
CLEAN_LOG_PATH = APP_DIR / "cleanup_log.jsonl"
SWIPE_DIR = APP_DIR / "swipe"  # Свайпалка: пометки по папкам, чтобы продолжить с того же места  # журнал уборки: что, откуда, куда, когда
LOG_PATH = APP_DIR / "tutor.log"
TITLE = "Репетитор"
RELOC_PATH = APP_DIR / "relocations.json"  # журнал переносов со ссылкой
GLOSSARY_PATH = APP_DIR / "glossary.json"  # словарик переводчика и новеллы
POMO_PATH = APP_DIR / "pomodoro.json"  # Помодоро: сегодняшние помидоры и тот, что идёт
MOVER_REUSE_SECONDS = 30 * 60  # после поправки типа диска собранный список программ годится полчаса
SETTING_KEYS = ("api_format", "base_url", "api_key", "model", "hotkey", "screen_marks", "theme", "program",
                "update_check", "capture", "window_frame", "friendly", "marks_animation", "second_look", "history",
                "price_in", "price_out", "price_currency", "show_cost", "cleanup_tools", "quarantine_days",
                "advisor_model", "advisor_base_url", "advisor_api_key", "advisor_price_in", "advisor_price_out",
                "guard_mode", "guard_model", "guard_base_url", "guard_api_key", "guard_price_in", "guard_price_out",
                "translator_connection", "translator_model", "translator_base_url", "translator_api_key", "translator_quality",
                "translator_price", "translator_parts", "translator_words_connection", "translator_words_model", "screen_hotkey", "screen_again_hotkey",
                "unity_see",
                "answer_check", "answer_check_detail", "show_reasoning", "chat_memory_enabled", "chat_memory_text",
                "hdd_target_dir", "chat_bg", "plate_alpha", "pixel_headings")
THEMES = ("classic", "glass", "soft", "soft-mint", "clay", "sis")
FILES_AT_ONCE, PICTURES_AT_ONCE = 10, 20  # столько файлов читаем за раз и столько картинок уходит с одним вопросом
LAID_MOST = 12  # столько последних снимков с экрана помогают переводить то же место ещё раз
LOOK_SOON, LOOK_LONG = 12, 60  # столько секунд пометки ждут второго взгляда, чтобы встать на экран, и столько ещё его ждёт чат
NO_PAINTER = ("Чтобы заново нарисовать картинку с переводом, нужна модель, которая рисует, например GPT Image. На сохранённых ключах такой не нашлось. "
              "Можно выбрать «Быстро»: перевод ляжет поверх снимка, и рисовать ничего не нужно.")
CHANGED = ("Страница после снимка поменялась (прокрутка, масштаб или другое окно), перевод встал бы мимо. "
           "Верни её как на снимке или сделай новый.")
ADV_STOPPED = "Оценка остановлена: окно закрыли. Выбери ещё раз, и я начну заново."
# системный заголовок окна под тему: (светлые значки на тёмном?, фон, текст, рамка)
THEME_CHROME = {
    "classic": (True, "#222023", "#ece8ea", None),
    "glass": (True, "#1f1648", "#ece6ff", "#3b2e78"),
    "soft": (False, "#e8ebef", "#3c4250", None),
    "soft-mint": (False, "#e6e3dc", "#34322e", None),
    "clay": (True, "#2f4386", "#fff6e6", None),
    "sis": (True, "#2a070c", "#e6d8b5", "#0b0304"),
}
# фон окна, пока страница ещё грузится: без вспышки чужого цвета
WINDOW_BG = {"classic": "#1a191b", "glass": "#15112b", "soft": "#e8ebef", "soft-mint": "#e6e3dc", "clay": "#f3ede4", "sis": "#1a0508"}
VOICE_SETTING_KEYS = ("voice_enabled", "voice_keep", "voice_hotkey", "voice_reply", "voice_auto_send", "tts_speaker",
                      "rvc_model", "rvc_index", "rvc_pitch", "rvc_index_rate", "stt_model",
                      "tts_engine", "fish_api_key", "fish_voice", "fish_model", "fish_speed", "fish_pitch", "mic_silence_ms", "voice_gender")
FISH_PHRASE = "Привет! Вот так теперь звучит мой голос. Подвинь высоту и темп, если что-то режет слух, и послушай ещё раз."
TEST_PHRASE = "Привет! Так теперь звучит мой голос. Если что-то режет слух, поменяй высоту в настройках."

# pythonw запускает программу без консоли: sys.stdout и sys.stderr тогда None, и некоторые
# библиотеки падают при первой же записи. Отправляем их вывод в файл.
if sys.stdout is None or sys.stderr is None:
    _console_path = APP_DIR / "console.log"
    _big = _console_path.exists() and _console_path.stat().st_size > 5_000_000
    _console = open(_console_path, "w" if _big else "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _console
    sys.stderr = sys.stderr or _console
try:
    import faulthandler
    faulthandler.enable(file=sys.stderr)
except Exception:
    pass

logging.basicConfig(filename=str(LOG_PATH), level=logging.INFO, encoding="utf-8",
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tutor")

try:
    import wincapture
    wincapture.set_dpi_awareness()
    import advisor
    import aim
    import autostart
    import chime
    import connections
    import core
    import contents
    import filechat
    import dossier
    import glossary
    import eye
    import history
    import illustrator
    import photoshop
    import instance
    import livesheet
    import mouse
    import mover
    import relocate
    import ocr
    import overlay
    import picker
    import openrouter_catalog
    import ddtokens_catalog
    import pomodoro
    import safety
    import screentext
    import shellmenu
    import spend
    import swipe
    import swipe_files
    import speech_text
    import translator
    import unity
    import unityhands
    import updates
    import viewwatch
    import voice
    import voice_presets
    import voicehost
    import webview
    import winframe
    from PIL import Image
    IMPORT_ERROR = None
except Exception:  # покажем понятное окно с ошибкой вместо молчаливого падения
    IMPORT_ERROR = traceback.format_exc()


def fatal_box(text: str) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10)
    else:
        print(text, file=sys.stderr)


def _clamp(value, lo, hi, default, cast=float):
    try:
        return max(lo, min(hi, cast(value)))
    except (TypeError, ValueError):
        return default


class Api:
    """Методы без подчёркивания вызываются из интерфейса: window.pywebview.api.*"""

    def __init__(self) -> None:
        self._window = None
        self._own_hwnd = None  # окно репетитора в Windows, узнаём перед показом
        self._chrome_theme = None  # тема, которую сейчас примеряют в настройках
        self._overlay = overlay.ScreenOverlay(rect_of=wincapture.window_rect)
        self._overlay.on_hidden = self._marks_gone
        self._overlay.on_esc = self._sheet_dismissed
        self._view_watch = None     # следит, тот ли вид в окне под пометками
        # живые пометки и голос: фразы устной части этого ответа и сколько из них уже зазвучало
        self._sync_lock = threading.Lock()
        self._voice_plan: list[str] = []
        self._voice_heard = 0
        self._marks_sync = False    # на экране пометки, которые ждут голоса
        self._mouse_stop = threading.Event()
        self._ps_action_lock = threading.Lock()
        self._ps_confirmation = None
        self._mouse_running = False
        # «Сделать в Unity»: какая карточка сейчас работает, что в карточках написано и какие дела ещё можно вернуть
        self._unity_lock = threading.Lock()
        self._unity_stop = threading.Event()
        self._unity_now = ""
        self._unity_leaving = False  # окно закрыли: в карточку уже не пишем, только убираем за собой
        self._unity_cards: dict[str, dict] = {}
        self._unity_jobs: list[unityhands.Job] = []
        self._answer_gen = 0        # номер последнего начатого ответа
        self._cleaner = None        # уборка диска: модуль безопасности (safety.py), создаётся при первом деле
        self._drop_hooked = False
        self._pending_ask: list[str] = []
        self._relocator = None  # перенос со ссылкой: журнал relocations.json
        self._reloc_notes: list[str] = []  # что доделано после сбоя: покажется в панели переселения
        self._check_lock = threading.Lock()  # перепроверка ответов: какие сейчас проверяются
        self._checking: set[int] = set()  # пути из меню правой кнопки, пока окно не готово
        # переселение на HDD: идёт ли разбор, его итог, собранный список (на случай поправки типа диска)
        self._mover = {"running": False, "stop": threading.Event(), "last": None, "data": None, "reuse": False}
        self._adv: dict = {}        # советчик по файлам: открытые разборы (номер -> пути, досье, ответы, разговоры)
        self._adv_lock = threading.Lock()
        self._shelf = filechat.Shelf()  # файлы, приложенные к вопросам в разговоре о файле
        self._swipers = {}          # Свайпалка: отдельно для фото (photo) и для файлов (file)
        self._swipe_mode = "photo"  # какая из них сейчас открыта
        self._config_lock = threading.RLock()
        self._cfg = core.load_config(CONFIG_PATH)
        self._prompt = ""
        self._voice_prompt = ""
        self._friend_prompt = ""    # тёплый режим (friend_prompt*.txt)
        self._gender_prompt = ""    # как говорить о себе: мужской, женский род или без рода (gender_prompt.txt)
        self._review_common = ""    # кнопка «Оценить работу»: общие правила (review_common.txt)
        self._review_subject = ""   # что оценивать в выбранной программе
        self._review_roles = {}     # роли: review_strict.txt и так далее
        self._chat_roles = {}       # свободный режим: роли как стиль общения (chat_roles.txt по разделам)
        self._load_prompts()
        self._store = core.ImageStore(TMP_DIR, int(self._cfg["max_image_side"]),
                                      int(self._cfg["max_image_pixels"]))
        # история разговоров: каждый разговор в своей папке history/<номер>/
        self._history = history.History(HISTORY_DIR, float(self._cfg.get("history_max_mb", 1000) or 0))
        # У Photoshop отдельные работы и прогресс. Старые журналы Illustrator никуда не переносим.
        self._journals = self._journal_store(self._cfg)
        self._parked_chats = {}  # при смене раздела не теряем разговор даже с выключенной историей
        # четыре разговора: обычные вопросы, открытый журнал, разговор о файле и переводчик; работаем с тем, что открыт (_conv)
        self._spaces = {"chat": {"store": self._history, "conv": core.Conversation(), "id": None, "meta": {}},
                        "journal": {"store": self._journals, "conv": core.Conversation(), "id": None, "meta": {}},
                        "file": self._new_file_chat(), "translate": self._new_translation()}
        self._space = "chat"
        self._big = {}              # последние снимки в полном размере: для второго взгляда на пометки и для переводчика
        self._aim_lock = threading.Lock()  # глазомер модели узнаём по одной
        self._aim_tries = {}        # сколько раз в этот запуск уже пробовали
        self._painter_state = ""    # search: ищем, на каком ключе есть модель для картинок, none: не нашли
        self._words_found = None    # какие модели на сохранённых ключах хорошо переводят (None: ещё не смотрели)
        self._reader = ocr.Host()  # читает текст со снимков для экранного перевода, живёт отдельным процессом
        self._picker = picker.Picker()
        self._glossary = glossary.Glossary(GLOSSARY_PATH)
        self._painters = {}         # последний перевод снимка: его можно поправить и сразу перерисовать
        self._painter_rest = None   # когда его пора отпустить
        self._sheet_busy = False    # перевод на экране ещё готовится
        self._place_was = None, None, None  # что выделяли на экране в прошлый раз: место, окно и где оно тогда было
        self._again = load_again()  # место, которое переводит F8: то же самое, только сюда входит и весь экран
        self._laid = {}             # последние снимки, переведённые быстро: номер -> (как переводили, что переводить не надо, всё ли вышло)
        self._on_screen = ""        # номер перевода, который сейчас лежит поверх экрана
        self._screen_ids = set()    # снимки, которые выбраны прямо на экране: перевод ложится поверх него
        self._setup = None          # как идёт установка чтения: {"state": "load" или "error", "text", "done", "total", "link"}
        self._setup_stop = threading.Event()
        self._screen_hotkey, self._screen_hotkey_error = None, ""
        self._again_hotkey, self._again_hotkey_error = None, ""
        self._chat_lock = threading.Lock()
        self._resumed = False
        self._ledger = spend.Ledger(USAGE_PATH)  # сколько токенов и денег ушло, по дням
        self._pomo = pomodoro.Pomodoro(POMO_PATH, self._cfg, self._on_pomodoro)
        self._busy = False
        self._cancel = threading.Event()
        self._started = threading.Event()
        self._capture_lock = threading.Lock()
        self._hotkey = None
        self._hotkey_error = ""
        self._voice_hotkey = None
        self._voice_hotkey_error = ""
        self._watcher = None
        self._voice = None
        self._voice_review = None
        self._voice_epoch = 0
        self._listening = False
        self._listen_stop = threading.Event()
        self._listen_lock = threading.Lock()
        self._ui_ready = threading.Event()
        self._update_lock = threading.RLock()
        self._update_channel = updates.channel_of(APP_DIR)
        self._update_revision = 0     # меняется при переключении канала
        self._update_request = 0      # устаревшая проверка не затрёт более новую
        self._update_seen = None      # только это предложение можно подтвердить
        self._update_busy = False
        self._update_result = updates.take_result()  # что написал установщик после обновления
        self._next_step = None      # «сделай это и нажми F9»: что ждём от неё перед следующим шагом
        self._next_turn = None      # номер ответа с этим шагом: удалят ответ, забудем и шаг
        self._ask_lock = threading.Lock()  # два вопроса сразу (двойной щелчок) не отправятся
        self._frame_custom = False  # окно без системной рамки, со своей шапкой (решается при запуске)
        self._icon_theme = None     # в цветах какой темы сейчас значок окна
        self._maxed = False         # такое окно развёрнуто на весь экран своей кнопкой
        self._normal_rect = None    # где оно было до этого
        # окно спрятано, вместо него маленький значок поверх остальных окон: бабочка или черепок (eye.py)
        self._eye = eye.EyeWindow(self._eye_action, load_eye_place())
        self._folded = False
        self._fold_lock = threading.RLock()
        self._voice_asleep = False  # запустились значком: голос ждёт, пока откроют окно
        self._voice_waits = 0       # сколько готовых фраз ждут, пока голос загрузится
        self._pomo_text = ""        # чем закончился последний помидор: эту фразу повторит значок

    # ------------------------------------------------------------ открытый разговор
    @property
    def _conv(self) -> core.Conversation:
        return self._spaces[self._space]["conv"]

    @property
    def _chat_id(self):
        return self._spaces[self._space]["id"]

    @_chat_id.setter
    def _chat_id(self, value) -> None:
        self._spaces[self._space]["id"] = value

    # ------------------------------------------------------------ для интерфейса

    def ready(self) -> dict:
        self._started.wait(3)
        self._ui_ready.set()
        self._pomo.start()  # помидор, который шёл до перезапуска, продолжается
        info = self._info()
        if self._update_result:  # «Репетитор обновлён до версии …» показываем один раз
            result, self._update_result = self._update_result, None
            info["updated"] = result | {"releases": updates.installed_release_notes(result, APP_DIR)}
        chat = self._resume_chat()
        if chat:
            info["chat"] = chat
        due = self._clean_due()
        if due:
            info["clean_due"] = due
        if not self._drop_hooked:
            self._drop_hooked = True
            threading.Thread(target=self._hook_drop, daemon=True).start()
        if self._pending_ask:  # запустили из меню правой кнопки: сразу открыть советчика
            info["ask"], self._pending_ask = self._pending_ask, []
        return info

    def _hook_drop(self) -> None:
        """Файл, брошенный на зону «Что это за файл?»: полный путь виден только в обработчике из Python."""
        try:
            from webview.dom import DOMEventHandler
            for zone, handler in (("#advDrop", self._adv_drop), ("#dzFile", self._file_drop)):
                el = self._window.dom.get_element(zone)
                if el is not None:
                    el.events.drop += DOMEventHandler(handler, True, True)
        except Exception:
            log.exception("hook drop")

    def _adv_drop(self, event) -> None:
        paths = self._dropped(event)
        if paths:
            self._js("advOpen", paths[:100])   # сколько из них взять, решает окно и говорит об этом

    def _file_drop(self, event) -> None:
        """Файл, брошенный в разговор о файле: приложить к вопросу."""
        paths = self._dropped(event)
        if paths:
            self._js("fileAttach", paths[:100])

    def _dropped(self, event) -> list:
        files = ((event or {}).get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        self._js("dropDone")
        if files and not paths:
            self._js("toast", "Полный путь к файлу не пришёл. Перетащи его из Проводника или выбери кнопкой.", 5000)
        return paths

    def _ipc(self, msg: dict) -> None:
        """Сообщение от второго запуска: показать окно и, если есть пути, открыть советчика."""
        self._open_window()
        if msg.get("ask"):
            if self._ui_ready.is_set():
                self._js("advOpen", msg["ask"])
            else:
                self._pending_ask.extend(msg["ask"])

    # ------------------------------------------------------------ история разговоров
    def _default_questions(self) -> list:
        return [prog["question"] for prog in core.PROGRAMS.values()] + [self._cfg.get("default_question") or ""]

    def _save_chat(self, space: str | None = None) -> None:
        """Записать разговор (по умолчанию открытый): обычный в историю (если она включена),
        журнал оценок в папку journals. Ошибка записи уходит только в журнал программы."""
        space = space or self._space
        self._save_space(self._spaces[space], needs_history=space != "journal")

    def _save_space(self, sp: dict, needs_history: bool = True) -> None:
        if needs_history and not self._cfg.get("history", True):
            return
        with self._chat_lock:
            try:
                turns = sp["conv"].all_turns()
                if all(t.kind in core.START_KINDS for t in turns):  # пусто или о файле ещё ничего не спросили
                    if sp["id"]:
                        sp["store"].delete(sp["id"])
                        sp["id"] = None
                    return
                if not sp["id"]:
                    sp["id"] = history.new_id(min((t.at for t in turns if t.at), default=None))
                sp["store"].save(sp["id"], turns, core.program_of(self._cfg), self._default_questions(),
                                 meta=sp["meta"] or None)
            except Exception:
                log.exception("history save")

    def _switch_space(self, name: str) -> None:
        """Перейти к обычным вопросам или к журналу: открытый разговор сохраняется."""
        if self._space == name:
            return
        self._leave_space()
        self._space = name

    def _leave_space(self) -> None:
        """Разговор уходит с экрана: сохранить его, а пометки, голос и пошаговый показ убрать."""
        self._save_chat()
        self._next_step = self._next_turn = None
        self._hide_overlay()
        self.stop_speaking()
        self._reset_voice_plan()

    def _resume_chat(self) -> dict | None:
        """При запуске: недавний разговор (моложе history_resume_hours) продолжается."""
        if self._resumed:
            return None
        self._resumed = True
        if not self._cfg.get("history", True) or self._conv.all_turns():
            return None
        try:
            program = core.program_of(self._cfg)
            last = next((i for i in self._history.list() if i.get("kind") not in ("file", "translate") and core.program_of(i) == program), None)
            hours = float(self._cfg.get("history_resume_hours", 3) or 0)
            if not last or hours <= 0 or time.time() - last["updated"] > hours * 3600:
                return None
            return self._open_chat(last["id"])
        except Exception:
            log.exception("history resume")
            return None

    def _open_chat(self, chat_id: str) -> dict:
        brief, turns = self._history.load(chat_id, TMP_DIR)
        self._next_step = self._next_turn = None
        sp = self._spaces["chat"]
        sp["conv"].load(turns)
        sp["id"] = chat_id
        self._space = "chat"
        self._remember(turns)
        return self._chat_payload(brief)

    def _remember(self, turns: list) -> None:
        """Картинки и файлы из истории снова доступны по номерам: их можно отправить ещё раз при правке."""
        for t in turns:
            for r in t.images:
                self._store.put(r)
            for f in t.files:
                self._shelf.put(f)

    def _chat_payload(self, brief: dict | None = None) -> dict:
        """Разговор для окна: вопросы с картинками и уже готовые ответы."""
        msgs = []
        last_imgs, run_imgs, prev_role, review = [], [], None, None
        turns = self._conv.all_turns()
        start = filechat.start_of(turns)
        for t in turns:
            if t.role == "user":
                if prev_role != "user":
                    run_imgs = []
                run_imgs = run_imgs + list(t.images)
                if run_imgs:
                    last_imgs = list(run_imgs)
                review = t.review
                if t.kind == filechat.FILE:  # начало разговора о файле: это карточка вверху, а не сообщение
                    prev_role = t.role
                    continue
                pics = {r.id: r.public() for r in t.images}
                files = [filechat.public(f, pics) for f in t.files]
                inner = {p["id"] for f in files for p in f["pics"]}
                msgs.append({"role": "user", "turn": t.id, "text": t.text,
                             "atts": [p for i, p in pics.items() if i not in inner], "review": t.review})
                if files:
                    msgs[-1]["files"] = files
                if t.kind:
                    msgs[-1]["kind"] = t.kind
            elif t.kind != filechat.ADVICE:
                keys: list = []
                html = core.render_reply(aim.put(t.text, (t.data or {}).get("marks")), last_imgs, keys, actions=self._actions(self._space), next_out=[],
                                         files=self._file_block(start), deed=(t.data or {}).get("unity"))
                msgs.append({"role": "assistant", "turn": t.id, "html": html, "review": t.review or review,
                             "usage": t.usage, "check": t.check})
                if self._space == "translate" and (t.data or {}).get("pictures"):
                    msgs[-1]["pictures"] = self._pictures(t)
                if self._space == "translate" and (t.data or {}).get("words"):
                    msgs[-1]["words"] = self._still_noted(t.data["words"])
            prev_role = t.role
        b = brief or {}
        out = {"id": self._chat_id, "title": b.get("title", ""), "updated": b.get("updated", 0), "messages": msgs}
        if start:
            out |= {"space": "file", "file": start.data | {"sent": {"text": start.text, "pics": [r.public() for r in start.images]}}}
        elif self._space == "translate":
            out["space"] = "translate"
        return out

    def history_list(self) -> dict:
        try:
            items = self._history.list()
        except Exception as e:
            log.exception("history list")
            return {"error": f"Не получилось прочитать историю: {e}"}
        for i in items:
            i["current"] = i["id"] == self._chat_id
        return {"items": items, "size": sum(i["size"] for i in items), "enabled": bool(self._cfg.get("history", True)),
                "max_mb": float(self._cfg.get("history_max_mb", 1000) or 0)}

    def history_open(self, chat_id) -> dict:
        if self._busy:
            return {"error": "Подожди, я ещё отвечаю. Разговор откроется, когда договорю."}
        if self._space != "journal" and str(chat_id) == self._chat_id:
            return {"ok": True, "chat": self._chat_payload(), "same": True}
        item = next((i for i in self._history.list() if i["id"] == str(chat_id)), {})
        if item.get("kind") == "file":  # разговор о файле от выбранной программы не зависит
            return self._open_file_chat(str(chat_id))
        if item.get("kind") == "translate":  # и переводчик тоже
            return self._open_translation(str(chat_id))
        program = item.get("program")
        if program and core.program_of({"program": program}) != core.program_of(self._cfg):
            title = core.PROGRAMS[core.program_of({"program": program})]["title"]
            return {"error": f"Чтобы продолжить этот разговор, выбери «{title}» в настройках."}
        self._switch_space("chat")
        self._save_chat()
        self.stop_speaking()
        self._hide_overlay()
        try:
            return {"ok": True, "chat": self._open_chat(str(chat_id))}
        except FileNotFoundError:
            return {"error": "Этого разговора уже нет в истории."}
        except Exception as e:
            log.exception("history open")
            return {"error": f"Не получилось открыть разговор: {e}"}

    def history_delete(self, chat_id) -> dict:
        chat = self._spaces["chat"]
        if self._busy and str(chat_id) in (chat["id"], self._spaces["file"]["id"], self._spaces["translate"]["id"]):
            return {"error": "Подожди, пока я договорю: этот разговор сейчас открыт."}
        current = str(chat_id) == chat["id"]
        ok = self._history.delete(str(chat_id))
        shown = self._forget_file_chats(str(chat_id))
        if shown:
            return {"ok": ok} | shown
        for program, parked in list(self._parked_chats.items()):
            if parked["id"] == str(chat_id):
                del self._parked_chats[program]
        if current:
            self._forget_current()
        return {"ok": ok, "current": current and self._space == "chat"}

    def history_clear(self) -> dict:
        if self._busy:
            return {"error": "Подожди, пока я договорю."}
        n = self._history.clear()
        self._parked_chats.clear()
        had = bool(self._spaces["chat"]["id"])
        if had:
            self._forget_current()
        return {"ok": True, "removed": n, "current": had and self._space == "chat"} | self._forget_file_chats()

    def _forget_current(self) -> None:
        """Обычный разговор удалён из истории: он же пропадает и с экрана."""
        chat = self._spaces["chat"]
        with self._chat_lock:
            chat["id"] = None
        chat["conv"].clear()
        if self._space == "chat":
            self._next_step = self._next_turn = None
            self._hide_overlay()
            self.stop_speaking()

    def _file_chats(self, chat_id: str | None = None) -> list:
        """Разговоры сбоку от обычного, которые сейчас в памяти: переводчик и о файлах, на экране и у карточек советчика.
        chat_id: только с этим номером."""
        chats = [self._spaces["translate"], self._spaces["file"], *(c for j in list(self._adv.values()) for c in j["chats"].values())]
        return [c for c in chats if c["id"] and chat_id in (None, c["id"])]

    def _forget_file_chats(self, chat_id: str | None = None) -> dict:
        """Разговор о файле или перевод удалён из истории (None: все). Если он на экране, вместо него снова обычные вопросы."""
        gone = self._file_chats(chat_id)
        shown = self._space in ("file", "translate") and any(c is self._spaces[self._space] for c in gone)
        for c in gone:
            c["id"] = None
            c["conv"].clear()
        if not shown:
            return {}
        self._switch_space("chat")
        return {"current": True, "chat": self._chat_payload()}

    # ------------------------------------------------------------ журналы оценок
    @staticmethod
    def _journal_store(cfg: dict) -> history.History:
        folder = JOURNALS_DIR / "photoshop" if core.program_of(cfg) == "photoshop" else JOURNALS_DIR
        return history.History(folder, 0)

    def _journals_on(self) -> bool:
        return core.program_of(self._cfg) in ("illustrator", "photoshop") and bool(self._cfg.get("journals", True))

    def _journal_brief(self) -> dict:
        sp = self._spaces["journal"]
        return {"id": sp["id"], "work": sp["meta"].get("work") or "Работа",
                "kind": sp["meta"].get("kind") or "journal",
                "evals": sum(1 for t in sp["conv"].all_turns() if core.is_rate_request(t))}

    def _journal_payload(self, brief: dict | None = None) -> dict:
        p = self._chat_payload(brief)
        p["space"] = "journal"
        p["journal"] = self._journal_brief()
        return p

    def _load_journal(self, jid: str, *, enter: bool = False) -> dict:
        brief, turns = self._journals.load(jid, TMP_DIR)
        if enter:  # не закрываем вопросы, если журнала в этом разделе нет
            self._enter_journal()
        sp = self._spaces["journal"]
        sp["conv"].load(turns)
        sp["id"] = jid
        sp["meta"] = {k: brief[k] for k in ("kind", "work", "keys") if brief.get(k)}
        for t in turns:
            for r in t.images:
                self._store.put(r)
        return brief

    def _enter_journal(self) -> None:
        self._leave_space()  # и из журнала в другой журнал тоже
        self._space = "journal"

    def journal_list(self) -> dict:
        try:
            items = self._journals.list()
        except Exception as e:
            log.exception("journal list")
            return {"error": f"Не получилось прочитать журналы: {e}"}
        open_id = self._spaces["journal"]["id"] if self._space == "journal" else None
        works, every = [], None
        for i in items:
            i["current"] = i["id"] == open_id
            if i.get("kind") == "progress_all":
                every = i
            else:
                i["thumb"] = self._journals.thumb(i["id"])
                works.append(i)
        return {"items": works, "all": every, "enabled": self._journals_on()}

    def journal_open(self, jid) -> dict:
        if self._busy:
            return {"error": "Подожди, я ещё отвечаю. Журнал откроется, когда договорю."}
        sp = self._spaces["journal"]
        if self._space == "journal" and str(jid) == sp["id"]:
            return {"ok": True, "chat": self._journal_payload(), "same": True}
        try:
            brief = self._load_journal(str(jid), enter=True)
        except FileNotFoundError:
            return {"error": "Этого журнала уже нет."}
        except Exception as e:
            log.exception("journal open")
            return {"error": f"Не получилось открыть журнал: {e}"}
        return {"ok": True, "chat": self._journal_payload(brief)}

    def journal_open_all(self) -> dict:
        """Журнал «Все работы»: сюда складываются ответы «Мой прогресс по всем работам»."""
        if self._busy:
            return {"error": "Подожди, я ещё отвечаю."}
        every = next((i for i in self._journals.list() if i.get("kind") == "progress_all"), None)
        if every:
            return self.journal_open(every["id"])
        self._enter_journal()
        sp = self._spaces["journal"]
        sp["conv"], sp["id"], sp["meta"] = core.Conversation(), None, {"kind": "progress_all", "work": "Все работы"}
        return {"ok": True, "chat": self._journal_payload()}

    def space_chat(self) -> dict:
        """«К вопросам»: снова обычный разговор, каким он был."""
        if self._busy:
            return {"error": "Подожди, я ещё отвечаю."}
        self._switch_space("chat")
        return {"ok": True, "chat": self._chat_payload()}

    def _untitled_work(self) -> str:
        t = time.localtime()
        months = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
        name = f"Работа от {t.tm_mday} {months[t.tm_mon - 1]}"
        taken = {i.get("work") for i in self._journals.list()}
        return name if name not in taken else name + time.strftime(", %H:%M", t)

    def journal_for_rate(self, ids) -> dict:
        """Перед «Оценить работу»: в какой журнал пойдёт оценка. Работу узнаём по имени файла в
        заголовке окна, а если его там нет, спрашиваем у редактора. Открыт журнал этой же работы
        (или имя файла не узнать): оценка идёт в него; другая работа: в её журнал или новый."""
        if self._busy:
            return {"error": self._busy_text()}
        if not self._journals_on():
            return {"ok": True, "skip": True}  # в 1С оценки остаются в обычном разговоре
        recs = [r for r in (self._store.get(i) for i in (ids or [])) if r]
        key, name = "", ""
        for r in recs:
            key, name = history.work_of(getattr(r, "title", "") or r.label)
            if key:
                break
        if not key and any(getattr(r, "hwnd", None) for r in recs):
            editor = photoshop if core.program_of(self._cfg) == "photoshop" else illustrator
            key, name = history.work_of(editor.document_name())
        sp = self._spaces["journal"]
        in_work = self._space == "journal" and (sp["meta"].get("kind") or "journal") == "journal" and sp["meta"].get("work")
        if in_work and (not key or key in (sp["meta"].get("keys") or [])):
            return {"ok": True, "switched": False, "chat": self._journal_payload()}
        target = None
        if key:
            target = next((i["id"] for i in self._journals.list()
                           if (i.get("kind") or "journal") == "journal" and key in (i.get("keys") or [])), None)
        other = sp["meta"].get("work") if in_work else None
        self._enter_journal()
        if target:
            brief = self._load_journal(target)
            return {"ok": True, "switched": True, "created": False, "other": other, "chat": self._journal_payload(brief)}
        sp["conv"], sp["id"] = core.Conversation(), None
        sp["meta"] = {"kind": "journal", "work": name or self._untitled_work(), "keys": [key] if key else []}
        return {"ok": True, "switched": True, "created": True, "other": other, "chat": self._journal_payload()}

    def journal_rename(self, jid, name) -> dict:
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:80]
        if not name:
            return {"error": "Название не может быть пустым."}
        sp = self._spaces["journal"]
        if str(jid) == str(sp["id"]) or (jid in (None, "") and sp["meta"]):
            sp["meta"]["work"] = name
            if sp["id"]:
                self._journals.set_meta(sp["id"], work=name)
            return {"ok": True, "work": name}
        if not self._journals.set_meta(str(jid), work=name):
            return {"error": "Этого журнала уже нет."}
        return {"ok": True, "work": name}

    def journal_merge(self, src, dst) -> dict:
        """Перенести оценки журнала src в журнал dst (по времени), src удаляется."""
        if self._busy:
            return {"error": self._busy_text()}
        src, dst = str(src), str(dst)
        if src == dst:
            return {"error": "Выбери другой журнал."}
        try:
            b_src, t_src = self._journals.load(src, TMP_DIR)
            b_dst, t_dst = self._journals.load(dst, TMP_DIR)
        except (FileNotFoundError, ValueError):
            return {"error": "Одного из журналов уже нет."}
        turns = sorted(t_dst + t_src, key=lambda t: (t.at, t.id))
        for n, t in enumerate(turns, 1):
            t.id = n
        keys = list(dict.fromkeys((b_dst.get("keys") or []) + (b_src.get("keys") or [])))
        self._journals.save(dst, turns, b_dst.get("program") or core.program_of(self._cfg), self._default_questions(),
                            meta={"kind": "journal", "work": b_dst.get("work") or "Работа", "keys": keys})
        self._journals.delete(src)
        sp = self._spaces["journal"]
        if self._space == "journal" and sp["id"] in (src, dst):
            brief = self._load_journal(dst)
            return {"ok": True, "chat": self._journal_payload(brief)}
        if sp["id"] in (src, dst):
            sp["conv"], sp["id"], sp["meta"] = core.Conversation(), None, {}
        return {"ok": True}

    def journal_delete(self, jid) -> dict:
        sp = self._spaces["journal"]
        current = str(jid) == str(sp["id"])
        if self._busy and current:
            return {"error": "Подожди, пока я договорю: этот журнал сейчас открыт."}
        ok = self._journals.delete(str(jid))
        was_open = current and self._space == "journal"
        if current:
            sp["conv"], sp["id"], sp["meta"] = core.Conversation(), None, {}
            if was_open:
                self._space = "chat"
                self._hide_overlay()
        return {"ok": ok, "current": was_open, "chat": self._chat_payload() if was_open else None}

    def progress(self) -> dict:
        """«Мой прогресс»: в журнале работы (первый и последний снимок плюс все оценки) или в журнале
        «Все работы» (тексты первых и последних оценок всех работ, без снимков)."""
        with self._ask_lock:
            problem = self._busy_text() or self._setup_text()
            if problem:
                return {"error": problem}
            if self._space != "journal":
                return {"error": "Открой журнал работы: прогресс считается по её оценкам."}
            sp = self._spaces["journal"]
            if (sp["meta"].get("kind") or "journal") == "progress_all":
                if not any(i.get("evals") for i in self._journals.list() if i.get("kind") != "progress_all"):
                    return {"error": "Пока нет оценённых работ: нажми «Оценить работу» в этом разделе."}
                text, images, kind = "📈 Мой прогресс по всем работам", [], "progress_all"
            else:
                rated = [t for t in sp["conv"].all_turns() if core.is_rate_request(t) and t.images]
                if not rated:
                    return {"error": "В этом журнале пока нет оценок: нажми «Оценить работу»."}
                images = [rated[0].images[0]]
                if len(rated) > 1 and rated[-1].images[0].id != rated[0].images[0].id:
                    images.append(rated[-1].images[0])
                text, kind = "📈 Мой прогресс в этой работе", "progress"
            review = core.review_mode(self._cfg.get("review_mode"))  # стоящая роль отвечает своим тоном
            turn = self._conv.add(core.Turn("user", text, images, review=review, kind=kind))
            self._start_answer()
            return {"ok": True, "turn": turn, "text": text, "atts": [r.public() for r in images], "review": review}

    @staticmethod
    def _plain_answer(text: str, limit: int) -> str:
        t = speech_text.strip_speak(text or "")
        t = re.sub(r"```.*?(```|$)", " ", t, flags=re.S)
        t = re.sub(r"[*_`#>|]+", "", t)
        t = re.sub(r"\s+", " ", t).strip()
        if len(t) > limit:
            t = t[:limit].rsplit(" ", 1)[0] + "…"
        return t

    @staticmethod
    def _when(at: float) -> str:
        t = time.localtime(at or time.time())
        months = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
        return f"{t.tm_mday} {months[t.tm_mon - 1]}, {t.tm_hour:02d}:{t.tm_min:02d}"

    ROLE_NAMES = {"strict": "строгий учитель", "soft": "мягкий учитель", "loving": "любящий учитель", "fan": "фанат"}

    def _digest_work(self, turns: list) -> str:
        evals = []
        for i, t in enumerate(turns):
            if core.is_rate_request(t):
                ans = next((u for u in turns[i + 1:] if u.role == "assistant"), None)
                if ans is not None:
                    evals.append((t.at, t.review, ans.text))
        if len(evals) > 12:
            evals = evals[:2] + evals[-10:]
        return "\n".join(f"{n}) {self._when(at)}, {self.ROLE_NAMES.get(role, 'репетитор')}: {self._plain_answer(text, 700)}"
                         for n, (at, role, text) in enumerate(evals, 1)) or "(оценок пока нет)"

    def _digest_all(self) -> str:
        lines = []
        works = [i for i in self._journals.list() if i.get("kind") != "progress_all" and i.get("evals")][:15]
        for item in works:
            data = self._journals._read(item["id"]) or {}
            turns = data.get("turns") or []
            evals = []
            for i, t in enumerate(turns):
                if history.is_rating(t):
                    ans = next((u for u in turns[i + 1:] if u.get("role") == "assistant"), None)
                    if ans:
                        evals.append((float(t.get("at") or 0), t.get("review"), str(ans.get("text") or "")))
            if not evals:
                continue
            first, last = evals[0], evals[-1]
            line = (f"• «{item.get('work') or item['title']}», оценок: {len(evals)}. "
                    f"Первая ({self._when(first[0])}, {self.ROLE_NAMES.get(first[1], 'репетитор')}): "
                    f"{self._plain_answer(first[2], 400)}")
            if len(evals) > 1:
                line += (f" Последняя ({self._when(last[0])}, {self.ROLE_NAMES.get(last[1], 'репетитор')}): "
                         f"{self._plain_answer(last[2], 600)}")
            lines.append(line)
        return "\n".join(lines) or "(оценённых работ пока нет)"

    def _space_blocks(self, last_user) -> list:
        """Добавки к инструкции в журнале: о журнале работы и о «Моём прогрессе»."""
        if self._space != "journal":
            return []
        sp = self._spaces["journal"]
        meta, jp = sp["meta"], self._journal_prompts
        work = meta.get("work") or "работа"
        blocks = []
        if (meta.get("kind") or "journal") == "journal" and jp.get("journal"):
            blocks.append(jp["journal"].replace("{work}", work))
        kind = getattr(last_user, "kind", "") if last_user else ""
        if kind == "progress" and jp.get("progress"):
            blocks.append(jp["progress"].replace("{work}", work).replace("{digest}", self._digest_work(sp["conv"].all_turns())))
        elif kind == "progress_all" and jp.get("progress_all"):
            blocks.append(jp["progress_all"].replace("{digest}", self._digest_all()))
        return blocks

    def send(self, text: str, ids: list, review=None, files: list | None = None) -> dict:
        """review: режим кнопки «Оценить работу» (strict, soft, loving, fan) или None. files: приложенные файлы."""
        with self._ask_lock:
            problem = self._busy_text() or self._setup_text()
            if problem:
                return {"error": problem}
            return self._ask(text, ids, review, files)

    # ------------------------------------------------ правка, удаление, ответ заново, озвучка
    # Окно знает номер каждой реплики (Turn.id) и присылает его сюда. Окно меняет ленту
    # так же, как здесь меняется разговор, поэтому модель видит ровно то, что на экране.

    def edit(self, from_id, text: str, ids: list, review=None, files: list | None = None) -> dict:
        """Свой вопрос поправили: разговор продолжается с него, всё, что было ниже, забывается.
        from_id: номер этого вопроса или первой реплики после него (None, если ниже ничего нет)."""
        with self._ask_lock:
            if self._busy:
                return {"error": self._busy_text()}
            if _turn_id(from_id):
                self._conv.truncate_from(_turn_id(from_id))
            problem = self._setup_text()
            if problem:
                return {"error": problem}
            return self._ask(text, ids, review, files)

    def regenerate(self, turn_id) -> dict:
        """«Ответить заново»: забыть этот ответ и всё, что ниже, и ответить на тот же вопрос."""
        with self._ask_lock:
            if self._busy:
                return {"error": self._busy_text()}
            tid = _turn_id(turn_id)
            if not tid:
                return {"error": "Непонятно, какой ответ повторить."}
            t = self._conv.get(tid)
            self._conv.truncate_from(tid)  # окно уже убрало этот ответ и всё, что ниже
            if t is None or t.role != "assistant" or self._conv.last_role() != "user":
                return {"error": "Вопроса к этому ответу уже нет в памяти разговора, поэтому ответить "
                                 "заново не получится. Задай его ещё раз."}
            problem = self._setup_text()
            if problem:
                return {"error": problem}
            self._start_answer()
            return {"ok": True}

    def forget(self, ids: list) -> dict:
        """Удалить реплики: модель их больше не увидит."""
        with self._ask_lock:
            if self._busy:
                return {"error": self._busy_text()}
            n = self._conv.remove(i for i in map(_turn_id, ids or []) if i)
            if self._next_turn and not self._conv.has(self._next_turn):
                self._next_step = self._next_turn = None  # ответ с шагом удалили: F9 снова просто снимок
            self._save_chat()
            return {"ok": True, "removed": n}

    # ---------------------------------------------------------------- перепроверка ответа подстраховщиком
    def _check_parts(self, conv, tid: int):
        """Ответ, вопрос к нему и картинки, которые модель видела, отвечая (как в ленте)."""
        last_imgs, run_imgs, prev_role, question, answer = [], [], None, "", None
        for t in conv.all_turns():
            if t.role == "user":
                if prev_role != "user":
                    run_imgs, question = [], ""
                run_imgs = run_imgs + list(t.images)
                if run_imgs:
                    last_imgs = list(run_imgs)
                question = "\n".join([question, *(core.file_text(f) for f in t.files), t.text]).strip()
            elif t.id == tid:
                answer = t
                break
            prev_role = t.role
        return answer, question, last_imgs[-4:]

    def recheck(self, turn_id, auto: bool = False) -> dict:
        """«Перепроверить»: подстраховщик ищет ошибки в ответе. Ответ не меняется, под ним появляется итог."""
        if not auto and str(self._cfg.get("answer_check") or "button") == "off":
            return {"error": "Перепроверка выключена в настройках."}
        tid = _turn_id(turn_id)
        conv = self._conv
        t, question, images = self._check_parts(conv, tid) if tid else (None, "", [])
        if t is None:
            return {"error": "Этого ответа уже нет в памяти разговора, перепроверить его не получится."}
        if core.needs_setup(self._cfg):
            return {"error": "Сначала укажи модель и ключ в настройках."}
        with self._check_lock:
            if tid in self._checking:
                return {"error": "Уже перепроверяю этот ответ."}
            self._checking.add(tid)
        self._js("onRecheck", tid, {"state": "checking"})
        threading.Thread(target=self._recheck_run, args=(conv, t, question, images), daemon=True).start()
        return {"ok": True}

    def _recheck_run(self, conv, t, question: str, images: list) -> None:
        usage = {"guard": []}
        notes: list[str] = []
        try:
            detail = advisor.answer_detail(self._cfg.get("answer_check_detail"))
            prompt = advisor.answer_guard_prompt((APP_DIR / "answer_guard_prompt.txt").read_text("utf-8"), detail)
            title = core.PROGRAMS[core.program_of(self._cfg)]["title"]
            start = filechat.start_of(conv.all_turns())  # разговор о файле: без досье проверять было бы не с чем
            res = advisor.call_role(self._cfg, "guard", prompt, advisor.check_text(title, question, t.text, start.text if start else ""), images,
                                    advisor.clean_answer_check, usage["guard"], lambda: False,
                                    extra={"max_tokens": advisor.ANSWER_DETAIL_TOKENS[detail]}, notes=notes)
            if res is None:
                out = {"error": "Подстраховщик ответил не по формату. Попробуй ещё раз или выбери ему другую модель."}
            else:
                out = res | {"model": advisor.own(self._cfg, "guard")["model"], "notes": notes, "at": time.time()}
        except core.ApiError as e:
            out = {"error": str(e)}
        except Exception as e:
            log.exception("recheck")
            out = {"error": f"Не получилось перепроверить: {e}"}
        out["spent"] = self._adv_spent(usage)
        if "error" not in out and any(x is t for x in conv.all_turns()):  # ответ ещё в разговоре
            t.check = out
            space = next((k for k, v in self._spaces.items() if v["conv"] is conv), None)
            if space:  # пока проверяли, могли открыть другой разговор: пишем в тот, где ответ
                self._save_chat(space)
        with self._check_lock:
            self._checking.discard(t.id)
        self._js("onRecheck", t.id, out)

    def speak_turn(self, turn_id) -> dict:
        """Озвучить ответ ещё раз, даже если ответы сейчас без звука: об этом попросили кнопкой."""
        with self._ask_lock:
            return self._speak_turn(turn_id)

    def _speak_turn(self, turn_id) -> dict:
        if self._busy or self._listening:  # не перебиваем новый ответ или запись
            return {"error": "Подожди, пока я договорю новый ответ."}
        t = self._conv.get(_turn_id(turn_id)) if _turn_id(turn_id) else None
        if t is None or t.role != "assistant":
            return {"error": "Этого ответа уже нет в памяти разговора, озвучить его не получится."}
        problem = self._voice_problem(listen=False)
        if problem:
            return {"error": problem}
        v = self._voice
        review = t.review
        if not review:
            # Старые ответы не хранили роль отдельно. В истории есть исходный вопрос.
            earlier = [u for u in self._conv.all_turns() if u.id < t.id and u.role == "user"]
            review = earlier[-1].review if earlier else None
        v.stop_speaking()
        epoch = self._activate_teacher_voice(review)
        if epoch is None:
            return {"error": "Не получилось переключить голос учителя."}
        if not v.can_speak() and (not v.loading() or review not in voice_presets.teacher_voices(self._cfg)):
            st = v.status()
            if st.get("state") == "loading" or v.loading():
                return {"error": "Голос ещё загружается, попробуй через минутку."}
            return {"error": "Голос не готов: " + str(st.get("tts_error") or st.get("note") or st.get("state"))}
        mode = self._cfg.get("voice_reply")
        feeder = speech_text.SpeechFeeder(mode if mode in ("short", "detail", "full") else "short")
        sentences = feeder.feed(t.text) + feeder.finish()
        if not sentences:
            return {"error": "В этом ответе нечего прочитать вслух."}
        self._reset_voice_plan()
        if v.can_speak():
            for s in sentences:
                v.say(s)
        else:
            self._queue_teacher_voice(v, epoch, sentences, manual=True)
        return {"ok": True}

    def set_review(self, mode) -> dict:
        """Кто сейчас отвечает: учитель или фанат «стоит», пока его не убрали, и отвечает
        на все вопросы, в том числе на «как лучше?». None: обычный репетитор."""
        self._cfg["review_mode"] = core.review_mode(mode) or ""
        self._save_cfg()
        return {"ok": True, "review_mode": core.review_mode(self._cfg["review_mode"])}

    def _busy_text(self) -> str:
        return "Подожди, я ещё отвечаю на прошлый вопрос." if self._busy else ""

    def _setup_text(self) -> str:
        if core.needs_setup(self._cfg) and self._space != "translate":  # картинки рисует другая модель: переводчик спросит сам
            return "Сначала заполни подключение к модели: кнопка с ползунками вверху."
        return ""

    def _ask(self, text: str, ids: list, review=None, files: list | None = None) -> dict:
        images = [r for r in (self._store.get(i) for i in (ids or [])) if r]
        if self._space == "translate":
            return self._ask_translator((text or "").strip(), images)
        recs = [f for f in (self._shelf.get(i) for i in (files or [])) if f] if self._space == "file" else []
        text = (text or "").strip()
        if not text:
            text = ((filechat.LOOK_ONE if len(recs) == 1 else filechat.LOOK_MANY) if recs
                    else core.IMAGE_ONLY_CAPTION if images and self._space != "journal" else self._default_question())
        images += [r for f in recs for r in (self._store.get(i) for i in f["images"]) if r]  # страницы и рисунки из файлов
        if recs and len(images) > PICTURES_AT_ONCE:
            return {"error": f"Картинок и страниц вместе с файлами: {len(images)}, а за один вопрос уходит не больше {PICTURES_AT_ONCE}. "
                             "Нажми карандаш у вопроса и убери часть файлов."}
        turn = self._conv.add(core.Turn("user", text, images, review=core.review_mode(review), files=recs))
        self._start_answer()
        return {"ok": True, "turn": turn}

    def _start_answer(self) -> None:
        self._next_step = self._next_turn = None  # новый ответ: прежний пошаговый показ закончился
        self.stop_speaking()
        self._busy = True
        self._cancel.clear()
        # у каждого ответа свой номер: прошлый ответ, дописывая историю и пометки уже после конца,
        # не должен снять «занято» с нового (иначе новый вопрос пустили бы посреди ответа)
        self._answer_gen += 1
        threading.Thread(target=self._worker(), args=(self._answer_gen,), daemon=True).start()

    def show_marks(self, key: str, anim: str = "fade", sync: bool = False) -> dict:
        """Показать пометки из ответа поверх настоящего окна. anim: fade (обычный ответ) или draw
        (пошаговый показ). Как именно они появляются, решает настройка: живые (по очереди, с волной
        у цели в пошаговом показе), спокойные (проявляются, в пошаговом показе прорисовываются) или
        сразу. sync: пункты, которые голос назовёт позже, ждут его (только у свежего ответа)."""
        item = core.SCREEN_MARKS.get(str(key))
        if not item:
            return {"error": "Эти пометки уже недоступны: они от старого снимка."}
        if not self._overlay.available:
            return {"error": "Пометки поверх экрана работают только в Windows."}
        rec, marks = item
        snap = tuple(rec.screen)
        spot = self._where_now(rec, "Окна, к которому эти пометки, сейчас не видно", "пометки на нём уже не совпадут")
        if isinstance(spot, str):
            return {"error": spot}
        where, follow = spot
        mode = core.marks_animation(self._cfg.get("marks_animation"))
        frames = live = None
        res = None
        try:
            if mode == "live":
                try:
                    live = overlay.plan_marks(marks, rec.w, rec.h, where, step=anim == "draw")
                    res = live.final if live else None
                except Exception:  # живые не вышли: покажем спокойно, как раньше
                    log.exception("plan marks")
                    live, mode = None, "calm"
            if live is None:
                res = overlay.render_marks(marks, rec.w, rec.h, where)
                if res and mode == "calm" and anim == "draw":
                    frames = overlay.render_marks_frames(marks, rec.w, rec.h, where)
        except Exception as e:
            log.exception("render marks")
            return {"error": f"Не получилось нарисовать пометки: {e}"}
        if not res:
            return {"error": "В этих пометках нечего показать."}
        img, x, y = res
        kind = "live" if live else (anim if mode == "calm" else None)
        seconds = float(self._cfg.get("screen_marks_seconds", 30) or 0)
        prepare = getattr(self._overlay, "prepare", None)
        if prepare:  # окно запускаем до замка: голос, который ждёт замка перед фразой, его не ждёт
            prepare()
        watch = self._make_watch(rec, snap, tuple(getattr(rec, "win", None) or snap))
        if self._view_moved(watch):  # пока она ждала ответ, вид в окне мог поменяться: тогда пометки встали бы мимо
            return {"error": "Вид в окне поменялся после снимка (прокрутка, масштаб или другое окно), "
                             "пометки встали бы мимо. Они есть на картинке в чате. Верни вид как на снимке "
                             "и нажми «Показать на экране» или сделай новый снимок.", "view_changed": True}
        with self._sync_lock:  # под замком: фраза, зазвучавшая прямо сейчас, не проскочит мимо
            hold = self._voice_holds(live) if sync else set()
            if hold:
                live.hold(hold)
                log.info("marks wait for the voice: %s", sorted(hold))
            self._stop_watch()
            self._overlay.show(img, x, y, rec.hwnd, follow, seconds, anim=kind, frames=frames, live=live)
            self._marks_sync = bool(hold)
        self._keep_watch(watch, "Вид в окне поменялся (прокрутка, масштаб или другое окно), поэтому пометки "
                                "с экрана убраны, чтобы не стоять мимо. На картинке в чате они остались.")
        return {"ok": True, "seconds": seconds}

    @staticmethod
    def _where_now(rec, gone: str, differs: str):
        """Где сейчас то, что на снимке: (место снимка на экране, место окна) или текст, почему показать нельзя."""
        snap = tuple(rec.screen)
        if not (rec.hwnd and wincapture.IS_WINDOWS):
            return snap, snap
        if not wincapture.user32.IsWindow(rec.hwnd) or wincapture.user32.IsIconic(rec.hwnd):
            return gone + ": разверни его и нажми ещё раз."
        with wincapture.physical_pixels():
            now = tuple(wincapture.window_rect(rec.hwnd))
        # снимок мог быть обрезан по краю экрана (у развёрнутого окна рамка заходит за экран),
        # поэтому сравниваем окно с ним же в момент снимка, а не с картинкой
        base = tuple(rec.win) if getattr(rec, "win", None) else snap
        if (abs((now[2] - now[0]) - (base[2] - base[0])) > 2
                or abs((now[3] - now[1]) - (base[3] - base[1])) > 2):
            log.info("marks: window %s at snapshot, %s now, snapshot %s", base, now, snap)
            return f"Окно поменяло размер после снимка, {differs}. Нажми F9, чтобы сделать новый снимок."
        dx, dy = now[0] - base[0], now[1] - base[1]
        # окно пометок едет за окном программы: сравнивает его со вторым местом
        return (snap[0] + dx, snap[1] + dy, snap[2] + dx, snap[3] + dy), now

    @staticmethod
    def _view_moved(watch) -> bool:
        """Вид в окне уже не тот, что на снимке."""
        try:
            with wincapture.physical_pixels():
                verdict = watch.check_once() if watch else None
        except Exception:
            log.exception("view check")
            return False
        if verdict:
            log.info("not shown on screen, view changed: %s %s", verdict, watch.last)
        return bool(verdict)

    def _keep_watch(self, watch, text: str) -> None:
        """Пока картинка на экране, следить за окном под ней: вид поменялся, значит, убрать её и сказать об этом."""
        if not watch:
            return

        def changed(reason, w=watch):
            if self._view_watch is not w:
                return
            self._view_watch = None
            self._overlay.hide()
            self._js("marksShown", False)
            self._js("notice", text)
        watch.on_change = changed
        self._view_watch = watch
        watch.start()

    def _confirm_photoshop(self, key, payload, token):
        """Подтверждение привязано к действию и цели; имя файла не уходит поставщику модели."""
        pending, self._ps_confirmation = self._ps_confirmation, None
        if "photoshop" not in self._actions() or self._mouse_running or self._busy:
            return None, {"ok": False, "message": "Действие сейчас недоступно. Попробуй ещё раз в разделе Photoshop."}
        if token:
            if not pending or pending[:3] != (key, payload, token) or time.monotonic() > pending[3]:
                return None, {"ok": False, "message": "Подтверждение устарело. Проверь документ ещё раз."}
            return pending[4], None
        target = photoshop.document_target()
        if not target:
            return None, {"ok": False, "message": "Не вижу активный документ. Открой работу в Photoshop для Windows."}
        nonce = secrets.token_urlsafe(18)
        self._ps_confirmation = (key, payload, nonce, time.monotonic() + 90, target)
        label = f"«{target[0]}»" + (f", слой «{target[2]}»" if target[2] else "")
        return None, {"ok": False, "confirm": nonce, "message": f"Выполнить в Photoshop: {label}?"}

    def run_script(self, key: str, confirmation: str = "") -> dict:
        """«Сделай за меня»: только по кнопке и только в том редакторе, для которого готовился ответ."""
        actions = self._actions()
        if "photoshop" in actions:
            editor, store = photoshop, core.PHOTOSHOP_PLANS
        elif "script" in actions:
            editor, store = illustrator, core.SCRIPTS
        else:
            return {"ok": False, "message": "Для этой программы скрипты выключены."}
        code = store.get(str(key))
        if not code:
            return {"ok": False, "message": "Этот скрипт уже недоступен: он из старого ответа."}
        danger = editor.file_danger(code)
        if danger:
            log.info("run_script %s refused by action validator", key)
            return {"ok": False, "message": danger}
        if editor is photoshop:
            with self._ps_action_lock:
                target, response = self._confirm_photoshop(key, code, confirmation)
                if response:
                    return response
                if self._overlay.visible:
                    self._hide_overlay(wait=True)
                    self._js("marksShown", False)
                ok, msg = photoshop.run(code, target=target)
                return {"ok": ok, "message": msg}
        if self._overlay.visible:
            self._hide_overlay(wait=True)
            self._js("marksShown", False)
        ok, msg = editor.run(code)
        log.info("run_script %s: %s %s", key, ok, msg[:200])
        return {"ok": ok, "message": msg}

    # ------------------------------------------------------------ «Проведи мышкой»
    def run_mouse(self, key: str, confirmation: str = "") -> dict:
        """Запускает показ мышкой. Сам показ идёт в своём потоке, ход виден в карточке."""
        if "mouse" not in self._actions():
            return {"ok": False, "message": "Для этой программы показ мышкой выключен."}
        is_ps = "photoshop" in self._actions()
        item = core.MOUSE_TASKS.get(str(key))
        if not item or str(key).startswith("ps_") != is_ps:
            return {"ok": False, "message": "Эта задача уже недоступна: она из старого ответа."}
        if not mouse.IS_WINDOWS:
            return {"ok": False, "message": "Показ мышкой работает только в Windows."}
        if self._mouse_running or self._busy or self._unity_now:
            return {"ok": False, "message": "Подожди, репетитор ещё занят."}
        task, hwnd, label = item
        if "unity" in self._actions() and hwnd not in [p.hwnd for p in unity.opened()]:  # на снимке мог быть урок в браузере
            hwnd = next((p.hwnd for p in unity.opened()), None)
            label = "окно Unity"
            if not hwnd:
                return {"ok": False, "message": "Не вижу открытой Unity. Открой свой проект и нажми ещё раз."}
        if not hwnd or not wincapture.user32.IsWindow(hwnd):
            hwnd = self._work_window()
            label = "окно, где ты работала"
        if not hwnd:
            return {"ok": False, "message": "Не знаю, в каком окне показывать. Сделай снимок окна (F9) и попроси ещё раз."}
        target = None
        if is_ps:
            if not wincapture.is_photoshop_window(hwnd):
                return {"ok": False, "message": "Для показа в Photoshop сделай снимок окна Photoshop и попроси ещё раз."}
            with self._ps_action_lock:
                target, response = self._confirm_photoshop(key, (task, hwnd), confirmation)
                if response:
                    return response
                self._mouse_running = True
        else:
            self._mouse_running = True
        self._mouse_stop.clear()
        threading.Thread(target=self._mouse_worker, args=(key, task, hwnd, label, target), daemon=True).start()
        return {"ok": True}

    def _mouse_caption(self, rect, text: str) -> None:
        l, t_, r, b = rect
        w, h = r - l, b - t_
        safe = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))[:110]
        bw = min(w - 20, 16 + 10 * len(safe))
        x = (w - bw) / 2
        svg = (f'<rect x="{x}" y="10" width="{bw}" height="38" rx="10" fill="#1d1a1c" fill-opacity="0.88" '
               f'stroke="#ff3b6b" stroke-width="2"/>'
               f'<text x="{w / 2}" y="35" font-size="17" text-anchor="middle" fill="#ffffff">{safe}</text>')
        res = overlay.render_marks(svg, w, h, rect)
        if res:
            self._stop_watch()  # окно пометок занято показом мышкой
            self._overlay.show(res[0], res[1], res[2], None, None, 0)

    def _mouse_worker(self, key: str, task: str, hwnd: int, label: str, target=None) -> None:
        inp = mouse.WinInput()
        steps: list[str] = []
        problem = ""
        summary, ok = "", False
        ex = None
        watching = threading.Event()

        def watch():  # Esc или движение мыши, пока модель думает
            while not watching.is_set():
                if ex is not None and not ex_busy[0]:
                    try:
                        if inp.esc_pressed():
                            ex.stop_reason = "ты нажала Esc"
                            self._mouse_stop.set()
                        elif ex.expected:
                            cx, cy = inp.cursor()
                            if (abs(cx - ex.expected[0]) > mouse.USER_MOVE_PX
                                    or abs(cy - ex.expected[1]) > mouse.USER_MOVE_PX):
                                ex.stop_reason = "ты взяла мышку"
                                self._mouse_stop.set()
                    except Exception:
                        log.exception("mouse watch")
                time.sleep(0.05)

        ex_busy = [False]
        threading.Thread(target=watch, daemon=True).start()
        self._window.hide()
        try:
            pid = inp.pid_of(hwnd)
            is_ps = target is not None
            guide = mouse.PHOTOSHOP_PROMPT if is_ps else mouse.UNITY_PROMPT if "unity" in self._actions() else mouse.AGENT_PROMPT

            def check_target():
                if not is_ps:
                    return
                if not pid or inp.pid_of(hwnd) != pid or not wincapture.is_photoshop_window(hwnd):
                    raise mouse.Stopped("не вижу исходное окно Photoshop")
                current = photoshop.document_target()
                if not current or current[:2] != target[:2]:
                    raise mouse.Stopped("в Photoshop сменился активный документ")


            if not aim.load(self._cfg.get("aims"), self._cfg):  # мышка поедет туда, куда скажет модель: сначала узнаём, как она это говорит
                self._mouse_caption(wincapture.window_rect(hwnd), "Проверяю, как модель видит экран. Это один раз. Esc: стоп")
            seen = self._learn_aim(self._cfg, self._mouse_stop.is_set)
            for n in range(1, mouse.MAX_ROUNDS + 1):
                if self._mouse_stop.is_set():
                    raise mouse.Stopped(ex.stop_reason if ex else "остановлено")
                if not wincapture.user32.IsWindow(hwnd):
                    summary = "Окно программы закрылось."
                    break
                if is_ps and not wincapture.is_photoshop_window(hwnd):
                    raise mouse.Stopped("не вижу исходное окно Photoshop")
                wincapture.focus_window(hwnd)
                time.sleep(0.25)
                check_target()
                rect = wincapture.window_rect(hwnd)
                self._hide_overlay(wait=True)
                img = wincapture.grab(rect)
                rec = self._store.add(img, label, self._shot_bounds())
                rec.screen, rec.hwnd = tuple(rect), hwnd
                self._mouse_caption(rect, f"Шаг {n}: смотрю на экран и думаю… Esc: стоп")
                done_text = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) or "пока ничего"
                prompt = (f"Задача: {task}\nСнимок окна «{label}», {rec.w}x{rec.h} пикселей.\n"
                          f"Уже сделано:\n{done_text}\n" + (f"Прошлый шаг не выполнен: {problem}\n" if problem else "")
                          + "Что дальше?")
                mu: dict = {}
                text, _ = core.ask(self._cfg, guide, [core.Turn("user", prompt, [rec])],
                                   should_stop=self._mouse_stop.is_set, usage=mu)
                self._ledger.add(spend.record(mu, self._cfg), kind="mouse")
                if self._mouse_stop.is_set():
                    raise mouse.Stopped(ex.stop_reason if ex else "остановлено")
                problem = ""
                try:
                    reply = mouse.parse_reply(text)
                    actions = mouse.validate(aim.rescale_actions(reply["do"], *seen.factor(rec.w, rec.h)) if seen else reply["do"], rec.w, rec.h)
                except mouse.ActionError as e:
                    problem = str(e)
                    log.warning("mouse round %s: %s", n, e)
                    continue
                say = reply["say"] or "делаю шаг"
                if reply["done"] and not actions:
                    summary, ok = say, True
                    break
                check_target()  # пока отвечала модель, вкладка могла смениться при том же HWND
                self._js("mouseStep", key, n, say)
                self._mouse_caption(rect, f"Шаг {n}: {say} · Esc: стоп")
                sx, sy = rect[2] - rect[0], rect[3] - rect[1]
                ex = mouse.Executor(inp, lambda x, y: (rect[0] + x * sx / rec.w, rect[1] + y * sy / rec.h),
                                    target_pid=pid, should_stop=self._mouse_stop.is_set,
                                    forbid_roots=(self._own(),))
                ex_busy[0] = True
                try:
                    ex.run(actions)
                finally:
                    ex_busy[0] = False
                steps.append(say)
                if reply["done"]:
                    summary, ok = say, True
                    break
                time.sleep(0.4)
            else:
                summary = f"Остановился после {mouse.MAX_ROUNDS} шагов, чтобы не увлечься. Можно попросить продолжить."
        except mouse.Stopped as e:
            summary = f"Остановлено: {e}."
        except core.ApiError as e:
            summary = f"Модель не ответила: {e}"
        except Exception as e:
            log.exception("mouse worker")
            summary = f"Что-то пошло не так: {e}"
        finally:
            watching.set()
            self._hide_overlay()
            self._window.show()
            self._mouse_running = False
            self._js("mouseDone", key, ok, summary, len(steps))

    # ------------------------------------------------------------ «Сделать в Unity»
    @staticmethod
    def _unity_project(hwnd=None) -> unity.Project:
        """Открытый проект, с которым получится работать, или UnityError с объяснением для неё."""
        project = unity.find(hwnd)
        old = unity.too_old(project.version)
        if old:
            raise unity.UnityError(old, "old")
        return project

    @staticmethod
    def _unity_hello(project: unity.Project, link: unity.Link, say) -> None:
        """Связь с проектом: ставит пакет, если его нет (она уже согласилась), и ждёт, пока Unity ответит."""
        have = unity.package_of(project.path)
        fresh = not have or have.startswith("0.")
        if fresh:
            say("Добавляю в проект пакет Unity Pipeline.")
            unity.add_package(project.path)
        if link.look()["status"] not in ("ready", "off"):
            wincapture.focus_window(project.hwnd)  # новый пакет и файлы Unity замечает, когда её окно выходит вперёд
            say("Жду, пока Unity его подключит. В первый раз это минута-две." if fresh else "Жду ответа от Unity.")
        link.wait_ready(unity.CONNECT if fresh else 90, say)

    def unity_state(self) -> dict:
        """Строчка в настройках: какой проект открыт и есть ли с ним связь."""
        try:
            project = self._unity_project()
        except unity.UnityError as e:
            return {"state": e.kind, "text": str(e)}
        name, have = f"«{project.name}» (Unity {unity.human(project.version)})", unity.package_of(project.path)
        if not have or have.startswith("0."):
            return {"state": "connect", "text": f"Открыт проект {name}, но связи с ним ещё нет."}
        s = unity.Link(project).look()["status"]
        return {"state": s, "text": f"Проект {name}: " + {"ready": "связь есть.", "settling": "Unity ещё загружается.",
                "blocked_by_dialog": "в Unity открыто окно с вопросом, ответь в нём.", "off": "связь выключена в Project Settings → Pipeline."}.get(s, "пакет стоит, но Unity сейчас не отвечает.")}

    def unity_connect(self) -> dict:
        """Кнопка «Подключить» в настройках: только пакет, без дела."""
        with self._unity_lock:
            if self._unity_now:
                return {"error": "Подожди, прошлое дело в Unity ещё не закончилось."}
            try:
                project = self._unity_project()
            except unity.UnityError as e:
                return {"error": str(e)}
            self._unity_now = "connect"
            self._unity_stop.clear()

        def work():
            try:
                self._unity_hello(project, unity.Link(project, self._unity_stop.is_set), lambda text: self._js("unityState", {"state": "wait", "text": text}))
                out = self.unity_state()
            except unity.UnityError as e:
                out = {"state": e.kind or "away", "text": str(e)}
            except Exception as e:
                log.exception("unity connect")
                out = {"state": "away", "text": f"Не получилось: {e}"}
            finally:
                self._unity_now = ""
            self._js("unityState", out)
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def unity_card(self, key: str) -> dict:
        """Ход работы для карточки, которую нарисовали заново: разговор могли закрыть и открыть."""
        card = self._unity_cards.get(str(key))
        return dict(card, running=self._unity_now == str(key)) if card else {}

    def run_unity(self, key: str, install: bool = False) -> dict:
        """Кнопка «Сделать в Unity». Пакета связи в проекте ещё нет: сначала спрашиваем. install: она согласна."""
        key = str(key)
        item = core.UNITY_TASKS.get(key)
        if "unity" not in self._actions(self._space):
            return {"ok": False, "message": "Эта кнопка работает в разделе Unity."}
        if not item:
            return {"ok": False, "message": "Эта задача уже недоступна: она из старого ответа. Попроси ещё раз."}
        problem = self._setup_text()
        if problem:
            return {"ok": False, "message": problem}
        with self._unity_lock:
            if self._unity_now or self._mouse_running or self._busy:
                return {"ok": False, "message": "Подожди, репетитор ещё занят."}
            try:
                project = self._unity_project(item[1])
            except unity.UnityError as e:
                return {"ok": False, "message": str(e)}
            have = unity.package_of(project.path)
            if (not have or have.startswith("0.")) and not install:
                return {"ok": False, "need": "package", "message":
                        f"Чтобы работать в проекте «{project.name}», нужна связь с ним. Это бесплатный пакет самой Unity, Unity Pipeline: он добавляется в проект один раз, "
                        "отвечает только этому компьютеру и не попадает в готовую игру. Unity минуту-две подумает."}
            self._unity_now = key
            self._unity_stop.clear()
        threading.Thread(target=self._unity_worker, args=(key, project, item[0]), daemon=True).start()
        return {"ok": True}

    def stop_unity(self) -> bool:
        self._unity_stop.set()
        return True

    def _unity_turn(self, task: str) -> tuple:
        """(разговор, ответ с этой кнопкой, вопрос к нему)."""
        for sp in self._spaces.values():
            question = None
            found = None
            for t in sp["conv"].all_turns():
                if t.role == "user":
                    question = t
                elif re.search(r"```[ \t]*unity\b", t.text, re.I) and task in " ".join(t.text.split()):
                    found = (sp["conv"], t, question)
            if found:
                return found
        return None, None, None

    def _unity_worker(self, key: str, project: unity.Project, task: str) -> None:
        conv, turn, question = self._unity_turn(task)
        card = self._unity_cards[key] = {"log": [], "ok": False, "summary": "", "end": None}
        while len(self._unity_cards) > 40:
            self._unity_cards.pop(next(iter(self._unity_cards)))
        ok, summary, job, spent = False, "", None, []
        cfg = dict(self._cfg)
        cfg["max_tokens"] = max(int(cfg.get("max_tokens") or 0), 8192)  # скрипт целиком длиннее обычного ответа

        def tell(*a) -> None:
            if not self._unity_leaving:
                self._js(*a)

        def say(n: int, text: str) -> None:
            card["log"].append({"n": n, "say": text, "steps": {}})
            tell("unitySay", key, n, text)

        def step(n: int, i: int, text: str, state: str, code: str = "") -> None:
            s = {"text": text, "state": state, "code": code[:6000]}
            if card["log"]:
                card["log"][-1]["steps"][i] = s
            tell("unityStep", key, n, i, s)

        def ask(turns: list) -> tuple[str, bool]:
            usage: dict = {}
            prompt = (APP_DIR / "unity_hands_prompt.txt").read_text("utf-8")
            try:
                return core.ask(cfg, prompt, turns, should_stop=self._unity_stop.is_set, usage=usage,
                                on_retry=lambda i, n: tell("notice", f"Модель перегружена у провайдера, пробую ещё раз ({i} из {n})…"))
            finally:
                rec = spend.record(usage, cfg)
                self._ledger.add(rec, kind="unity")
                if rec:
                    spent.append(rec)

        def picture(b64: str, label: str):
            import base64
            import io
            return self._store.add(Image.open(io.BytesIO(base64.b64decode(b64))), label, self._shot_bounds(cfg))
        try:
            link = unity.Link(project, self._unity_stop.is_set)
            self._unity_hello(project, link, lambda text: say(0, text))
            about = [f"Она спросила: «{question.text.strip()}»"] if question else []
            if turn:
                about.append("Ответ репетитора, под которым она нажала кнопку:\n" + unityhands.cut(re.sub(r"```[ \t]*(?:unity|mouse|overlay|svg|next|speak)\b.*?(?:```|$)", "", turn.text, flags=re.S), 12000))
            job = unityhands.Job(link, task, "\n\n".join(about), ask, say, step, picture, self._unity_stop,
                                 pictures=[r for r in (question.images if question else [])][-3:])
            job.card = key
            self._unity_jobs = self._unity_jobs[-19:] + [job]
            ok, summary = job.run()
        except unity.UnityError as e:
            summary = str(e)
        except unity.CommandError as e:
            summary = f"Unity не выполнила шаг: {unityhands.cut(e, 300)}"
        except core.ApiError as e:
            summary = f"Модель не ответила: {e}"
        except Exception as e:
            log.exception("unity worker")
            summary = f"Что-то пошло не так: {e}. Подробности в tutor.log."
        try:
            self._unity_done(key, card, job, ok, summary, spent, conv, turn, task)
        finally:
            self._unity_now = ""

    def _unity_done(self, key, card, job, ok, summary, spent, conv, turn, task) -> None:
        deed = unityhands.deeds(job, summary) if job else {}
        touched = bool(deed.get("files") or deed.get("scene") or (job and job.files.moved))
        end = {"back": touched, "save": bool(deed.get("scene")), "files": deed.get("files") or [], "pic": job.shot.url if job and job.shot else ""}
        total = spend.together(None, spent)
        if total and total.get("cost") and self._cfg.get("show_cost", True):
            end["cost"] = f"{total['cost']:.2f} {total['currency']}".replace(".", ",")
        card.update(ok=ok, summary=summary, end=end)
        if job and not touched:
            self._unity_jobs.remove(job)
        if turn is not None and touched:
            turn.data = (turn.data or {}) | {"unity": deed | {"task": task, "ok": ok}}
            self._save_where(conv)
        log.info("unity job: ok=%s rounds=%s files=%s", ok, job.rounds if job else 0, len(end["files"]))
        if not self._unity_leaving:
            self._js("unityDone", key, ok, summary, end)

    def _save_where(self, conv) -> None:
        """Сохраняет тот разговор, где это произошло: открыть за это время могли и другой."""
        space = next((k for k, v in self._spaces.items() if v["conv"] is conv), None)
        if space:
            self._save_chat(space)

    def undo_unity(self, key: str, sure: bool = False) -> dict:
        """«Вернуть как было». sure: она согласна отменить и то, что сделали уже после."""
        key = str(key)
        with self._unity_lock:
            if self._unity_now or self._mouse_running:
                return {"ok": False, "message": "Подожди, репетитор ещё занят."}
            job = next((j for j in reversed(self._unity_jobs) if j.card == key), None)
            if not job:
                return {"ok": False, "message": "Это дело вернуть уже нельзя: репетитор с тех пор запускали заново. В Unity помогает Ctrl+Z."}
            same = [j for j in self._unity_jobs if j.link.project.path == job.link.project.path]
            if same[-1] is not job:
                return {"ok": False, "message": f"После этого в проекте сделано ещё одно дело: «{unityhands.cut(same[-1].task, 80)}». Сначала верни его."}
            self._unity_now = key
        try:
            project = next((p for p in unity.opened() if p.path == job.link.project.path), None)
            if not project:
                return {"ok": False, "message": f"Открой в Unity проект «{job.link.project.name}» и нажми ещё раз."}
            r = unityhands.undo(job, project, sure, before=same[-2].key if len(same) > 1 else "")
            if r["ok"]:
                self._unity_jobs.remove(job)
                r["more"] = any(j.card == key for j in self._unity_jobs)
                conv, turn, _ = self._unity_turn(job.task)
                if turn is not None and (turn.data or {}).get("unity"):
                    turn.data["unity"]["undone"] = True
                    self._save_where(conv)
                card = self._unity_cards.get(key)
                if card:
                    card.update(log=[], ok=True, summary=r["message"], end={"back": r["more"]})
            return r
        except (unity.UnityError, unity.CommandError) as e:
            return {"ok": False, "message": str(e)}
        except Exception as e:
            log.exception("unity undo")
            return {"ok": False, "message": f"Не получилось вернуть: {e}"}
        finally:
            self._unity_now = ""

    def _unity_glance(self, hwnd=None) -> str:
        """Что сейчас в её проекте: уходит вместе с вопросом. Быстро или никак: ответ из-за Unity не ждёт."""
        if "unity" not in self._actions() or not self._cfg.get("unity_see", True) or self._unity_now:
            return ""
        out: list[str] = []

        def look():
            try:
                out.append(unityhands.glance(unity.find(hwnd)))
            except (unity.UnityError, unity.CommandError) as e:
                log.info("unity glance: %s", getattr(e, "kind", "") or type(e).__name__)
            except Exception:
                log.exception("unity glance")
        t = threading.Thread(target=look, daemon=True)
        t.start()
        t.join(4)
        return out[0] if out else ""

    def hide_marks(self) -> bool:
        self._hide_overlay()
        return True

    def _hide_overlay(self, wait: bool = False) -> None:
        self._stop_watch()
        self._overlay.hide(wait=wait)

    def _stop_watch(self) -> None:
        w, self._view_watch = self._view_watch, None
        if w:
            w.stop()

    def _sheet_dismissed(self) -> None:
        """Esc, пока перевод на экране. Если он ещё не готов, то и продолжать его незачем."""
        if self._sheet_busy:
            self._cancel.set()

    def _marks_gone(self) -> None:
        """Пометки исчезли сами (время вышло, окно закрыли или поменяли размер)."""
        self._stop_watch()
        self._js("marksShown", False)

    def _make_watch(self, rec, snap: tuple, base: tuple):
        """Сторож вида в окне для пометок этого снимка (или None, если сравнивать не с чем)."""
        try:
            import base64 as b64
            import io
            from PIL import Image
            ref = Image.open(io.BytesIO(b64.b64decode(rec.b64)))
            ref.load()
        except Exception:
            log.exception("view watch: snapshot")
            return None
        hwnd = rec.hwnd if wincapture.IS_WINDOWS else None

        def region():
            if not hwnd:
                return snap
            if not wincapture.user32.IsWindow(hwnd) or wincapture.user32.IsIconic(hwnd):
                return None
            now = tuple(wincapture.window_rect(hwnd))
            if (now[2] - now[0], now[3] - now[1]) != (base[2] - base[0], base[3] - base[1]):
                return None  # размер поменялся: пометки и так уберутся
            dx, dy = now[0] - base[0], now[1] - base[1]
            return (snap[0] + dx, snap[1] + dy, snap[2] + dx, snap[3] + dy)

        def title():
            try:
                if not hwnd or not wincapture.user32.IsWindow(hwnd):
                    return None
                return wincapture.window_title(hwnd)
            except Exception:
                return None

        def own_rect():
            own = self._own()
            return tuple(wincapture.window_rect(own)) if own else None

        return viewwatch.Watch(ref, region, title, getattr(rec, "title", "") or "", own_rect, wincapture.grab,
                               None, pixels=bool(getattr(self._overlay, "capture_safe", False)),
                               wrap=wincapture.physical_pixels)

    def stop(self) -> bool:
        self._cancel.set()
        return self.stop_speaking()

    def new_chat(self) -> bool:
        if self._space == "translate":  # в переводчике «+» даёт чистый лист здесь же
            self._leave_space()
            self._spaces["translate"] = self._new_translation()
            return True
        self._switch_space("chat")  # из журнала: к обычным вопросам
        self._save_chat()  # прошлый разговор остаётся в истории
        with self._chat_lock:
            self._chat_id = None
        self._conv.clear()
        self._next_step = self._next_turn = None
        self._hide_overlay()
        self.stop_speaking()
        return True

    def add_image(self, data_url: str, label: str = "картинка") -> dict:
        try:
            return self._take(core.open_data_url(data_url), label).public()
        except Exception as e:
            log.exception("add_image")
            return {"error": f"Не получилось добавить картинку: {e}"}

    def _take(self, img, label: str):
        """Снимок или картинка к вопросу. Переводчику нужны все точки: по уменьшенной мелкий текст не разобрать."""
        if self._space == "translate":
            rec = translator.keep(img, label, TMP_DIR)
            self._store.put(rec)
            return rec
        rec = self._store.add(img, label, self._shot_bounds())
        self._big[rec.id] = img
        while len(self._big) > 2:
            self._big.pop(next(iter(self._big)))
        return rec

    def _shot_bounds(self, cfg: dict | None = None) -> tuple[int, int, int]:
        """Какого размера снимок отправлять модели (выбранной или из cfg), чтобы её сервер не сжал его ещё раз."""
        side, pixels = int(self._cfg["max_image_side"]), int(self._cfg["max_image_pixels"])
        known = aim.load(self._cfg.get("aims"), cfg or self._cfg)
        return known.bounds(side, pixels) if known else (side, pixels, 0)

    # ------------------------------------------------------------ точность пометок (aim.py)

    def _ask_aside(self, cfg: dict, should_stop, spent: list | None = None):
        """Вопрос модели о картинке в стороне от разговора: лист с мишенями или увеличенный снимок.
        Возвращает ask(правила, вопрос, картинка, пределы) -> (ответ, размер отправленной картинки)."""
        cfg = cfg | {"max_tokens": max(int(cfg.get("max_tokens") or 0), core.DEFAULTS["max_tokens"]),
                     "retry_attempts": min(int(cfg.get("retry_attempts", 20)), 3)}

        def ask(system: str, text: str, img, bounds=None) -> tuple[str, tuple[int, int]]:
            side, pixels, short = bounds or self._shot_bounds(cfg)
            rec = core.make_image_rec(img, "для точности пометок", side, pixels, short=short)
            usage: dict = {}
            try:
                said, _ = core.ask(cfg, system, [core.Turn("user", text, [rec])], should_stop=should_stop, usage=usage)
            finally:
                cost = spend.record(usage, cfg)
                self._ledger.add(cost, kind="look")
                if spent is not None and cost:
                    spent.append(cost)
            return said, (rec.w, rec.h)
        return ask

    def _learn_aim(self, cfg: dict, should_stop=lambda: False, again: bool = False):
        """Глазомер модели: один раз показываем ей лист с мишенями и смотрим, как она называет их места. again: узнать
        заново, даже если уже знаем. None: не вышло. Кто пришёл вторым, дождётся первого, а не спросит ещё раз."""
        key = aim.model_key(cfg)
        with self._aim_lock:
            known = None if again else aim.load(self._cfg.get("aims"), cfg)
            if known or (not again and self._aim_tries.get(key, 0) >= 2):
                return known
            self._aim_tries[key] = self._aim_tries.get(key, 0) + 1
            ask = self._ask_aside(cfg, should_stop)

            def show(size):
                page, where = aim.sheet(size=size)
                said, _ = ask(aim.SHEET_RULES, aim.SHEET_ASK, page, (max(size), size[0] * size[1], 0))
                return where, aim.read_sheet(said)
            try:
                found = aim.judge(*show(aim.SHEET))
                if found and found.rule not in ("exact", "loose"):  # необычное правило проверяем ещё раз, на листе другой формы
                    found = aim.confirm(found, *show(aim.SHEET2))
            except core.ApiError as e:
                log.info("aim of %s: %s", key, e)
                return None
            log.info("aim of %s: %s", key, found)
            if found:
                with self._config_lock:
                    self._cfg["aims"] = aim.remember(self._cfg.get("aims"), cfg, found)
                    self._save_cfg()
            return found

    def _eye_on(self, cfg: dict, images: list, gen, spent: list):
        """Присмотр за пометками этого ответа. Закончится, если нажать «Стоп» или задать новый вопрос."""
        def stale() -> bool:
            return self._cancel.is_set() or (gen is not None and gen != self._answer_gen)
        mode = self._cfg.get("second_look")
        return aim.Eye(images, {r.id: self._big[r.id] for r in images if r.id in self._big}, aim.load(self._cfg.get("aims"), cfg),
                       lambda: self._learn_aim(cfg), self._ask_aside(cfg, stale, spent),
                       mode if mode in aim.LOOKS else "auto", stale)

    def _marks_settled(self, watcher, conv, turn, images: list, usage: dict | None, looks: list, anim: str) -> None:
        """Ответ уже в чате. Дождаться второго взгляда, переставить пометки в чате и показать их на экране. Если второй взгляд
        долгий, на экран они встанут раньше, а потом поправятся. usage: цена самого ответа, looks: цена второго взгляда."""
        def refresh(final: bool) -> list[str]:
            marks, keys = watcher.marks(), []
            figures = core.overlay_figures(aim.put(turn.text, marks), images, keys)
            if marks:
                turn.data = (turn.data or {}) | {"marks": marks}
            turn.usage = spend.together(usage, looks)
            if conv is self._conv:  # в другом разговоре под тем же номером чужой ответ
                self._js("marksSettled", turn.id, figures, turn.usage, final)
            space = next((k for k, v in self._spaces.items() if v["conv"] is conv), None)
            if final and space:
                self._save_chat(space)
            return keys
        done = watcher.wait(LOOK_SOON) or watcher.stale()
        before = watcher.marks()
        self._marks_on_screen(refresh(done), anim, watcher)
        if done:
            return
        watcher.wait(LOOK_LONG)
        keys = refresh(True)
        if watcher.marks() != before and self._overlay.visible:
            self._marks_on_screen(keys, "fade", watcher, sync=False)

    def _marks_on_screen(self, keys: list, anim: str, watcher=None, sync: bool = True) -> None:
        """Пометки свежего ответа поверх окна программы, если это включено и она ещё не спросила что-то новое."""
        if not keys or not self._cfg.get("screen_marks", True) or (watcher and watcher.stale()):
            return
        res = self.show_marks(keys[0], anim, sync=sync)
        if res.get("ok"):
            self._js("marksShown", keys[0], res["seconds"])
        elif res.get("error"):
            self._js("notice", res["error"])

    def snap(self) -> dict:
        target = self._watcher.last if self._watcher else None
        try:
            return self._capture(target).public()  # кнопка с камерой: окно, где ты работала до этого
        except Exception as e:
            log.exception("snap")
            return {"error": f"Не получилось сделать снимок: {e}"}

    def set_on_top(self, value: bool) -> bool:
        """Булавка: держать окно поверх остальных. Менять это можно только в потоке самого окна. Отсюда оно замирало навсегда:
        Windows ждёт ответа от потока окна, а тот ждёт Python, который занят этим самым вызовом."""
        self._cfg["always_on_top"] = bool(value)
        self._on_ui(lambda: setattr(self._window, "on_top", bool(value)))
        self._save_cfg()
        return True

    def get_settings(self) -> dict:
        out = {k: self._cfg.get(k, "") for k in SETTING_KEYS + VOICE_SETTING_KEYS}
        out["chat_memory_enabled"] = self._cfg.get("chat_memory_enabled") is True
        out["chat_memory_text"] = core.clean_chat_memory(self._cfg.get("chat_memory_text"))
        out.pop("api_key", None)  # сохранённый ключ не нужен интерфейсу
        out["translator_has_key"] = bool(out.pop("translator_api_key", ""))
        out["connection_editor"] = connections.fields(self._cfg)
        out["connection"] = connections.public(self._cfg)
        out["voice_presets"] = voice_presets.public(self._cfg)
        out["voice"] = self._voice_status()
        out["files"] = voice.list_voice_files()
        out["spend"] = self._ledger.totals()
        out["cleanup_tools"] = self._cleanup_on()  # «авто» уже решено: в 1С выключено, в остальных режимах нет
        out["quarantine_days"] = self._q_days()
        out["chat_bg"] = self._chat_bg()
        out["plate_alpha"] = _clamp(self._cfg.get("plate_alpha", 90), 30, 100, 90, int)
        out["pixel_headings"] = bool(self._cfg.get("pixel_headings", True))
        out["answer_check_detail"] = advisor.answer_detail(self._cfg.get("answer_check_detail"))
        out.update(self._update_settings())
        return out

    def _change_connection(self, change, *args) -> dict:
        with self._ask_lock, self._config_lock:
            if self._busy:
                return {"error": self._busy_text()}
            try:
                new = change(self._cfg, *args)
                core.save_config(CONFIG_PATH, new)
            except ValueError as e:
                return {"error": str(e)}
            except OSError:
                log.exception("save connection")
                return {"error": "Не получилось сохранить подключение. Проверь, доступна ли папка для записи."}
            self._cfg = new
        return {"connection": connections.public(new), "connection_editor": connections.fields(new),
                "needs_setup": core.needs_setup(new)}

    def connection_save(self, data: dict) -> dict:
        if not isinstance(data, dict):
            return {"error": "Не получилось прочитать подключение."}
        return self._change_connection(connections.save, data)

    def connection_select(self, profile_id: str, model_id: str = "") -> dict:
        return self._change_connection(connections.select, profile_id, model_id)

    def openrouter_models(self, profile_id: str = "", draft_key: str = "") -> dict:
        if not isinstance(profile_id, str) or not isinstance(draft_key, str):
            return {"error": "Не получилось прочитать подключение OpenRouter."}
        with self._config_lock:
            key = draft_key.strip() or connections.openrouter_saved_key(self._cfg, profile_id)
        if not key:
            return {"error": "Вставь ключ API OpenRouter."}
        try:
            return {"models": openrouter_catalog.models(key)}
        except ValueError as e:
            return {"error": str(e)}

    def ddtokens_models(self, profile_id: str = "", addr: str = "", draft_key: str = "") -> dict:
        if not all(isinstance(v, str) for v in (profile_id, addr, draft_key)):
            return {"error": "Не получилось прочитать подключение DDTokens."}
        origin = connections.ddtokens_origin(addr)
        if not origin:
            return {"error": "Каталог доступен только для адресов DDTokens."}
        with self._config_lock:
            key = draft_key.strip() or connections.ddtokens_saved_key(self._cfg, profile_id, origin)
        if not key:
            return {"error": "Вставь ключ API для этого адреса DDTokens."}
        try:
            return {"models": ddtokens_catalog.models(origin, key)}
        except ValueError as e:
            return {"error": str(e)}

    def save_settings(self, data: dict) -> dict:
        with self._ask_lock, self._config_lock:
            new, err = self._merge_settings(data)
            if err:
                return {"error": err}
            if any(new[k] != self._cfg[k] for k in voice_presets.KEYS):
                new["voice_presets_managed"] = True
            new = voice_presets.sync(new)
            if self._busy and any(self._cfg.get(k) != new.get(k) for k in connections.TRANSPORT_FIELDS):
                return {"error": self._busy_text()}
            try:
                new = connections.reset_edited_roles(self._cfg, connections.update_legacy(self._cfg, new, data or {}))
            except ValueError as e:
                return {"error": str(e)}
            old, old_program, program = self._cfg, core.program_of(self._cfg), core.program_of(new)
            changed = old_program != program
            leave = changed and self._space != "chat"
            if changed and (self._busy or self._mouse_running or self._listening or self._ps_action_lock.locked() or self._unity_now):
                return {"error": "Подожди, пока я договорю или закончу показ и запись, потом смени программу."}
            hotkey_changed = new["hotkey"] != self._cfg.get("hotkey")
            screen_hotkey_changed = any(new.get(k) != self._cfg.get(k) for k in ("screen_hotkey", "screen_again_hotkey"))
            voice_hotkey_changed = (new["voice_hotkey"] != self._cfg.get("voice_hotkey")
                                    or new["voice_enabled"] != self._cfg.get("voice_enabled"))
            try:
                core.save_config(CONFIG_PATH, new)
            except OSError:
                log.exception("save config")
                return {"error": "Не получилось сохранить настройки. Проверь, доступна ли папка для записи."}
            if leave:
                self._switch_space("chat")  # сохранить под старым названием и в старой папке
            if changed:
                self._ps_confirmation = None
                self._save_chat()
                self._next_step = self._next_turn = None
                self._hide_overlay()
                self.stop_speaking()
                self._reset_voice_plan()
                self._parked_chats[old_program] = self._spaces["chat"]
                self._spaces["chat"] = self._parked_chats.pop(program, None) or {
                    "store": self._history, "conv": core.Conversation(), "id": None, "meta": {}
                }
                self._journals = self._journal_store(new)
                self._spaces["journal"] = {"store": self._journals, "conv": core.Conversation(), "id": None, "meta": {}}
            self._cfg = new
            self._load_prompts()
        clean_chat_bg(new.get("chat_bg", ""))
        if hotkey_changed:
            self._restart_hotkey(push=False)
        if screen_hotkey_changed:
            self._restart_screen_hotkey()
        if voice_hotkey_changed:
            self._restart_voice_hotkey(push=False)
        if self._space == "translate":
            self._find_painter()
        if self._voice:
            with self._config_lock:
                cfg = self._cfg
                # Непривязанный голос следует настройкам; уже говорящий учитель
                # сохраняет тембр до начала следующей озвучки.
                if self._voice_review in voice_presets.teacher_voices(cfg):
                    cfg = cfg | getattr(self, "_runtime_voice_fields", {})
                self._runtime_voice_fields = voice_presets.values(cfg)
                self._voice.apply(cfg)
            self._check_fish(old, new)
        self._chrome_theme = None
        self._apply_chrome()
        info = self._info()
        if changed:
            info["chat"] = self._chat_payload()
        if (new["window_frame"] == "custom") != self._frame_custom:
            info["restart_note"] = "Рамка окна поменяется, когда репетитор запустится заново."
        return info

    def _form_cfg(self, data: dict) -> dict:
        """Настройки с тем, что сейчас в форме (ещё не сохранено)."""
        cfg = dict(self._cfg)
        for k in SETTING_KEYS:
            if k in (data or {}):
                if (k == "api_key" and not str(data[k]).strip()
                        and data.get("use_saved_key") and data["use_saved_key"] == cfg.get("active_profile")
                        and connections.same_origin(cfg.get("base_url", ""), data.get("base_url", ""))):
                    continue
                cfg[k] = str(data[k]).strip()
        return connections.reset_edited_roles(self._cfg, connections.keep_role_transport(self._cfg, cfg))

    def check_roles(self, data: dict) -> dict:
        """Проверка связи советчика и подстраховщика (уборка): у них могут быть свои модель, адрес и ключ.
        Каждой роли один короткий вопрос с её настройками, без замены на общие."""
        cfg = self._form_cfg(data)
        if core.needs_setup(cfg):
            return {"error": "Сначала заполни основные адрес, ключ и модель."}
        out = {}
        for role in ("advisor", "guard"):
            o = advisor.own(cfg, role)
            rc = advisor.role_cfg(cfg, role) | {"max_tokens": 50, "retry_attempts": 1}
            res = {"model": o["model"], "own_model": o["own_model"], "own_url": o["own_url"], "own_key": o["own_key"],
                   "key_tail": o["key_tail"], "ok": False}
            try:
                text, _ = core.ask(rc, "Отвечай очень коротко.", [core.Turn("user", "Ответь одним словом: связь есть?")])
                res["ok"], res["text"] = bool(text.strip()), text.strip()[:120]
                if not res["ok"]:
                    res["error"] = "Модель вернула пустой ответ."
            except core.ApiError as e:
                res["error"] = str(advisor.role_error(cfg, role, e))
            except Exception as e:
                log.exception("check role")
                res["error"] = str(e)
            out[role] = res
        return out

    def check(self, data: dict) -> dict:
        cfg = self._form_cfg(data)
        if core.needs_setup(cfg):
            return {"text_ok": False, "error": "Заполни адрес, ключ и модель."}
        try:
            out = core.check_connection(cfg)
            if out.get("image_ok"):  # заодно узнаём, как модель называет места на снимке: от этого зависят пометки
                found = self._learn_aim(cfg, again=True)
                out["aim"] = found.said if found else ""
            return out
        except Exception as e:
            log.exception("check")
            return {"text_ok": False, "error": str(e)}

    # ------------------------------------------------------------ голос: для интерфейса

    def mic(self) -> dict:
        """Кнопка с микрофоном: начать или закончить вопрос голосом (без снимка экрана)."""
        if self._listening:
            self._listen_stop.set()
            return {"ok": True}
        problem = self._voice_problem(listen=True)
        if problem:
            return {"error": problem}
        threading.Thread(target=self._listen_flow, daemon=True).start()
        return {"ok": True}

    def voice_soon(self) -> bool:
        """Она начала печатать вопрос, а ответы звучат вслух: голос успеет проснуться к первой фразе."""
        if self._voice and self._space != "translate" and self._speech_mode() != "off":
            self._voice.wake("speak")
        return True

    def stop_speaking(self) -> bool:
        with self._config_lock:
            self._voice_epoch += 1
            if self._voice:
                self._voice.stop_speaking()
        return True

    def set_muted(self, value: bool) -> dict:
        self._cfg["voice_muted"] = bool(value)
        self._save_cfg()
        if value:
            self.stop_speaking()
        return self._info()

    def _voice_preset_state(self, cfg: dict) -> dict:
        return {"voice_presets": voice_presets.public(cfg), "fields": voice_presets.values(cfg),
                "voice": self._voice_status(), "files": voice.list_voice_files()}

    def _check_fish(self, old: dict, new: dict) -> None:
        """Голос Fish Audio поменялся: подключиться сразу, чтобы ошибка в ключе или ссылке была видна в настройках. Это быстро и
        почти без памяти, а голоса на компьютере подождут, пока понадобятся."""
        if new.get("tts_engine") == "fish" and any(old.get(k) != new.get(k) for k in voice.FISH_KEYS):
            self._voice.wake("speak")

    def _change_voice_preset(self, ident: str, name: str | None, data: dict) -> dict:
        with self._ask_lock, self._config_lock:
            if self._busy or self._listening or (self._voice and getattr(self._voice, "speaking", False)):
                return {"error": "Дождись конца ответа или записи, чтобы переключить голос."}
            old = self._cfg
            if name is None:
                preset = voice_presets.find(old, ident)
                if preset is None:
                    return {"error": "Этот голос больше не найден. Открой настройки заново."}
                data = voice_presets.values(preset)
            else:
                data = {k: v for k, v in data.items() if k in voice_presets.KEYS or k == "fish_api_key"}
            new, err = self._merge_settings(data, voice_only=True)
            if err:
                return {"error": err}
            if new["tts_engine"] == "fish" and not voice.fish_voice_id(new["fish_voice"]):
                return {"error": "Вставь ссылку или ID голоса Fish Audio."}
            try:
                if name is None:
                    new["active_voice_preset"] = ident
                else:
                    new = voice_presets.save(old, ident, name, new)
                new["voice_presets_managed"] = True
                core.save_config(CONFIG_PATH, new)
            except ValueError as exc:
                return {"error": str(exc)}
            except OSError:
                log.exception("save voice preset")
                return {"error": "Не удалось сохранить голос. Проверь доступ к папке программы."}
            self._cfg = new
            self._load_prompts()
            if self._voice:
                self._activate_teacher_voice(None, refresh=True)
                self._check_fish(old, new)
            return self._voice_preset_state(new)

    def teacher_voice_set(self, role: str, ident: str) -> dict:
        """Назначить сохранённый голос или вернуть общий голос для этой роли."""
        if role not in voice_presets.TEACHER_ROLES or not isinstance(ident, str):
            return {"error": "Выбери учителя и сохранённый голос."}
        with self._ask_lock, self._config_lock:
            if ident and voice_presets.find(self._cfg, ident) is None:
                return {"error": "Этот голос больше не найден. Открой настройки заново."}
            teachers = voice_presets.teacher_voices(self._cfg)
            if ident:
                teachers[role] = ident
            else:
                teachers.pop(role, None)
            new = dict(self._cfg, teacher_voices=teachers)
            try:
                core.save_config(CONFIG_PATH, new)
            except OSError:
                return {"error": "Не удалось сохранить голос учителя. Проверь доступ к папке программы."}
            self._cfg = new
            return {"voice_presets": voice_presets.public(new)}

    def voice_preset_save(self, ident: str, name: str, data: dict) -> dict:
        if not isinstance(ident, str) or not isinstance(name, str) or not isinstance(data, dict):
            return {"error": "Не удалось прочитать настройки голоса."}
        return self._change_voice_preset(ident, name, data)

    def voice_preset_select(self, ident: str) -> dict:
        if not isinstance(ident, str) or not ident:
            return {"error": "Выбери сохранённый голос."}
        return self._change_voice_preset(ident, None, {})

    def voice_test(self, data: dict) -> dict:
        """Применяет голосовые настройки из формы и произносит пробную фразу."""
        with self._ask_lock, self._config_lock:
            if self._busy or self._listening:
                return {"error": "Дождись конца ответа или записи, чтобы проверить голос."}
            new, err = self._merge_settings(data, voice_only=True)
            if err:
                return {"error": err}
            if self._voice is None:
                return {"error": "Голос ещё не запустился, попробуй через пару секунд."}
            hotkey_changed = (new.get("voice_hotkey") != self._cfg.get("voice_hotkey")
                              or new.get("voice_enabled") != self._cfg.get("voice_enabled"))
            if any(new[k] != self._cfg[k] for k in voice_presets.KEYS):
                new["voice_presets_managed"] = True
            self._cfg = voice_presets.sync(new)
            self._save_cfg()
        if hotkey_changed:
            self._restart_voice_hotkey()
        if not new.get("voice_enabled"):
            return {"error": "Голос выключен: поставь галочку «Включить голос»."}
        with self._ask_lock:
            if self._busy or self._listening:
                return {"error": "Дождись конца ответа или записи, чтобы проверить голос."}
            self.stop_speaking()
            epoch = self._activate_teacher_voice(None, refresh=True)
            if epoch is None:
                return {"error": "Не получилось открыть выбранный голос."}
            if self._voice.status()["state"] == "missing":
                return {"error": "Голосовая часть не установлена: закрой репетитор и запусти install_voice.bat."}
            feeder = speech_text.SpeechFeeder("full")
            self._queue_teacher_voice(self._voice, epoch, feeder.feed(TEST_PHRASE) + feeder.finish(), manual=True)
        return {"ok": True}

    def fish_try(self, pitch: float, speed: float) -> dict:
        """«Послушать» под ползунками Fish Audio: та же фраза с новой высотой и темпом, настройки не сохраняются."""
        end = time.monotonic() + 25
        if self._voice:
            self._voice.wake("speak")
        while self._voice and self._voice.loading() and time.monotonic() < end:
            time.sleep(0.1)     # голос только что сохранили, и он подключается
        with self._ask_lock:
            v = self._voice
            if self._busy or self._listening:
                return {"error": "Дождись конца ответа или записи."}
            if v is None or not self._cfg.get("voice_enabled"):
                return {"error": "Голос выключен: поставь галочку «Включить голос» и сохрани."}
            if self._activate_teacher_voice(None) is None or v.loading():
                return {"error": "Голос ещё загружается, попробуй через пару секунд."}
            if not v.try_fish(FISH_PHRASE, _clamp(pitch, -12.0, 12.0, 0.0), _clamp(speed, 0.5, 2.0, 1.0)):
                return {"error": v.status().get("fish_error") or "Сначала сохрани голос Fish Audio, потом его можно подстроить."}
        return {"ok": True}

    def pick_chat_bg(self) -> dict:
        """Картинка за чатом: выбор файла, своя копия в ui/bg (большую уменьшаем). В настройки она
        попадёт по кнопке «Сохранить», до этого только показывается."""
        dialog = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog is None:
            dialog = getattr(webview, "OPEN_DIALOG", 10)
        try:
            res = self._window.create_file_dialog(dialog, allow_multiple=False, file_types=(
                "Картинки (*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.gif)", "Все файлы (*.*)"))
        except Exception as e:
            log.exception("file dialog")
            return {"error": f"Не открылось окно выбора файла: {e}"}
        if not res:
            return {"cancel": True}
        return import_chat_bg(Path(res[0] if isinstance(res, (list, tuple)) else res))

    def pick_voice_file(self, kind: str) -> dict:
        """Выбор файла .pth или .index: копируем его в папку voices."""
        ext = ".index" if kind == "index" else ".pth"
        types = ("Индекс RVC (*.index)",) if ext == ".index" else ("Модель RVC (*.pth)",)
        dialog = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog is None:  # старые версии pywebview
            dialog = getattr(webview, "OPEN_DIALOG", 10)
        try:
            res = self._window.create_file_dialog(dialog, allow_multiple=False,
                                                  file_types=types + ("Все файлы (*.*)",))
        except Exception as e:
            log.exception("file dialog")
            return {"error": f"Не открылось окно выбора файла: {e}"}
        if not res:
            return {"cancel": True}
        src = Path(res[0] if isinstance(res, (list, tuple)) else res)
        if src.suffix.lower() != ext:
            return {"error": f"Нужен файл {ext}, а выбран {src.name}."}
        voice.VOICES_DIR.mkdir(parents=True, exist_ok=True)
        dest = voice.VOICES_DIR / src.name
        try:
            with self._config_lock:
                if src.resolve() != dest.resolve():
                    # Не заменяем одноимённый файл, которым может пользоваться другой голос.
                    i = 2
                    while dest.exists():
                        dest = voice.VOICES_DIR / f"{src.stem} ({i}){src.suffix}"
                        i += 1
                    shutil.copy2(src, dest)
        except Exception as e:
            log.exception("copy voice file")
            return {"error": f"Не получилось скопировать файл: {e}"}
        return {"name": dest.name, "files": voice.list_voice_files()}

    # ------------------------------------------------------------ внутреннее

    def _merge_settings(self, data: dict, voice_only: bool = False) -> tuple[dict, str]:
        data = data or {}
        new = dict(self._cfg)
        keys = VOICE_SETTING_KEYS if voice_only else SETTING_KEYS + VOICE_SETTING_KEYS
        for k in keys:
            if k not in data:
                continue
            v = data[k]
            if k in ("voice_enabled", "voice_keep", "voice_auto_send", "screen_marks", "update_check", "friendly", "history",
                     "show_cost", "show_reasoning", "cleanup_tools", "pixel_headings", "translator_parts", "unity_see"):
                new[k] = bool(v)
            elif k == "chat_memory_enabled":
                new[k] = v is True
            elif k == "chat_memory_text":
                new[k] = core.clean_chat_memory(v)
            elif k == "plate_alpha":
                new[k] = _clamp(v, 30, 100, 90, int)
            elif k == "chat_bg":  # только своя копия из ui/bg, которую выбрали через pick_chat_bg
                v = str(v or "").strip()
                new[k] = v if BG_RE.fullmatch(v) and (UI_DIR / v).is_file() else ""
            elif k == "quarantine_days":
                new[k] = _clamp(v, 1, 365, 7, int)
            elif k == "guard_mode":
                new[k] = v if v in advisor.GUARD_MODES else "risky"
            elif k == "answer_check":
                new[k] = v if v in advisor.ANSWER_CHECK_MODES else "button"
            elif k == "answer_check_detail":
                new[k] = advisor.answer_detail(v)
            elif k in ("price_in", "price_out", "advisor_price_in", "advisor_price_out", "guard_price_in",
                       "guard_price_out"):
                new[k] = round(min(spend._num(v), 1_000_000.0), 4)
            elif k == "translator_price":
                new[k] = round(min(spend._num(v), 1_000_000.0), 4)
            elif k == "translator_quality":
                new[k] = v if v in translator.QUALITIES else core.DEFAULTS[k]
            elif k == "translator_api_key":  # пустое поле не стирает сохранённый ключ
                new[k] = str(v or "").strip() or new.get(k, "")
            elif k == "price_currency":
                new[k] = str(v or "").strip()[:4] or "₽"
            elif k == "marks_animation":
                new[k] = core.marks_animation(v)
            elif k == "second_look":
                new[k] = v if v in aim.LOOKS else "auto"
            elif k == "rvc_pitch":
                new[k] = _clamp(v, -24, 24, 0, int)
            elif k == "fish_pitch":
                new[k] = round(_clamp(v, -12.0, 12.0, 0.0), 1)
            elif k == "fish_speed":
                new[k] = round(_clamp(v, 0.5, 2.0, 1.0), 2)
            elif k == "fish_model":
                new[k] = v if re.fullmatch(r"[\w.-]{1,60}", v := str(v or "").strip()) else core.DEFAULTS[k]
            elif k == "rvc_index_rate":
                new[k] = round(_clamp(v, 0.0, 1.0, 0.66), 2)
            elif k == "mic_silence_ms":
                new[k] = _clamp(v, 400, 5000, 2000, int)
            else:
                new[k] = str(v).strip()
        if new.get("theme") not in THEMES:
            new["theme"] = "classic"
        new["program"] = core.program_of(new)
        new["capture"] = "screen" if new.get("capture") == "screen" else "window"
        new["window_frame"] = "system" if new.get("window_frame") == "system" else "custom"
        if new["api_format"] not in connections.FORMATS:
            return new, "Неизвестный формат API."
        if new.get("voice_reply") not in core.VOICE_REPLIES:
            new["voice_reply"] = "short"
        if new.get("stt_model") not in voice.STT_CHOICES:
            new["stt_model"] = "auto"
        if new.get("tts_engine") not in ("silero", "fish"):
            new["tts_engine"] = "silero"
        if new.get("voice_gender") not in core.GENDERS:
            new["voice_gender"] = "auto"
        new["fish_voice"] = voice.fish_voice_id(new.get("fish_voice", "")) or str(new.get("fish_voice") or "").strip()
        problem = self._check_painter(new, data)
        if problem:
            return new, problem
        if new.get("voice_enabled") and new["tts_engine"] == "fish":
            if not str(new.get("fish_api_key") or "").strip():
                return new, "Для Fish Audio нужен ключ API: его выдают на fish.audio в разделе для разработчиков."
            if not voice.fish_voice_id(new["fish_voice"]):
                return new, "Для Fish Audio нужна ссылка на голос: открой его страницу на fish.audio и скопируй адрес."
        try:
            snap_hk = core.parse_hotkey(new["hotkey"])
        except ValueError as e:
            return new, f"Горячая клавиша снимка: {e}."
        if new.get("voice_enabled"):
            try:
                voice_hk = core.parse_hotkey(new.get("voice_hotkey") or "F10")
            except ValueError as e:
                return new, f"Голосовая клавиша: {e}."
            if voice_hk[:2] == snap_hk[:2]:
                return new, "Голосовая клавиша должна отличаться от клавиши снимка."
        try:
            screen_hk = core.parse_hotkey(new.get("screen_hotkey") or "Shift+F9")
        except ValueError as e:
            return new, f"Клавиша перевода с экрана: {e}."
        if screen_hk[:2] in (snap_hk[:2], voice_hk[:2] if new.get("voice_enabled") else None):
            return new, "Клавиша перевода с экрана должна отличаться от клавиши снимка и голосовой."
        try:
            again_hk = core.parse_hotkey(new.get("screen_again_hotkey") or "F8")
        except ValueError as e:
            return new, f"Клавиша «То же место ещё раз»: {e}."
        if again_hk[:2] in (snap_hk[:2], screen_hk[:2], voice_hk[:2] if new.get("voice_enabled") else None):
            return new, "Клавиша «То же место ещё раз» должна отличаться от остальных клавиш."
        return new, ""

    def _key_name(self, key: str, default: str) -> str:
        """Горячая клавиша так, как её показывают."""
        try:
            return core.parse_hotkey(self._cfg.get(key) or default)[2]
        except ValueError:
            return str(self._cfg.get(key, ""))

    def _info(self) -> dict:
        return {
            "hotkey_display": self._key_name("hotkey", "F9"),
            "hotkey_error": self._hotkey_error,
            "voice_hotkey_display": self._key_name("voice_hotkey", "F10"),
            "voice_hotkey_error": self._voice_hotkey_error,
            "on_top": bool(self._cfg.get("always_on_top", True)),
            "needs_setup": core.needs_setup(self._cfg),
            "connection": connections.public(self._cfg),
            "show_reasoning": self._cfg.get("show_reasoning", True) is not False,
            "default_question": self._default_question(),
            "program": core.program_of(self._cfg),
            "rate_work": self._rates(),  # кнопка со звёздочками оценивает работу или только выбирает роль
            "answer_check": str(self._cfg.get("answer_check") or "button"),  # кнопка «Перепроверить» под ответами
            "version": updates.local_info(APP_DIR)["version"],
            "update_check": bool(self._cfg.get("update_check", True)),
            **self._update_settings(),
            "app_dir": str(APP_DIR),
            "theme": self._cfg.get("theme", "classic") if self._cfg.get("theme") in THEMES else "classic",
            "voice_enabled": bool(self._cfg.get("voice_enabled", True)),
            "voice_muted": bool(self._cfg.get("voice_muted", False)),
            "voice_reply": self._cfg.get("voice_reply", "short"),
            "voice": self._voice_status(),
            "friendly": bool(self._cfg.get("friendly", False)),
            "review_mode": core.review_mode(self._cfg.get("review_mode")),
            "gender": self._gender(),  # как репетитор сейчас говорит о себе (для «авто» уже решено)
            "voice_gender": self._cfg.get("voice_gender", "auto"),
            "marks_animation": core.marks_animation(self._cfg.get("marks_animation")),
            "history": bool(self._cfg.get("history", True)),
            "journals": self._journals_on(),
            "cleanup": self._cleanup_on(),
            "advisor_content": self._cfg.get("advisor_content") if self._cfg.get("advisor_content") in ("names", "all") else "",
            "swipe_undo_seconds": _clamp(self._cfg.get("swipe_undo_seconds", 5), 1, 60, 5, int),
            "swipe_files_order": self._swipe_files_cfg("order"),
            "swipe_files_dirs": self._swipe_files_cfg("dirs"),
            "swipe_subfolders": bool(self._cfg.get("swipe_subfolders", False)),
            "swipe_order": self._cfg.get("swipe_order") if self._cfg.get("swipe_order") in swipe.ORDERS else "name",
            "swipe_sound": bool(self._cfg.get("swipe_sound", False)),
            "pomodoro": self._pomo.state(),
            "translator": self._painter_info(),
            "space": self._space,
            "show_cost": bool(self._cfg.get("show_cost", True)),
            "frameless": self._frame_custom,
            "eye": self._eye.available,  # логотип в шапке сворачивает окно в значок
            "maxed": self._maxed,
            "chat_bg": self._chat_bg(),
            "plate_alpha": _clamp(self._cfg.get("plate_alpha", 90), 30, 100, 90, int),
            "pixel_headings": bool(self._cfg.get("pixel_headings", True)),
        }

    def _chat_bg(self) -> str:
        v = str(self._cfg.get("chat_bg") or "")
        return v if BG_RE.fullmatch(v) and (UI_DIR / v).is_file() else ""

    def _voice_status(self) -> dict:
        if self._voice is None:
            return {"state": "off", "note": "", "can_speak": False, "can_listen": False}
        return self._voice.status()

    def _save_cfg(self) -> None:
        with self._config_lock:
            try:
                core.save_config(CONFIG_PATH, self._cfg)
            except Exception:
                log.exception("save config")

    def _js(self, fn: str, *args) -> None:
        if self._window is None:
            return
        params = ", ".join(json.dumps(a, ensure_ascii=False) for a in args)
        try:
            self._window.evaluate_js(f"window.app && app.{fn}({params})")
        except Exception:
            log.exception("evaluate_js %s", fn)

    # ---------------------------------------------------------------- ответ модели

    def _speech_mode(self) -> str:
        """Как озвучивать этот ответ: short, detail, full или off."""
        v = self._voice
        if (v is None or not self._cfg.get("voice_enabled", True) or self._cfg.get("voice_muted")
                or v.status().get("state") in ("off", "missing")
                or (v.status().get("state") == "error" and not v.loading())):
            return "off"
        mode = self._cfg.get("voice_reply", "short")
        return mode if mode in ("short", "detail", "full") else "off"

    # ------------------------------------------------------------ обновления
    def _update_settings(self) -> dict:
        with self._update_lock:
            return {"update_channel": self._update_channel, "update_revision": self._update_revision,
                    "update_build": updates.local_info(APP_DIR).get("channel", "stable")}

    def update_set_channel(self, channel: str) -> dict:
        """Меняем только канал этой копии; все старые предложения больше не действуют."""
        if not isinstance(channel, str) or channel not in updates.BRANCHES:
            return {"error": "Неизвестный канал обновлений."}
        with self._update_lock:
            if self._update_busy:
                return {"error": "Нельзя менять канал, пока устанавливается обновление."}
            if channel != self._update_channel:
                try:
                    updates.save_channel(APP_DIR, channel)
                except OSError:
                    log.exception("save update channel")
                    return {"error": "Не получилось сохранить канал. Проверь, доступна ли папка для записи."}
                self._update_channel = channel
                self._update_revision += 1
                self._update_seen = None
            return self._update_settings()

    def update_check(self) -> dict:
        """Кнопка «Проверить сейчас» и фоновая проверка пользуются одним источником."""
        with self._update_lock:
            if self._update_busy:
                return {"error": "Обновление уже идёт."}
            channel = self._update_channel
            revision = self._update_revision
            self._update_request += 1
            request = self._update_request
            cfg = {"update_repo": self._cfg.get("update_repo")}
        try:
            info = updates.check(cfg, app_dir=APP_DIR, channel=channel)
        except updates.UpdateError as e:
            info = {"error": str(e)}
        except Exception:
            log.exception("update check")
            info = {"error": "Не получилось проверить обновления. Подробности в tutor.log."}
        with self._update_lock:
            if revision != self._update_revision or request != self._update_request or self._update_busy:
                return {"stale": True}
            info.update(channel=channel, update_revision=revision, offer_id=request)
            self._update_seen = dict(info) if info.get("available") else None
        return info

    def update_install(self, offer_id: int | None = None) -> dict:
        """Подтверждается именно та версия и тот канал, которые были показаны в окне."""
        with self._update_lock:
            if self._update_busy:
                return {"error": "Обновление уже идёт."}
            if self._busy or self._mouse_running or self._unity_now:
                return {"error": "Подожди, пока репетитор закончит, и нажми ещё раз."}
            info = self._update_seen
            if (not info or offer_id != info["offer_id"] or info["channel"] != self._update_channel
                    or info["repo"] != updates.repo_of(self._cfg, self._update_channel)):
                return {"error": "Предложение обновления изменилось. Проверь ещё раз в настройках.", "recheck": True}
            if not updates.IS_WINDOWS:
                return {"error": "Обновление само ставится только в Windows."}
            self._update_busy = True
            self._update_request += 1
            threading.Thread(target=self._update_worker, args=(info,), daemon=True).start()
        return {"ok": True}

    def _update_worker(self, info: dict) -> None:
        last = [0.0]

        def progress(done: int, total: int) -> None:
            now = time.monotonic()
            if now - last[0] >= 0.2 or done == total:
                last[0] = now
                self._js("updateProgress", {"stage": "download", "done": done, "total": total})

        try:
            stage = updates.staging_for(APP_DIR)
            self._js("updateProgress", {"stage": "download", "done": 0, "total": 0})
            urls = updates.archive_urls(info["repo"], info.get("commit"), channel=info["channel"])
            zip_path = updates.download(urls, stage / "update.zip", on_progress=progress)
            self._js("updateProgress", {"stage": "unpack"})
            root = updates.unpack(zip_path, stage / "unpacked", expect_version=info["version"], channel=info["channel"])
            self._js("updateProgress", {"stage": "install"})
            updates.launch_installer(root, APP_DIR)
        except updates.UpdateError as e:
            error = str(e)
        except Exception:
            log.exception("update")
            error = "Обновление не получилось. Подробности в tutor.log."
        else:
            # Установщик ждёт выхода именно этой копии. До выхода канал не меняем.
            log.info("update to %s (%s): installer started", info["version"], info["channel"])
            time.sleep(0.8)
            self._close_for_update()
            return
        with self._update_lock:
            self._update_busy = False
        self._js("updateError", error)

    def _close_for_update(self) -> None:
        """Закрываем окно, чтобы установщик мог заменить файлы."""
        try:
            self._window.destroy()
        except Exception:
            log.exception("close for update")
            os._exit(0)

    def _update_loop(self) -> None:
        """Тихая проверка: через несколько секунд после запуска и дальше раз в 12 часов."""
        self._ui_ready.wait(60)
        time.sleep(4)
        while True:
            if self._cfg.get("update_check", True):
                info = self.update_check()
                if "update_revision" in info:
                    if info.get("error"):
                        log.info("update check: %s", info["error"])
                    self._js("updateAvailable", info)
            time.sleep(12 * 3600)

    # ------------------------------------------------------------ уборка диска: карантин и журнал (этап 1)
    # Удаляет и переносит только safety.Cleaner: по кнопке, с подтверждением, после перепроверки.
    # Пока работает «Проведи мышкой», всё это заблокировано.
    def _cleanup_on(self) -> bool:
        v = self._cfg.get("cleanup_tools")
        return v if isinstance(v, bool) else core.program_of(self._cfg) != "1c"  # 1С у мамы на работе

    def _q_days(self) -> int:
        return _clamp(self._cfg.get("quarantine_days", 7), 1, 365, 7, int)

    def _clean(self) -> "safety.Cleaner":
        if self._cleaner is None:
            if safety.IS_WINDOWS:
                zones = safety.Zones.from_env(APP_DIR)
            else:  # не Windows (разработка): всё, кроме домашней папки, под запретом
                home = str(Path.home())
                zones = safety.Zones(roots=["/"], system_root="/", windows=["/bin", "/boot", "/etc", "/lib", "/sbin",
                                                                               "/usr", "/var", "/proc", "/sys", "/dev"],
                                     programs=["/opt"], program_data=["/srv"], users=str(Path(home).parent),
                                     profile=home, containers=[home], own=[str(APP_DIR)],
                                     quarantine_home=os.path.join(home, ".local", "share", "repetitor-quarantine"))
            self._cleaner = safety.Cleaner(zones, CLEAN_LOG_PATH)
        return self._cleaner

    def _clean_block(self) -> str:
        if not self._cleanup_on():
            return "Уборка выключена в настройках."
        if self._mouse_running:
            return "Пока работает «Проведи мышкой», уборка ничего не удаляет и не переносит."
        return ""

    @staticmethod
    def _q_public(it: dict, days: int, now: float) -> dict:
        left = max(0, days - int((now - it.get("time", now)) // 86400))
        return {"id": it["id"], "name": it["name"], "original": it.get("original", ""),
                "folder": os.path.dirname(it.get("original", "")), "size": it.get("size", 0),
                "is_dir": bool(it.get("is_dir")), "files": it.get("files", 1), "time": it.get("time", 0),
                "path": it["path"], "remind_in": left}

    @staticmethod
    def _log_public(e: dict) -> dict:
        return {k: e.get(k) for k in ("id", "action", "name", "path", "size", "is_dir", "time", "ok", "error",
                                      "undone", "undoable", "in_bin", "renamed", "from_quarantine")} | {
            "folder": os.path.dirname(e.get("path") or "")}

    @staticmethod
    def _check_public(c: dict) -> dict:
        return {k: c.get(k) for k in ("id", "name", "path", "real", "ok", "kind", "reason", "advice", "size", "is_dir",
                                      "files", "warnings", "locked", "can_trash", "trash_reason", "trash_warn",
                                      "can_quarantine", "cloud", "cloud_only")} | {
            "folder": os.path.dirname(c.get("real") or c.get("path") or "")}

    def clean_state(self) -> dict:
        """Для панели «Карантин и журнал»: что в карантине и что было сделано."""
        if not self._cleanup_on():
            return {"enabled": False}
        try:
            c = self._clean()
            now, days = time.time(), self._q_days()
            items = [self._q_public(it, days, now) for it in c.quarantine()]
            return {"enabled": True, "days": days, "items": items, "total": sum(i["size"] for i in items),
                    "log": [self._log_public(e) for e in c.log(200)], "blocked": self._clean_block()}
        except Exception as e:
            log.exception("clean_state")
            return {"enabled": True, "error": f"Не получилось прочитать карантин: {e}", "items": [], "log": []}

    def clean_pick(self, kind: str = "file") -> dict:
        """Выбрать файлы или папку в окне Windows: полные пути приходят только так."""
        block = self._clean_block()
        return {"error": block} if block else self._pick(kind)

    def _pick(self, kind: str, folder: str = "") -> dict:
        if not self._window:
            return {"paths": []}
        try:
            fd = getattr(webview, "FileDialog", None)
            if kind == "folder":
                r = self._window.create_file_dialog(fd.FOLDER if fd else webview.FOLDER_DIALOG)
            else:
                r = self._window.create_file_dialog(fd.OPEN if fd else webview.OPEN_DIALOG, directory=folder, allow_multiple=True)
        except Exception as e:
            log.exception("clean_pick")
            return {"error": f"Не открылось окно выбора: {e}"}
        if isinstance(r, str):  # одни версии pywebview отдают строку, другие список
            r = [r]
        return {"paths": [str(x) for x in (r or [])]}

    def clean_check(self, paths: list) -> dict:
        """Проверить выбранное: что можно, что нельзя и почему. Ключ из ответа нужен для действия."""
        block = self._clean_block()
        if block:
            return {"error": block}
        paths = [str(x) for x in (paths or []) if str(x).strip()][:300]
        if not paths:
            return {"error": "Ничего не выбрано."}
        try:
            plan = self._clean().plan(paths)
        except Exception as e:
            log.exception("clean_check")
            return {"error": f"Проверка не получилась: {e}"}
        return {"token": plan["token"], "items": [self._check_public(c) for c in plan["items"]]}

    def clean_do(self, token: str, ids: list, action: str) -> dict:
        """В Корзину или в карантин то, что проверено и подтверждено (перед этим всё проверяется заново)."""
        block = self._clean_block()
        if block:
            return {"error": block}
        try:
            r = self._clean().execute(token, ids, action, hwnd=self._own())
        except Exception as e:
            log.exception("clean_do")
            return {"error": f"Не получилось: {e}"}
        log.info("clean %s: done %s, failed %s", action, r.get("done"), r.get("failed"))
        r["state"] = self.clean_state()
        return r

    def clean_restore(self, item_id: str) -> dict:
        block = self._clean_block()
        if block:
            return {"error": block}
        r = self._clean().restore(item_id)
        r["state"] = self.clean_state()
        return r

    def clean_purge(self, item_ids: list) -> dict:
        """Из карантина в Корзину (ничего не сломалось)."""
        block = self._clean_block()
        if block:
            return {"error": block}
        r = self._clean().purge(list(item_ids or []), hwnd=self._own())
        r["state"] = self.clean_state()
        return r

    def clean_undo(self, entry_id: str) -> dict:
        block = self._clean_block()
        if block:
            return {"error": block}
        r = self._clean().undo(entry_id)
        r["state"] = self.clean_state()
        return r

    def clean_snooze(self, item_ids: list) -> dict:
        n = self._clean().snooze(list(item_ids or [])) if self._cleanup_on() else 0
        return {"ok": True, "snoozed": n}

    def clean_open_bin(self) -> dict:
        try:
            self._clean().backend.open_bin()
        except Exception as e:
            log.exception("open bin")
            return {"error": f"Не открылась Корзина: {e}"}
        return {"ok": True}

    def open_link(self, url: str) -> dict:
        """Ссылка из ответа: открыть сайт в обычном браузере. Само окно Репетитора никуда переходить не должно."""
        url = str(url or "").strip()
        if not re.match(r"https?://[^\s/]", url, re.I):
            return {"error": "Открыть можно только ссылку на сайт."}
        try:
            webbrowser.open(url)
        except Exception as e:
            log.exception("open link")
            return {"error": f"Браузер не открылся: {e}"}
        return {"ok": True}

    def clean_reveal(self, path: str) -> dict:
        try:
            self._clean().backend.reveal(str(path or ""))
        except Exception as e:
            log.exception("reveal")
            return {"error": f"Не открылась папка: {e}"}
        return {"ok": True}

    # ------------------------------------------------------------ советчик по файлам и подстраховщик (этап 3)
    # ИИ только советует. Кнопки «В Корзину» и «В карантин» идут через clean_do: с перепроверкой.
    def _adv_prompts(self) -> dict:
        def read(name):
            path = APP_DIR / name
            return path.read_text("utf-8") if path.exists() else ""
        return {"advisor": read("advisor_prompt.txt"), "guard": read("guard_prompt.txt")}

    def _adv_spent(self, usage: dict) -> dict:
        """Записать расход по ролям и вернуть сумму для карточки."""
        total = {"in": 0, "out": 0, "cost": None, "currency": ""}
        for role, lst in usage.items():
            rcfg = advisor.role_cfg(self._cfg, role)
            for u in lst:
                rec = spend.record(u, rcfg)
                if not rec:
                    continue
                self._ledger.add(rec, kind=role)
                total["in"] += rec["in"]
                total["out"] += rec["out"]
                total["currency"] = rec["currency"]
                if rec["cost"] is not None:
                    total["cost"] = round((total["cost"] or 0) + rec["cost"], 6)
        return total

    def adv_content(self, mode: str) -> dict:
        """Что видит нейросеть: names (список, размеры, даты) или all (ещё и содержимое). Спрашиваем один раз."""
        self._cfg["advisor_content"] = "all" if mode == "all" else "names"
        self._save_cfg()
        return {"mode": self._cfg["advisor_content"]}

    def _adv_avoid(self):
        """Откуда содержимое не берём никогда: папка самого Репетитора (в ней ключи), карантин, 1С, Windows."""
        z = self._clean().zones
        closed = [*z.own, *(os.path.normcase(q) for q in z.quarantine_dirs()), *z.one_c, *z.windows]
        return lambda path: any(safety.inside(safety.norm(path), c) for c in closed)

    def adv_start(self, paths: list) -> dict:
        """Начать разбор: сразу отдаёт проверку безопасности, а мнения моделей приходят потом в app.advItem."""
        block = self._clean_block()
        if block:
            return {"error": block}
        if core.needs_setup(self._cfg):
            return {"error": "Сначала укажи модель и ключ в настройках."}
        paths = [str(x) for x in (paths or []) if str(x).strip()][:15]
        if not paths:
            return {"error": "Ничего не выбрано."}
        try:
            plan = self._clean().plan(paths)
        except Exception as e:
            log.exception("adv_start")
            return {"error": f"Проверка не получилась: {e}"}
        job = os.urandom(6).hex()
        items = plan["items"]
        with self._adv_lock:
            if len(self._adv) > 20:
                self._adv.pop(next(iter(self._adv)))
            self._adv[job] = {"token": plan["token"], "items": items, "dossiers": [None] * len(items), "looks": [None] * len(items),
                              "results": [None] * len(items), "chats": {}, "stop": threading.Event()}
        threading.Thread(target=self._adv_worker, args=(job,), daemon=True).start()
        return {"job": job, "token": plan["token"], "items": [self._check_public(c) for c in items]}

    def _adv_worker(self, job: str) -> None:
        j = self._adv.get(job)
        if not j:
            return
        checks = {c["path"]: c for c in j["items"]}
        try:
            ds = dossier.build([c["path"] for c in j["items"]], checks.__getitem__)
        except Exception as e:
            log.exception("dossier")
            for i in range(len(j["items"])):
                self._js("advItem", job, i, {"error": f"Досье не собралось: {e}"})
            return
        j["dossiers"] = ds
        for i in range(len(ds)):
            if j["stop"].is_set():
                self._js("advItem", job, i, {"error": ADV_STOPPED})
            else:
                self._adv_run(job, i, self._cfg.get("advisor_content") == "all")

    def _adv_run(self, job: str, i: int, content: bool) -> dict:
        """Заглянуть внутрь (папка: обзор, файл: содержимое, если разрешено) и спросить советчика."""
        j = self._adv.get(job)
        if not j:
            return {}
        d, size = j["dossiers"][i], self._adv_size(j["dossiers"][i])
        self._js("advItem", job, i, {"state": "looking"} | size)
        try:
            k = filechat.look(d, content, self._adv_avoid())
        except Exception:
            log.exception("look inside")
            k = {"text": "", "pictures": [], "overview": None}
        images = [self._store.add(im, label) for im, label in k["pictures"]]
        self._js("advItem", job, i, {"state": "thinking"} | size)
        try:
            r = advisor.advise(self._cfg, self._adv_prompts(), d, k["text"], images, j["stop"].is_set)
        except core.ApiError as e:
            r = {"error": str(e), "usage": {}}
        except Exception as e:
            log.exception("advise")
            r = {"error": f"Не получилось спросить: {e}", "usage": {}}
        if not r.get("final") and j["stop"].is_set():
            r["error"] = ADV_STOPPED
        r["spent"] = self._adv_spent(r.pop("usage", {}) or {})
        r["sent"] = {"text": advisor.dossier_text(d, k["text"]), "pics": [im.public() for im in images]}
        r["seen"] = (k["overview"] or {}).get("stats") or {"content": bool(k["text"] or images)}
        r.update(size)
        if k["overview"]:
            k["overview"]["sheet"] = None  # картинка уже в хранилище, вторая в памяти не нужна
        j["looks"][i], j["results"][i] = k | {"images": images, "pictures": []}, r
        j["chats"] = {key: chat for key, chat in j["chats"].items() if i not in key}  # оценка новая: и разговор о ней новый
        self._js("advItem", job, i, r)
        return r

    @staticmethod
    def _adv_size(d: dict) -> dict:
        """Размер из досье для карточки: у запрещённого места его считает досье, а не проверка."""
        return {"size": d.get("size", 0), "files": d.get("files", 0), "size_partial": bool(d.get("size_partial"))}

    def adv_more(self, job: str, idx: int) -> dict:
        """«Показать ИИ содержимое»: оценить тот же файл или папку ещё раз, теперь с содержимым."""
        j = self._adv.get(str(job))
        try:
            idx = int(idx)
            d = j["dossiers"][idx]
        except Exception:
            return {"error": "Этот разбор уже закрыт, начни заново."}
        if d is None:
            return {"error": "Досье ещё собирается, подожди немного."}
        if not d.get("is_dir") and contents.secret(d["name"]):
            return {"error": "Похоже на пароли или личный документ: сам такой файл не отправляю. В разговоре его можно приложить скрепкой."}
        j["stop"].clear()
        threading.Thread(target=self._adv_run, args=(str(job), idx, True), daemon=True).start()
        return {"ok": True}

    def adv_stop(self, job: str) -> dict:
        j = self._adv.get(str(job))
        if j:
            j["stop"].set()
        return {"ok": True}

    # ------------------------------------------------------------ разговор о файле или папке после оценки (filechat.py)
    # Это такой же разговор, как обычный: тот же ввод, голос, снимки, правка и история. Своё у него только начало
    # (досье и оценка) и то, что к вопросу можно приложить файл.
    def _new_file_chat(self) -> dict:
        return {"store": self._history, "conv": core.Conversation(), "id": None, "meta": {"kind": "file"}}

    def _enter_file_chat(self, chat: dict) -> dict:
        self._leave_space()
        self._spaces["file"], self._space = chat, "file"
        return {"ok": True, "chat": self._chat_payload()}

    def adv_chat(self, job: str, idx=None) -> dict:
        """Поговорить об этом файле или папке (idx=None: обо всех сразу). Уже начатый разговор продолжается."""
        if self._busy:
            return {"error": "Подожди, я ещё отвечаю."}
        j = self._adv.get(str(job))
        try:
            which = tuple(range(len(j["items"]))) if idx is None else (int(idx),)
            if any(j["results"][i] is None for i in which):
                return {"error": "Оценка ещё не готова, подожди немного."}
        except Exception:
            return {"error": "Этот разбор уже закрыт, начни заново."}
        chat = j["chats"].get(which)
        if chat is None or not chat["conv"].all_turns():
            chat = j["chats"][which] = self._new_file_chat()
            looks = [j["looks"][i] for i in which]
            subjects = [{"name": d["name"], "path": d["path"], "is_dir": d["is_dir"], "item": self._check_public(j["items"][i]) | self._adv_size(d),
                         "result": {k: r.get(k) for k in ("advice", "guard", "final", "notes", "error", "seen")}}
                        for i, d, r in ((i, j["dossiers"][i], j["results"][i]) for i in which)]
            images = [im for k in looks for im in k["images"]][:4]
            for t in filechat.begin(subjects, [j["dossiers"][i] for i in which], looks, images):
                chat["conv"].add(t)
        return self._enter_file_chat(chat)

    def _open_file_chat(self, chat_id: str) -> dict:
        """Разговор о файле из истории. Если он ещё в памяти, продолжается тот же: иначе из карточки советчика открылся бы
        другой, без новых вопросов, и записался бы поверх."""
        chat = next(iter(self._file_chats(chat_id)), None)
        if chat:
            return self._enter_file_chat(chat)
        try:
            _, turns = self._history.load(chat_id, TMP_DIR)
        except FileNotFoundError:
            return {"error": "Этого разговора уже нет в истории."}
        except Exception as e:
            log.exception("file chat open")
            return {"error": f"Не получилось открыть разговор: {e}"}
        chat = self._new_file_chat() | {"id": chat_id}
        chat["conv"].load(turns)
        self._remember(turns)
        return self._enter_file_chat(chat)

    def _file_block(self, start):
        """Как рисовать просьбу нейросети показать ей файл из папки. None: разговор не о файле."""
        return (lambda body: filechat.ask_html(body, start.data, self._adv_avoid())) if start else None

    def file_attach(self, paths: list) -> dict:
        """Прочитать файлы (или папки) и приложить их к вопросу. Уйдут они, только когда вопрос отправят."""
        if self._space != "file":
            return {"error": "Файлы можно прикладывать в разговоре о файле."}
        out, bad = [], []
        paths = [str(x) for x in (paths or []) if str(x).strip()]
        if len(paths) > FILES_AT_ONCE:
            bad.append(f"За один раз читаю не больше {FILES_AT_ONCE} файлов, остальные приложи следующим вопросом.")
            paths = paths[:FILES_AT_ONCE]
        for path in paths:  # чем больше файлов сразу, тем меньше от каждого: иначе один вопрос не поместится в модель
            try:
                r = contents.read(path, min(contents.READ_CHARS, core.FILES_CHARS // len(paths)), self._adv_avoid(), 4 if len(paths) < 3 else 1)
            except Exception as e:
                log.exception("file attach")
                r = {"error": f"«{os.path.basename(path)}» не прочитался: {e}"}
            if r.get("error"):
                bad.append(r["error"])
                continue
            images = [self._store.add(im, label) for im, label in r["pictures"]]
            out.append(filechat.public(self._shelf.add(r, images), {im.id: im.public() for im in images}))
        return {"files": out} | ({"error": " ".join(bad)} if bad else {})

    def file_inside(self, names: list) -> dict:
        """Файлы из этой папки, которые попросила нейросеть. Путь проверяется заново: наружу он не ведёт."""
        start = filechat.start_of(self._spaces["file"]["conv"].all_turns())
        found = [filechat.resolve(start.data if start else None, n) for n in (names or [])[:filechat.ASK_MAX]]
        avoid = self._adv_avoid()
        found = [x[0] for x in found if x and not contents.secret(x[1]) and not avoid(x[0])]
        return self.file_attach(found) if found else {"error": "Этих файлов здесь уже нет."}

    def file_pick(self) -> dict:
        """Окно выбора файла, открытое сразу в папке, о которой разговор."""
        start = filechat.start_of(self._spaces["file"]["conv"].all_turns())
        first = start.data["subjects"][0] if start else {"path": "", "is_dir": True}
        folder = first["path"] if first["is_dir"] else os.path.dirname(first["path"])
        return self._pick("file", folder if os.path.isdir(folder) else "")

    # ------------------------------------------------------------ переводчик (translator.py)
    # Свой разговор, как у файла. Снимок возвращается той же картинкой с русским текстом (рисует отдельная модель) или словами
    # (отвечает обычная). От выбранной программы, роли и голоса он не зависит.
    def _new_translation(self) -> dict:
        return {"store": self._history, "conv": core.Conversation(), "id": None, "meta": {"kind": "translate"}}

    def translator_open(self, ids: list | None = None) -> dict:
        """Открыть переводчик. ids: снимки, которые уже приложены к вопросу: они уходят туда вместе с ней, в полном размере."""
        if self._busy:
            return {"error": "Подожди, я ещё отвечаю."}
        self._switch_space("translate")
        self._find_painter()
        self._find_words()
        return {"ok": True, "chat": self._chat_payload(), "atts": [self._enlarged(r).public() for r in map(self._store.get, ids or []) if r],
                "translator": self._painter_info()}

    def _enlarged(self, rec):
        img = self._big.pop(rec.id, None)
        if img is None or (img.width, img.height) == (rec.w, rec.h):
            return rec
        big = self._take(img, rec.label)
        big.screen, big.hwnd, big.win, big.title = rec.screen, rec.hwnd, rec.win, rec.title
        return big

    def _open_translation(self, chat_id: str) -> dict:
        """Перевод из истории."""
        chat = self._spaces["translate"]
        if chat["id"] != chat_id:
            try:
                _, turns = self._history.load(chat_id, TMP_DIR)
            except FileNotFoundError:
                return {"error": "Этого разговора уже нет в истории."}
            except Exception as e:
                log.exception("translation open")
                return {"error": f"Не получилось открыть разговор: {e}"}
            chat = self._new_translation() | {"id": chat_id}
            chat["conv"].load(turns)
            self._remember(turns)
        self._leave_space()
        self._spaces["translate"], self._space = chat, "translate"
        self._find_painter()
        self._find_words()
        return {"ok": True, "chat": self._chat_payload()}

    def translator_reply(self, mode: str) -> dict:
        """Чем отвечать на снимок: картинкой или текстом."""
        self._cfg["translator_reply"] = mode if mode in translator.REPLIES else "picture"
        self._save_cfg()
        return self._painter_info()

    def translator_lang(self, code: str) -> dict:
        """На какой язык переводить."""
        self._cfg["translator_lang"] = code if code in translator.LANGS else "ru"
        self._save_cfg()
        return self._painter_info()

    def translator_words(self, connection: str = "", model: str = "") -> dict:
        """Какой моделью переводить словами. Пустая модель: той же, что в обычном чате."""
        with self._ask_lock, self._config_lock:
            if self._busy and self._space == "translate":
                return {"error": self._busy_text()}
            self._cfg |= {"translator_words_connection": str(connection or "") if model else "", "translator_words_model": str(model or "").strip()}
            self._save_cfg()
        return self._painter_info()

    def words_later(self) -> dict:
        """Совет взять другую модель прочитан: про эту больше не напоминаем."""
        best = translator.advice(self._cfg, self._words_found or [])
        if best:
            self._cfg["translator_words_skip"] = best["model"]
            self._save_cfg()
        return self._painter_info()

    def words_models(self) -> dict:
        """Для настроек: какие модели на сохранённых ключах хорошо переводят, лучшие первыми."""
        try:
            self._words_found = translator.words_search(self._cfg)
        except Exception as e:
            log.exception("words models")
            return {"error": f"Не получилось загрузить списки моделей: {e}"}
        return {"items": self._words_found}

    def _find_words(self) -> None:
        """Посмотреть, нет ли на сохранённых ключах модели, которая переводит заметно лучше. Это только списки, они бесплатные."""
        if self._words_found is not None or str(self._cfg.get("translator_words_model") or ""):
            return
        self._words_found = []

        def look():
            self.words_models()
            self._js("painter", self._painter_info())
        threading.Thread(target=look, daemon=True).start()

    def _painter_info(self) -> dict:
        """Всё, что окну нужно знать о переводчике: чем рисует, чем переводит, на какой язык, готов ли экранный перевод."""
        who, words = translator.painter(self._cfg), translator.speaker(self._cfg)
        reply = self._cfg.get("translator_reply")
        best = translator.advice(self._cfg, self._words_found or [])
        return {"state": "ready" if who else self._painter_state, "model": who["model"] if who else "", "name": who["name"] if who else "",
                "reply": reply if reply in translator.REPLIES else "fast", "lang": translator.language(self._cfg),
                "book": {k: v for k, v in (self._glossary.book(self._book()) or {}).items() if k in ("id", "name")},
                "langs": [[k, v[0]] for k, v in translator.LANGS.items()],
                "words": {"model": words.get("model") or "", "own": bool(self._cfg.get("translator_words_model")),
                          "best": best if best and best["model"] != self._cfg.get("translator_words_skip") else None},
                "screen": {"can": self._overlay.available, "ready": ocr.ready(), "size": max(1, round(ocr.left_to_load() / 1_000_000)), "setup": self._setup,
                           "hotkey": self._key_name("screen_hotkey", "Shift+F9"), "hotkey_error": self._screen_hotkey_error,
                           "again": self._key_name("screen_again_hotkey", "F8"), "again_error": self._again_hotkey_error, "place": bool(self._again)}}

    def _find_painter(self) -> None:
        """Рисовать ещё некем: поискать на сохранённых ключах модель для картинок. Это только списки моделей, они бесплатные."""
        if translator.painter(self._cfg) or self._painter_state == "search":
            return
        self._painter_state = "search"

        def look():
            found = None
            try:
                found = translator.search(self._cfg)
            except Exception:
                log.exception("translator search")
            with self._config_lock:
                if found and translator.painter(self._cfg) is None:
                    self._cfg |= {"translator_connection": found["connection"], "translator_model": found["model"]}
                    self._save_cfg()
                    log.info("translator: found %s", found["model"])
                self._painter_state = "" if found else "none"
            self._js("painter", self._painter_info())
        threading.Thread(target=look, daemon=True).start()

    def painter_models(self, data: dict) -> dict:
        """Модели для картинок на ключе, выбранном в настройках (ещё не сохранённом)."""
        data = data if isinstance(data, dict) else {}
        cfg = self._cfg | {k: str(data.get(k) or "").strip() for k in ("translator_connection", "translator_base_url")}
        typed = str(data.get("translator_api_key") or "").strip()
        if typed or not connections.same_origin(cfg["translator_base_url"], self._cfg.get("translator_base_url", "")):
            cfg["translator_api_key"] = typed  # сохранённый ключ чужому адресу не показываем
        who = translator.connection(cfg)
        if who is None:
            return {"error": "Впиши адрес и ключ, и я загружу список моделей."}
        try:
            return {"models": translator.models(who)}
        except ValueError as e:
            return {"error": str(e)}
        except Exception as e:
            log.exception("painter models")
            return {"error": f"Не получилось загрузить список: {e}"}

    def _check_painter(self, new: dict, data: dict) -> str:
        """Настройки переводчика из формы. Возвращает, что с ними не так, или пустую строку."""
        if "translator_connection" not in data:
            return ""
        who, base = new["translator_connection"], new["translator_base_url"]
        if who == translator.OWN:
            if not base.startswith(("https://", "http://")):
                return "Переводчик: впиши полный адрес API, он начинается с https://."
            if not str(data.get("translator_api_key") or "").strip() and not (
                    self._cfg.get("translator_api_key") and connections.same_origin(base, self._cfg.get("translator_base_url", ""))):
                return "Переводчик: впиши ключ для этого адреса."
        elif who and not any(c["id"] == who for c in translator.saved(new)):
            new["translator_connection"] = who = ""
        if not who:
            new["translator_model"] = ""  # «подобрать само»: поищет, когда откроют переводчик
        return ""

    def _ask_translator(self, text: str, images: list) -> dict:
        shown = bool(images) and images[0].id in self._screen_ids  # место выбрано прямо на экране
        job = translator.job(self._conv.snapshot())
        reply = "fast" if shown else translator.reply_kind(text, bool(images), job.kind if job else "", self._painter_info()["reply"])
        if reply == "picture" and translator.painter(self._cfg) is None and self._painter_state != "search":
            return {"error": NO_PAINTER, "fix": "setup"}
        if reply == "fast" and not ocr.ready():
            return {"error": "Чтобы перевести снимок быстро, нужно один раз скачать модуль, который читает текст.", "fix": "reader"}
        if reply != "picture" and core.needs_setup(translator.speaker(self._cfg)):
            return {"error": "Чтобы переводить, сначала заполни подключение к модели: кнопка с ползунками вверху."}
        text = text or (translator.SCREEN if shown else translator.CAPTION)
        turn = self._conv.add(core.Turn("user", text, images, data={"reply": reply} | ({"show": True} if shown else {})))
        self._start_answer()
        return {"ok": True, "turn": turn}

    def _worker(self):
        """Кто отвечает на последний вопрос: словами, перевод поверх снимка или новая картинка."""
        last = next((t for t in reversed(self._conv.snapshot()) if t.role == "user"), None)
        reply = (last.data or {}).get("reply") if self._space == "translate" and last else ""
        return {"picture": self._draw, "fast": self._lay}.get(reply, self._answer)

    def _draw(self, gen: int) -> None:
        """Ответ картинкой."""
        conv = self._spaces["translate"]["conv"]

        def done(fn: str, *args) -> None:
            if gen == self._answer_gen:
                self._busy = False  # как и в _answer: раньше, чем окно узнает о конце
            self._js(fn, *args)
        try:
            turn, note = self._drawn(translator.job(conv.snapshot()), bool(self._cfg.get("translator_parts")))
            conv.add(turn)
            done("onDrawn", turn.id, self._pictures(turn), note, turn.usage)
        except translator.Stopped:
            conv.pop_last_user()
            done("onStopped")
        except core.ApiError as e:
            conv.pop_last_user()
            done("onError", str(e), True, getattr(e, "fix", "") or "text")
        except Exception as e:
            log.exception("draw")
            conv.pop_last_user()
            done("onError", f"Что-то пошло не так: {e}. Подробности в tutor.log.", True, "text")
        finally:
            if gen == self._answer_gen:
                self._busy = False
        self._save_chat("translate")

    def _drawn(self, job, parts: bool) -> tuple:
        """Нарисовать всё, о чём просят: (готовый ответ, приписка к нему). parts: большие снимки по частям."""
        while self._painter_state == "search" and translator.painter(self._cfg) is None:  # снимок отправлен раньше, чем нашёлся ключ
            if self._cancel.wait(.1):
                raise translator.Stopped
        who = translator.painter(self._cfg)
        if who is None or job is None:
            raise translator.DrawError(NO_PAINTER, "setup")
        self._js("drawing", [r.public() for r in job.originals])
        pages = []
        for r in job.originals:
            img, (before, was) = translator.opened(r), job.before.get(r.id, (None, 0))
            cut = (parts or was) and translator.rough(who) or translator.scale_of(*img.size) < translator.ALWAYS_CUT
            pages.append(translator.Page(img, translator.opened(before) if before else None, translator.parts(img) if cut else []))
        code = translator.language(self._cfg)
        prompts = translator.worded(self._translator_prompts, code)
        prompts |= {"picture": self._with_words(prompts.get("picture", ""), prompts, self._glossary.words(self._book(), code), None, tail=False, learn=False)}
        got = translator.translate(who, pages, prompts, job.wishes, self._cancel.is_set,
                                   lambda i, n: self._js("notice", f"Модель перегружена у провайдера, пробую ещё раз ({i} из {n})…"),
                                   lambda n, total: self._js("drawn", n, total))
        failed = [d for d in got if isinstance(d, Exception)]
        if len(failed) == len(got):
            raise failed[0]
        turn, notes, count = core.Turn("assistant", translator.DONE, data={"pictures": []}), [], 0
        usage = {"in": 0, "out": 0, "cached": 0}
        for r, page, d in zip(job.originals, pages, got):
            if d in failed:
                continue
            rec = translator.keep(d.image, "перевод: " + r.label, TMP_DIR)
            self._store.put(rec)
            turn.images.append(rec)
            turn.data["pictures"].append({"id": rec.id, "from": r.id, "fits": d.fits, "parts": len(page.boxes),
                                          "finer": len(translator.parts(page.img)) if translator.rough(who) and not page.boxes else 0})
            count += d.count
            usage = {k: usage[k] + d.usage.get(k, 0) for k in usage}
            if d.missed:
                notes.append(f"Не получилось частей: {d.missed} из {len(page.boxes)}, на их месте остался оригинал. {d.why}")
        if failed:
            notes.append(f"Не получилось картинок: {len(failed)} из {len(got)}. {failed[0]}")
        price = spend._num(self._cfg.get("translator_price"))
        if price or usage["in"] or usage["out"]:
            turn.usage = usage | {"cost": round(price * count, 6) if price else None, "currency": spend.prices(self._cfg)[3], "pictures": count}
            self._ledger.add(turn.usage)
        return turn, " ".join(notes)

    def _pictures(self, turn) -> list:
        """Переводы из ответа для окна: картинка, её оригинал и что с ней можно сделать."""
        recs, out = {r.id: r for r in turn.images}, []
        for p in turn.data["pictures"]:
            rec, old = recs.get(p["id"]), self._store.get(p["from"])
            if rec:  # картинку могли удалить из папки истории руками
                out.append(rec.public() | {"from": old.public() if old else None, "finer": int(p.get("finer") or 0), "fits": bool(p.get("fits")), "pairs": p.get("pairs"),
                                           "screen": bool(old and old.screen and p.get("fits") and self._overlay.available)})
        return out

    # ------------------------------------------------------------ словарик и новеллы (glossary.py)

    def _book(self) -> str:
        """Новелла, которую сейчас переводим. Пусто: обычный перевод."""
        ident = str(self._cfg.get("translator_book") or "")
        return ident if ident != glossary.COMMON and self._glossary.has(ident) else ""

    def _with_words(self, base: str, sections: dict, rules: list, text: str | None, remember: bool = False, langs: dict | None = None, tail: bool = True,
                    learn: bool = True) -> str:
        """Инструкция вместе со словариком и новеллой. text: в нём ищем слова, остальные модели не нужны. None: текста не знаем
        (он на картинке), поэтому отправляем самые важные."""
        novel = self._glossary.book(self._book())
        return translator.with_book(base, sections, glossary.rules(glossary.among(rules, text), langs), novel, self._glossary.tail(novel["id"]) if novel and tail else (),
                                    learn=bool(learn and novel and novel["learn"]), remember=remember)

    def _talk_rules(self, turns: list) -> str:
        """Инструкция для разговора в переводчике. На какой язык переводить, решает она, поэтому словарик берём целиком, а если
        он большой, то слова из последних реплик."""
        prompts = translator.worded(self._translator_prompts, translator.language(self._cfg))
        rules, fresh = self._glossary.words(self._book(), None), [t for t in turns if t.role in ("user", "assistant")][-4:]
        text = None if len(rules) <= glossary.SHOWN_MOST or any(t.images for t in fresh) else "\n".join(t.text for t in fresh)
        return self._with_words(prompts.get("text", ""), prompts, rules, text, remember=True, langs={k: v[0] for k, v in translator.LANGS.items()}, tail=len(turns) <= 2)

    def _note_words(self, found: list, book: str, code: str = "") -> list[dict]:
        """Записать в словарик то, что модель прислала строчками «[+]» и «[*]». Имена, которые она нашла сама, нужны только новелле."""
        out, learn = [], bool(book and self._glossary.book(book)["learn"])
        for source, target, note, by in found[:30]:
            if by == glossary.FOUND and not learn:
                continue
            w = self._glossary.put(book or glossary.COMMON, source, target, note, by, glossary.language_of(target, code) if code else "")
            if w:
                out.append(w | {"book": book or glossary.COMMON})
        if out:
            self._js("glossaryChanged")
        return out

    def _still_noted(self, words: list) -> list[dict]:
        """Из записанного при этом ответе то, что в словарике ещё есть."""
        return [w for w in words if any(x["source"] == w["source"] and x["target"] == w["target"] for x in (self._glossary.book(w.get("book")) or {}).get("words", ()))]

    def glossary_state(self) -> dict:
        """Словарик для окна: общие слова, все новеллы и та, что выбрана."""
        book = self._book()
        return {"books": self._glossary.books()[1:], "active": book, "common": self._glossary.book(glossary.COMMON), "novel": self._glossary.book(book) if book else None}

    def _changed_glossary(self) -> dict:
        self._js("painter", self._painter_info())
        return self.glossary_state()

    def glossary_use(self, ident: str = "") -> dict:
        """Включить новеллу. Пусто: обычный перевод."""
        self._cfg["translator_book"] = str(ident or "") if self._glossary.has(ident) and ident != glossary.COMMON else ""
        self._save_cfg()
        return self._changed_glossary()

    def glossary_add(self, name: str) -> dict:
        """Новая новелла, сразу и включённая."""
        return self.glossary_use(self._glossary.add(str(name or "")))

    def glossary_edit(self, ident: str, data: dict) -> dict:
        data = data if isinstance(data, dict) else {}
        self._glossary.edit(ident, data.get("name"), data.get("about"), data.get("learn"))
        return self._changed_glossary()

    def glossary_drop(self, ident: str) -> dict:
        self._glossary.drop(ident)
        return self.glossary_use("")

    def glossary_forget(self, ident: str) -> dict:
        self._glossary.forget(ident)
        return self._changed_glossary()

    def word_put(self, book: str, source: str, target: str = "", note: str = "", old: str = "") -> dict:
        """Записать или исправить слово. Пустой перевод: не переводить."""
        code = translator.language(self._cfg)
        w = self._glossary.put(book or glossary.COMMON, source, target, note, glossary.ME, glossary.language_of(str(target or ""), code), old)
        if w is None:
            return {"error": "Впиши слово, как оно выглядит в оригинале." if not glossary.key(source) else "Не получилось записать слово."}
        return self._changed_glossary() | {"word": w | {"book": book or glossary.COMMON}}

    def word_remove(self, book: str, source: str) -> dict:
        self._glossary.remove(book or glossary.COMMON, source)
        return self._changed_glossary()

    def _keep_painter(self, pid: str, painter) -> None:
        """Последнюю картинку можно поправить сразу, не читая снимок заново. Больше одной не храним, и ту недолго: с большим
        экраном это 30 МБ."""
        self._painters.clear()
        self._painters[pid] = painter
        if self._painter_rest:
            self._painter_rest.cancel()
        self._painter_rest = threading.Timer(ocr.IDLE, self._painters.clear)
        self._painter_rest.daemon = True
        self._painter_rest.start()

    def pair_edit(self, pid: str, index: int, text: str) -> dict:
        """Она поправила перевод одной надписи. Снимок рисуем заново с её словами: модель для этого не нужна."""
        with self._ask_lock:
            if self._busy:
                return {"error": self._busy_text()}
            conv, turn = self._conv, next((t for t in self._conv.all_turns() for p in (t.data or {}).get("pictures") or [] if p["id"] == pid), None)
            p = next((p for p in turn.data["pictures"] if p["id"] == pid), None) if turn else None
            old = self._store.get(p["from"]) if p else None
            text = " / ".join(x.strip() for x in str(text or "").replace("\r", "").split("\n") if x.strip())
            if old is None or not p.get("pairs") or not 0 <= index < len(p["pairs"]):
                return {"error": "Этого снимка уже нет, поправить его не получится."}
            if not text:
                return {"error": "Впиши перевод."}
            pairs = [list(x) for x in p["pairs"]]
            was, pairs[index][1] = pairs[index][1], text
            try:
                painter = self._painter_again(old, pairs, self._painters.get(pid))
                rec = translator.keep(painter.result(), "перевод: " + old.label, TMP_DIR)
            except (ocr.OcrError, ocr.Stopped) as e:
                return {"error": str(e) or "Не получилось прочитать снимок."}
            except Exception as e:
                log.exception("pair edit")
                return {"error": f"Не получилось перерисовать: {e}"}
            self._store.put(rec)
            self._painters.pop(pid, None)
            self._keep_painter(rec.id, painter)
            turn.images = [rec if r.id == pid else r for r in turn.images]
            p |= {"id": rec.id, "pairs": pairs}
            turn.text = translator.pairs_text([x for q in turn.data["pictures"] for x in q.get("pairs") or []]) or translator.DONE
            if self._on_screen == pid:                    # этот перевод сейчас лежит поверх экрана: поправим и там
                self._on_screen = rec.id
                if self._overlay.visible and isinstance(self._view_watch, livesheet.LiveSheet):
                    self._view_watch.paint(painter, True)
        book = self._book()
        self._glossary.remember(book, [pairs[index][:2]])
        self._save_chat("translate")
        card = next(x for x in self._pictures(turn) if x["id"] == rec.id)
        return {"ok": True, "picture": card, "suggest": glossary.suggest(pairs[index][0], was, text)}

    def _painter_again(self, old, pairs: list, painter=None):
        """Нарисовать перевод снимка old заново, без модели. painter: художник, который его уже рисовал. Если его нет, снимок
        читается ещё раз: надо знать, где какая надпись."""
        if painter is None:
            img = translator.opened(old)
            painter = screentext.Painter(img, screentext.blocks(img, self._read_lines(old, img, lambda: False)), translator.language(self._cfg))
        left, said = list(painter.found), {}
        for a, b, *n in pairs:                            # тот же кусок ищем по словам, а из одинаковых берём с тем же номером
            same = [x for x in left if x.text == a]
            block = next((x for x in same if n and x.n == n[0]), same[0] if same else None)
            if block:
                left.remove(block)
                said[block.n] = b
        painter.again(said)
        return painter

    # ------------------------------------------------------------ быстрый перевод: поверх снимка и поверх экрана

    def screen_setup(self) -> dict:
        """«Скачать»: поставить то, что читает текст с экрана (ocr.py)."""
        if self._setup and self._setup["state"] == "load":
            return self._painter_info()
        self._setup = {"state": "load", "text": "Готовлюсь…", "done": 0, "total": 1}
        self._setup_stop.clear()

        def tell(text, done, total):
            self._setup = {"state": "load", "text": text, "done": done, "total": total}
            self._js("screenSetup", self._setup)

        def run():
            try:
                self._reader.close()  # старые библиотеки не должны быть заняты
                ocr.install(updates.interpreters()[0], tell, self._setup_stop.is_set)
                self._reader.warm()  # не хватает части Windows: лучше узнать сейчас
                self._setup = None
                log.info("ocr: installed")
                self._restart_screen_hotkey()
            except ocr.Stopped:
                self._setup = None
            except ocr.OcrError as e:
                self._setup = {"state": "error", "text": str(e), "link": e.link}
            except Exception as e:
                log.exception("ocr setup")
                self._setup = {"state": "error", "text": f"Не получилось: {e}", "link": ""}
            self._js("painter", self._painter_info())
        threading.Thread(target=run, daemon=True).start()
        return self._painter_info()

    def screen_setup_stop(self) -> dict:
        self._setup_stop.set()
        if self._setup and self._setup["state"] == "error":
            self._setup = None
        return self._painter_info()

    def _screen_problem(self) -> dict | None:
        """Что мешает перевести экран прямо сейчас."""
        if not self._overlay.available:
            return {"error": "Перевод поверх экрана работает только в Windows."}
        if not ocr.ready():
            return {"error": "Чтобы читать текст с экрана, нужно один раз скачать модуль. Открой переводчик и нажми «Скачать».", "fix": "reader"}
        if core.needs_setup(translator.speaker(self._cfg)):
            return {"error": "Чтобы переводить, сначала заполни подключение к модели: кнопка с ползунками вверху."}
        return {"error": self._busy_text()} if self._busy else None

    def screen_translate(self, what: str = "region") -> dict:
        """Кнопки «Область», «Весь экран» и «Ещё раз» (again)."""
        if what == "again" and self._sheet_off():
            return {"ok": True}
        problem = self._screen_problem()
        if problem:
            return problem
        threading.Thread(target=self._screen_flow, args=(what,), daemon=True).start()
        return {"ok": True}

    def _on_screen_hotkey(self) -> None:
        if self._picker.open:                  # нажали ещё раз, пока выбирают место: то же, что в прошлый раз
            self._picker.same()
            return
        threading.Thread(target=self._screen_flow, args=("region",), daemon=True).start()

    def _on_again_hotkey(self) -> None:
        """Одно нажатие переводит место, которое выделили в прошлый раз, следующее убирает перевод с экрана."""
        if self._picker.open:
            self._picker.same()
        elif not self._sheet_off():
            threading.Thread(target=self._screen_flow, args=("again",), daemon=True).start()

    def _sheet_off(self) -> bool:
        """Убрать перевод, который лежит на экране или ещё готовится. False: убирать нечего. Если под переводом уже другая
        страница и большая часть надписей спряталась, это тоже «нечего»: место пора переводить заново."""
        live = self._view_watch
        if self._sheet_busy and not self._cancel.is_set():
            self._cancel.set()
        elif not (isinstance(live, livesheet.LiveSheet) and self._overlay.visible and live.fits):
            return False
        self._hide_overlay()
        self._js("marksShown", False)
        return True

    def _again_rect(self) -> tuple | None:
        """Где сейчас то место, которое переводит F8. Окно сдвинули: место едет за ним. Окно закрыли или поменяли ему размер:
        место остаётся там же на экране. None: его ещё не выбирали или его экран отключили."""
        if not self._again:
            return None
        rect, hwnd, win = self._again
        if hwnd and wincapture.IS_WINDOWS and wincapture.user32.IsWindow(hwnd) and not wincapture.user32.IsIconic(hwnd):
            now = tuple(wincapture.window_rect(hwnd))
            if (now[2] - now[0], now[3] - now[1]) == (win[2] - win[0], win[3] - win[1]):
                dx, dy = now[0] - win[0], now[1] - win[1]
                rect = rect[0] + dx, rect[1] + dy, rect[2] + dx, rect[3] + dy
            self._again = rect, hwnd, now
        rects = [m["rect"] for m in wincapture.monitors()]
        if not any(wincapture.rects_overlap(rect, r) for r in rects):
            return None
        whole = min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)
        rect = max(rect[0], whole[0]), max(rect[1], whole[1]), min(rect[2], whole[2]), min(rect[3], whole[3])
        return rect if min(rect[2] - rect[0], rect[3] - rect[1]) >= picker.LEAST else None

    def _last_place(self) -> tuple | None:
        """Где сейчас то место, которое выделяли в прошлый раз: его окно могли сдвинуть или закрыть."""
        rect, hwnd, win = self._place_was
        if not hwnd or not wincapture.IS_WINDOWS:
            return rect
        if not wincapture.user32.IsWindow(hwnd) or wincapture.user32.IsIconic(hwnd):
            return None
        now = wincapture.window_rect(hwnd)
        if (now[2] - now[0], now[3] - now[1]) != (win[2] - win[0], win[3] - win[1]):
            return None
        dx, dy = now[0] - win[0], now[1] - win[1]
        return rect[0] + dx, rect[1] + dy, rect[2] + dx, rect[3] + dy

    def _screen_flow(self, what: str) -> None:
        """Выбрать место на экране и перевести его. region: выделить мышкой, screen: весь экран, где открыта программа, again: то
        же место, что в прошлый раз, сразу, ничего не спрашивая."""
        if not self._capture_lock.acquire(blocking=False):
            return
        rec = None
        try:
            if what == "again" and self._cancel.is_set():  # прошлый перевод только что убрали, не дождавшись: ему нужно мгновение
                late = time.monotonic() + 6
                while self._busy and time.monotonic() < late:
                    time.sleep(.05)
            problem = self._screen_problem()
            if problem:
                self._say_on_screen(problem["error"])
                self._js("notice", problem["error"])
                return
            self._reader.wake()  # пока она выделяет место, чтение успеет загрузиться
            rec = self._pick_screen(what)
        except Exception as e:
            log.exception("screen translation")
            self._js("notice", f"Не получилось сделать снимок экрана: {e}")
        finally:
            self._capture_lock.release()
        if rec is None:
            return
        if what == "again" and rec.id in self._laid:       # с прошлого раза там ничего не поменялось: перевод уже есть
            self._lay_ready(rec)
            return
        self._screen_ids.add(rec.id)
        if self._space == "translate" and what != "again":  # переводчик открыт: вопрос задаст само окно, и в ленте всё будет как обычно
            self._js("screenShot", rec.public())
            return
        with self._ask_lock:
            if self._busy:
                self._say_on_screen(self._busy_text())
                return
            self._spaces["translate"]["conv"].add(core.Turn("user", translator.SCREEN, [rec], data={"reply": "fast", "show": True}))
            self._busy = True
            self._cancel.clear()
            self._answer_gen += 1
            threading.Thread(target=self._lay, args=(self._answer_gen, True, what == "again"), daemon=True).start()

    def _lay_ready(self, rec) -> None:
        """Положить на экран готовый перевод снимка rec."""
        try:
            pid, pairs = self._translation_of(rec.id)
            got = self._lay_pairs(rec, pid, pairs)
        except (ocr.OcrError, ocr.Stopped) as e:
            got = {"error": str(e) or "Не получилось прочитать снимок."}
        except Exception as e:
            log.exception("ready translation")
            got = {"error": f"Что-то пошло не так: {e}. Подробности в tutor.log."}
        if got.get("error"):
            self._say_on_screen(got["error"])
            self._js("notice", got["error"])
        else:
            self._js("marksShown", "tr:screen", 0)

    def _translation_of(self, rid: str) -> tuple:
        """Последний быстрый перевод снимка: (номер картинки, надписи) или ("", [])."""
        for t in reversed(self._spaces["translate"]["conv"].all_turns()):
            for p in (t.data or {}).get("pictures") or []:
                if p["from"] == rid and p.get("pairs"):
                    return p["id"], p["pairs"]
        return "", []

    def _how(self) -> tuple:
        """Чем и как сейчас переводим: язык, модель, новелла и словарик. Поменялось что-то из этого, и прежний перевод не годится."""
        code, book = translator.language(self._cfg), self._book()
        return code, translator.speaker(self._cfg).get("model"), book, tuple(self._glossary.words(book, code))

    def _untouched(self, img):
        """Прошлый снимок этого же места, если там с тех пор ничего не поменялось и его перевод ещё годится."""
        rid = next(reversed(self._laid), None)
        old = self._store.get(rid) if rid else None
        if old is None or self._laid[rid][0] != self._how() or not self._laid[rid][2] or not self._translation_of(rid)[0]:
            return None
        if (old.w, old.h) != img.size:
            img = core.fit_image(img, translator.SIDE, translator.PIXELS)
        return old if viewwatch.untouched(translator.opened(old), img) else None

    def _said_before(self) -> dict:
        """Что на снимках уже переводили при тех же настройках: {текст: перевод}. Исправленное руками тоже здесь."""
        out, how = {}, self._how()
        for rid, (was, same, _) in self._laid.items():
            if was == how:
                out |= {text: "=" for text in same} | {p[0]: p[1] for p in self._translation_of(rid)[1]}
        return out

    def _pick_screen(self, what: str):
        """Снимок места, которое выбрали на экране, или None, если передумали."""
        target, _ = self._work_target()
        own = None if self._folded else self._own()
        with wincapture.physical_pixels():
            place = self._again_rect() if what == "again" else None
            if place and own and not wincapture.rects_overlap(wincapture.window_rect(own), place):
                own = None                         # окно репетитора в стороне: прятать его незачем
            if self._overlay.visible:
                self._hide_overlay(wait=True)
                self._js("marksShown", False)
            if own:  # окно репетитора на снимке и под рукой не нужно
                wincapture.hide_quietly(own)
                time.sleep(.3)
            try:
                rects = [m["rect"] for m in wincapture.monitors()]
                whole = place or (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))
                with self._eye.unseen(whole):
                    shot = wincapture.grab(whole)  # до затемнения: каким экран был, когда попросили
                if place:
                    rect = place
                elif what == "screen":
                    rect = wincapture.monitor_rect_of(wincapture.window_rect(target)) if target else wincapture.cursor_monitor_rect()
                else:
                    last = self._last_place()
                    then = "" if last else f"Потом это место переведёт {self._key_name('screen_again_hotkey', 'F8')}. "
                    rect = self._picker.pick(f"Выдели мышкой, что перевести. {then}{'Пробел: то же место, ' if last else ''}Enter: весь экран, Esc: отмена", last)
                    if rect is None:
                        return None
                    rect = last if rect == picker.SAME else rect
                    rect = rect or wincapture.cursor_monitor_rect()
                hwnd = wincapture.window_around(rect) if what != "screen" else None
            finally:
                if own:
                    wincapture.show_quietly(own)
            img = shot.crop((rect[0] - whole[0], rect[1] - whole[1], rect[2] - whole[0], rect[3] - whole[1]))
            title = wincapture.window_title(hwnd or target)
            rec = self._untouched(img) if place else None
            if rec is None:
                rec = translator.keep(img, "весь экран" if tuple(rect) in map(tuple, rects) else f"место в окне «{title}»" if title else "место на экране", TMP_DIR)
                self._store.put(rec)
            rec.screen, rec.hwnd, rec.title = tuple(rect), hwnd, wincapture.window_title(hwnd) if hwnd else ""
            rec.win = tuple(wincapture.window_rect(hwnd)) if hwnd else None
            if not place:
                if what != "screen" and tuple(rect) not in map(tuple, rects):
                    self._place_was = rec.screen, rec.hwnd, rec.win
                self._again = rec.screen, rec.hwnd, rec.win
                save_state(again=list(rec.screen))
                self._js("painter", self._painter_info())
            self._overlay.prepare()
            if hwnd and not self._overlay.capture_safe:
                rec.peek = self._can_peek(img, rect, hwnd)
            log.info("screen translation: %s rect=%s window=%s%s", what, rect, wincapture.window_info(hwnd), "" if self._overlay.capture_safe else f" peek={rec.peek}")
            return rec

    @staticmethod
    def _can_peek(img, rect: tuple, hwnd: int) -> bool:
        """Отдаёт ли Windows верную картинку этого окна: по ней видно, что сейчас под переводом. img: снимок этого же места."""
        try:
            got = wincapture.window_picture(hwnd)
            if not got:
                return False
            pic, (l, t) = got
            same = viewwatch.compare(viewwatch.small(img), viewwatch.small(pic.crop((rect[0] - l, rect[1] - t, rect[2] - l, rect[3] - t))))
            return same["verdict"] is None and same["changed"] < .1
        except Exception:
            log.exception("window picture")
            return False

    def _say_on_screen(self, text: str) -> None:
        """Короткая надпись у мыши: окно репетитора может быть свёрнуто, и подсказку в нём не увидят."""
        if not self._overlay.available:
            return
        with wincapture.physical_pixels():
            l, t, r, _ = wincapture.cursor_monitor_rect()
            scale = next((m["scale"] for m in wincapture.monitors() if tuple(m["rect"])[:2] == (l, t)), 1.0)
        tip = picker.hint_image(text, scale)
        self._stop_watch()
        self._overlay.show(tip, (l + r - tip.width) // 2, t + round(28 * scale), seconds=4, anim="fade")

    def _lay(self, gen: int, quiet: bool = False, again: bool = False) -> None:
        """Ответ «быстро»: текст читает сама программа, слова переводит модель, а перевод ложится на те же места снимка. Если
        место выбирали на экране, то сразу и поверх него. quiet: лента в окне ответа не ждёт. again: место то же, что в прошлый
        раз, и знакомые надписи модель второй раз не переводит."""
        conv = self._spaces["translate"]["conv"]

        def done(fn: str, *args) -> None:
            if gen == self._answer_gen:
                self._busy = False
            if not quiet:
                self._js(fn, *args)

        def failed(text: str, fix: str) -> None:
            conv.pop_last_user()
            done("onError", text, True, fix)
            if quiet:
                self._say_on_screen(text)
                self._js("notice", text)
        last = next((t for t in reversed(conv.snapshot()) if t.role == "user"), None)
        show = bool(last and (last.data or {}).get("show"))
        try:
            turn, note = self._lay_out(translator.job(conv.snapshot()), show, quiet, again)
            conv.add(turn)
            done("onDrawn", turn.id, self._pictures(turn), note, turn.usage, turn.data.get("words") or [])
            if quiet and note:
                self._js("notice", note)
        except (translator.Stopped, ocr.Stopped):
            conv.pop_last_user()
            done("onStopped")
        except core.ApiError as e:
            failed(str(e), getattr(e, "fix", "") or "")
        except ocr.OcrError as e:
            failed(str(e), "reader")
        except Exception as e:
            log.exception("quick translation")
            failed(f"Что-то пошло не так: {e}. Подробности в tutor.log.", "")
        finally:
            if gen == self._answer_gen:
                self._busy = False
        if quiet and self._space == "translate":  # переводчик открыт, а вопрос задала клавиша: лента узнаёт о нём сейчас
            self._js("screenDone", self._chat_payload())
        self._save_chat("translate")

    def _lay_out(self, job, show: bool, quiet: bool, again: bool = False) -> tuple:
        """Перевести снимки быстро: (готовый ответ, приписка к нему)."""
        if job is None:
            raise translator.DrawError("Снимка, который надо перевести, уже нет.")
        words, code, stop = translator.speaker(self._cfg), translator.language(self._cfg), self._cancel.is_set
        words["max_tokens"] = max(int(words.get("max_tokens") or 0), 8192)
        prompts, spent, noted, book = translator.worded(self._translator_prompts, code), [], [], self._book()
        rules = self._glossary.words(book, code)
        before = self._said_before() if again else {}
        if not quiet:
            self._js("drawing", [r.public() for r in job.originals])

        def ask(kind, text, pic, take):
            recs = [core.make_image_rec(pic, "строки со снимка", translator.TEXT_SIDE, translator.TEXT_PIXELS)] if pic else []
            usage: dict = {}
            system = self._with_words(prompts.get(kind, ""), prompts, rules, None if pic else text.replace(screentext.BREAK, " "), remember=bool(job.wishes))
            try:
                core.ask(words, system, [core.Turn("user", text, recs)], take, stop, usage=usage)
            finally:
                spent.append(spend.record(usage, words))
        turn, notes, pairs = core.Turn("assistant", "", data={"pictures": []}), [], []
        for r in job.originals:
            img = translator.opened(r)
            self._sheet_busy = show
            sheet = self._sheet(r) if show else None
            try:
                lines = self._read_lines(r, img, stop)
                if not any(x.text for x in lines) and not screentext.unread(lines):
                    raise translator.DrawError("Текста на этом месте не нашлось. Выдели место побольше или приблизь его.")
                if sheet:
                    sheet("Перевожу…")
                got = screentext.translate(img, lines, ask, code, r.title or "", job.wishes, sheet or (lambda painter: None), stop, rules, before)
                if stop():
                    raise translator.Stopped
                if sheet:
                    sheet(got.painter, True)
            except BaseException:
                if show:
                    self._hide_overlay()
                raise
            finally:
                self._sheet_busy = False
            if not got.pairs:
                notes.append(f"Переводить здесь нечего: всё уже на {translator.LANGS[code][1]} или это не слова.")
            if got.error or got.lost > 2:
                notes.append(f"Перевелось не всё: {got.error}" if got.error else f"Модель пропустила надписей: {got.lost}. Нажми «Ответить заново», если среди них нужные.")
            rec = translator.keep(got.painter.result(), "перевод: " + r.label, TMP_DIR)
            self._store.put(rec)
            self._keep_painter(rec.id, got.painter)
            if show:
                self._on_screen = rec.id
            turn.images.append(rec)
            turn.data["pictures"].append({"id": rec.id, "from": r.id, "fits": True, "parts": 0, "finer": 0, "pairs": [list(p) for p in got.pairs]})
            pairs += got.pairs
            noted += self._note_words(got.words, book, code)
            self._glossary.remember(book, [p[:2] for p in got.pairs])
            self._laid.pop(r.id, None)
            self._laid[r.id] = self._how(), got.same, not got.error and not got.lost
            for old in list(self._laid)[:-LAID_MOST]:
                del self._laid[old]
        if noted:
            turn.data["words"] = noted
        turn.text = translator.pairs_text(pairs) or translator.DONE
        turn.usage = spend.together(None, [u for u in spent if u])
        if turn.usage:
            turn.usage.pop("looks", None)
            self._ledger.add(turn.usage)
        return turn, " ".join(notes)

    def _read_lines(self, rec, img, stop) -> list:
        """Строки на снимке."""
        scale = 1.0
        if rec.screen:
            x, y = (rec.screen[0] + rec.screen[2]) / 2, (rec.screen[1] + rec.screen[3]) / 2
            with wincapture.physical_pixels():
                scale = next((m["scale"] for m in wincapture.monitors() if m["rect"][0] <= x < m["rect"][2] and m["rect"][1] <= y < m["rect"][3]), 1.0)
        started = time.monotonic()
        lines = self._reader.lines(img, scale, stop)
        log.info("ocr: %d lines on %dx%d in %.1f s", len(lines), img.width, img.height, time.monotonic() - started)
        return lines

    def _sheet(self, rec):
        """Прозрачный лист поверх выбранного места: перевод появляется на нём по мере готовности. Возвращает функцию: ей дают
        надпись о том, что сейчас происходит, или художника (screentext.Painter), у которого на листе прибавилось."""
        live = self._live(rec)
        live.tell("Читаю текст…")
        got = self._lay_over(rec, live)
        if got.get("error"):
            self._js("notice", got["error"])

        def change(what, final: bool = False) -> None:
            if isinstance(what, str):
                live.tell(what)
            else:
                live.paint(what, final)
            if final and self._view_watch is live and self._overlay.visible:
                self._js("marksShown", "tr:screen", 0)
        return change

    def _live(self, rec) -> livesheet.LiveSheet:
        """Лист для перевода снимка rec. На нём видны только те надписи, под которыми сейчас тот же текст, что на снимке."""
        snap, base, hwnd = tuple(rec.screen), tuple(rec.win or rec.screen), rec.hwnd
        with wincapture.physical_pixels():
            scale = next((m["scale"] for m in wincapture.monitors() if wincapture.rects_overlap(m["rect"], snap)), 1.0)

        def look():
            where = snap
            if hwnd and wincapture.IS_WINDOWS:
                if not wincapture.user32.IsWindow(hwnd) or wincapture.user32.IsIconic(hwnd):
                    return None
                now = wincapture.window_rect(hwnd)
                if (now[2] - now[0], now[3] - now[1]) != (base[2] - base[0], base[3] - base[1]):
                    return None                # размер окна поменялся: перевод сейчас уберётся сам
                where = snap[0] + now[0] - base[0], snap[1] + now[1] - base[1], snap[2] + now[0] - base[0], snap[3] + now[1] - base[1]
            if self._overlay.capture_safe or not self._overlay.visible:
                return wincapture.grab(where), True, None

            def who(x, y):
                top = wincapture.window_at(where[0] + x, where[1] + y)
                return 0 if top == own else top
            own = self._own()
            got = wincapture.window_picture(hwnd) if rec.peek else None
            if got:
                img, (l, t) = got
                return img.crop((where[0] - l, where[1] - t, where[2] - l, where[3] - t)), True, who
            return wincapture.grab(where), False, who

        def gone():
            if self._view_watch is live:
                self._view_watch = None
                self._overlay.hide()
                self._js("marksShown", False)
        live = livesheet.LiveSheet(translator.opened(rec), look, self._overlay.update, gone, lambda text: picker.hint_image(text, scale),
                                   wincapture.last_input, wincapture.physical_pixels)
        return live

    def _lay_over(self, rec, live) -> dict:
        """Положить лист live на экран, туда, откуда был снимок rec."""
        if not self._overlay.available:
            return {"error": "Поверх окна перевод показывается только в Windows."}
        spot = self._where_now(rec, "Окна, с которого был снимок, сейчас не видно", "перевод на нём уже не совпадёт")
        if isinstance(spot, str):
            return {"error": spot}
        where, follow = spot
        self._overlay.prepare()
        self._hide_overlay(wait=True)          # прошлая картинка помешала бы посмотреть на страницу
        with wincapture.physical_pixels():
            if not live.check():
                live.stop()
                return {"error": CHANGED}
        under = None if self._folded or not self._cfg.get("always_on_top", True) else self._own()
        self._overlay.show(live.picture(), where[0], where[1], rec.hwnd, follow, 0, anim="fade" if live.done else None, under=under, esc=True)
        self._view_watch = live
        live.start()
        return {"ok": True, "seconds": 0}

    def picture_parts(self, turn_id) -> dict:
        """«Чётче»: те же снимки ещё раз, но по частям. Готовое встаёт на место прежнего, а если не вышло, прежнее остаётся."""
        with self._ask_lock:
            if self._busy:
                return {"error": self._busy_text()}
            conv, t = self._conv, self._conv.get(_turn_id(turn_id))
            if t is None or not (t.data or {}).get("pictures"):
                return {"error": "Этого перевода уже нет в памяти разговора."}
            if translator.painter(self._cfg) is None:
                return {"error": NO_PAINTER}
            self._busy = True
            self._cancel.clear()
            self._answer_gen += 1
            threading.Thread(target=self._sharpen, args=(self._answer_gen, conv, t), daemon=True).start()
            return {"ok": True}

    def _sharpen(self, gen: int, conv, t) -> None:
        try:
            new, note = self._drawn(translator.job([x for x in conv.snapshot() if x.id < t.id]), True)
            t.images, t.data = new.images, new.data
            if t.usage and new.usage:  # этот ответ стоил и то и другое
                new.usage = new.usage | {k: (t.usage.get(k) or 0) + (new.usage.get(k) or 0) for k in ("in", "out", "cached", "pictures")}
                new.usage["cost"] = None if new.usage["cost"] is None else round(new.usage["cost"] + (t.usage.get("cost") or 0), 6)
            t.usage = new.usage or t.usage
            out = {"pictures": self._pictures(t), "note": note, "usage": t.usage}
        except translator.Stopped:
            out = {"stopped": True}
        except core.ApiError as e:
            out = {"error": str(e)}
        except Exception as e:
            log.exception("sharpen")
            out = {"error": f"Что-то пошло не так: {e}. Подробности в tutor.log."}
        if gen == self._answer_gen:
            self._busy = False
        self._js("onSharper", t.id, out)
        self._save_chat("translate")

    def _picture(self, pid) -> tuple:
        """Перевод и его оригинал по номеру картинки."""
        for t in self._conv.all_turns():
            for p in (t.data or {}).get("pictures") or []:
                if p["id"] == pid:
                    return self._store.get(pid), self._store.get(p["from"])
        return None, None

    def picture_show(self, pid) -> dict:
        """«Показать на экране»: перевод поверх того окна, с которого был снимок. Мышь проходит сквозь него, поэтому можно
        нажимать настоящие кнопки под переводом."""
        new, old = self._picture(pid)
        if new is None or old is None or not old.screen:
            return {"error": "Показать поверх окна можно только снимок, сделанный сейчас, пока Репетитор не закрывали."}
        pairs = next((p["pairs"] for t in self._conv.all_turns() for p in (t.data or {}).get("pictures") or [] if p["id"] == pid and p.get("pairs")), None)
        if pairs and (pid in self._painters or ocr.ready()):
            try:
                return self._lay_pairs(old, pid, pairs)
            except (ocr.OcrError, ocr.Stopped):
                log.exception("sheet again")   # прочитать снимок не вышло: покажем готовую картинку
        if not self._overlay.available:
            return {"error": "Поверх окна перевод показывается только в Windows."}
        spot = self._where_now(old, "Окна, с которого был снимок, сейчас не видно", "перевод на нём уже не совпадёт")
        if isinstance(spot, str):
            return {"error": spot}
        where, follow = spot
        self._overlay.prepare()
        watch = self._make_watch(old, tuple(old.screen), tuple(old.win or old.screen))
        if self._view_moved(watch):
            return {"error": CHANGED}
        img = translator.opened(new).resize((where[2] - where[0], where[3] - where[1]), Image.LANCZOS).convert("RGBA")
        own, under = None if self._folded else self._own(), None
        if own and self._cfg.get("always_on_top", True):
            under = own
        elif own:  # окно без «поверх всех» оказалось бы под переводом: на его месте оставляем просвет
            with wincapture.physical_pixels():
                l, t, r, b = wincapture.window_rect(own)
            img.paste((0, 0, 0, 0), (l - where[0], t - where[1], r - where[0], b - where[1]))
        self._stop_watch()
        # без сравнения вида страницы не узнать, что её прокрутили: тогда перевод уйдёт сам
        seconds = 0 if self._overlay.capture_safe else 60
        self._overlay.show(img, where[0], where[1], old.hwnd, follow, seconds, anim="fade", under=under, esc=True)
        self._keep_watch(watch, "Страница под переводом поменялась, поэтому с экрана он убран. В чате он остался.")
        return {"ok": True, "seconds": seconds}

    def _lay_pairs(self, old, pid: str, pairs: list) -> dict:
        """Готовые надписи поверх того места, с которого был снимок old."""
        painter = self._painters.get(pid)
        if painter is None:
            painter = self._painter_again(old, pairs)
            self._keep_painter(pid, painter)
        live = self._live(old)
        live.paint(painter, True)
        got = self._lay_over(old, live)
        if got.get("ok"):
            self._on_screen = pid
        return got

    def picture_open(self, pid) -> dict:
        """Открыть перевод в обычном просмотрщике картинок."""
        rec, _ = self._picture(pid)
        path = UI_DIR / rec.url if rec else None
        if path is None or not path.is_file():
            return {"error": "Этой картинки уже нет."}
        if sys.platform != "win32":
            return {"error": "Просмотрщик открывается только в Windows."}
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError as e:
            return {"error": f"Не открылось: {e.strerror or e}"}
        return {"ok": True}

    def picture_save(self, pid) -> dict:
        rec, _ = self._picture(pid)
        if rec is None or not self._window:
            return {"error": "Этой картинки уже нет."}
        ext = ".png" if rec.media_type == "image/png" else ".jpg"
        try:
            fd = getattr(webview, "FileDialog", None)
            r = self._window.create_file_dialog(fd.SAVE if fd else webview.SAVE_DIALOG, file_types=("Картинка (*.png;*.jpg)",),
                                                save_filename=time.strftime("Перевод %Y-%m-%d %H-%M") + ext)
        except Exception as e:
            log.exception("picture save")
            return {"error": f"Не открылось окно сохранения: {e}"}
        path = r if isinstance(r, str) else (r or [""])[0]
        if not path:
            return {"cancel": True}
        path = Path(path)
        try:
            if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                path = path.with_name(path.name + ext)
            if path.suffix.lower() == ext:
                path.write_bytes((UI_DIR / rec.url).read_bytes())
            else:
                translator.opened(rec).save(path, **({} if path.suffix.lower() == ".png" else {"quality": 95, "subsampling": 0}))
        except OSError as e:
            return {"error": f"Не получилось сохранить: {e.strerror or e}"}
        return {"ok": True, "name": path.name}

    # ------------------------------------------------------------ переселение на HDD (этап 4): только советы
    def mover_state(self) -> dict:
        """Последний разбор (он живёт, пока открыт Репетитор) и идёт ли новый."""
        return {"running": self._mover["running"], "last": self._mover["last"]}

    def mover_start(self) -> dict:
        if not self._cleanup_on():
            return {"error": "Уборка выключена в настройках."}
        if core.needs_setup(self._cfg):
            return {"error": "Сначала укажи модель и ключ в настройках."}
        if self._mover["running"]:
            return {"error": "Уже смотрю, подожди немного."}
        self._mover["running"] = True
        self._mover["stop"].clear()
        threading.Thread(target=self._mover_worker, daemon=True).start()
        return {"ok": True}

    def mover_stop(self) -> dict:
        self._mover["stop"].set()
        return {"ok": True}

    def _mover_worker(self) -> None:
        stop = self._mover["stop"].is_set
        progress = lambda text: self._js("moverProgress", text)
        try:
            cached = self._mover.get("data")
            if self._mover.get("reuse") and cached and time.time() - cached[0] < MOVER_REUSE_SECONDS:
                progress("Беру уже собранный список программ…")  # поменяли только тип диска
                data = copy.deepcopy(cached[1])
            else:
                data = mover.collect(progress, stop)
                self._mover["data"] = (time.time(), copy.deepcopy(data))
            self._mover["reuse"] = False
            mover.apply_kinds(data, self._cfg.get("disk_types"))
            target = str(self._cfg.get("hdd_target_dir") or "").strip() or mover.default_target(data["disks"])
            pins = self._mover_pins()
            cands = [it for it in mover.candidates(data["items"]) if mover.pin_key(it) not in pins]
            res = {"results": {}, "errors": [], "usage": {}}
            if not data["has_hdd"]:
                res["errors"].append("HDD не нашёлся: переносить некуда. Если HDD есть, но определился неверно, "
                                     "выбери у его плашки вверху «HDD» и нажми «Посмотреть программы» ещё раз. "
                                     "Если его нет в списке совсем, проверь, что у него есть буква диска.")
            elif cands and not stop():
                prompts = {k: (APP_DIR / f).read_text("utf-8") for k, f in
                           (("mover", "mover_prompt.txt"), ("mover_guard", "mover_guard_prompt.txt"))}
                cfg = self._cfg | {"_disks": [{k: d[k] for k in ("letter", "kind")} | {"free_gb": round(d["free"] / 1024 ** 3)}
                                              for d in data["disks"]], "_target": target}
                res = mover.advise(cfg, prompts, cands, progress, stop)
            spent = self._adv_spent(res.pop("usage", {}) or {})
            rows = []
            for it in data["items"]:
                r = res["results"].get(it["id"])
                pin = pins.get(mover.pin_key(it))
                if pin and it.get("media") != "HDD":
                    r = mover.pinned(it, pin)  # её отметка важнее советчика
                elif it.get("media") == "HDD":
                    r = {"verdict": "on_hdd", "method": "none", "risk": "", "reason": "Уже на HDD.", "notes": [],
                         "guard": None, "advisor_verdict": None, "freed": 0}
                elif r is None:
                    r = {"verdict": "unknown", "method": "none", "risk": "", "reason": "Не разобрано.", "notes": [],
                         "guard": None, "advisor_verdict": None, "freed": 0}
                rows.append({k: it.get(k) for k in ("id", "name", "publisher", "kind", "location", "drive", "media",
                                                     "size", "last_used", "last_src", "services", "drivers", "anticheat",
                                                     "appid")}
                            | {"last_text": mover.last_text(it), "pin_key": mover.pin_key(it)} | r)
            scope = self._reloc_scope()  # можно ли перенести со ссылкой: сам или с правами администратора
            for row in rows:
                if row.get("kind") == "program" and row.get("location") and row.get("media") != "HDD":
                    mode, why = self._reloc_place(row["location"], scope)
                else:
                    mode, why = "", ""
                row["reloc_ok"], row["reloc_admin"], row["reloc_why"] = bool(mode), mode == "admin", why
            for c in (data.get("extras") or {}).get("caches", []):
                mode, why = self._reloc_place(c.get("path") or "", scope)
                c["reloc_ok"], c["reloc_admin"], c["reloc_why"] = bool(mode), mode == "admin", why
            rows.sort(key=lambda r: (-(r["freed"] or 0), -(r["size"] or 0)))
            sent = [mover.for_model(it) for it in cands] if data["has_hdd"] else []
            last = {"disks": data["disks"], "rows": rows, "target": target, "errors": res["errors"], "spent": spent,
                    "extras": data.get("extras") or {},
                    "freed": sum(r["freed"] or 0 for r in rows), "time": time.time(), "stopped": stop(), "sent": sent}
            self._mover["last"] = last
            self._js("moverDone", last)
        except core.ApiError as e:
            self._js("moverDone", {"error": str(e)})
        except Exception as e:
            log.exception("mover")
            self._js("moverDone", {"error": f"Не получилось: {e}"})
        finally:
            self._mover["running"] = False

    def _mover_pins(self) -> dict:
        return {k: v for k, v in dict(self._cfg.get("mover_pins") or {}).items() if v in mover.PIN_VERDICTS}

    def mover_pin(self, key: str, verdict=None) -> dict:
        """Отметка пользователя у программы: нужна на SSD или можно на HDD (None снимает). Запоминается
        и сразу меняет итог в таблице, без нового разбора."""
        key = str(key or "").strip()
        if not key or len(key) > 300 or (verdict is not None and verdict not in mover.PIN_VERDICTS):
            return {"error": "Непонятная отметка."}
        pins = self._mover_pins()
        if verdict:
            pins[key] = verdict
        else:
            pins.pop(key, None)
        self._cfg["mover_pins"] = pins
        self._save_cfg()
        last = self._mover.get("last")
        if not last:
            return {"ok": True}
        for i, row in enumerate(last["rows"]):
            if row.get("pin_key") != key or row.get("media") == "HDD":
                continue
            if verdict:
                new = mover.pinned(row, verdict)
            else:
                new = row.get("before_pin") or {"verdict": "unknown", "method": "none", "risk": "", "notes": [],
                                                "reason": "Отметка снята: разбери заново, чтобы спросить советчика.",
                                                "guard": None, "advisor_verdict": None, "freed": 0}
            keep = {k: row[k] for k in ("verdict", "method", "risk", "reason", "notes", "guard", "advisor_verdict",
                                        "freed") if k in row}
            row = {k: v for k, v in row.items() if k not in ("pinned",)} | new
            if verdict and "before_pin" not in row:
                row["before_pin"] = keep
            if not verdict:
                row.pop("before_pin", None)
                row.pop("pinned", None)
            last["rows"][i] = row
        last["freed"] = sum(r.get("freed") or 0 for r in last["rows"])
        return {"ok": True, "last": last}

    def mover_disks(self) -> dict:
        """Диски и их тип сразу при открытии панели: тип можно поправить ещё до разбора."""
        cached = self._mover.get("last")
        if cached:
            return {"disks": cached["disks"]}
        try:
            data = mover.apply_kinds({"disks": mover.disks(), "items": []}, self._cfg.get("disk_types"))
        except Exception as e:
            log.exception("mover disks")
            return {"disks": [], "error": f"Не получилось узнать диски: {e}"}
        return {"disks": data["disks"]}

    def mover_disk_type(self, letter: str, kind: str) -> dict:
        """Поправить тип диска руками: SSD, HDD или auto (как определила программа)."""
        letter = str(letter or "").strip().upper()
        if not re.fullmatch(r"[A-Z]:", letter) or kind not in ("SSD", "HDD", "auto"):
            return {"error": "Непонятно, какой диск и какой тип."}
        types = {k: v for k, v in dict(self._cfg.get("disk_types") or {}).items() if v in ("SSD", "HDD")}
        if kind == "auto":
            types.pop(letter, None)
        else:
            types[letter] = kind
        self._cfg["disk_types"] = types
        self._save_cfg()
        last = self._mover.get("last")
        if last:
            mover.apply_kinds({"disks": last["disks"], "items": []}, types)
            self._mover["reuse"] = bool(self._mover.get("data"))  # следующий разбор без пересчёта программ
            return {"ok": True, "disks": last["disks"], "rerun": True}
        return {"ok": True} | self.mover_disks()

    OPEN_URIS = {"store": "ms-settings:appsfeatures", "apps": "ms-settings:appsfeatures",
                 "steam": "steam://open/games", "epic": "com.epicgames.launcher://",
                 "savelocations": "ms-settings:savelocations", "storage": "ms-settings:storagesense"}

    def mover_open(self, what: str, arg=None) -> dict:
        """Открыть нужное место: Параметры, Steam (можно сразу страницу игры), Epic. Только из списка."""
        what = str(what)
        if what == "steam_game":  # страница игры в библиотеке Steam: оттуда до «Переместить» два клика
            appid = str(arg or "")
            uri = f"steam://nav/games/details/{appid}" if appid.isdigit() and len(appid) <= 10 else ""
        else:
            uri = self.OPEN_URIS.get(what)
        if not uri:
            return {"error": "Неизвестно, что открыть."}
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
        except Exception as e:
            return {"error": f"Не открылось: {e}"}
        return {"ok": True}

    # ------------------------------------------------------------ перенос со ссылкой (этапы 5б и 5в)
    # Переносит только код, только по кнопке и после подтверждения; ИИ и агентные режимы сюда не дотягиваются.
    # Папки в Program Files: шаги с правами администратора делает relohelper.py после окна Windows (UAC).
    def _reloc(self):
        if self._relocator is None:
            self._relocator = relocate.Relocator(RELOC_PATH, elevate=relocate.Elevator(str(APP_DIR / "relohelper.py"),
                                                                                   hwnd=self._own))
        return self._relocator

    def _reloc_recover(self) -> None:
        try:
            self._reloc_notes += self._reloc().recover()
        except Exception:
            log.exception("relocate recover")

    def _reloc_scope(self):
        """Где и как можно переносить. Один на разбор: реестр (программы, службы) читается один раз."""
        known = [x for x in (safety.known_folder(g) for g in safety.KNOWN_FOLDERS.values()) if x]
        return relocate.Scope(os.environ.get("USERPROFILE", ""), str(APP_DIR), known)

    def _reloc_place(self, src: str, scope=None) -> tuple[str, str]:
        """(«direct» | «admin» | «», почему нельзя)."""
        try:
            return (scope or self._reloc_scope()).mode(src)
        except Exception as e:  # реестр или права папки не прочитались: тогда просто не переносим
            log.exception("relocate scope")
            return "", f"Не получилось проверить папку: {e}"

    def _hdd_letters(self) -> set[str]:
        last = self._mover.get("last")
        disks = last["disks"] if last else mover.apply_kinds({"disks": mover.disks(), "items": []},
                                                             self._cfg.get("disk_types"))["disks"]
        return {d["letter"] for d in disks if d.get("kind") == "HDD"}

    def _reloc_dst(self, src: str, kind: str) -> str:
        """Куда переносить: папка из настроек (или самый свободный HDD), для кэшей «Кэши» на том же диске."""
        last = self._mover.get("last") or {}
        base = str(self._cfg.get("hdd_target_dir") or "").strip() or last.get("target") or \
            mover.default_target(mover.apply_kinds({"disks": mover.disks(), "items": []}, self._cfg.get("disk_types"))["disks"])
        if not base:
            return ""
        if kind == "cache":
            base = os.path.join(os.path.splitdrive(base)[0] + os.sep, "Кэши")
        name = relocate.safe_name(os.path.basename(src.rstrip("\\/")))
        dst, n = os.path.join(base, name), 2
        while os.path.lexists(dst):
            dst, n = os.path.join(base, f"{name} ({n})"), n + 1
        return dst

    def reloc_state(self) -> dict:
        r = self._reloc()
        try:
            found, issues = r.audit()  # «снова на SSD», HDD не подключён
        except Exception:
            log.exception("relocate audit")
            found, issues = [], {}
        notes, self._reloc_notes = self._reloc_notes + found, []
        recs = r.public()
        for x in recs:
            if issues.get(x["id"]):
                x["issue"] = issues[x["id"]]
            if x["state"] == "stale":
                x["dst_exists"] = os.path.isdir(x["dst"] or "")
        return {"records": recs, "notes": notes, "busy": r.busy()}

    def reloc_plan(self, src: str, title: str = "", kind: str = "program") -> dict:
        """Проверка перед переносом: можно ли, куда, сколько места, нужны ли права администратора. Ничего не меняет."""
        block = self._clean_block()
        if block:
            return {"error": block}
        src = str(src or "").strip()
        kind = "cache" if kind == "cache" else "program"
        mode, why = self._reloc_place(src)
        if not mode:
            return {"error": why}
        dst = self._reloc_dst(src, kind)
        if not dst:
            return {"error": "HDD не нашёлся: переносить некуда."}
        if mover.drive_of(dst) not in self._hdd_letters():
            return {"error": f"Папка для переноса ({dst}) не на HDD. Поправь её в настройках или тип диска."}
        chk = self._reloc().check(src, dst)
        stale = [x["dst"] for x in self._reloc().records if x["state"] == "stale" and relocate.norm(x["src"]) == relocate.norm(src)
                 and os.path.isdir(x["dst"])]
        return chk | {"src": src, "dst": dst, "title": title or os.path.basename(src), "kind": kind,
                      "admin": mode == "admin", "stale": stale}

    def reloc_start(self, src: str, dst: str, title: str = "", kind: str = "program") -> dict:
        block = self._clean_block()
        if block:
            return {"error": block}
        mode, why = self._reloc_place(str(src or ""))
        if not mode:
            return {"error": why}
        if mover.drive_of(str(dst or "")) not in self._hdd_letters():
            return {"error": "Папка для переноса не на HDD."}
        try:
            rec = self._reloc().start(str(src), str(dst), str(title or ""), "cache" if kind == "cache" else "program",
                                      admin=mode == "admin")
        except relocate.RelocError as e:
            return {"error": str(e)}
        threading.Thread(target=self._reloc_job, args=("run", rec["id"]), daemon=True).start()
        return {"ok": True, "id": rec["id"]}

    def _reloc_progress(self, rid: str):
        return lambda step, done, total, files: self._js("relocProgress", rid,
                                                         {"step": step, "done": done, "total": total, "files": files})

    def _reloc_job(self, what: str, rid: str) -> None:
        r = self._reloc()
        progress = self._reloc_progress(rid)
        try:
            if what == "run":
                r.run(rid, progress)
            elif what == "confirm":
                r.confirm(rid, progress)
            elif what == "return":
                r.give_back(rid, progress)
            elif what == "fix":
                r.fix(rid, progress)
        except (relocate.RelocError, OSError) as e:
            log.exception("relocate %s", what)
            rec = r.get(rid)
            self._js("relocDone", rid, (next((x for x in r.public() if x["id"] == rid), {}) if rec else {})
                     | {"error_now": str(e)})
            return
        self._js("relocDone", rid, next((x for x in r.public() if x["id"] == rid), {}))

    def reloc_stop(self) -> dict:
        self._reloc().stop.set()
        return {"ok": True}

    def reloc_confirm(self, rid: str) -> dict:
        """«Работает»: старая копия на SSD удаляется насовсем (копия на HDD сверена и работает)."""
        block = self._clean_block()
        if block:
            return {"error": block}
        rec = self._reloc().get(str(rid))
        if not rec or rec["state"] != "linked":
            return {"error": "Этот перенос сейчас нельзя подтвердить."}
        threading.Thread(target=self._reloc_job, args=("confirm", rec["id"]), daemon=True).start()
        return {"ok": True}

    def reloc_rollback(self, rid: str) -> dict:
        """«Не работает, верни как было». Работает и при выключенной уборке (это откат), но не при «Проведи мышкой»."""
        if self._mouse_running:
            return {"error": "Пока работает «Проведи мышкой», уборка ничего не удаляет и не переносит."}
        rid = str(rid)
        try:
            self._reloc().rollback(rid, self._reloc_progress(rid))
        except (relocate.RelocError, OSError) as e:
            rec = next((x for x in self._reloc().public() if x["id"] == rid), {})
            self._js("relocDone", rid, rec | {"error_now": str(e)})
            return {"error": str(e), "record": rec}
        rec = next((x for x in self._reloc().public() if x["id"] == rid), {})
        self._js("relocDone", rid, rec)
        return {"ok": True, "record": rec}

    def reloc_return(self, rid: str) -> dict:
        """«Вернуть на SSD»: обратный перенос со сверкой."""
        block = self._clean_block()
        if block:
            return {"error": block}
        rec = self._reloc().get(str(rid))
        if not rec or rec["state"] != "done":
            return {"error": "Эту программу сейчас нельзя вернуть."}
        if self._reloc().busy():
            return {"error": "Уже идёт другой перенос, дождись его."}
        threading.Thread(target=self._reloc_job, args=("return", rec["id"]), daemon=True).start()
        return {"ok": True}

    def reloc_fix(self, rid: str) -> dict:
        """«Починить»: доделать шаг, оставшийся после сбоя (в Program Files с окном прав администратора).
        Как и откат, работает при выключенной уборке, но не при «Проведи мышкой»."""
        if self._mouse_running:
            return {"error": "Пока работает «Проведи мышкой», уборка ничего не удаляет и не переносит."}
        rec = self._reloc().get(str(rid))
        if not rec or not rec.get("fix"):
            return {"error": "Здесь нечего чинить."}
        if self._reloc().busy():
            return {"error": "Уже идёт другой перенос, дождись его."}
        threading.Thread(target=self._reloc_job, args=("fix", rec["id"]), daemon=True).start()
        return {"ok": True}

    def reloc_forget(self, rid: str) -> dict:
        return {"ok": self._reloc().forget(str(rid)), "records": self._reloc().public()}

    def mover_folder_props(self, key: str) -> dict:
        """Свойства папки пользователя сразу на вкладке «Расположение»: там Windows сама переносит папку
        на другой диск вместе с содержимым. Сам Репетитор ничего не переносит."""
        last = self._mover.get("last") or {}
        folder = next((f for f in (last.get("extras") or {}).get("folders", []) if f.get("key") == key), None)
        if not folder:
            return {"error": "Неизвестная папка."}
        if sys.platform != "win32":
            return {"error": "Это бывает только в Windows."}
        try:
            import ctypes
            page = "Расположение" if (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x19 else "Location"
            ctypes.windll.ole32.CoInitializeEx(None, 2)  # окну свойств нужен COM в этом потоке
            sh = ctypes.windll.shell32
            sh.SHObjectProperties.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p]
            if not sh.SHObjectProperties(None, 2, folder["path"], page):  # 2: SHOP_FILEPATH
                os.startfile(folder["path"], "properties")  # type: ignore[call-arg]
        except Exception as e:
            log.exception("folder props")
            return {"error": f"Не открылось: {e}"}
        return {"ok": True}

    def shell_menu(self, on=None) -> dict:
        """Пункт «Спросить Репетитора: что это?» в меню правой кнопки: узнать, добавить, убрать."""
        if on is not None:
            err = shellmenu.install(APP_DIR) if on else shellmenu.remove()
            if err:
                return {"error": err, "on": shellmenu.installed()}
        return {"on": shellmenu.installed(), "windows": shellmenu.IS_WINDOWS}

    def adv_speak(self, text: str) -> dict:
        problem = self._voice_problem(listen=False)
        if problem:
            return {"error": problem}
        v = self._voice
        with self._ask_lock:
            if self._busy or self._listening:
                return {"error": "Дождись конца ответа или записи, чтобы включить озвучку."}
            v.stop_speaking()
            epoch = self._activate_teacher_voice(None)
            if epoch is None or (not v.can_speak() and not v.loading()):
                return {"error": "Голос пока не готов."}
            feeder = speech_text.SpeechFeeder("full")
            sentences = feeder.feed(str(text or "")[:3000]) + feeder.finish()
            if v.can_speak():
                for s in sentences:
                    v.say(s)
            else:
                self._queue_teacher_voice(v, epoch, sentences, manual=True)
            return {"ok": True}

    # ------------------------------------------------------------ Свайпалка (этап 2 уборки; порядок показа: её этап 2)
    def _swipe(self, mode: str = "") -> "swipe.Swiper":
        """Открытая Свайпалка. mode: перейти к фото (photo) или к файлам (file)."""
        if mode and mode != self._swipe_mode:
            old = self._swipers.get(self._swipe_mode)
            if old:
                old.pause()  # разбор прошлой папки больше не нужен
            self._swipe_mode = mode
        mode = self._swipe_mode
        if mode not in self._swipers:
            opts = {"media_port": safe_port, "notify": self._js}  # ход разбора «мусора» и готовый порядок
            self._swipers[mode] = (swipe_files.FileSwiper(SWIPE_DIR, TMP_DIR / "swipe", self._clean(), **opts) if mode == "file"
                                   else swipe.Swiper(swipe.Progress(SWIPE_DIR), TMP_DIR / "swipe", **opts))
        return self._swipers[mode]

    def _swipe_files_cfg(self, what: str, value: str = "") -> str:
        """Порядок (order) и что делать с папками внутри (dirs) у Свайпалки для файлов. value: запомнить новое."""
        allowed, key = {"order": swipe_files.ORDERS, "dirs": swipe_files.DIRS}[what], "swipe_files_" + what
        now = self._cfg.get(key) if self._cfg.get(key) in allowed else allowed[0]
        if value in allowed and value != now:
            self._cfg[key] = now = value
            self._save_cfg()
        return now

    def _swipe_order_cfg(self, order: str) -> str:
        if self._swipe_mode == "file":
            return self._swipe_files_cfg("order", order)
        order = order if order in swipe.ORDERS else "name"
        if self._cfg.get("swipe_order") != order:
            self._cfg["swipe_order"] = order
            self._save_cfg()
        return order

    def swipe_pick(self) -> dict:
        block = self._clean_block()
        if block:
            return {"error": block}
        r = self.clean_pick("folder")
        if r.get("error"):
            return r
        return {"folder": (r.get("paths") or [""])[0]}

    def swipe_places(self, dirs: str = "") -> dict:
        """Кнопки быстрого выбора у Свайпалки для файлов: «Загрузки», «Рабочий стол», «Документы»."""
        block = self._clean_block()
        if block:
            return {"error": block}
        try:
            return {"places": swipe_files.places(SWIPE_DIR, self._clean(), self._swipe_files_cfg("dirs", str(dirs or "")))}
        except Exception:
            log.exception("swipe_places")
            return {"places": []}  # останется «Другая папка…»

    def swipe_open(self, folder: str, subfolders=False, order: str = "", mode: str = "photo") -> dict:
        """Открыть папку. У фото subfolders: брать ли из подпапок; у файлов: whole, inside или no (swipe_files.DIRS)."""
        block = self._clean_block()
        if block:
            return {"error": block}
        try:
            files = mode == "file"
            sw = self._swipe("file" if files else "photo")
            if files:
                r = sw.open(str(folder or ""), self._swipe_files_cfg("dirs", str(subfolders)), self._swipe_order_cfg(str(order or "")))
                return r if r.get("error") else r | {"counts": sw.counts(), "emoji": {k: v[0] for k, v in swipe_files.KINDS.items()}}
            r = sw.open(str(folder or ""), bool(subfolders), self._swipe_order_cfg(str(order or self._cfg.get("swipe_order") or "name")))
        except Exception as e:
            log.exception("swipe_open")
            return {"error": f"Папка не открылась: {e}"}
        if not r.get("error"):
            if bool(subfolders) != bool(self._cfg.get("swipe_subfolders", False)):
                self._cfg["swipe_subfolders"] = bool(subfolders)
                self._save_cfg()
            r["counts"] = self._swipe().counts()
        return r

    def swipe_view(self, iid: str) -> dict:
        return self._swipe().view(iid)

    def swipe_order(self, order: str) -> dict:
        """Порядок показа: по имени, «сначала мусор», по месяцам, сначала большие. Мусор ищется здесь же,
        на компьютере, без ИИ: ход приходит событием swipeAnalyze, готовый порядок событием swipeOrdered."""
        sw = self._swipe()
        if not sw.folder:
            return {"error": "Папка не открыта."}
        return sw.set_order(self._swipe_order_cfg(str(order or "")))

    def swipe_sound(self, on: bool) -> dict:
        """Видео в Свайпалке со звуком или без: запоминается, следующие видео идут так же."""
        on = bool(on)
        if bool(self._cfg.get("swipe_sound", False)) != on:
            self._cfg["swipe_sound"] = on
            self._save_cfg()
        return {"ok": True, "sound": on}

    def swipe_reveal(self, iid: str) -> dict:
        """«Показать в папке»: файл в Проводнике."""
        path = self._swipe("file").path(iid)
        return self.clean_reveal(path) if path else {"error": "Нет такого файла."}

    def swipe_launch(self, iid: str) -> dict:
        """«Открыть»: как двойной щелчок. Программы, установщики и скрипты отсюда не запускаются."""
        sw = self._swipe("file")
        path = sw.path(iid)
        if not path or not swipe_files.can_open(os.path.basename(path), sw.items[int(iid)]["kind"]):
            return {"error": "Такое Репетитор сам не открывает: можно показать в папке."}
        if not os.path.exists(path):
            return {"error": "Файла уже нет на этом месте."}
        if sys.platform != "win32":
            return {"error": "Это бывает только в Windows."}
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError as e:
            return {"error": f"Не открылось: {e.strerror or e}"}
        return {"ok": True}

    def swipe_mark(self, iid: str, mark: str) -> dict:
        return self._swipe().mark(iid, mark)

    def swipe_finish(self, ids: list) -> dict:
        """Итог: помеченное «удалить» проверяет модуль безопасности, дальше обычное подтверждение."""
        paths = self._swipe().paths(ids)
        if not paths:
            return {"error": "Ничего не помечено на удаление."}
        return self.clean_check(paths)

    def swipe_done(self, paths: list) -> dict:
        sw = self._swipe()
        sw.finished([str(x) for x in (paths or [])])
        return {"ok": True, "items": sw.items, "counts": sw.counts()} | sw.payload()  # порядок с новыми id

    def _clean_due(self) -> dict | None:
        """Что в карантине дольше, чем просили ждать: окно спросит «ничего не сломалось?»."""
        if not self._cleanup_on():
            return None
        try:
            due = self._clean().due(self._q_days())
        except Exception:
            log.exception("clean due")
            return None
        if not due:
            return None
        return {"count": len(due), "size": sum(x.get("size", 0) for x in due), "ids": [x["id"] for x in due],
                "days": self._q_days()}

    def _clean_watch(self) -> None:
        """Раз в шесть часов: не пора ли напомнить про карантин (окно бывает открыто сутками)."""
        self._ui_ready.wait(120)
        while True:
            time.sleep(6 * 3600)
            due = self._clean_due()
            if due:
                self._js("cleanDue", due)

    # ------------------------------------------------------------ Помодоро (отсчёт и фразы в pomodoro.py)
    def pomo_do(self, action: str) -> dict:
        """Кнопки таймера: start, toggle, next, more, stop (look: просто узнать, что сейчас).
        Возвращает, что теперь показывать."""
        return self._pomo.act(str(action))

    def pomo_set(self, data: dict) -> dict:
        """Минуты и галочки из панели таймера сохраняются сразу."""
        with self._config_lock:
            self._cfg.update(pomodoro.merged(self._cfg, data))
            self._save_cfg()
            return self._pomo.set_options(self._cfg)

    def _on_pomodoro(self, event: str, state: dict) -> None:
        """Время вышло (или компьютер спал): показать в окне, позвонить, мигнуть и сказать вслух."""
        if event == "soon":  # до звонка меньше минуты: голос успеет проснуться
            if state["opts"]["voice"] and self._voice and self._speech_mode() != "off":
                self._voice.wake("speak")
            return
        rang = event in ("focus_end", "break_end")
        role = core.review_mode(self._cfg.get("review_mode"))
        text = self._pomo_text = self._pomo_phrase(state) if rang else ""
        # пока она диктует вопрос, не звеним: звонок попал бы в микрофон
        sound = rang and state["opts"]["sound"] and not self._listening
        folded = self._folded
        if folded:  # окна нет: звенит и отвечает сам значок
            self._eye.timer(state)
            if rang:
                self._eye.ring(state, text)
            elif event == "slept":
                self._eye.say("Компьютер спал, поэтому таймер на паузе.", (("toggle", "Продолжить"),), 15)
            if sound:
                chime.play(event == "break_end", self._theme() == "sis")
        self._js("pomodoro", state, {"kind": event, "text": text, "sound": sound and not folded})
        if not rang:
            return
        try:
            if not folded:
                winframe.flash(self._own())
        except Exception:
            log.exception("flash")
        if state["opts"]["voice"]:
            threading.Thread(target=self._pomo_say, args=(text, role, 1.6 if sound else 0), daemon=True,
                             name="pomodoro-voice").start()

    def _pomo_phrase(self, state: dict) -> str:
        role = core.review_mode(self._cfg.get("review_mode"))
        return pomodoro.phrase(state, pomodoro.speaker(role, bool(self._cfg.get("friendly"))))

    def _pomo_say(self, text: str, role: str | None, delay: float) -> None:
        """Фраза таймера голосом того, кто сейчас отвечает. Ответ и запись вопроса не перебивает."""
        time.sleep(delay)  # сначала звонок
        v = self._voice
        with self._ask_lock:
            # голоса ждёт готовый ответ: хватит звонка, а то он пропал бы
            if self._speech_mode() == "off" or self._busy or self._listening or v.speaking or self._voice_waits:
                return
            epoch = self._activate_teacher_voice(role)
            v.wake("speak")
        end = time.monotonic() + 20  # голос может ещё загружаться
        while epoch is not None and time.monotonic() < end:
            with self._config_lock:
                if epoch != self._voice_epoch or self._busy or self._listening or self._cfg.get("voice_muted"):
                    return
                if v.can_speak():
                    feeder = speech_text.SpeechFeeder("full")
                    for s in feeder.feed(text) + feeder.finish():
                        v.say(s)
                    return
                if not v.loading():
                    return
            time.sleep(0.2)

    # ------------------------------------------------------------ чему учит репетитор
    def _load_prompts(self) -> None:
        """Подсказки для нейросети под выбранную программу (Illustrator, Photoshop, 1С или свободный режим)."""
        prog = core.PROGRAMS[core.program_of(self._cfg)]

        def read(name: str) -> str:
            path = APP_DIR / name if name else None
            return path.read_text("utf-8") if path and path.is_file() else ""

        self._prompt = read(prog["prompt"])
        self._voice_prompt = read(prog["voice_prompt"])
        self._friend_prompt = read(prog["friend_prompt"])
        self._gender_prompt = read(core.GENDER_PROMPT)
        self._review_common = read(core.REVIEW_COMMON)
        self._review_subject = read(prog["review_subject"])
        self._review_roles = {mode: read(name) for mode, name in core.REVIEW_ROLE_FILES.items()}
        self._chat_roles = core.split_sections(read(prog.get("roles", "")))[1]
        self._journal_prompts = core.split_sections(read("journal_prompt.txt"))[1]
        # разговор о файле одинаков при любой программе: свободный режим и правила такого разговора
        free = core.PROGRAMS["free"]
        self._file_prompts = {"prompt": read(free["prompt"]).rstrip() + "\n\n" + read("file_chat_prompt.txt").strip(),
                              "voice": read(free["voice_prompt"]), "friend": read(free["friend_prompt"]),
                              "roles": core.split_sections(read(free["roles"]))[1]}
        self._translator_prompts = core.split_sections(read("translator_prompt.txt"))[1]

    def _actions(self, space: str = "chat") -> tuple:
        return () if space in ("file", "translate") else core.PROGRAMS[core.program_of(self._cfg)]["actions"]

    def _rates(self) -> bool:
        """Оценивает ли кнопка со звёздочками работу. В свободном режиме она только выбирает роль."""
        return bool(core.PROGRAMS[core.program_of(self._cfg)].get("rate", True))

    def _default_question(self) -> str:
        """Вопрос, если отправили только снимок. Свой текст из config.json важнее."""
        q = str(self._cfg.get("default_question") or "").strip()
        if not q or q == core.DEFAULTS["default_question"]:
            q = core.PROGRAMS[core.program_of(self._cfg)]["question"]
        return q

    def _system_prompt(self, mode: str, review: str | None = None, extra: list | None = None, about_file: bool = False) -> str:
        own = self._file_prompts if about_file else {
            "prompt": self._prompt, "voice": self._voice_prompt, "friend": self._friend_prompt, "roles": self._chat_roles}
        prompt, rates = own["prompt"], self._rates() and not about_file
        try:  # в инструкции про пошаговый показ называем ту клавишу, что стоит в настройках
            key = core.parse_hotkey(self._cfg.get("hotkey", "F9"))[2]
            if key and key != "F9":
                prompt = prompt.replace("F9", key)
        except ValueError:
            pass
        review = core.review_mode(review)
        parts = [prompt.rstrip()]
        about = core.gender_block(self._gender_prompt, self._gender(review))
        if about:  # один блок «О себе»: мужской, женский род или без рода
            parts.append(about)
        if mode in ("short", "detail"):
            if own["voice"].strip():  # одна строка о длине устной части, у роли и у «подробно» своя
                # длина «при полной оценке» нужна только там, где роли оценивают работу
                parts.append(core.voice_block(own["voice"], review if rates else None, detail=mode == "detail"))
        else:
            parts.append(core.NO_SPEAK)
        if self._warm(review) and own["friend"].strip():
            parts.append(own["friend"].strip())
        if review:  # роль в конце: тон и подача, остальные правила от неё не меняются
            if not rates:  # свободный режим и разговор о файле: роль это стиль общения, оценки работы нет
                block = core.chat_role_block(own["roles"], review)
            else:
                block = core.review_block(self._review_common, self._review_subject, self._review_roles.get(review, ""))
            if block:
                parts.append(block)
        parts += [b for b in (extra or []) if b]  # журнал оценок и «Мой прогресс»
        return "\n\n".join(parts)

    def _warm(self, review=None) -> bool:
        """Тёплый режим: включён и не стоит строгий учитель (ему ласка и строка про время не нужны)."""
        return bool(self._cfg.get("friendly")) and core.review_mode(review) != "strict"

    def _gender(self, review=None) -> str:
        """Как репетитор говорит о себе. «Авто» берёт род диктора Silero, если голос работает."""
        v = self._voice
        ready = v is None or v.status().get("state") not in ("missing", "error")
        return core.gender_of(voice_presets.for_teacher(self._cfg, review), voice_ready=ready)

    def _answer(self, gen: int | None = None) -> None:
        buf: list[str] = []
        last = [time.monotonic()]
        cfg = dict(self._cfg)
        if self._space == "translate":  # у переводчика своя модель, а перевод страницы длиннее обычного ответа
            cfg = translator.speaker(self._cfg)
            cfg["max_tokens"] = max(int(cfg.get("max_tokens") or 0), 8192)
        summary, shown, summary_at = "", "", 0.0
        summary_limit = 16_000
        mode, feeder = "off", None
        v = self._voice
        voice_epoch, deferred_speech = None, []
        self._reset_voice_plan()
        # ответ ложится в тот разговор, где задан вопрос (обычный или журнал оценок)
        space = self._space
        conv = self._spaces[space]["conv"]
        images, looks = conv.last_images(), []  # второй взгляд на пометки: чьи они и во что он обошёлся
        watcher = self._eye_on(cfg, images, gen, looks) if images and space != "translate" else None

        def speak(sentences: list[str]) -> None:
            with self._config_lock:
                if self._cancel.is_set() or voice_epoch != self._voice_epoch:
                    return
                if not v.can_speak():
                    if v.loading():
                        deferred_speech.extend(sentences)
                    return
                for s in deferred_speech + sentences:
                    if s.strip():
                        with self._sync_lock:
                            self._voice_plan.append(s.strip())
                        v.say(s)
                deferred_speech.clear()

        def on_delta(d: str) -> None:
            buf.append(d)
            if feeder:
                speak(feeder.feed(d))
            if watcher:
                watcher.feed(d)
            now = time.monotonic()
            if now - last[0] > 0.06:
                self._js("onChunk", "".join(buf))
                buf.clear()
                last[0] = now

        def push_summary(force=False) -> None:
            nonlocal shown, summary_at
            if (summary.strip() and shown != summary and mine() and not self._cancel.is_set()
                    and self._cfg.get("show_reasoning", True)
                    and (force or time.monotonic() - summary_at >= 0.15)):
                shown, summary_at = summary, time.monotonic()
                self._js("onReasoning", summary)

        def add_summary(delta: str) -> None:
            nonlocal summary
            if self._cfg.get("show_reasoning", True):
                summary += delta[:max(0, summary_limit - len(summary))]
                push_summary()

        def mine() -> bool:
            return gen is None or gen == self._answer_gen

        def done(fn: str, *args) -> None:
            if mine():
                self._busy = False  # раньше, чем интерфейс узнает о конце: он может сразу задать новый вопрос
            self._js(fn, *args)

        try:
            def on_retry(i: int, n: int) -> None:
                self._js("notice", f"Модель перегружена у провайдера, пробую ещё раз ({i} из {n})…")

            turns = conv.snapshot()
            last_user = next((t for t in reversed(turns) if t.role == "user"), None)
            review = core.review_mode(last_user.review) if last_user else None
            if (v and cfg.get("voice_enabled", True) and not cfg.get("voice_muted") and space != "translate"
                    and cfg.get("voice_reply", "short") in ("short", "detail", "full")):
                voice_epoch = self._activate_teacher_voice(review)
                if voice_epoch is not None:
                    mode = self._speech_mode()
                if mode != "off":
                    v.wake("speak")  # проснётся, пока модель думает
                feeder = speech_text.SpeechFeeder(mode) if mode != "off" else None
            start = filechat.start_of(turns)  # разговор о файле: досье и лист с картинками модель видит всегда
            system = (self._talk_rules(turns) if space == "translate"
                      else self._system_prompt(mode, review, self._space_blocks(last_user), about_file=bool(start)))
            # снимок последней оценки виден и после других снимков: «было и стало», «почему второе?»
            # (только для рисунков: старые кадровые документы 1С лишний раз не отправляем;
            # к «Моему прогрессу» нужные снимки уже приложены)
            pin = ({r.id for r in start.images} if start
                   else core.pinned_images(turns) if review and core.program_of(self._cfg) in ("illustrator", "photoshop", "unity")
                   and not getattr(last_user, "kind", "") else None)
            if space == "translate":  # одному переводу заметки и время ни к чему, а картинки нужны поменьше
                turns = translator.for_words(turns, int(cfg.get("keep_images_in_last_turns", 2)))
            elif space != "journal":  # проверить исходный вопрос до добавления строки о времени
                turns = core.with_chat_memory(turns, cfg)
            if "unity" in self._actions(space):  # что уже сделано по кнопке и что сейчас в проекте
                turns = unityhands.with_glance(unityhands.with_deeds(turns), self._unity_glance(next((r.hwnd for r in images if r.hwnd), None)) if space == "chat" else "")
            if self._warm(review) and space != "translate":  # тёплому режиму полезно знать, сколько прошло времени
                turns = core.with_time_note(turns)
            usage: dict = {}

            def ask(said):
                return core.ask(cfg, system, said, on_delta, self._cancel.is_set, on_retry, pin=pin, usage=usage,
                                on_reasoning=add_summary if cfg.get("show_reasoning", True) else None)
            blind = f"{cfg.get('base_url')} {cfg.get('model')}"  # модель, которая уже отказалась от картинок
            meta = self._spaces[space]["meta"]
            if start and meta.get("blind") == blind:
                turns = filechat.without_pictures(turns)
            try:
                text, truncated = ask(turns)
            except core.ApiError as e:
                fewer = filechat.without_pictures(turns)
                if not start or not core.sees_no_pictures(e) or all(a is b for a, b in zip(turns, fewer)):
                    raise
                log.info("file chat without pictures: %s", e)
                text, truncated = ask(fewer)
                meta["blind"] = blind
                self._js("notice", "Эта модель не принимает картинки, поэтому отвечаю только по списку и текстам.")
            push_summary(force=True)
            spent = spend.record(usage, cfg)
            self._ledger.add(spent)
            if buf:
                self._js("onChunk", "".join(buf))
            stopped = self._cancel.is_set()
            if feeder and not stopped:
                speak(feeder.finish())
            if not text.strip():
                conv.pop_last_user()
                if stopped:
                    done("onStopped")
                else:
                    msg = ("Модель исчерпала лимит до начала ответа. Попробуй короткий вопрос в новом чате "
                           "или выбери другую модель."
                           if truncated else "Провайдер не прислал текст ответа. Попробуй отправить короткий вопрос без картинки "
                           "в новом чате. Если и он пустой, проверь подключение или выбери другую модель.")
                    done("onError", msg, True)
                self._save_chat(space)
                return
            if deferred_speech and not stopped:
                self._queue_teacher_voice(v, voice_epoch, deferred_speech, track=True)
            if watcher and not stopped:
                watcher.finish(text)
            data = {}
            if space == "translate":  # строчки для словарика в ответе не нужны
                clean, found = glossary.take(text)
                noted = self._note_words(found, self._book()) if found and not stopped else []
                text = clean if clean.strip() else "Готово." if noted else text
                if noted:
                    data["words"] = noted
                if not stopped and last_user and translator.material(last_user.text):
                    self._glossary.remember(self._book(), [(last_user.text[-600:], text[-600:])])
            looking = bool(watcher and not stopped and watcher.busy)
            marks = watcher.marks() if watcher else None  # пометки, поправленные к этой минуте
            said = core.Turn("assistant", text, review=review, usage=spend.together(spent, looks), data=(data | ({"marks": marks} if marks else {})) or None)
            turn = conv.add(said)
            keys: list[str] = []
            steps: list[str] = []
            html = core.render_reply(aim.put(text, marks), images, keys, actions=self._actions(space), next_out=steps,
                                     files=self._file_block(start))
            self._next_step = steps[-1] if steps and not stopped else None
            self._next_turn = turn if self._next_step else None
            note = ""
            if stopped:
                note = "Ответ остановлен."
            elif truncated:
                note = "Ответ обрезан: модели не хватило лимита. Увеличь max_tokens в config.json."
            # в журнале полоска над лентой узнаёт, сколько теперь оценок
            extra = {"journal": self._journal_brief()} if space == "journal" else {}
            if looking:
                extra["looking"] = True
            if data.get("words"):
                extra["words"] = data["words"]
            done("onDone", html, note, turn, said.usage, *([extra] if extra else []))
            self._save_chat(space)
            if (str(self._cfg.get("answer_check") or "") == "always" and not stopped and not truncated
                    and conv is self._conv and space != "translate"):
                self.recheck(turn, auto=True)  # «проверять каждый ответ»: подстраховщик смотрит сам
            # в пошаговом показе линия к следующему шагу прорисовывается, в остальных ответах
            # пометки просто плавно проявляются: номера не приходится ждать
            anim = "draw" if steps else "fade"
            if looking:
                try:
                    self._marks_settled(watcher, conv, said, images, spent, looks, anim)
                except Exception:  # ответ уже в чате: из-за пометок его не теряем
                    log.exception("second look")
                    self._js("marksSettled", turn, [], None, True)
            elif not stopped:
                self._marks_on_screen(keys, anim)
        except core.ApiError as e:
            conv.pop_last_user()
            done("onError", str(e), True)
            self._save_chat(space)
        except Exception as e:
            log.exception("answer")
            conv.pop_last_user()
            done("onError", f"Что-то пошло не так: {e}. Подробности в tutor.log.", True)
            self._save_chat(space)
        finally:
            if mine():
                self._busy = False

    # ---------------------------------------------------------------- снимки

    def _capture_mode(self) -> str:
        return "screen" if self._cfg.get("capture") == "screen" else "window"

    def _capture(self, target, popup=None):
        """Снимок окна программы (или всего экрана с ним). Репетитор прячется без потери фокуса
        у программы: если в ней открыто меню, оно так и останется открытым."""
        with self._capture_lock, wincapture.physical_pixels():
            mode = self._capture_mode()
            rect, label, is_window = wincapture.capture_plan(target, mode, popup)
            log.info("capture mode=%s label=%s rect=%s target=%s popup=%s dpi=%s", mode, label, rect,
                     wincapture.window_info(target), wincapture.window_info(popup), wincapture.dpi_awareness())
            if self._overlay.visible:  # свои пометки на снимок не нужны
                self._hide_overlay(wait=True)
                self._js("marksShown", False)
            own = self._own()
            hide = bool(own) and not self._folded and wincapture.rects_overlap(wincapture.window_rect(own), rect)
            if hide:  # прячем себя, чтобы не попасть на снимок
                wincapture.hide_quietly(own)
                time.sleep(0.3)
            try:
                with self._eye.unseen(rect):
                    img = wincapture.grab(rect)
            finally:
                if hide:
                    wincapture.show_quietly(own)
            rec = self._take(img, label)
            rec.screen = tuple(rect)
            rec.hwnd = target if target and is_window else None
            rec.title = wincapture.window_title(rec.hwnd) if rec.hwnd else ""
            if rec.hwnd:  # где было окно целиком: снимок мог обрезаться краем экрана
                rec.win = tuple(wincapture.window_rect(rec.hwnd))
            log.info("capture saved: screen=%s win=%s hwnd=%s", rec.screen, rec.win, rec.hwnd)
            return rec

    def _work_target(self) -> tuple:
        """(окно программы, всплывшее над ним окно вроде диалога экспорта)."""
        fg = wincapture.foreground_window()
        last = self._watcher.last if self._watcher else None
        hwnd = wincapture.work_window(fg, last)
        popup = fg if fg and hwnd and fg != hwnd and wincapture.root_window(fg) == hwnd else None
        return hwnd, popup

    def _work_window(self):
        return self._work_target()[0]

    def _on_hotkey(self) -> None:
        threading.Thread(target=self._hotkey_worker, daemon=True).start()

    def _hotkey_worker(self) -> None:
        if self._capture_lock.locked():
            return
        try:
            step = None if self._busy else self._next_step
            rec = self._capture(*self._work_target())
            own = self._own()
            if wincapture.ensure_on_screen(own, self._window_size()):
                log.warning("window was off screen, moved to the cursor")
            if step:  # пошаговый показ: фокус не трогаем, чтобы меню в программе осталось открытым
                self._js("nextShot", rec.public(), step)
                return
            if self._folded:
                self._open_window()
            else:
                wincapture.focus_window(own)
            self._js("addAttachment", rec.public())
            self.voice_soon()  # сейчас будет вопрос
            if self._cfg.get("auto_send"):
                self._js("sendNow")
        except Exception as e:
            log.exception("hotkey capture")
            if self._folded:
                self._open_window()  # иначе о неудаче никто не узнает
            self._js("notice", f"Не получилось сделать снимок: {e}")

    # ---------------------------------------------------------------- голос

    def _activate_teacher_voice(self, review, *, refresh=False):
        """Подменяет только настройки движка. Общий выбранный голос и config.json не меняются."""
        with self._config_lock:
            self._voice_epoch += 1
            if self._voice:
                cfg = voice_presets.for_teacher(self._cfg, review)
                old = getattr(self, "_runtime_voice_fields", voice_presets.values(self._cfg))
                fields = voice_presets.values(cfg)
                if refresh or fields != old:
                    try:
                        self._voice.apply(cfg)
                    except Exception:
                        log.exception("activate teacher voice")
                        self._js("notice", "Не получилось переключить голос учителя.")
                        return None
                self._runtime_voice_fields = fields
            self._voice_review = review
            return self._voice_epoch

    def _queue_teacher_voice(self, v, epoch, sentences, *, track=False, manual=False):
        """Не задерживает вывод текста, пока грузится назначенная модель голоса."""
        pending = [s.strip() for s in sentences if s.strip()]
        v.wake("speak")

        def play():
            self._voice_waits += 1
            try:
                wait()
            finally:
                self._voice_waits -= 1

        def wait():
            end = time.monotonic() + 120
            while time.monotonic() < end:
                with self._config_lock:
                    if (epoch != self._voice_epoch or self._listening
                            or (not manual and (self._cancel.is_set() or self._cfg.get("voice_muted")))):
                        return
                    if v.can_speak():
                        if track:
                            with self._sync_lock:
                                self._voice_plan.extend(pending)
                        for s in pending:
                            v.say(s)
                        return
                    if not v.loading():
                        break
                time.sleep(0.1)
            self._js("notice", "Голос не загрузился. Ответ остался в чате; его можно озвучить ещё раз.")
        threading.Thread(target=play, daemon=True, name="teacher-voice-ready").start()

    def _voice_problem(self, listen: bool) -> str:
        v = self._voice
        if v is None or not self._cfg.get("voice_enabled", True):
            return "Голос выключен. Включить можно в настройках (кнопка с ползунками)."
        st = v.status()
        if st["state"] == "missing":
            return "Голосовая часть не установлена: закрой репетитор и запусти install_voice.bat."
        if listen and not st.get("can_listen"):
            v.wake("listen")
            return "Распознавание речи не загрузилось: " + (str(st.get("stt") or st.get("note") or "") or "причина в tutor.log") + ". Пробую ещё раз."
        return ""

    def _on_voice_hotkey(self) -> None:
        threading.Thread(target=self._listen_flow, daemon=True).start()

    def _listen_flow(self) -> None:
        if self._listening:  # повторное нажатие заканчивает вопрос
            self._listen_stop.set()
            return
        if not self._listen_lock.acquire(blocking=False):
            return
        try:
            if self._folded:
                self._open_window()  # что идёт запись, видно только в окне
            problem = self._voice_problem(listen=True)
            if problem:
                self._js("notice", problem)
                return
            v = self._voice
            with self._config_lock:
                self._voice_epoch += 1
                was_speaking = v.speaking
                v.stop_speaking()
            if was_speaking:
                time.sleep(0.15)  # чтобы хвост ответа не попал в микрофон
            self._listen_stop.clear()
            self._listening = True
            self._js("voiceState", "listening")
            text = ""
            try:
                audio = v.record(self._listen_stop)
                if audio is not None:
                    self._js("voiceState", "recognizing")
                    text = v.transcribe(audio)
            finally:
                self._listening = False
                self._js("voiceState", "idle")
            if not text:
                self._js("notice", "Не получилось разобрать слова. Попробуй ещё раз, чуть громче или ближе к микрофону.")
                return
            self._js("voiceQuestion", text, [],
                     bool(self._cfg.get("voice_auto_send", True)))
        except Exception as e:
            log.exception("listen")
            self._js("notice", f"Микрофон: {e}")
        finally:
            self._listen_lock.release()

    def _on_voice_status(self, status: dict) -> None:
        self._js("setVoice", status)

    def _reset_voice_plan(self) -> None:
        """Новый ответ или повтор вслух: прошлые фразы больше не ждём."""
        with self._sync_lock:
            self._voice_plan, self._voice_heard = [], 0
            if self._marks_sync:
                self._marks_sync = False
                self._overlay.release_all()

    def _on_speaking(self, value: bool) -> None:
        self._js("speaking", bool(value))
        if not value:  # голос замолчал: пометки, которые его ждали, появляются по очереди
            with self._sync_lock:
                if self._marks_sync:
                    self._marks_sync = False
                    self._overlay.release_all()

    def _on_sentence(self, text: str) -> None:
        """Фраза устной части вот-вот зазвучит: пункты, которые она называет, появляются на экране."""
        text = (text or "").strip()
        with self._sync_lock:
            plan = self._voice_plan
            try:
                j = plan.index(text, self._voice_heard)
            except ValueError:
                return
            said = plan[self._voice_heard:j + 1]  # фразы, которые не смогли прозвучать, тоже считаем
            self._voice_heard = j + 1
            if self._marks_sync:
                nums = sorted({n for s in said for n in speech_text.ordinals(s)})
                if nums:
                    self._overlay.release(nums)

    def _voice_holds(self, live) -> set:
        """Номера пунктов, которые голос назовёт позже: живые пометки этих пунктов его подождут.
        Зовётся под self._sync_lock."""
        v = self._voice
        if live is None or v is None or not getattr(v, "speaking", False):
            return set()
        said = {n for s in self._voice_plan[:self._voice_heard] for n in speech_text.ordinals(s)}
        later = {n for s in self._voice_plan[self._voice_heard:] for n in speech_text.ordinals(s)}
        return (later - said) & live.numbers

    def _auto_pick_voice(self) -> None:
        """Если в папке voices одна модель (и один индекс), выбираем их сами."""
        if self._cfg.get("voice_presets_managed"):
            return
        try:
            files = voice.list_voice_files()
        except Exception:
            return
        changed = False
        if not self._cfg.get("rvc_model") and len(files["models"]) == 1:
            self._cfg["rvc_model"] = files["models"][0]
            changed = True
        if self._cfg.get("rvc_model") and not self._cfg.get("rvc_index") and len(files["indexes"]) == 1:
            self._cfg["rvc_index"] = files["indexes"][0]
            changed = True
        if changed:
            self._cfg = voice_presets.sync(self._cfg)
            self._save_cfg()

    # ---------------------------------------------------------------- горячие клавиши

    def _register(self, key: str, default: str, callback, hk_id: int):
        """Возвращает (поток, текст ошибки)."""
        if not wincapture.IS_WINDOWS:
            return None, "Горячие клавиши работают только в Windows. Пользуйся кнопками."
        try:
            mods, vk, shown = core.parse_hotkey(self._cfg.get(key) or default)
        except ValueError as e:
            return None, f"Клавиша не настроена: {e}."
        t = wincapture.HotkeyThread(mods, vk, callback, hk_id)
        t.start()
        t.ready.wait(2)
        if not t.ok:
            return None, f"Сочетание {shown} уже занято другой программой. Выбери другое в настройках."
        log.info("hotkey %s registered (%s)", shown, key)
        return t, ""

    def _start_hotkey(self) -> None:
        self._hotkey, self._hotkey_error = self._register("hotkey", "F9", self._on_hotkey, 1)

    def _start_screen_hotkey(self) -> None:
        """Клавиши экранного перевода. Пока читать текст нечем, их не занимаем."""
        self._screen_hotkey, self._screen_hotkey_error = None, ""
        self._again_hotkey, self._again_hotkey_error = None, ""
        if ocr.ready():
            self._screen_hotkey, self._screen_hotkey_error = self._register("screen_hotkey", "Shift+F9", self._on_screen_hotkey, 3)
            self._again_hotkey, self._again_hotkey_error = self._register("screen_again_hotkey", "F8", self._on_again_hotkey, 4)

    def _restart_screen_hotkey(self) -> None:
        self._stop_thread(self._screen_hotkey)
        self._stop_thread(self._again_hotkey)
        self._start_screen_hotkey()

    def _start_voice_hotkey(self) -> None:
        self._voice_hotkey, self._voice_hotkey_error = None, ""
        if self._cfg.get("voice_enabled", True):
            self._voice_hotkey, self._voice_hotkey_error = self._register(
                "voice_hotkey", "F10", self._on_voice_hotkey, 2)

    @staticmethod
    def _stop_thread(t) -> None:
        if t:
            t.stop()
            t.join(1)

    def _restart_hotkey(self, push: bool = True) -> None:
        self._stop_thread(self._hotkey)
        self._hotkey = None
        self._start_hotkey()
        if push:
            self._js("setInfo", self._info())

    def _restart_voice_hotkey(self, push: bool = True) -> None:
        self._stop_thread(self._voice_hotkey)
        self._voice_hotkey = None
        self._start_voice_hotkey()
        if push:
            self._js("setInfo", self._info())

    # ---------------------------------------------------------------- жизненный цикл окна

    def _own(self):
        return self._own_hwnd or wincapture.find_own_window(TITLE)

    def _window_size(self) -> tuple[int, int]:
        return int(self._cfg.get("width", 480)), int(self._cfg.get("height", 800))

    def _before_show(self, window) -> None:
        """Ставит окно на место, пока его ещё не видно (вызывается в потоке окна)."""
        if not wincapture.IS_WINDOWS:
            return
        try:
            try:
                self._own_hwnd = int(window.native.Handle.ToInt64())
            except Exception:
                self._own_hwnd = wincapture.find_own_window(TITLE)
            wincapture.place_window(self._own_hwnd, load_window_state(), self._window_size())
        except Exception:
            log.exception("place window")
        if self._frame_custom:
            winframe.prepare(self._own_hwnd)
        self._apply_chrome()
        try:
            # pywebview сам перекрашивает заголовок, когда меняются настройки Windows;
            # наш обработчик подписан позже и возвращает цвета темы
            from Microsoft.Win32 import SystemEvents
            SystemEvents.UserPreferenceChanged += lambda sender, args: self._apply_chrome()
        except Exception:
            log.debug("no SystemEvents hook", exc_info=True)

    def theme_chrome(self, name: str) -> bool:
        """Заголовок окна под тему, в том числе пока тема только примеряется в настройках."""
        if name not in THEMES:
            return False
        self._chrome_theme = name
        if wincapture.IS_WINDOWS and name != self._icon_theme:
            self._icon_theme = name
            self._set_icon(name)
        return self._apply_chrome()

    def _apply_chrome(self) -> bool:
        if not wincapture.IS_WINDOWS:
            return False
        try:
            name = self._chrome_theme or self._cfg.get("theme", "classic")
            dark, caption, text, border = THEME_CHROME.get(name, THEME_CHROME["classic"])
            return wincapture.set_title_bar(self._own(), dark, caption, text, border)
        except Exception:
            log.exception("title bar")
            return False

    # ------------------------------------------------------------ своя шапка окна
    # Окно без системной рамки (window_frame: custom): шапка нарисована в интерфейсе,
    # её кнопки и края окна вызывают эти методы.

    def win_drag(self) -> dict:
        """Потянули за шапку. Развёрнутое окно сначала возвращается к прежнему размеру."""
        hwnd = self._own()
        if not self._frame_custom or not hwnd or not winframe.IS_WINDOWS:
            return {"ok": False, "max": self._maxed}
        if not winframe.button_down():
            return {"ok": False, "max": self._maxed}
        if self._maxed and winframe.good_rect(self._normal_rect):
            rect = winframe.drag_out_rect(self._normal_rect, winframe.window_rect(hwnd), winframe.cursor())
            winframe.set_rect(hwnd, rect)
            winframe.set_round(hwnd, True)
            self._maxed = False
        self._start_frame_drag(hwnd, None)
        return {"ok": True, "max": self._maxed}

    def win_resize(self, edge: str) -> dict:
        hwnd = self._own()
        if not self._frame_custom or self._maxed or not hwnd or winframe.hit_code(edge) in (None, winframe.HTCAPTION):
            return {"ok": False}
        self._start_frame_drag(hwnd, str(edge).lower())
        return {"ok": True}

    def _start_frame_drag(self, hwnd: int, edge: str | None) -> None:
        """Двигать окно (edge=None) или менять размер. За шапку его тянет сама Windows, а если её цикл перемещения почему-то
        не начался, окно поедет за мышью из запасного потока. За край окно без системной рамки она не тянет никогда, поэтому
        там ждать её нечего: размер меняем сами и сразу."""
        start = (winframe.cursor(), winframe.window_rect(hwnd))
        if not edge:
            self._on_ui(lambda: winframe.begin(hwnd))

        def fallback():
            try:
                how = winframe.follow_if_needed(hwnd, edge, *start, wait=0 if edge else .3)
                if how == "by hand" and not edge:
                    log.warning("window drag: Windows did not take over, moved by hand")
            except Exception:
                log.exception("frame drag fallback")
        threading.Thread(target=fallback, daemon=True).start()

    def win_min(self) -> bool:
        try:
            self._window.minimize()
        except Exception:
            log.exception("minimize")
        return True

    def win_max(self) -> dict:
        """Развернуть на весь экран (без панели задач) или вернуть как было."""
        hwnd = self._own()
        if not hwnd or not winframe.IS_WINDOWS or winframe.is_minimized(hwnd):
            return {"max": self._maxed}
        try:
            if self._maxed:
                if winframe.good_rect(self._normal_rect):
                    winframe.set_rect(hwnd, self._normal_rect)
                winframe.set_round(hwnd, True)
                self._maxed = False
            else:
                self._normal_rect = winframe.window_rect(hwnd)
                winframe.set_rect(hwnd, winframe.work_area(hwnd))
                winframe.set_round(hwnd, False)
                self._maxed = True
        except Exception:
            log.exception("maximize")
        return {"max": self._maxed}

    def win_close(self) -> bool:
        try:
            self._window.destroy()  # как крестик: сначала запомнится место окна
        except Exception:
            log.exception("close")
        return True

    # ------------------------------------------------------------ значок вместо окна (как он себя ведёт, в eye.py, рисунок в eye_art.py)

    def _theme(self) -> str:
        name = self._chrome_theme or self._cfg.get("theme", "classic")
        return name if name in THEMES else "classic"

    def eye_fold(self, logo: dict | None = None) -> bool:
        """Щелчок по логотипу в шапке: окно прячется, остаётся значок. logo: где логотип на странице, {x, y, size}
        в пикселях экрана от её угла. Значок появится ровно на нём и перелетит на своё место."""
        with self._fold_lock:
            if self._folded or self._mouse_running:
                return self._folded
            near = start = None
            try:
                with wincapture.physical_pixels():
                    left, top, right, bottom = winframe.client_rect(self._own())
                near = (left + right) / 2, (top + bottom) / 2
                start = left + float(logo["x"]), top + float(logo["y"]), clamp_logo(logo["size"])
            except Exception:
                log.debug("eye start", exc_info=True)
            if not self._show_eye(near, start):
                return False
            self._folded = True
            self._window.hide()
            self._page_rests(True)
        return True

    def _page_rests(self, rests: bool) -> None:
        """Окно спрятано: страница отдаёт память, которая ей пока не нужна. Окно открыли: забирает обратно."""
        def go():
            page = getattr(getattr(getattr(self._window, "native", None), "browser", None), "webview", None)
            if page is not None:
                level = type(page.CoreWebView2.MemoryUsageTargetLevel)
                page.CoreWebView2.MemoryUsageTargetLevel = level.Low if rests else level.Normal
        self._on_ui(go)

    def _start_folded(self) -> None:
        """Запустились вместе с Windows: окно создано спрятанным, показываем значок. Если он не появился,
        открываем окно, иначе программы не было бы видно совсем."""
        if self._show_eye():
            self._pomo.start()  # помидор, который шёл до перезапуска, продолжается, даже если страница ещё грузится
        else:
            self._open_window()

    def _show_eye(self, near=None, start=None) -> bool:
        state = self._pomo.state()
        if not self._eye.show(self._theme(), state, near, start):
            log.warning("the eye did not appear")
            return False
        if state["status"] == "ring":  # звонок ещё ждёт ответа: кнопки нужны и значку
            self._eye.ring(state, self._pomo_text or self._pomo_phrase(state))
        elif not read_state().get("hint"):  # в самый первый раз значок рассказывает, что с ним делать
            save_state(hint=True)
            self._eye.say("Я здесь. Щёлкни, и откроется окно. А ещё меня можно перетащить, куда удобно.",
                          (("ok", "Понятно"),), 20)
        return True

    def _open_window(self) -> None:
        """Показать окно и вывести его вперёд. Значок, если был, прячется."""
        with self._fold_lock:
            folded, self._folded = self._folded, False
            try:
                if self._window:
                    if folded:
                        self._page_rests(False)
                    if not folded or winframe.is_minimized(self._own()):
                        self._window.restore()
                    self._window.show()
                if folded and self._frame_custom and not self._maxed:
                    # окно, созданное спрятанным, pywebview проводит через прозрачность, и стиль рамки теряется
                    winframe.prepare(self._own())
                wincapture.focus_window(self._own())
            except Exception:
                log.exception("open window")
            self._eye.hide()
        self._wake_voice()

    def _wake_voice(self) -> None:
        """Запустились значком, и вот окно открыли: голос, который просили держать наготове, пора загрузить."""
        with self._fold_lock:
            asleep, self._voice_asleep = self._voice_asleep, False
            if asleep and self._voice:
                self._voice.start()

    def _eye_action(self, name: str) -> None:
        """Нажали на значок, на кнопку в его облачке или выбрали пункт меню."""
        try:
            if name == "open":
                self._open_window()
            elif name == "quit":
                self.win_close()
            elif name == "moved":
                save_state(eye=[round(v) for v in self._eye.mind.home])
            else:
                state = self._pomo.act(name)
                self._eye.timer(state)
                self._js("pomodoro", state)
        except Exception:
            log.exception("eye action %s", name)

    def autostart(self, on=None) -> dict:
        """Запуск вместе с Windows: узнать, включить, выключить."""
        err = ""
        if on is not None:
            err = autostart.enable(APP_DIR) if on else autostart.disable(APP_DIR)
        return autostart.state(APP_DIR) | ({"error": err} if err else {})

    def _on_ui(self, fn) -> None:
        """Выполнить в потоке окна: только там Windows разрешает отпустить мышь у страницы.
        Отсюда нельзя звать self._js: окно ждало бы само себя."""
        def safe():
            try:
                fn()
            except Exception:
                log.exception("ui call")
        form = getattr(self._window, "native", None)
        if form is not None:
            try:
                from System import Action
                form.BeginInvoke(Action(safe))
                return
            except Exception:
                log.debug("BeginInvoke failed", exc_info=True)
        safe()

    def _set_icon(self, theme: str) -> None:
        """Значок окна и кнопки на панели задач в цветах темы."""
        path = icon_path(theme)
        form = getattr(self._window, "native", None)
        if form is None or not path:
            return

        def go():
            from System.Drawing import Icon
            form.Icon = Icon(str(path))
        self._on_ui(go)

    def _check_on_screen(self) -> None:
        """Запасная проверка после показа: окно не должно остаться за краем экранов."""
        try:
            self._window.events.shown.wait(20)
            time.sleep(0.5)
            if wincapture.ensure_on_screen(self._own(), self._window_size()):
                log.warning("window was off screen after start, moved to the cursor")
        except Exception:
            log.exception("check on screen")

    def _on_start(self) -> None:
        try:
            log.info("dpi awareness of the process: %s", wincapture.dpi_awareness())
            if self._folded:
                self._start_folded()
            if wincapture.IS_WINDOWS:
                threading.Thread(target=self._check_on_screen, daemon=True).start()
            self._start_hotkey()
            self._start_screen_hotkey()
            if wincapture.IS_WINDOWS:
                self._watcher = wincapture.ForegroundWatcher()
                self._watcher.start()
            self._auto_pick_voice()
            self._voice = voicehost.VoiceHost(self._cfg, on_status=self._on_voice_status,
                                              on_speaking=self._on_speaking, on_sentence=self._on_sentence)
            self._start_voice_hotkey()
            with self._fold_lock:
                if not self._voice_asleep:
                    self._voice.start()
            if self._cfg.get("update_check", True):
                threading.Thread(target=self._update_loop, daemon=True).start()
            threading.Thread(target=self._clean_watch, daemon=True).start()
            threading.Thread(target=self._reloc_recover, daemon=True).start()
        except Exception:
            log.exception("start")
        finally:
            self._started.set()

    def _on_closing(self) -> None:
        self._eye.hide()
        self._save_chat()
        self._pomo.close()
        try:  # свёрнутое и развёрнутое окно не запоминаем, остаётся прошлое место
            rect = wincapture.window_normal_rect(self._own())
            if self._maxed:  # развёрнуто своей кнопкой: запоминаем, где окно было до этого
                rect = self._normal_rect if winframe.good_rect(self._normal_rect) else None
            if rect:
                save_state(rect=list(rect))
        except Exception:
            log.exception("save window state")

    def _on_closed(self) -> None:
        self._unity_leaving = True
        self._unity_stop.set()
        end = time.monotonic() + 5  # помощник в Unity успеет остановить игру, которую запустил
        while self._unity_now and time.monotonic() < end:
            time.sleep(0.05)
        for sw in self._swipers.values():
            sw.close()
        self._setup_stop.set()
        self._picker.cancel()
        for t in (self._hotkey, self._voice_hotkey, self._screen_hotkey, self._again_hotkey):
            if t:
                t.stop()
        if self._watcher:
            self._watcher.stop()
        self._listen_stop.set()
        if self._voice:
            self._voice.close()
        self._reader.close()
        shutil.rmtree(TMP_DIR, ignore_errors=True)


BG_MAX = 2000  # сторона картинки за чатом: хватает на окно во весь экран при масштабе 200%


def import_chat_bg(src: Path) -> dict:
    """Копия картинки в ui/bg под именем по содержимому: chat-<хэш>.jpg (или .png, если есть прозрачность)."""
    import hashlib
    import io
    from PIL import Image, ImageOps
    try:
        with Image.open(src) as im:
            im.load()
            im = ImageOps.exif_transpose(im)
            alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
            im = im.convert("RGBA" if alpha else "RGB")
    except Exception as e:  # не картинка, битый файл или слишком огромная
        log.info("chat bg: %s: %s", src, e)
        return {"error": f"Это не картинка, которую я умею открыть: {src.name}."}
    if max(im.size) > BG_MAX:
        im.thumbnail((BG_MAX, BG_MAX), Image.LANCZOS)
    buf = io.BytesIO()
    if alpha:
        im.save(buf, "PNG", optimize=True)
    else:
        im.save(buf, "JPEG", quality=92, optimize=True)
    data = buf.getvalue()
    name = f"chat-{hashlib.sha1(data).hexdigest()[:12]}.{'png' if alpha else 'jpg'}"
    try:
        BG_DIR.mkdir(parents=True, exist_ok=True)
        (BG_DIR / name).write_bytes(data)
    except OSError as e:
        log.exception("chat bg write")
        return {"error": f"Не получилось сохранить картинку: {e}"}
    return {"url": f"bg/{name}", "w": im.width, "h": im.height}


def clean_chat_bg(keep: str) -> None:
    """В ui/bg лежат только наши копии картинок; оставляем ту, что в настройках."""
    if not BG_DIR.is_dir():
        return
    for p in BG_DIR.glob("chat-*"):
        if f"bg/{p.name}" != keep and BG_RE.fullmatch(f"bg/{p.name}"):
            try:
                p.unlink()
            except OSError:
                pass


def icon_path(theme: str) -> Path | None:
    """Значок в цветах темы (icons/<тема>.ico), запасной: классический."""
    for name in (theme, "classic"):
        p = APP_DIR / "icons" / f"{name}.ico"
        if p.exists():
            return p
    return None


def set_app_id() -> None:
    """Своя «карточка» на панели задач: значок репетитора, а не Python, и не в одной куче
    с другими программами на Python."""
    if not wincapture.IS_WINDOWS:
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FleshAndLore.Repetitor")
    except Exception:
        log.debug("app id", exc_info=True)


def _turn_id(value) -> int | None:
    """Номер реплики из окна. Мусор не превращаем в 0: «всё начиная с 0» стёрло бы весь разговор."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def read_state() -> dict:
    """state.json: где стояло окно (rect), где значок (eye), показана ли подсказка про него (hint).
    Старую запись (x, y от pywebview) не читаем: из-за путаницы pywebview с масштабом окно по
    ней могло оказаться за краем мониторов."""
    try:
        st = json.loads(STATE_PATH.read_text("utf-8")) if STATE_PATH.exists() else {}
        return st if isinstance(st, dict) and st.get("v") == 2 else {}
    except Exception:
        log.exception("read window state")
        return {}


_state_lock = threading.Lock()


def save_state(**part) -> None:
    """Дописать в state.json, остальное в нём не трогая."""
    with _state_lock:
        try:
            STATE_PATH.write_text(json.dumps(read_state() | part | {"v": 2}), "utf-8")
        except OSError:
            log.exception("save window state")


def load_again() -> tuple | None:
    """Какое место на экране переводит F8: его выделяли до перезапуска. Окна с тех пор другие, поэтому помним только место."""
    r = read_state().get("again")
    if isinstance(r, list) and len(r) == 4 and all(type(v) is int for v in r) and min(r[2] - r[0], r[3] - r[1]) >= picker.LEAST:
        return tuple(r), None, None
    return None


def load_window_state() -> tuple | None:
    """Где окно стояло в прошлый раз, в пикселях экрана Windows."""
    r = read_state().get("rect")
    if (isinstance(r, list) and len(r) == 4 and all(type(v) is int for v in r)
            and r[2] - r[0] >= 100 and r[3] - r[1] >= 100):
        return tuple(r)
    return None


def load_eye_place() -> tuple | None:
    """Куда она поставила значок."""
    p = read_state().get("eye")
    return tuple(p) if isinstance(p, list) and len(p) == 2 and all(type(v) is int for v in p) else None


def clamp_logo(size) -> float:
    return max(16.0, min(400.0, float(size)))


# Порты, которые Chromium (а с ним окно WebView2) не открывает никогда, страница тогда
# показывает ERR_UNSAFE_PORT. Сам pywebview берёт случайный порт от 1023 до 65535 и может
# попасть на такой (6697, порт IRC, однажды так и попался). Список из net/base/port_util.cc.
UNSAFE_PORTS = frozenset({
    1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79, 87, 95, 101, 102, 103,
    104, 109, 110, 111, 113, 115, 117, 119, 123, 135, 137, 139, 143, 161, 179, 389, 427, 465, 512, 513,
    514, 515, 526, 530, 531, 532, 540, 548, 554, 556, 563, 587, 601, 636, 989, 990, 993, 995, 1719, 1720,
    1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080,
})
SAFE_PORTS = range(49152, 65536)  # верхний диапазон: опасных портов в нём нет вовсе


def safe_port(bind=None) -> int | None:
    """Свободный порт для страницы окна, который браузер точно откроет. Сначала просим порт
    у системы (она даёт из верхнего диапазона), потом пробуем случайные оттуда же; занятые
    и запрещённые (в том числе зарезервированные Hyper-V) пропускаем. None: пусть выбирает
    pywebview, как раньше."""
    def try_bind(port: int) -> int | None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                return None
            return sock.getsockname()[1]
    bind = bind or try_bind
    for port in [0] + random.sample(SAFE_PORTS, 40):
        got = bind(port)
        if got and got > 1024 and got not in UNSAFE_PORTS:
            return got
    return None


def initial_geometry(cfg: dict) -> tuple:
    """Что сказать pywebview при создании окна. Настоящее место окно получает перед
    показом (Api._before_show), а это запасной вариант: угол основного монитора
    виден при любом масштабе. Без x и y WinForms сам двигал бы окно к центру."""
    return 100, 100, int(cfg.get("width", 480)), int(cfg.get("height", 800))


def ask_args(argv: list[str]) -> list[str] | None:
    """tutor.py --ask путь [путь…]: запуск из меню правой кнопки или «Отправить»."""
    if "--ask" not in argv:
        return None
    return [a for a in argv[argv.index("--ask") + 1:] if a.strip()]


EYE_ARG = "--eye"  # запуск вместе с Windows (autostart.py): сразу значком, без окна
AUTOPLAY_ARG = "--autoplay-policy=no-user-gesture-required"


def allow_autoplay() -> None:
    """Видео в Свайпалке должно сразу играть со звуком, если он включён: иначе WebView2 ждёт щелчка по самому видео."""
    cur = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
    if "--autoplay-policy" not in cur:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (cur + " " + AUTOPLAY_ARG).strip()


def main() -> None:
    ask = ask_args(sys.argv[1:])
    as_eye = ask is None and EYE_ARG in sys.argv[1:]
    allow_autoplay()
    lock = instance.Lock(APP_DIR / "instance.lock")
    deadline = time.monotonic() + 20
    while not lock.acquire():  # Репетитор уже открыт: передаём ему пути (или просто просим показаться)
        if as_eye:
            return  # автозапуску показывать нечего: программа уже работает
        if instance.hand_over(APP_DIR, {"ask": ask} if ask else {"show": True}, wait=2):
            return
        if time.monotonic() > deadline:  # открыт, но молчит; а если он как раз закрывался, замок уже свободен
            fatal_box("Репетитор уже запущен, но не отвечает. Закрой его в диспетчере задач и открой снова.")
            return
    shutil.rmtree(TMP_DIR, ignore_errors=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    api = Api()
    clean_chat_bg(api._chat_bg())  # копии картинок, которые так и не сохранили
    api._pending_ask = list(ask or [])[:15]
    server = instance.Server(APP_DIR, api._ipc)
    set_app_id()
    x, y, w, h = initial_geometry(api._cfg)
    theme = api._cfg.get("theme") if api._cfg.get("theme") in THEMES else "classic"
    # своя шапка вместо белой системной; в config.json "window_frame": "system" вернёт обычную рамку
    api._frame_custom = wincapture.IS_WINDOWS and api._cfg.get("window_frame") != "system"
    api._icon_theme = theme
    # значком: окно создаётся спрятанным, а модели голоса подождут, чтобы не тормозить включение компьютера
    api._folded = as_eye and api._eye.available
    api._voice_asleep = api._folded and api._pomo.state()["status"] == "idle"
    window = webview.create_window(
        TITLE, url="ui/index.html", js_api=api, width=w, height=h, x=x, y=y,
        min_size=(380, 520), on_top=bool(api._cfg.get("always_on_top", True)),
        frameless=api._frame_custom, easy_drag=False, shadow=True, hidden=api._folded,
        background_color=WINDOW_BG.get(theme, WINDOW_BG["classic"]), text_select=True)
    api._window = window
    window.events.before_show += api._before_show
    window.events.closing += api._on_closing
    window.events.closed += api._on_closed
    log.info("start, config: %s", CONFIG_PATH)
    icon = icon_path(theme)
    port = safe_port()
    log.info("page port: %s", port or "pywebview chooses")
    webview.start(api._on_start, debug=bool(api._cfg.get("debug", False)), icon=str(icon) if icon else None,
                  http_port=port)
    server.close()
    logging.shutdown()
    os._exit(0)  # фоновые потоки голоса не должны держать процесс после закрытия окна


if __name__ == "__main__":
    if IMPORT_ERROR:
        log.error("import failed:\n%s", IMPORT_ERROR)
        fatal_box("Не хватает библиотек для запуска.\n\nЗапусти run.bat: он сам всё доустановит.\n\n"
                  + IMPORT_ERROR.strip().splitlines()[-1])
        sys.exit(1)
    try:
        main()
    except Exception:
        log.exception("fatal")
        fatal_box("Репетитор не запустился.\n\n" + traceback.format_exc(limit=2)
                  + "\nПодробности в файле tutor.log.")
        sys.exit(1)
