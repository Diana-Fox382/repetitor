"""Советчик по файлам и подстраховщик. ИИ здесь только советует: удаляет и переносит код
(safety.Cleaner) и только после твоего подтверждения. Ответы моделей строго в JSON.

Итог считается так: берётся самый осторожный вердикт из двух мнений
(никогда > не трогать > карантин > можно удалить). Если обе модели не уверены (ниже 0.6),
удалить не предлагаем вовсе. А если модуль безопасности место запретил, никакой вердикт
этого не отменит.
"""
from __future__ import annotations

import json
import logging
import re

import core
import dossier

log = logging.getLogger("tutor")

VERDICTS = ("delete_ok", "quarantine", "keep", "never")  # от смелого к осторожному
CAUTION = {v: i for i, v in enumerate(VERDICTS)}
TITLES = {"delete_ok": "Смело удаляй", "quarantine": "Можно, но через карантин",
          "keep": "Лучше не трогать", "never": "Ни в коем случае"}
ACTIONS = ("trash", "quarantine", "none")
LOW_CONFIDENCE = 0.6
GUARD_MODES = ("risky", "always", "off")
ROLE_KEYS = ("base_url", "api_key", "model", "api_format", "price_in", "price_out")
ROLE_NAMES = {"advisor": "Советчик", "guard": "Подстраховщик"}
FIELD_NAMES = {"advisor": "«Советчик: адрес и ключ»", "guard": "«Подстраховщик: адрес и ключ»"}


def role_cfg(cfg: dict, role: str) -> dict:
    """Настройки для роли (advisor или guard): свои модель, ключ и цены, если заданы, иначе общие.
    Ответ идёт потоком, как в чате: большой ответ пишется долго, а без потока соединение
    обрывается по таймауту, пока модель ещё пишет."""
    out = dict(cfg)
    base = cfg.get(f"{role}_connection_base")
    if isinstance(base, dict):
        out.update({k: base[k] for k in (*ROLE_KEYS, "price_currency", "price_cached") if k in base})
    for k in ROLE_KEYS:
        v = cfg.get(f"{role}_{k}")
        if v not in (None, "", 0, 0.0):
            out[k] = str(v).strip() if isinstance(v, str) else v
    out["max_tokens"] = min(int(cfg.get("max_tokens", 4096) or 4096), 2000)
    out["retry_attempts"] = min(int(cfg.get("retry_attempts", 20) or 20), 4)
    return out


def main_cfg(cfg: dict) -> dict:
    """Общие настройки без своих у ролей: на них роль отвечает, если её ключ не подошёл."""
    return {k: v for k, v in cfg.items() if not k.startswith(("advisor_", "guard_"))}


def own(cfg: dict, role: str) -> dict:
    """Что у роли своё: модель, адрес, ключ (для подсказок и журнала, сам ключ не показывается)."""
    rc = role_cfg(cfg, role)
    key = str(rc.get("api_key") or "")
    return {"model": str(rc.get("model") or ""), "own_model": bool(str(cfg.get(f"{role}_model") or "").strip()),
            "own_url": bool(str(cfg.get(f"{role}_base_url") or "").strip()),
            "own_key": bool(str(cfg.get(f"{role}_api_key") or "").strip()),
            "key_tail": key[-4:] if len(key) >= 8 else ""}


def is_auth_error(e: Exception) -> bool:
    return str(e).startswith(("Ошибка 401", "Ошибка 403"))


def is_fatal_error(e: Exception) -> bool:
    """Ошибка, которая повторится на каждом запросе: ключ, доступ, адрес."""
    t = str(e)
    return is_auth_error(e) or t.startswith(("Ошибка 404", "Не получилось подключиться"))


def role_error(cfg: dict, role: str, e: Exception) -> core.ApiError:
    """Ошибка с подписью, чья она: иначе непонятно, какой ключ проверять."""
    o = own(cfg, role)
    who = ROLE_NAMES[role] + (f" (модель {o['model']})" if o["model"] else "")
    hint = ""
    if is_auth_error(e):
        if o["own_key"]:
            hint = (f" У него свой ключ{' на …' + o['key_tail'] if o['key_tail'] else ''}: проверь его в "
                    f"{FIELD_NAMES[role]} или сотри, чтобы взялся общий.")
        elif o["own_model"] or o["own_url"]:
            hint = (f" У него своя модель или адрес, а ключ общий. Если у провайдера на эту модель отдельный ключ, "
                    f"впиши его в {FIELD_NAMES[role]}, или сотри свою модель, чтобы взялась общая.")
    return core.ApiError(f"{who}: {e}{hint}")


def call_role(cfg: dict, role: str, system: str, text: str, images, clean, usage_out: list, should_stop,
              on_delta=None, extra: dict | None = None, notes: list | None = None):
    """Спросить роль. Если её свои ключ, модель или адрес не подошли (401, 403), спрашивает основной
    моделью и пишет об этом заметку. Другие ошибки уходят наверх с подписью роли."""
    rc = role_cfg(cfg, role) | (extra or {})
    try:
        return _ask_json(rc, system, text, images, clean, usage_out, should_stop, on_delta)
    except core.ApiError as e:
        o = own(cfg, role)
        log.warning("%s failed: model=%s own_model=%s own_url=%s own_key=%s key_tail=%s: %s", role, o["model"],
                    o["own_model"], o["own_url"], o["own_key"], o["key_tail"], e)
        mc = role_cfg(main_cfg(cfg), role) | (extra or {})
        differs = any(str(mc.get(k) or "") != str(rc.get(k) or "") for k in ("base_url", "api_key", "model", "api_format"))
        if not (is_auth_error(e) and differs) or should_stop():
            raise role_error(cfg, role, e) from e
        try:
            got = _ask_json(mc, system, text, images, clean, usage_out, should_stop, on_delta)
        except core.ApiError as e2:
            log.warning("%s fallback to the main model failed: %s", role, e2)
            raise role_error(cfg, role, e) from e
        if notes is not None:
            notes.append(f"{ROLE_NAMES[role]}: свои настройки не подошли ({str(e)[:160]}), поэтому ответила основная "
                         f"модель {mc.get('model')}. Проверь {FIELD_NAMES[role]} в настройках.")
        return got


def _num01(v, default=0.5) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, x))


def extract_json(text: str) -> dict | None:
    """Достаёт объект JSON из ответа, даже если модель обернула его в ```json или добавила слова."""
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else None
    except json.JSONDecodeError:
        pass
    start = t.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            c = t[i]
            if in_str:
                esc = (c == "\\") and not esc
                if c == '"' and not esc:
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(t[start:i + 1])
                        if isinstance(v, dict):
                            return v
                    except json.JSONDecodeError:
                        break
                    break
        start = t.find("{", start + 1)
    return None


def clean_advice(d: dict | None) -> dict | None:
    if not d or d.get("verdict") not in VERDICTS:
        return None
    s = lambda k: str(d.get(k) or "").strip()[:1500]
    action = d.get("action") if d.get("action") in ACTIONS else \
        {"delete_ok": "trash", "quarantine": "quarantine"}.get(d["verdict"], "none")
    points = lambda k, n: [str(x).strip()[:300] for x in (d.get(k) if isinstance(d.get(k), list) else []) if str(x).strip()][:n]
    return {"verdict": d["verdict"], "what_is_it": s("what_is_it"), "why_here": s("why_here"),
            "if_deleted": s("if_deleted"), "action": action, "confidence": _num01(d.get("confidence")),
            "need_content": bool(d.get("need_content")), "inside": points("inside", 8), "save_first": points("save_first", 8)}


def clean_guard(d: dict | None) -> dict | None:
    if not d or d.get("verdict") not in VERDICTS:
        return None
    issues = d.get("issues") if isinstance(d.get("issues"), list) else []
    return {"agree": bool(d.get("agree")), "verdict": d["verdict"], "confidence": _num01(d.get("confidence")),
            "issues": [str(x).strip()[:400] for x in issues if str(x).strip()][:6]}


def need_guard(mode: str, advice: dict, min_conf: float) -> bool:
    if mode == "off":
        return False
    if mode == "always":
        return True
    # risky: проверяем всё, что предлагает удалить, и всё, в чём советчик не уверен
    return advice["verdict"] in ("delete_ok", "quarantine") or advice["confidence"] < min_conf


def merge(advice: dict, guard: dict | None, safety_ok: bool) -> dict:
    """Итоговый вердикт и что можно предложить сделать."""
    verdicts = [advice["verdict"]] + ([guard["verdict"]] if guard else [])
    final = max(verdicts, key=CAUTION.get)
    confs = [advice["confidence"]] + ([guard["confidence"]] if guard else [])
    low = all(c < LOW_CONFIDENCE for c in confs)
    if low and final == "delete_ok":
        final = "quarantine"  # обе не уверены: удаление не предлагаем, самое смелое здесь карантин
    if not safety_ok:
        final = "never"
    can_trash = safety_ok and final == "delete_ok"
    can_quarantine = safety_ok and final in ("delete_ok", "quarantine")
    disagree = bool(guard) and (not guard["agree"] or guard["verdict"] != advice["verdict"])
    return {"verdict": final, "title": TITLES[final], "can_trash": can_trash, "can_quarantine": can_quarantine,
            "low_confidence": low, "disagree": disagree}


def _ask_json(cfg: dict, system: str, text: str, images, clean, usage_out: list, should_stop,
              on_delta=None) -> dict | None:
    """Спрашивает и разбирает JSON. Если не разобралось, просит ещё раз, один раз."""
    turns = [core.Turn("user", text, list(images or []))]
    for attempt in range(2):
        u: dict = {}
        reply, _ = core.ask(cfg, system, turns, on_delta=on_delta or (lambda d: None), should_stop=should_stop, usage=u)
        usage_out.append(u)
        got = clean(extract_json(reply))
        if got or should_stop():
            return got
        turns = turns + [core.Turn("assistant", reply or "(пусто)"),
                         core.Turn("user", "Ответ не разобрался. Пришли только один объект JSON строго по формату, "
                                           "без пояснений и без ```.")]
    return None


# ------------------------------------------------------------------ перепроверка обычных ответов Репетитора
ANSWER_VERDICTS = ("ok", "issues", "wrong")
ANSWER_CHECK_MODES = ("button", "always", "off")
ANSWER_DETAILS = ("short", "medium", "full")  # подробность итога: коротко (как было), средне, развёрнуто
ANSWER_DETAIL_TOKENS = {"short": 1500, "medium": 2500, "full": 4500}
ANSWER_DETAIL_TEXT = {
    "short": ("Подробность ответа: коротко. issues: каждая ошибка одной фразой, что не так и почему. "
              "fix: 1–4 предложения. checked: оставь пустым."),
    "medium": ("Подробность ответа: средне. issues: каждая ошибка в 1–2 предложениях: что именно неверно, почему и к чему "
               "приведёт, если сделать как в ответе. fix: как правильно, 2–6 предложений, по шагам, если шагов несколько. "
               "checked: 2–3 предложения: что именно ты проверил (пункты меню, шаги, утверждения) и на чём основан вывод. "
               "checked заполняй и тогда, когда ошибок нет."),
    "full": ("Подробность ответа: развёрнуто. Пройди ответ по порядку, шаг за шагом. issues: каждая ошибка в 2–4 "
             "предложениях: что сказано в ответе, как на самом деле, почему ты так считаешь (что видно на снимке, как это "
             "устроено в программе) и что случится, если сделать по ответу. fix: полный правильный порядок действий, "
             "каждый шаг с новой строки и с номером («1. …»), с точными названиями меню и кнопок. checked: 4–8 предложений: "
             "какие шаги и утверждения ты проверил и что с каждым из них, что не удалось проверить по снимку и вопросу и "
             "насколько ты уверен. checked заполняй и тогда, когда ошибок нет. Не раздувай текст ради длины: пиши только "
             "то, что поможет ученице."),
}


def answer_detail(v) -> str:
    return v if v in ANSWER_DETAILS else "short"


def answer_guard_prompt(base: str, detail: str) -> str:
    """Задание подстраховщику ответов: общий текст и подробность, выбранная в настройках."""
    return base.rstrip() + "\n\n" + ANSWER_DETAIL_TEXT[answer_detail(detail)]


def clean_answer_check(d: dict | None) -> dict | None:
    if not d or d.get("verdict") not in ANSWER_VERDICTS:
        return None
    issues = d.get("issues") if isinstance(d.get("issues"), list) else []
    issues = [str(x).strip()[:1500] for x in issues if str(x).strip()][:10]
    verdict = d["verdict"]
    if verdict != "ok" and not issues and not str(d.get("fix") or "").strip():
        verdict = "ok"  # «есть ошибки», но ни одной не названо: считать нечего
    return {"verdict": verdict, "issues": issues if verdict != "ok" else [],
            "fix": str(d.get("fix") or "").strip()[:4000] if verdict != "ok" else "",
            "checked": str(d.get("checked") or "").strip()[:3000], "confidence": _num01(d.get("confidence"))}


def answer_for_check(text: str) -> str:
    """Ответ для проверки: без устной части (она повторяет текст), пометки и схемы заменены словами."""
    t = re.sub(r"```speak[^\n]*\n.*?```", "", text or "", flags=re.S)
    t = re.sub(r"```overlay[^\n]*\n.*?```", "[тут на снимке пометка: обведено место, куда нажать]", t, flags=re.S)
    t = re.sub(r"```svg[^\n]*\n.*?```", "[тут схема-картинка]", t, flags=re.S)
    return t.strip()


def check_text(program_title: str, question: str, answer: str, about: str = "") -> str:
    """about: досье и обзор, если это разговор о файле: без них подстраховщику не с чем сверить ответ."""
    head = (f"Это разговор о файле или папке с её компьютера, а не о программе. Вот что Репетитор о них знает:\n<<<\n{about[:24000]}\n>>>"
            if about else f"Чему учит Репетитор: {program_title}.")
    return (f"{head}\n\nВопрос ученицы:\n<<<\n{(question or '(только картинка)').strip()[:4000 if not about else 16000]}"
            f"\n>>>\n\nОтвет Репетитора:\n<<<\n{answer_for_check(answer)[:12000]}\n>>>")


def dossier_text(d: dict, inside: str = "") -> str:
    """Что уходит модели о файле или папке. inside: обзор папки или содержимое файла словами (filechat.look)."""
    out = "Досье (собрано программой, а не человеком):\n" + json.dumps(dossier.for_model(d), ensure_ascii=False, indent=1)
    return out + ("\n\n" + inside if inside else "")


def advise(cfg: dict, prompts: dict, d: dict, inside: str = "", images=None, should_stop=lambda: False) -> dict:
    """Полный разбор одного файла или папки: советчик, при надобности подстраховщик, итог.
    Возвращает {"advice", "guard", "final", "usage": {"advisor": [...], "guard": [...]}, "error"}."""
    usage = {"advisor": [], "guard": []}
    notes: list[str] = []
    text = dossier_text(d, inside)
    # с содержимым есть над чем подумать, а рассуждения входят в тот же предел: обычных 2000 на них не хватало бы
    extra = {"max_tokens": int(cfg.get("max_tokens", 4096) or 4096)} if inside else None

    def ask(role: str, said: str, clean):
        try:
            return call_role(cfg, role, prompts[role], said, images, clean, usage[role], should_stop, extra=extra, notes=notes)
        except core.ApiError as e:
            if not images or not core.sees_no_pictures(e) or should_stop():
                raise
            log.info("%s: once more without pictures (%s)", role, e)
            got = call_role(cfg, role, prompts[role], said, None, clean, usage[role], should_stop, extra=extra, notes=notes)
            notes.append(f"{ROLE_NAMES[role]}: эта модель не принимает картинки, поэтому ответ только по списку и текстам.")
            return got
    advice = ask("advisor", text, clean_advice)
    if not advice:
        return {"error": "Советчик ответил не по формату. Попробуй ещё раз или выбери другую модель.", "usage": usage,
                "notes": notes}
    guard = None
    mode = str(cfg.get("guard_mode") or "risky")
    mode = mode if mode in GUARD_MODES else "risky"
    if need_guard(mode, advice, _num01(cfg.get("guard_min_confidence"), 0.7)) and not should_stop():
        gtext = text + "\n\nМнение советчика:\n" + json.dumps(advice, ensure_ascii=False, indent=1)
        problem = "Подстраховщик не смог ответить, поэтому удаление не предлагаю."
        try:
            guard = ask("guard", gtext, clean_guard)
        except core.ApiError as e:
            guard, problem = None, f"{e} Поэтому удаление не предлагаю."
        if guard is None:
            # подстраховщик не ответил: считаем, что он не согласен, и не удаляем
            guard = {"agree": False, "verdict": "keep", "confidence": 0.0, "issues": [problem]}
    final = merge(advice, guard, bool(d.get("safety", {}).get("allowed")))
    return {"advice": advice, "guard": guard, "final": final, "usage": usage, "notes": notes}
