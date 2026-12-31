"""Сколько стоят ответы.

Сервер модели присылает вместе с ответом, сколько токенов ушло: на входе (вопрос, история,
снимки, инструкции) и на выходе (сам ответ). Цены за миллион токенов берутся из настроек
(их видно в кабинете провайдера). Итоги по дням лежат в usage.json рядом с программой и
никуда не отправляются.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("tutor")
KEEP_DAYS = 400


def _num(v, default: float = 0.0) -> float:
    try:
        x = float(str(v).replace(",", ".").replace(" ", "").replace(" ", ""))
    except (TypeError, ValueError):
        return default
    return x if x >= 0 else default


def prices(cfg: dict) -> tuple[float, float, float, str]:
    """(вход, выход, вход из кэша, валюта) за миллион токенов. Нули: цены не заданы."""
    p_in, p_out = _num(cfg.get("price_in")), _num(cfg.get("price_out"))
    p_cached = _num(cfg.get("price_cached"), -1)
    if p_cached < 0:
        p_cached = p_in  # цены кэша не знаем: считаем как обычный вход, сумма выйдет не меньше настоящей
    cur = str(cfg.get("price_currency") or "₽").strip()[:4] or "₽"
    return p_in, p_out, p_cached, cur


def cost(usage: dict, cfg: dict) -> float | None:
    p_in, p_out, p_cached, _ = prices(cfg)
    if not (p_in or p_out):
        return None
    inp, out = int(usage.get("in") or 0), int(usage.get("out") or 0)
    cached = min(int(usage.get("cached") or 0), inp)
    return ((inp - cached) * p_in + cached * p_cached + out * p_out) / 1_000_000


def record(usage: dict | None, cfg: dict) -> dict | None:
    """Токены ответа и его цена, как они сохраняются у реплики. None, если сервер ничего не прислал."""
    if not usage or not (usage.get("in") or usage.get("out")):
        return None
    c = cost(usage, cfg)
    rec = {"in": int(usage.get("in") or 0), "out": int(usage.get("out") or 0),
           "cached": int(usage.get("cached") or 0), "cost": None if c is None else round(c, 6),
           "currency": prices(cfg)[3]}
    return rec


def together(rec: dict | None, more: list) -> dict | None:
    """Ответ вместе с запросами, которые помогли ему потом (второй взгляд на пометки). Сам rec не меняется."""
    if not more:
        return rec
    out = dict(rec or {"in": 0, "out": 0, "cached": 0, "cost": 0.0, "currency": more[0].get("currency")})
    for m in more:
        for k in ("in", "out", "cached"):
            out[k] = int(out.get(k) or 0) + int(m.get(k) or 0)
        out["cost"] = None if out.get("cost") is None or m.get("cost") is None else round(out["cost"] + m["cost"], 6)
    return out | {"looks": len(more)}


class Ledger:
    """Итоги по дням: сколько токенов и денег, сколько ответов."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("days"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"v": 1, "days": {}}

    def add(self, rec: dict | None, when: float | None = None, kind: str = "answer") -> None:
        if not rec:
            return
        day = time.strftime("%Y-%m-%d", time.localtime(when if when is not None else time.time()))
        with self._lock:
            try:
                data = self._read()
                d = data["days"].setdefault(day, {"in": 0, "out": 0, "cached": 0, "answers": 0, "calls": 0,
                                                  "cost": 0.0, "priced": 0})
                d["in"] += int(rec.get("in") or 0)
                d["out"] += int(rec.get("out") or 0)
                d["cached"] += int(rec.get("cached") or 0)
                d["calls"] += 1
                if kind == "answer":
                    d["answers"] += 1
                if rec.get("cost") is not None:
                    d["cost"] = round(d["cost"] + float(rec["cost"]), 6)
                    d["priced"] += 1
                    data["currency"] = rec.get("currency") or data.get("currency") or "₽"
                for old in sorted(data["days"])[:-KEEP_DAYS]:
                    data["days"].pop(old, None)
                tmp = self.path.with_name(self.path.name + ".part")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
                os.replace(tmp, self.path)
            except Exception:
                log.exception("usage ledger")

    def totals(self, now: float | None = None) -> dict:
        data = self._read()
        t = time.localtime(now if now is not None else time.time())
        today, month = time.strftime("%Y-%m-%d", t), time.strftime("%Y-%m", t)

        def sum_days(keys):
            out = {"in": 0, "out": 0, "cached": 0, "answers": 0, "calls": 0, "cost": 0.0, "priced": 0}
            for k in keys:
                d = data["days"].get(k) or {}
                for f in out:
                    out[f] += d.get(f, 0) or 0
            out["cost"] = round(out["cost"], 4)
            out["tokens"] = out["in"] + out["out"]
            return out

        return {"today": sum_days([today]), "month": sum_days([k for k in data["days"] if k.startswith(month)]),
                "month_index": t.tm_mon, "currency": data.get("currency") or "₽"}
