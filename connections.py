"""Локальные подключения: у одного адреса и ключа может быть много моделей.

Верхнеуровневые поля config.json остаются зеркалом выбранной пары. Старый
config.json с одним подключением подхватывается без повторного ввода ключа.
"""
from __future__ import annotations

import copy
import math
import uuid
from urllib.parse import urlsplit


PROVIDER_FIELDS = ("api_format", "base_url", "api_key")
MODEL_FIELDS = ("model", "price_in", "price_out", "price_cached", "price_currency")
TRANSPORT_FIELDS = PROVIDER_FIELDS + MODEL_FIELDS
FORMATS = ("openai", "anthropic", "openrouter")
OPENROUTER_URL = "https://openrouter.ai/api/v1"


def openrouter_url(addr: str) -> bool:
    return _text(addr).rstrip("/") == OPENROUTER_URL


def openrouter_saved_key(cfg: dict, profile_id: str) -> str:
    p = _find(cfg.get("connection_profiles", []), profile_id)
    return p["api_key"] if p and openrouter_url(p["base_url"]) else ""


_DDTOKENS_HOSTS = ("apiddt.com", "ddtnew.com")


def ddtokens_origin(addr: str) -> str:
    """Каталог принимает ключи только на известных HTTPS-адресах DDTokens."""
    try:
        u = urlsplit(_text(addr))
        if (u.scheme == "https" and u.hostname in _DDTOKENS_HOSTS
                and u.netloc.lower() == u.hostname
                and u.path.rstrip("/") in ("", "/v1") and not u.query and not u.fragment):
            return "https://" + u.hostname
    except ValueError:
        pass
    return ""


def ddtokens_saved_key(cfg: dict, profile_id: str, origin: str) -> str:
    p = _find(cfg.get("connection_profiles", []), profile_id)
    return p["api_key"] if p and origin and ddtokens_origin(p["base_url"]) == origin else ""


def _text(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def _price(v, default=0.0) -> float:
    try:
        n = float(str(v).replace(",", "."))
        return round(min(n, 1_000_000.0), 4) if n >= 0 and math.isfinite(n) else default
    except (ValueError, TypeError):
        return default


def _model(data: dict, uid: str, name: str) -> dict:
    return {
        "id": uid,
        "name": _text(name)[:100],
        "model": _text(data.get("model")),
        "price_in": _price(data.get("price_in")),
        "price_out": _price(data.get("price_out")),
        # -1: цену кешированных токенов отдельно не задали
        "price_cached": _price(data.get("price_cached"), -1.0),
        "price_currency": _text(data.get("price_currency"))[:4] or "₽",
    }


def _provider(data: dict) -> dict:
    fmt = data.get("api_format")
    return {
        "api_format": fmt if fmt in FORMATS else "openai",
        "base_url": _text(data.get("base_url")),
        "api_key": _text(data.get("api_key")),
    }


def _find(items, uid):
    return next((x for x in items if x["id"] == uid), None)


def _host(addr: str) -> str:
    try:
        return urlsplit(addr).hostname or ""
    except ValueError:
        return ""


def same_origin(a: str, b: str) -> bool:
    try:
        x, y = urlsplit(a), urlsplit(b)
        return bool(x.hostname and (x.scheme, x.hostname, x.port) == (y.scheme, y.hostname, y.port))
    except ValueError:
        return False


def _caption(p: dict) -> str:
    return p["name"] or _host(p["base_url"]) or "Подключение"


def _apply(cfg: dict, profiles: list, profile_id: str) -> dict:
    p = _find(profiles, profile_id)
    if p is None:
        return dict(cfg, connection_profiles=profiles, active_profile="")
    m = _find(p["models"], p["active_model"])
    fields = {k: p[k] for k in PROVIDER_FIELDS}
    if m is None:
        m = _model({}, "", "")
    fields.update({k: m[k] for k in MODEL_FIELDS})
    return dict(cfg, **fields, connection_profiles=profiles, active_profile=p["id"])


def load(cfg: dict) -> dict:
    """Нормализует данные с диска и подхватывает единственное старое подключение."""
    raw = cfg.get("connection_profiles")
    profiles, seen = [], set()
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict) or not (pid := _text(p.get("id"))) or pid in seen:
            continue
        seen.add(pid)
        models, model_ids = [], set()
        entries = p.get("models")
        for m in entries if isinstance(entries, list) else []:
            if (not isinstance(m, dict) or not (mid := _text(m.get("id")))
                    or mid in model_ids or not _text(m.get("model"))):
                continue
            model_ids.add(mid)
            models.append(_model(m, mid, m.get("name", "")))
        active = _text(p.get("active_model"))
        if active not in model_ids:
            active = models[0]["id"] if models else ""
        profiles.append(dict(_provider(p), id=pid, name=_text(p.get("name"))[:100],
                             models=models, active_model=active))
    if not profiles and any(_text(cfg.get(k)) for k in ("base_url", "api_key", "model")):
        models = [_model(cfg, "legacy-model", "")] if _text(cfg.get("model")) else []
        profiles.append(dict(_provider(cfg), id="legacy", name="", models=models,
                             active_model=models[0]["id"] if models else ""))
    active = _text(cfg.get("active_profile"))
    if not _find(profiles, active):
        active = profiles[0]["id"] if profiles else ""
    return _apply(cfg, profiles, active)


def public(cfg: dict) -> dict:
    """Для быстрых списков: только подписи и непрозрачные идентификаторы, без ключей."""
    return {
        "active": cfg.get("active_profile", ""),
        "profiles": [
            {"id": p["id"], "name": _caption(p), "active_model": p["active_model"],
             "models": [{"id": m["id"], "name": m["name"] or m["model"], "model": m["model"]} for m in p["models"]]}
            for p in cfg.get("connection_profiles", [])
        ],
    }


def fields(cfg: dict) -> dict:
    """Редактор получает только текущие не секретные поля. Пустой ключ означает «не менять»."""
    p = _find(cfg.get("connection_profiles", []), cfg.get("active_profile"))
    m = _find(p["models"], p["active_model"]) if p else None
    return {k: cfg.get(k, "") for k in ("api_format", "base_url") + MODEL_FIELDS} | {
        "profile_id": p["id"] if p else "",
        "profile_name": p["name"] if p else "",
        "model_id": m["id"] if m else "",
        "model_name": m["name"] if m else "",
        "has_key": bool(cfg.get("api_key")),
    }


def keep_role_transport(old: dict, new: dict) -> dict:
    """Не подставлять ключ от другого провайдера в отдельно настроенную роль.

    До смены подключения адрес, ключ и формат могли браться по отдельности.
    Сохраняем для такой роли прежние значения по умолчанию; её явные поля не меняем.
    Без своих ключа/адреса/формата роль по-прежнему следует за общим подключением.
    """
    if any(old.get(k) != new.get(k) for k in PROVIDER_FIELDS) and old.get("base_url"):
        for role in ("advisor", "guard"):
            binding = f"{role}_connection_base"
            if (not isinstance(new.get(binding), dict)
                    and any(_text(old.get(f"{role}_{k}")) for k in PROVIDER_FIELDS)):
                new[binding] = {k: old[k] for k in TRANSPORT_FIELDS if k in old}
    return new


def reset_edited_roles(old: dict, new: dict) -> dict:
    for role in ("advisor", "guard"):
        if any(_text(old.get(f"{role}_{k}")) != _text(new.get(f"{role}_{k}")) for k in PROVIDER_FIELDS):
            new.pop(f"{role}_connection_base", None)
    return new


def select(cfg: dict, profile_id: str, model_id: str = "") -> dict:
    profiles = copy.deepcopy(cfg.get("connection_profiles", []))
    p = _find(profiles, profile_id)
    if p is None:
        raise ValueError("Подключение больше не найдено. Открой настройки заново.")
    if model_id:
        if _find(p["models"], model_id) is None:
            raise ValueError("Эта модель не принадлежит выбранному подключению.")
        p["active_model"] = model_id
    return keep_role_transport(cfg, _apply(cfg, profiles, p["id"]))


def save(cfg: dict, data: dict) -> dict:
    """Сохраняет введённое подключение и модель без сетевой проверки."""
    return keep_role_transport(cfg, _save(cfg, data, check_address=True))


def _save(cfg: dict, data: dict, *, check_address: bool) -> dict:
    pid, mid = _text(data.get("profile_id")), _text(data.get("model_id"))
    profiles = copy.deepcopy(cfg.get("connection_profiles", []))
    p = _find(profiles, pid)
    if pid and p is None:
        raise ValueError("Подключение больше не найдено. Открой настройки заново.")
    if p is None:
        p = {"id": uuid.uuid4().hex, "models": [], "active_model": ""}
        profiles.append(p)
    values = _provider(p | data)
    if values["api_format"] == "openrouter":
        if not openrouter_url(values["base_url"]):
            raise ValueError("Для формата OpenRouter используется только официальный адрес OpenRouter.")
        values["base_url"] = OPENROUTER_URL
        if p.get("base_url") and not openrouter_url(p["base_url"]):
            raise ValueError("Для OpenRouter добавь отдельное подключение с его ключом.")
    if not values["api_key"] and "api_key" in data:
        prev_url = _text(p.get("base_url"))
        if check_address and prev_url and not same_origin(prev_url, values["base_url"]):
            raise ValueError("Адрес провайдера изменился. Введи ключ для нового адреса.")
        values["api_key"] = _text(p.get("api_key"))
    if check_address:
        url = values["base_url"]
        if not url.startswith(("https://", "http://")) or not _host(url) or any(x.isspace() for x in url):
            raise ValueError("Укажи полный адрес API: https://… или http://…")
        if not values["api_key"]:
            raise ValueError("Введи ключ, чтобы сохранить подключение.")
    p.update(values)
    p["name"] = _text(data.get("profile_name", p.get("name")))[:100]

    if data.get("catalog_pick") is True and (values["api_format"] == "openrouter" or ddtokens_origin(values["base_url"])):
        existing = next((m for m in p["models"] if m["model"] == _text(data.get("model"))), None)
        if existing:
            p["active_model"] = existing["id"]
            return _apply(cfg, profiles, p["id"])
    prev = _find(p["models"], mid)
    if mid and prev is None:
        raise ValueError("Эта модель не принадлежит выбранному подключению.")
    model = _text(data.get("model"))
    if mid and not model:
        raise ValueError("Введи ID модели из кабинета провайдера.")
    if model:
        m = _model((prev or {}) | data, mid or uuid.uuid4().hex, data.get("model_name", ""))
        if prev is not None:
            p["models"][p["models"].index(prev)] = m
        else:
            p["models"].append(m)
        p["active_model"] = m["id"]
    return _apply(cfg, profiles, p["id"])


def update_legacy(old: dict, new: dict, supplied: dict) -> dict:
    """Старый вызов save_settings с полями транспорта обновляет выбранную пару."""
    if not any(k in supplied and old.get(k) != new.get(k) for k in TRANSPORT_FIELDS):
        return new
    editor = fields(old)
    editor.update({k: new[k] for k in TRANSPORT_FIELDS if k in new})
    if not editor["profile_id"] and not any(editor.get(k) for k in ("base_url", "api_key", "model")):
        return new
    return keep_role_transport(old, _save(new, editor, check_address=False))
