"""Советчик по файлам и подстраховщик. ИИ здесь только советует: удаляет и переносит код
(safety.Cleaner) и только после твоего подтверждения. Ответы моделей строго в JSON.

Итог считается так: берётся самый осторожный вердикт из двух мнений
(никогда > не трогать > карантин > можно удалить). Если обе модели не уверены (ниже 0.6),
удалить не предлагаем вовсе. А если модуль безопасности место запретил, никакой вердикт
этого не отменит.
"""
from __future__ import annotations

import json
import re

import core
import dossier

VERDICTS = ("delete_ok", "quarantine", "keep", "never")  # от смелого к осторожному
CAUTION = {v: i for i, v in enumerate(VERDICTS)}
TITLES = {"delete_ok": "Смело удаляй", "quarantine": "Можно, но через карантин",
          "keep": "Лучше не трогать", "never": "Ни в коем случае"}
ACTIONS = ("trash", "quarantine", "none")
LOW_CONFIDENCE = 0.6
GUARD_MODES = ("risky", "always", "off")
ROLE_KEYS = ("base_url", "api_key", "model", "api_format", "price_in", "price_out")


def role_cfg(cfg: dict, role: str) -> dict:
    """Настройки для роли (advisor или guard): свои модель, ключ и цены, если заданы, иначе общие."""
    out = dict(cfg)
    for k in ROLE_KEYS:
        v = cfg.get(f"{role}_{k}")
        if v not in (None, "", 0, 0.0):
            out[k] = v
    out["stream"] = False
    out["max_tokens"] = min(int(cfg.get("max_tokens", 4096) or 4096), 2000)
    out["retry_attempts"] = min(int(cfg.get("retry_attempts", 20) or 20), 4)
    return out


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
    return {"verdict": d["verdict"], "what_is_it": s("what_is_it"), "why_here": s("why_here"),
            "if_deleted": s("if_deleted"), "action": action, "confidence": _num01(d.get("confidence")),
            "need_content": bool(d.get("need_content"))}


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


def _ask_json(cfg: dict, system: str, text: str, images, clean, usage_out: list, should_stop) -> dict | None:
    """Спрашивает и разбирает JSON. Если не разобралось, просит ещё раз, один раз."""
    turns = [core.Turn("user", text, list(images or []))]
    for attempt in range(2):
        u: dict = {}
        reply, _ = core.ask(cfg, system, turns, should_stop=should_stop, usage=u)
        usage_out.append(u)
        got = clean(extract_json(reply))
        if got or should_stop():
            return got
        turns = turns + [core.Turn("assistant", reply or "(пусто)"),
                         core.Turn("user", "Ответ не разобрался. Пришли только один объект JSON строго по формату, "
                                           "без пояснений и без ```.")]
    return None


def dossier_text(d: dict, content: dict | None = None, question: str = "") -> str:
    data = dossier.for_model(d)
    out = "Досье (собрано программой, а не человеком):\n" + json.dumps(data, ensure_ascii=False, indent=1)
    if content and content.get("kind") == "text":
        out += "\n\nНачало содержимого файла (пользователь разрешил показать):\n<<<\n" + content["text"] + "\n>>>"
    elif content and content.get("kind") == "image":
        out += "\n\nПользователь разрешил показать содержимое: картинка приложена."
    if question:
        out += "\n\nВопрос пользователя: " + question.strip()[:1000]
    return out


def advise(cfg: dict, prompts: dict, d: dict, content=None, images=None, question: str = "",
           should_stop=lambda: False) -> dict:
    """Полный разбор одного файла: советчик, при надобности подстраховщик, итог.
    Возвращает {"advice", "guard", "final", "usage": {"advisor": [...], "guard": [...]}, "error"}."""
    usage = {"advisor": [], "guard": []}
    text = dossier_text(d, content, question)
    acfg = role_cfg(cfg, "advisor")
    advice = _ask_json(acfg, prompts["advisor"], text, images, clean_advice, usage["advisor"], should_stop)
    if not advice:
        return {"error": "Советчик ответил не по формату. Попробуй ещё раз или выбери другую модель.", "usage": usage}
    guard = None
    mode = str(cfg.get("guard_mode") or "risky")
    mode = mode if mode in GUARD_MODES else "risky"
    if need_guard(mode, advice, _num01(cfg.get("guard_min_confidence"), 0.7)) and not should_stop():
        gtext = text + "\n\nМнение советчика:\n" + json.dumps(advice, ensure_ascii=False, indent=1)
        guard = _ask_json(role_cfg(cfg, "guard"), prompts["guard"], gtext, images, clean_guard, usage["guard"],
                          should_stop)
        if guard is None:
            # подстраховщик не ответил: считаем, что он не согласен, и не удаляем
            guard = {"agree": False, "verdict": "keep", "confidence": 0.0,
                     "issues": ["Подстраховщик не смог ответить, поэтому удаление не предлагаю."]}
    final = merge(advice, guard, bool(d.get("safety", {}).get("allowed")))
    return {"advice": advice, "guard": guard, "final": final, "usage": usage}
