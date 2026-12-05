"""Репетитор: окно-помощник для Illustrator и любых других программ.

Горячая клавиша делает снимок активного окна, ты пишешь вопрос, а модель
отвечает текстом, схемами и пометками прямо на твоём скриншоте.
Голосовая клавиша делает снимок и слушает вопрос, а ответ звучит вслух
выбранным голосом (нужен install_voice.bat).

Запуск: run.bat (или python tutor.py).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
UI_DIR = APP_DIR / "ui"
TMP_DIR = UI_DIR / "tmp"
CONFIG_PATH = APP_DIR / "config.json"
PROMPT_PATH = APP_DIR / "prompt.txt"
VOICE_PROMPT_PATH = APP_DIR / "voice_prompt.txt"
STATE_PATH = APP_DIR / "state.json"
HISTORY_DIR = APP_DIR / "history"
USAGE_PATH = APP_DIR / "usage.json"
LOG_PATH = APP_DIR / "tutor.log"
TITLE = "Репетитор"
SETTING_KEYS = ("api_format", "base_url", "api_key", "model", "hotkey", "screen_marks", "theme", "program",
                "update_check", "capture", "window_frame", "friendly", "marks_animation", "history",
                "price_in", "price_out", "price_currency", "show_cost")
THEMES = ("classic", "glass", "soft", "soft-mint", "clay")
# системный заголовок окна под тему: (светлые значки на тёмном?, фон, текст, рамка)
THEME_CHROME = {
    "classic": (True, "#222023", "#ece8ea", None),
    "glass": (True, "#1f1648", "#ece6ff", "#3b2e78"),
    "soft": (False, "#e8ebef", "#3c4250", None),
    "soft-mint": (False, "#e6e3dc", "#34322e", None),
    "clay": (True, "#2f4386", "#fff6e6", None),
}
# фон окна, пока страница ещё грузится: без вспышки чужого цвета
WINDOW_BG = {"classic": "#1a191b", "glass": "#15112b", "soft": "#e8ebef", "soft-mint": "#e6e3dc", "clay": "#f3ede4"}
VOICE_SETTING_KEYS = ("voice_enabled", "voice_hotkey", "voice_reply", "voice_auto_send", "tts_speaker",
                      "rvc_model", "rvc_index", "rvc_pitch", "rvc_index_rate", "stt_model",
                      "tts_engine", "fish_api_key", "fish_voice", "mic_silence_ms", "voice_gender")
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
    import core
    import history
    import illustrator
    import mouse
    import overlay
    import spend
    import speech_text
    import updates
    import viewwatch
    import voice
    import webview
    import winframe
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
        self._view_watch = None     # следит, тот ли вид в окне под пометками
        # живые пометки и голос: фразы устной части этого ответа и сколько из них уже зазвучало
        self._sync_lock = threading.Lock()
        self._voice_plan: list[str] = []
        self._voice_heard = 0
        self._marks_sync = False    # на экране пометки, которые ждут голоса
        self._mouse_stop = threading.Event()
        self._mouse_running = False
        self._cfg = core.load_config(CONFIG_PATH)
        self._prompt = ""
        self._voice_prompt = ""
        self._friend_prompt = ""    # тёплый режим (friend_prompt*.txt)
        self._gender_prompt = ""    # как говорить о себе: мужской, женский род или без рода (gender_prompt.txt)
        self._review_common = ""    # кнопка «Оценить работу»: общие правила (review_common.txt)
        self._review_subject = ""   # что оценивать в этой программе (review_illustrator.txt, review_1c.txt)
        self._review_roles = {}     # роли: review_strict.txt и так далее
        self._load_prompts()
        self._store = core.ImageStore(TMP_DIR, int(self._cfg["max_image_side"]),
                                      int(self._cfg["max_image_pixels"]))
        self._conv = core.Conversation()
        # история разговоров: каждый разговор в своей папке history/<номер>/
        self._history = history.History(HISTORY_DIR, float(self._cfg.get("history_max_mb", 1000) or 0))
        self._chat_id: str | None = None
        self._chat_lock = threading.Lock()
        self._resumed = False
        self._ledger = spend.Ledger(USAGE_PATH)  # сколько токенов и денег ушло, по дням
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
        self._listening = False
        self._listen_stop = threading.Event()
        self._listen_lock = threading.Lock()
        self._ui_ready = threading.Event()
        self._update_seen = None    # найденная новая версия, её и ставим по кнопке
        self._update_busy = False
        self._update_result = updates.take_result()  # что написал установщик после обновления
        self._next_step = None      # «сделай это и нажми F9»: что ждём от неё перед следующим шагом
        self._next_turn = None      # номер ответа с этим шагом: удалят ответ, забудем и шаг
        self._ask_lock = threading.Lock()  # два вопроса сразу (двойной щелчок) не отправятся
        self._frame_custom = False  # окно без системной рамки, со своей шапкой (решается при запуске)
        self._icon_theme = None     # в цветах какой темы сейчас значок окна
        self._maxed = False         # такое окно развёрнуто на весь экран своей кнопкой
        self._normal_rect = None    # где оно было до этого

    # ------------------------------------------------------------ для интерфейса

    def ready(self) -> dict:
        self._started.wait(3)
        self._ui_ready.set()
        info = self._info()
        if self._update_result:  # «Репетитор обновлён до версии …» показываем один раз
            info["updated"], self._update_result = self._update_result, None
        chat = self._resume_chat()
        if chat:
            info["chat"] = chat
        return info

    # ------------------------------------------------------------ история разговоров
    def _default_questions(self) -> list:
        return [prog["question"] for prog in core.PROGRAMS.values()] + [self._cfg.get("default_question") or ""]

    def _save_chat(self) -> None:
        """Записать разговор в историю (если она включена). Ошибка записи уходит только в журнал."""
        if not self._cfg.get("history", True):
            return
        with self._chat_lock:
            try:
                turns = self._conv.all_turns()
                if not turns:
                    if self._chat_id:
                        self._history.delete(self._chat_id)
                        self._chat_id = None
                    return
                if not self._chat_id:
                    self._chat_id = history.new_id(min((t.at for t in turns if t.at), default=None))
                self._history.save(self._chat_id, turns, core.program_of(self._cfg), self._default_questions())
            except Exception:
                log.exception("history save")

    def _resume_chat(self) -> dict | None:
        """При запуске: недавний разговор (моложе history_resume_hours) продолжается."""
        if self._resumed:
            return None
        self._resumed = True
        if not self._cfg.get("history", True) or self._conv.all_turns():
            return None
        try:
            last = self._history.latest()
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
        self._conv.load(turns)
        self._chat_id = chat_id
        for t in turns:
            for r in t.images:
                self._store.put(r)
        return self._chat_payload(brief)

    def _chat_payload(self, brief: dict | None = None) -> dict:
        """Разговор для окна: вопросы с картинками и уже готовые ответы."""
        msgs = []
        last_imgs, run_imgs, prev_role, review = [], [], None, None
        for t in self._conv.all_turns():
            if t.role == "user":
                if prev_role != "user":
                    run_imgs = []
                run_imgs = run_imgs + list(t.images)
                if run_imgs:
                    last_imgs = list(run_imgs)
                review = t.review
                msgs.append({"role": "user", "turn": t.id, "text": t.text,
                             "atts": [r.public() for r in t.images], "review": t.review})
            else:
                keys: list = []
                html = core.render_reply(t.text, last_imgs, keys, actions=self._actions(), next_out=[])
                msgs.append({"role": "assistant", "turn": t.id, "html": html, "review": review,
                             "usage": t.usage})
            prev_role = t.role
        b = brief or {}
        return {"id": self._chat_id, "title": b.get("title", ""), "updated": b.get("updated", 0),
                "messages": msgs}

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
        if str(chat_id) == self._chat_id:
            return {"ok": True, "chat": self._chat_payload(), "same": True}
        self._save_chat()
        if self._voice:
            self._voice.stop_speaking()
        self._hide_overlay()
        try:
            return {"ok": True, "chat": self._open_chat(str(chat_id))}
        except FileNotFoundError:
            return {"error": "Этого разговора уже нет в истории."}
        except Exception as e:
            log.exception("history open")
            return {"error": f"Не получилось открыть разговор: {e}"}

    def history_delete(self, chat_id) -> dict:
        if self._busy and str(chat_id) == self._chat_id:
            return {"error": "Подожди, пока я договорю: этот разговор сейчас открыт."}
        current = str(chat_id) == self._chat_id
        ok = self._history.delete(str(chat_id))
        if current:
            self._forget_current()
        return {"ok": ok, "current": current}

    def history_clear(self) -> dict:
        if self._busy:
            return {"error": "Подожди, пока я договорю."}
        n = self._history.clear()
        had = bool(self._chat_id)
        if had:
            self._forget_current()
        return {"ok": True, "removed": n, "current": had}

    def _forget_current(self) -> None:
        with self._chat_lock:
            self._chat_id = None
        self._conv.clear()
        self._next_step = self._next_turn = None
        self._hide_overlay()
        if self._voice:
            self._voice.stop_speaking()

    def send(self, text: str, ids: list, review=None) -> dict:
        """review: режим кнопки «Оценить работу» (strict, soft, loving, fan) или None."""
        with self._ask_lock:
            problem = self._busy_text() or self._setup_text()
            if problem:
                return {"error": problem}
            return self._ask(text, ids, review)

    # ------------------------------------------------ правка, удаление, ответ заново, озвучка
    # Окно знает номер каждой реплики (Turn.id) и присылает его сюда. Окно меняет ленту
    # так же, как здесь меняется разговор, поэтому модель видит ровно то, что на экране.

    def edit(self, from_id, text: str, ids: list, review=None) -> dict:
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
            return self._ask(text, ids, review)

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

    def speak_turn(self, turn_id) -> dict:
        """Озвучить ответ ещё раз, даже если ответы сейчас без звука: об этом попросили кнопкой."""
        if self._busy:  # новый ответ звучит сам, не перебиваем его старым
            return {"error": "Подожди, пока я договорю новый ответ."}
        t = self._conv.get(_turn_id(turn_id)) if _turn_id(turn_id) else None
        if t is None or t.role != "assistant":
            return {"error": "Этого ответа уже нет в памяти разговора, озвучить его не получится."}
        problem = self._voice_problem(listen=False)
        if problem:
            return {"error": problem}
        v = self._voice
        if not v.can_speak():
            st = v.status()
            if st.get("state") == "loading" or v.loading():
                return {"error": "Голос ещё загружается, попробуй через минутку."}
            return {"error": "Голос не готов: " + str(st.get("tts_error") or st.get("note") or st.get("state"))}
        mode = self._cfg.get("voice_reply")
        feeder = speech_text.SpeechFeeder(mode if mode in ("short", "detail", "full") else "short")
        sentences = feeder.feed(t.text) + feeder.finish()
        if not sentences:
            return {"error": "В этом ответе нечего прочитать вслух."}
        v.stop_speaking()
        self._reset_voice_plan()
        for s in sentences:
            v.say(s)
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
        if core.needs_setup(self._cfg):
            return "Сначала заполни подключение к модели: кнопка с ползунками вверху."
        return ""

    def _ask(self, text: str, ids: list, review=None) -> dict:
        images = [r for r in (self._store.get(i) for i in (ids or [])) if r]
        text = (text or "").strip() or self._default_question()
        turn = self._conv.add(core.Turn("user", text, images, review=core.review_mode(review)))
        self._start_answer()
        return {"ok": True, "turn": turn}

    def _start_answer(self) -> None:
        self._next_step = self._next_turn = None  # новый ответ: прежний пошаговый показ закончился
        if self._voice:
            self._voice.stop_speaking()
        self._busy = True
        self._cancel.clear()
        threading.Thread(target=self._answer, daemon=True).start()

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
        where = follow = snap
        if rec.hwnd and wincapture.IS_WINDOWS:
            if not wincapture.user32.IsWindow(rec.hwnd) or wincapture.user32.IsIconic(rec.hwnd):
                return {"error": "Окна, к которому эти пометки, сейчас не видно: разверни его и нажми ещё раз."}
            with wincapture.physical_pixels():
                now = tuple(wincapture.window_rect(rec.hwnd))
            # снимок мог быть обрезан по краю экрана (у развёрнутого окна рамка заходит за экран),
            # поэтому сравниваем окно с ним же в момент снимка, а не с картинкой
            base = tuple(rec.win) if getattr(rec, "win", None) else snap
            if (abs((now[2] - now[0]) - (base[2] - base[0])) > 2
                    or abs((now[3] - now[1]) - (base[3] - base[1])) > 2):
                log.info("marks: window %s at snapshot, %s now, snapshot %s", base, now, snap)
                return {"error": "Окно поменяло размер после снимка, пометки на нём уже не совпадут. "
                                 "Нажми F9, чтобы сделать новый снимок."}
            dx, dy = now[0] - base[0], now[1] - base[1]
            where = (snap[0] + dx, snap[1] + dy, snap[2] + dx, snap[3] + dy)
            follow = now  # окно пометок едет за окном программы: сравнивает его с этим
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
        if watch:  # пока она ждала ответ, вид в окне мог поменяться: тогда пометки встали бы мимо
            try:
                with wincapture.physical_pixels():
                    verdict = watch.check_once()
            except Exception:
                log.exception("view check")
                verdict = None
            if verdict:
                log.info("marks not shown, view changed: %s %s", verdict, watch.last)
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
        if watch:
            def changed(reason, w=watch):
                if self._view_watch is not w:
                    return
                self._view_watch = None
                self._overlay.hide()
                self._js("marksShown", False)
                self._js("notice", "Вид в окне поменялся (прокрутка, масштаб или другое окно), поэтому пометки "
                                   "с экрана убраны, чтобы не стоять мимо. На картинке в чате они остались.")
            watch.on_change = changed
            self._view_watch = watch
            watch.start()
        return {"ok": True, "seconds": seconds}

    def run_script(self, key: str) -> dict:
        """«Сделай за меня»: запустить скрипт из ответа в открытом Illustrator (только по кнопке)."""
        if "script" not in self._actions():
            return {"ok": False, "message": "Для этой программы скрипты выключены."}
        code = core.SCRIPTS.get(str(key))
        if not code:
            return {"ok": False, "message": "Этот скрипт уже недоступен: он из старого ответа."}
        if self._overlay.visible:
            self._hide_overlay(wait=True)
            self._js("marksShown", False)
        ok, msg = illustrator.run(code)
        log.info("run_script %s: %s %s", key, ok, msg[:200])
        return {"ok": ok, "message": msg}

    # ------------------------------------------------------------ «Проведи мышкой»
    def run_mouse(self, key: str) -> dict:
        """Запускает показ мышкой. Сам показ идёт в своём потоке, ход виден в карточке."""
        if "mouse" not in self._actions():
            return {"ok": False, "message": "Для этой программы показ мышкой выключен."}
        item = core.MOUSE_TASKS.get(str(key))
        if not item:
            return {"ok": False, "message": "Эта задача уже недоступна: она из старого ответа."}
        if not mouse.IS_WINDOWS:
            return {"ok": False, "message": "Показ мышкой работает только в Windows."}
        if self._mouse_running or self._busy:
            return {"ok": False, "message": "Подожди, репетитор ещё занят."}
        task, hwnd, label = item
        if not hwnd or not wincapture.user32.IsWindow(hwnd):
            hwnd = self._work_window()
            label = "окно, где ты работала"
        if not hwnd:
            return {"ok": False, "message": "Не знаю, в каком окне показывать. Сделай снимок окна (F9) и попроси ещё раз."}
        self._mouse_running = True
        self._mouse_stop.clear()
        threading.Thread(target=self._mouse_worker, args=(key, task, hwnd, label), daemon=True).start()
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

    def _mouse_worker(self, key: str, task: str, hwnd: int, label: str) -> None:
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
            for n in range(1, mouse.MAX_ROUNDS + 1):
                if self._mouse_stop.is_set():
                    raise mouse.Stopped(ex.stop_reason if ex else "остановлено")
                if not wincapture.user32.IsWindow(hwnd):
                    summary = "Окно программы закрылось."
                    break
                wincapture.focus_window(hwnd)
                time.sleep(0.25)
                rect = wincapture.window_rect(hwnd)
                self._hide_overlay(wait=True)
                img = wincapture.grab(rect)
                rec = self._store.add(img, label)
                rec.screen, rec.hwnd = tuple(rect), hwnd
                self._mouse_caption(rect, f"Шаг {n}: смотрю на экран и думаю… Esc: стоп")
                done_text = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) or "пока ничего"
                prompt = (f"Задача: {task}\nСнимок окна «{label}», {rec.w}x{rec.h} пикселей.\n"
                          f"Уже сделано:\n{done_text}\n" + (f"Прошлый шаг не выполнен: {problem}\n" if problem else "")
                          + "Что дальше?")
                mu: dict = {}
                text, _ = core.ask(self._cfg, mouse.AGENT_PROMPT, [core.Turn("user", prompt, [rec])],
                                   should_stop=self._mouse_stop.is_set, usage=mu)
                self._ledger.add(spend.record(mu, self._cfg), kind="mouse")
                if self._mouse_stop.is_set():
                    raise mouse.Stopped(ex.stop_reason if ex else "остановлено")
                problem = ""
                try:
                    reply = mouse.parse_reply(text)
                    actions = mouse.validate(reply["do"], rec.w, rec.h)
                except mouse.ActionError as e:
                    problem = str(e)
                    log.warning("mouse round %s: %s", n, e)
                    continue
                say = reply["say"] or "делаю шаг"
                if reply["done"] and not actions:
                    summary, ok = say, True
                    break
                self._js("mouseStep", key, n, say)
                self._mouse_caption(rect, f"Шаг {n}: {say} · Esc: стоп")
                sx, sy = rect[2] - rect[0], rect[3] - rect[1]
                ex = mouse.Executor(inp, lambda x, y: (rect[0] + x * sx / rec.w, rect[1] + y * sy / rec.h),
                                    target_pid=pid, should_stop=self._mouse_stop.is_set)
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
        if self._voice:
            self._voice.stop_speaking()
        return True

    def new_chat(self) -> bool:
        self._save_chat()  # прошлый разговор остаётся в истории
        with self._chat_lock:
            self._chat_id = None
        self._conv.clear()
        self._next_step = self._next_turn = None
        self._hide_overlay()
        if self._voice:
            self._voice.stop_speaking()
        return True

    def add_image(self, data_url: str, label: str = "картинка") -> dict:
        try:
            return self._store.add_data_url(data_url, label).public()
        except Exception as e:
            log.exception("add_image")
            return {"error": f"Не получилось добавить картинку: {e}"}

    def snap(self) -> dict:
        target = self._watcher.last if self._watcher else None
        try:
            return self._capture(target).public()  # кнопка с камерой: окно, где ты работала до этого
        except Exception as e:
            log.exception("snap")
            return {"error": f"Не получилось сделать снимок: {e}"}

    def set_on_top(self, value: bool) -> bool:
        self._cfg["always_on_top"] = bool(value)
        try:
            self._window.on_top = bool(value)
        except Exception:
            log.exception("on_top")
        self._save_cfg()
        return True

    def get_settings(self) -> dict:
        out = {k: self._cfg.get(k, "") for k in SETTING_KEYS + VOICE_SETTING_KEYS}
        out["voice"] = self._voice_status()
        out["files"] = voice.list_voice_files()
        out["spend"] = self._ledger.totals()
        return out

    def save_settings(self, data: dict) -> dict:
        new, err = self._merge_settings(data)
        if err:
            return {"error": err}
        hotkey_changed = new["hotkey"] != self._cfg.get("hotkey")
        voice_hotkey_changed = (new["voice_hotkey"] != self._cfg.get("voice_hotkey")
                                or new["voice_enabled"] != self._cfg.get("voice_enabled"))
        self._cfg = new
        self._save_cfg()
        self._load_prompts()  # программа могла смениться
        if hotkey_changed:
            self._restart_hotkey(push=False)
        if voice_hotkey_changed:
            self._restart_voice_hotkey(push=False)
        if self._voice:
            self._voice.apply(self._cfg)
        self._chrome_theme = None
        self._apply_chrome()
        info = self._info()
        if (new["window_frame"] == "custom") != self._frame_custom:
            info["restart_note"] = "Рамка окна поменяется, когда репетитор запустится заново."
        return info

    def check(self, data: dict) -> dict:
        cfg = dict(self._cfg)
        for k in SETTING_KEYS:
            if k in (data or {}):
                cfg[k] = str(data[k]).strip()
        if core.needs_setup(cfg):
            return {"text_ok": False, "error": "Заполни адрес, ключ и модель."}
        try:
            return core.check_connection(cfg)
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
        threading.Thread(target=self._listen_flow, args=(False,), daemon=True).start()
        return {"ok": True}

    def stop_speaking(self) -> bool:
        if self._voice:
            self._voice.stop_speaking()
        return True

    def set_muted(self, value: bool) -> dict:
        self._cfg["voice_muted"] = bool(value)
        self._save_cfg()
        if value and self._voice:
            self._voice.stop_speaking()
        return self._info()

    def voice_test(self, data: dict) -> dict:
        """Применяет голосовые настройки из формы и произносит пробную фразу."""
        new, err = self._merge_settings(data, voice_only=True)
        if err:
            return {"error": err}
        if self._voice is None:
            return {"error": "Голос ещё не запустился, попробуй через пару секунд."}
        hotkey_changed = (new.get("voice_hotkey") != self._cfg.get("voice_hotkey")
                          or new.get("voice_enabled") != self._cfg.get("voice_enabled"))
        self._cfg = new
        self._save_cfg()
        if hotkey_changed:
            self._restart_voice_hotkey()
        if not new.get("voice_enabled"):
            return {"error": "Голос выключен: поставь галочку «Включить голос»."}
        self._voice.apply(self._cfg)
        if self._voice.status()["state"] == "missing":
            return {"error": "Голосовая часть не установлена: закрой репетитор и запусти install_voice.bat."}
        threading.Thread(target=self._say_when_ready, args=(TEST_PHRASE,), daemon=True).start()
        return {"ok": True}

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
            if src.resolve() != dest.resolve():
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
            if k in ("voice_enabled", "voice_auto_send", "screen_marks", "update_check", "friendly", "history",
                     "show_cost"):
                new[k] = bool(v)
            elif k in ("price_in", "price_out"):
                new[k] = round(min(spend._num(v), 1_000_000.0), 4)
            elif k == "price_currency":
                new[k] = str(v or "").strip()[:4] or "₽"
            elif k == "marks_animation":
                new[k] = core.marks_animation(v)
            elif k == "rvc_pitch":
                new[k] = _clamp(v, -24, 24, 0, int)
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
        if new["api_format"] not in ("openai", "anthropic"):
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
        return new, ""

    def _info(self) -> dict:
        def shown(key, default):
            try:
                return core.parse_hotkey(self._cfg.get(key, default))[2]
            except ValueError:
                return str(self._cfg.get(key, ""))

        return {
            "hotkey_display": shown("hotkey", "F9"),
            "hotkey_error": self._hotkey_error,
            "voice_hotkey_display": shown("voice_hotkey", "F10"),
            "voice_hotkey_error": self._voice_hotkey_error,
            "on_top": bool(self._cfg.get("always_on_top", True)),
            "needs_setup": core.needs_setup(self._cfg),
            "default_question": self._default_question(),
            "program": core.program_of(self._cfg),
            "version": updates.local_info(APP_DIR)["version"],
            "update_check": bool(self._cfg.get("update_check", True)),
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
            "show_cost": bool(self._cfg.get("show_cost", True)),
            "frameless": self._frame_custom,
            "maxed": self._maxed,
        }

    def _voice_status(self) -> dict:
        if self._voice is None:
            return {"state": "off", "note": "", "can_speak": False, "can_listen": False}
        return self._voice.status()

    def _save_cfg(self) -> None:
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
                or v.status().get("state") in ("off", "missing", "error")):
            return "off"
        mode = self._cfg.get("voice_reply", "short")
        return mode if mode in ("short", "detail", "full") else "off"

    # ------------------------------------------------------------ обновления
    def update_check(self) -> dict:
        """Кнопка «Проверить сейчас» в настройках."""
        try:
            info = updates.check(self._cfg)
        except updates.UpdateError as e:
            return {"error": str(e)}
        except Exception:
            log.exception("update check")
            return {"error": "Не получилось проверить обновления. Подробности в tutor.log."}
        self._update_seen = info if info.get("available") else None
        return info

    def update_install(self) -> dict:
        """Скачать новую версию и запустить установщик. Репетитор закроется и откроется заново."""
        if self._update_busy:
            return {"error": "Обновление уже идёт."}
        if self._busy or self._mouse_running:
            return {"error": "Подожди, пока репетитор закончит, и нажми ещё раз."}
        info = self._update_seen
        if not info:
            return {"error": "Сначала проверь обновления в настройках."}
        if not updates.IS_WINDOWS:
            return {"error": "Обновление само ставится только в Windows."}
        self._update_busy = True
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
            self._js("updateProgress", {"stage": "download", "done": 0, "total": 0})
            urls = updates.archive_urls(updates.repo_of(self._cfg), info.get("commit"))
            zip_path = updates.download(urls, updates.STAGING / "update.zip", on_progress=progress)
            self._js("updateProgress", {"stage": "unpack"})
            root = updates.unpack(zip_path, updates.STAGING / "unpacked", expect_version=info["version"])
            self._js("updateProgress", {"stage": "install"})
            updates.launch_installer(root, APP_DIR)
            log.info("update to %s: installer started", info["version"])
            time.sleep(0.8)
            self._close_for_update()
        except updates.UpdateError as e:
            self._js("updateError", str(e))
        except Exception:
            log.exception("update")
            self._js("updateError", "Обновление не получилось. Подробности в tutor.log.")
        finally:
            self._update_busy = False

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
            if self._cfg.get("update_check", True) and not self._update_busy:
                try:
                    info = updates.check(self._cfg)
                    if info.get("available"):
                        self._update_seen = info
                        self._js("updateAvailable", info)
                except Exception as e:
                    log.info("update check: %s", e)
            time.sleep(12 * 3600)

    # ------------------------------------------------------------ чему учит репетитор
    def _load_prompts(self) -> None:
        """Подсказки для нейросети под выбранную программу (Illustrator или 1С)."""
        prog = core.PROGRAMS[core.program_of(self._cfg)]

        def read(name: str) -> str:
            path = APP_DIR / name
            return path.read_text("utf-8") if path.exists() else ""

        self._prompt = read(prog["prompt"])
        self._voice_prompt = read(prog["voice_prompt"])
        self._friend_prompt = read(prog["friend_prompt"])
        self._gender_prompt = read(core.GENDER_PROMPT)
        self._review_common = read(core.REVIEW_COMMON)
        self._review_subject = read(prog["review_subject"])
        self._review_roles = {mode: read(name) for mode, name in core.REVIEW_ROLE_FILES.items()}

    def _actions(self) -> tuple:
        return core.PROGRAMS[core.program_of(self._cfg)]["actions"]

    def _default_question(self) -> str:
        """Вопрос, если отправили только снимок. Свой текст из config.json важнее."""
        q = str(self._cfg.get("default_question") or "").strip()
        if not q or q == core.DEFAULTS["default_question"]:
            q = core.PROGRAMS[core.program_of(self._cfg)]["question"]
        return q

    def _system_prompt(self, mode: str, review: str | None = None) -> str:
        prompt = self._prompt
        try:  # в инструкции про пошаговый показ называем ту клавишу, что стоит в настройках
            key = core.parse_hotkey(self._cfg.get("hotkey", "F9"))[2]
            if key and key != "F9":
                prompt = prompt.replace("F9", key)
        except ValueError:
            pass
        review = core.review_mode(review)
        parts = [prompt.rstrip()]
        about = core.gender_block(self._gender_prompt, self._gender())
        if about:  # один блок «О себе»: мужской, женский род или без рода
            parts.append(about)
        if mode in ("short", "detail"):
            if self._voice_prompt.strip():  # одна строка о длине устной части, у роли и у «подробно» своя
                parts.append(core.voice_block(self._voice_prompt, review, detail=mode == "detail"))
        else:
            parts.append(core.NO_SPEAK)
        if self._warm(review) and self._friend_prompt.strip():
            parts.append(self._friend_prompt.strip())
        if review:  # роль в конце: тон и подача, остальные правила от неё не меняются
            block = core.review_block(self._review_common, self._review_subject, self._review_roles.get(review, ""))
            if block:
                parts.append(block)
        return "\n\n".join(parts)

    def _warm(self, review=None) -> bool:
        """Тёплый режим: включён и не стоит строгий учитель (ему ласка и строка про время не нужны)."""
        return bool(self._cfg.get("friendly")) and core.review_mode(review) != "strict"

    def _gender(self) -> str:
        """Как репетитор говорит о себе. «Авто» берёт род диктора Silero, если голос работает."""
        v = self._voice
        ready = v is None or v.status().get("state") not in ("missing", "error")
        return core.gender_of(self._cfg, voice_ready=ready)

    def _answer(self) -> None:
        buf: list[str] = []
        last = [time.monotonic()]
        mode = self._speech_mode()
        feeder = speech_text.SpeechFeeder(mode) if mode != "off" else None
        v = self._voice
        self._reset_voice_plan()

        def speak(sentences: list[str]) -> None:
            for s in sentences:
                if not self._cancel.is_set():
                    v.say(s)
                    if s.strip() and v.can_speak():
                        with self._sync_lock:
                            self._voice_plan.append(s.strip())

        def on_delta(d: str) -> None:
            buf.append(d)
            if feeder:
                speak(feeder.feed(d))
            now = time.monotonic()
            if now - last[0] > 0.06:
                self._js("onChunk", "".join(buf))
                buf.clear()
                last[0] = now

        def done(fn: str, *args) -> None:
            self._busy = False  # раньше, чем интерфейс узнает о конце: он может сразу задать новый вопрос
            self._js(fn, *args)

        try:
            def on_retry(i: int, n: int) -> None:
                self._js("notice", f"Модель перегружена у провайдера, пробую ещё раз ({i} из {n})…")

            turns = self._conv.snapshot()
            last_user = next((t for t in reversed(turns) if t.role == "user"), None)
            review = core.review_mode(last_user.review) if last_user else None
            system = self._system_prompt(mode, review)
            # снимок последней оценки виден и после других снимков: «было и стало», «почему второе?»
            # (только для рисунков: старые кадровые документы 1С лишний раз не отправляем)
            pin = core.pinned_images(turns) if review and core.program_of(self._cfg) == "illustrator" else None
            if self._warm(review):  # тёплому режиму полезно знать, сколько прошло времени
                turns = core.with_time_note(turns)
            usage: dict = {}
            text, truncated = core.ask(self._cfg, system, turns, on_delta, self._cancel.is_set, on_retry, pin=pin,
                                       usage=usage)
            spent = spend.record(usage, self._cfg)
            self._ledger.add(spent)
            if buf:
                self._js("onChunk", "".join(buf))
            stopped = self._cancel.is_set()
            if feeder and not stopped:
                speak(feeder.finish())
            if not text.strip():
                self._conv.pop_last_user()
                if stopped:
                    done("onStopped")
                else:
                    done("onError", "Модель прислала пустой ответ. Попробуй ещё раз.", True)
                self._save_chat()
                return
            turn = self._conv.add(core.Turn("assistant", text, usage=spent))
            keys: list[str] = []
            steps: list[str] = []
            html = core.render_reply(text, self._conv.last_images(), keys, actions=self._actions(), next_out=steps)
            self._next_step = steps[-1] if steps and not stopped else None
            self._next_turn = turn if self._next_step else None
            note = ""
            if stopped:
                note = "Ответ остановлен."
            elif truncated:
                note = "Ответ обрезан: модели не хватило лимита. Увеличь max_tokens в config.json."
            done("onDone", html, note, turn, spent)
            self._save_chat()
            if keys and self._cfg.get("screen_marks", True) and not stopped:
                # в пошаговом показе линия к следующему шагу прорисовывается, в остальных ответах
                # пометки просто плавно проявляются: номера не приходится ждать
                res = self.show_marks(keys[0], "draw" if steps else "fade", sync=True)
                if res.get("ok"):
                    self._js("marksShown", keys[0], res["seconds"])
                elif res.get("error"):
                    self._js("notice", res["error"])
        except core.ApiError as e:
            self._conv.pop_last_user()
            done("onError", str(e), True)
            self._save_chat()
        except Exception as e:
            log.exception("answer")
            self._conv.pop_last_user()
            done("onError", f"Что-то пошло не так: {e}. Подробности в tutor.log.", True)
            self._save_chat()
        finally:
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
            hide = bool(own) and wincapture.rects_overlap(wincapture.window_rect(own), rect)
            if hide:  # прячем себя, чтобы не попасть на снимок
                wincapture.hide_quietly(own)
                time.sleep(0.3)
            try:
                img = wincapture.grab(rect)
            finally:
                if hide:
                    wincapture.show_quietly(own)
            rec = self._store.add(img, label)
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
            wincapture.focus_window(own)
            self._js("addAttachment", rec.public())
            if self._cfg.get("auto_send"):
                self._js("sendNow")
        except Exception as e:
            log.exception("hotkey capture")
            self._js("notice", f"Не получилось сделать снимок: {e}")

    # ---------------------------------------------------------------- голос

    def _voice_problem(self, listen: bool) -> str:
        v = self._voice
        if v is None or not self._cfg.get("voice_enabled", True):
            return "Голос выключен. Включить можно в настройках (кнопка с ползунками)."
        st = v.status()
        if st["state"] == "missing":
            return "Голосовая часть не установлена: закрой репетитор и запусти install_voice.bat."
        if listen and not st.get("can_listen"):
            if st["state"] == "loading" or "загружа" in str(st.get("stt", "")):
                return "Распознавание речи ещё загружается, подожди немного."
            return "Распознавание речи не загрузилось: " + str(st.get("stt") or st.get("note") or "")
        return ""

    def _on_voice_hotkey(self) -> None:
        threading.Thread(target=self._listen_flow, args=(True,), daemon=True).start()

    def _listen_flow(self, snapshot: bool) -> None:
        if self._listening:  # повторное нажатие заканчивает вопрос
            self._listen_stop.set()
            return
        if not self._listen_lock.acquire(blocking=False):
            return
        try:
            problem = self._voice_problem(listen=True)
            if problem:
                self._js("notice", problem)
                return
            v = self._voice
            was_speaking = v.speaking
            v.stop_speaking()
            rec = None
            if snapshot and self._cfg.get("voice_snapshot", True):
                try:
                    rec = self._capture(*self._work_target())
                except Exception:
                    log.exception("voice snapshot")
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
            log.info("voice question: %s", text)
            self._js("voiceQuestion", text, [rec.public()] if rec else [],
                     bool(self._cfg.get("voice_auto_send", True)))
        except Exception as e:
            log.exception("listen")
            self._js("notice", f"Микрофон: {e}")
        finally:
            self._listen_lock.release()

    def _say_when_ready(self, text: str, timeout: float = 900) -> None:
        end = time.monotonic() + timeout
        v = self._voice
        while time.monotonic() < end and (v.loading() or v.status()["state"] == "loading"):
            time.sleep(0.3)
        if v.can_speak():
            for s in speech_text.SpeechFeeder("full").feed(text + "\n"):
                v.say(s)
        else:
            st = v.status()
            self._js("notice", "Голос пока не готов: " + (st.get("tts_error") or st.get("note") or st["state"]))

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
        """Двигать окно (edge=None) или менять размер: просим Windows, а если её цикл
        перемещения почему-то не начался, окно поедет за мышью из запасного потока."""
        start = (winframe.cursor(), winframe.window_rect(hwnd))
        self._on_ui(lambda: winframe.begin(hwnd, edge))

        def fallback():
            try:
                how = winframe.follow_if_needed(hwnd, edge, *start)
                if how == "by hand":
                    log.warning("window %s: Windows did not take over, moved by hand", "drag" if not edge else "resize " + edge)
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
            if wincapture.IS_WINDOWS:
                threading.Thread(target=self._check_on_screen, daemon=True).start()
            self._start_hotkey()
            if wincapture.IS_WINDOWS:
                self._watcher = wincapture.ForegroundWatcher()
                self._watcher.start()
            self._auto_pick_voice()
            self._voice = voice.VoiceEngine(self._cfg, on_status=self._on_voice_status,
                                            on_speaking=self._on_speaking, on_sentence=self._on_sentence)
            self._start_voice_hotkey()
            self._voice.start()
            if self._cfg.get("update_check", True):
                threading.Thread(target=self._update_loop, daemon=True).start()
        except Exception:
            log.exception("start")
        finally:
            self._started.set()

    def _on_closing(self) -> None:
        self._save_chat()
        try:  # свёрнутое и развёрнутое окно не запоминаем, остаётся прошлое место
            rect = wincapture.window_normal_rect(self._own())
            if self._maxed:  # развёрнуто своей кнопкой: запоминаем, где окно было до этого
                rect = self._normal_rect if winframe.good_rect(self._normal_rect) else None
            if rect:
                STATE_PATH.write_text(json.dumps({"v": 2, "rect": list(rect)}), "utf-8")
        except Exception:
            log.exception("save window state")

    def _on_closed(self) -> None:
        for t in (self._hotkey, self._voice_hotkey):
            if t:
                t.stop()
        if self._watcher:
            self._watcher.stop()
        self._listen_stop.set()
        if self._voice:
            self._voice.stop_speaking()
        shutil.rmtree(TMP_DIR, ignore_errors=True)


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


def load_window_state() -> tuple | None:
    """Где окно стояло в прошлый раз, в пикселях экрана Windows. Старую запись
    (x, y от pywebview) не читаем: из-за путаницы pywebview с масштабом окно по
    ней могло оказаться за краем мониторов."""
    try:
        st = json.loads(STATE_PATH.read_text("utf-8")) if STATE_PATH.exists() else {}
        r = st.get("rect") if isinstance(st, dict) and st.get("v") == 2 else None
        if (isinstance(r, list) and len(r) == 4 and all(type(v) is int for v in r)
                and r[2] - r[0] >= 100 and r[3] - r[1] >= 100):
            return tuple(r)
    except Exception:
        log.exception("read window state")
    return None


def initial_geometry(cfg: dict) -> tuple:
    """Что сказать pywebview при создании окна. Настоящее место окно получает перед
    показом (Api._before_show), а это запасной вариант: угол основного монитора
    виден при любом масштабе. Без x и y WinForms сам двигал бы окно к центру."""
    return 100, 100, int(cfg.get("width", 480)), int(cfg.get("height", 800))


def main() -> None:
    shutil.rmtree(TMP_DIR, ignore_errors=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    api = Api()
    set_app_id()
    x, y, w, h = initial_geometry(api._cfg)
    theme = api._cfg.get("theme") if api._cfg.get("theme") in THEMES else "classic"
    # своя шапка вместо белой системной; в config.json "window_frame": "system" вернёт обычную рамку
    api._frame_custom = wincapture.IS_WINDOWS and api._cfg.get("window_frame") != "system"
    api._icon_theme = theme
    window = webview.create_window(
        TITLE, url="ui/index.html", js_api=api, width=w, height=h, x=x, y=y,
        min_size=(380, 520), on_top=bool(api._cfg.get("always_on_top", True)),
        frameless=api._frame_custom, easy_drag=False, shadow=True,
        background_color=WINDOW_BG.get(theme, WINDOW_BG["classic"]), text_select=True)
    api._window = window
    window.events.before_show += api._before_show
    window.events.closing += api._on_closing
    window.events.closed += api._on_closed
    log.info("start, config: %s", CONFIG_PATH)
    icon = icon_path(theme)
    webview.start(api._on_start, debug=bool(api._cfg.get("debug", False)), icon=str(icon) if icon else None)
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
