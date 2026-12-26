"""Именованные наборы озвучки. Ключ Fish, микрофон и горячие клавиши общие."""
from __future__ import annotations

import uuid

DEFAULTS = {"tts_engine": "silero", "fish_voice": "", "fish_model": "s3-pro-free", "fish_speed": 1.0, "fish_pitch": 0.0, "tts_speaker": "aidar",
            "rvc_model": "", "rvc_index": "", "rvc_pitch": 0,
            "rvc_index_rate": 0.66, "voice_gender": "auto"}
KEYS = tuple(DEFAULTS)
TEACHER_ROLES = ("strict", "soft", "loving", "fan")


def values(source):
    return {k: source.get(k, default) if source.get(k) is not None else default
            for k, default in DEFAULTS.items()}


def load(cfg):
    """Подхватить текущий голос старой версии без изменений и повторного ввода."""
    used, presets = set(), []
    raw = cfg.get("voice_presets")
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        ident, name = entry.get("id"), entry.get("name")
        if not isinstance(ident, str) or not ident or ident in used or not isinstance(name, str) or not name.strip():
            continue
        used.add(ident)
        # модель и темп раньше были общими: у голосов, сохранённых тогда, остаются прежние
        shared = {k: cfg[k] for k in ("fish_model", "fish_speed") if cfg.get(k) is not None}
        presets.append({"id": ident, "name": name.strip()[:100], **values(shared | entry)})
    active = cfg.get("active_voice_preset")
    if not isinstance(active, str) or active not in used:
        active = "original-voice"
        while active in used:
            active = uuid.uuid4().hex
        presets.insert(0, {"id": active, "name": "Мой голос", **values(cfg)})
    # Верхний уровень остаётся источником для активного голоса, в том числе
    # если пользователь менял старый config.json вручную.
    return sync(dict(cfg, voice_presets=presets, active_voice_preset=active))


def sync(cfg):
    selected = cfg["active_voice_preset"]
    presets = [p | values(cfg) if p["id"] == selected else p for p in cfg["voice_presets"]]
    out = dict(cfg, voice_presets=presets)
    out["teacher_voices"] = teacher_voices(out)
    return out


def public(cfg):
    return {"active": cfg["active_voice_preset"], "teachers": teacher_voices(cfg),
            "items": [{"id": p["id"], "name": p["name"]} for p in cfg["voice_presets"]]}


def find(cfg, ident):
    return next((p for p in cfg["voice_presets"] if p["id"] == ident), None)


def save(cfg, ident, name, fields):
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError("Введи название голоса (до 100 символов).")
    if ident and not find(cfg, ident):
        raise ValueError("Этот голос больше не найден. Открой настройки заново.")
    data = cfg | values(fields)
    if "fish_api_key" in fields:
        data["fish_api_key"] = fields["fish_api_key"]
    if not ident:
        ident = uuid.uuid4().hex
        presets = [*cfg["voice_presets"], {"id": ident, "name": name, **values(fields)}]
    else:
        presets = [p | {"name": name} | values(fields) if p["id"] == ident else p for p in cfg["voice_presets"]]
    return dict(data, voice_presets=presets, active_voice_preset=ident)


def teacher_voices(cfg):
    data = cfg.get("teacher_voices")
    if not isinstance(data, dict):
        return {}
    available = {p["id"] for p in cfg.get("voice_presets", [])}
    return {role: ident for role, ident in data.items()
            if role in TEACHER_ROLES and isinstance(ident, str) and ident in available}


def for_teacher(cfg, role):
    ident = teacher_voices(cfg).get(role)
    preset = find(cfg, ident) if ident else None
    # Настройки транспорта, Fish API key и микрофона не входят в набор голоса.
    return cfg | values(preset) if preset else cfg
