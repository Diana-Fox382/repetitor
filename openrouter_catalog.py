"""Подгружает модели OpenRouter с учётом настроек привязанного ключа."""
from __future__ import annotations

import re

import requests

from connections import OPENROUTER_URL

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}")
_LIMIT = 500
_MAX_PAGES = 4


def models(key: str) -> list[dict]:
    if not re.fullmatch(r"[!-~]{1,512}", key):
        raise ValueError("Вставь ключ API OpenRouter без пробелов.")
    found = {}
    for page in range(_MAX_PAGES):
        try:
            with requests.get(
                OPENROUTER_URL + "/models/user",
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                params={"limit": _LIMIT, "offset": page * _LIMIT, "output_modalities": "text"},
                timeout=(5, 7), allow_redirects=False,
            ) as response:
                if response.status_code in (401, 403):
                    raise ValueError("OpenRouter не принял ключ. Проверь его или вставь новый.")
                if response.status_code == 429:
                    raise ValueError("OpenRouter просит немного подождать. Обнови список позже.")
                if response.status_code != 200:
                    raise ValueError("OpenRouter не отдал список моделей. Попробуй обновить.")
                try:
                    payload = response.json()
                except ValueError:
                    raise ValueError("OpenRouter вернул непонятный список моделей.") from None
        except requests.exceptions.RequestException:
            raise ValueError("Не удалось подключиться к OpenRouter. Проверь интернет и обнови список.") from None
        entries = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(entries, list) or len(entries) > _LIMIT:
            raise ValueError("OpenRouter вернул непонятный список моделей.")
        for item in entries:
            if not isinstance(item, dict):
                continue
            ident = item.get("id", "")
            if not isinstance(ident, str) or not _ID.fullmatch(ident):
                continue
            architecture = item.get("architecture")
            architecture = architecture if isinstance(architecture, dict) else {}
            inputs = architecture.get("input_modalities")
            outputs = architecture.get("output_modalities")
            if isinstance(outputs, list) and "text" not in outputs:
                continue
            name = item.get("name")
            name = " ".join(name.split())[:160] if isinstance(name, str) else ""
            has_images = isinstance(inputs, list) and "image" in inputs
            found.setdefault(ident, {"id": ident, "name": name or ident, "images": has_images})
        if len(entries) < _LIMIT:
            return sorted(found.values(), key=lambda x: (not x["images"], x["name"].casefold(), x["id"]))
    raise ValueError("Список OpenRouter слишком большой. Попробуй обновить позже.")
