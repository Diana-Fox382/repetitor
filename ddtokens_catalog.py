"""Список моделей DDTokens, доступных токену выбранного подключения."""
from __future__ import annotations

import json
import re

import requests

from connections import ddtokens_origin

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}")
_MAX_BYTES = 2_000_000
_MAX_MODELS = 10_000


def models(origin: str, key: str) -> list[dict]:
    if not origin or ddtokens_origin(origin) != origin:
        raise ValueError("Неизвестный адрес DDTokens.")
    if not re.fullmatch(r"[!-~]{1,512}", key):
        raise ValueError("Вставь ключ API DDTokens без пробелов.")
    try:
        with requests.get(
            origin + "/v1/models",
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            timeout=(5, 8), allow_redirects=False, stream=True,
        ) as response:
            if response.status_code in (401, 403):
                raise ValueError("DDTokens не принял ключ или не дал доступ к каталогу.")
            if response.status_code == 429:
                raise ValueError("DDTokens просит подождать. Обнови список позже.")
            if response.status_code != 200:
                raise ValueError("DDTokens не отдал список моделей. Можно ввести ID вручную.")
            data = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                data.extend(chunk)
                if len(data) > _MAX_BYTES:
                    raise ValueError("DDTokens вернул слишком большой список моделей.")
            try:
                payload = json.loads(data)
            except (ValueError, RecursionError):
                raise ValueError("DDTokens вернул непонятный список моделей.") from None
    except requests.exceptions.RequestException:
        raise ValueError("Не удалось подключиться к DDTokens. Попробуй обновить список.") from None
    entries = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(entries, list) or len(entries) > _MAX_MODELS:
        raise ValueError("DDTokens вернул непонятный список моделей.")
    found = {}
    for item in entries:
        ident = item.get("id") if isinstance(item, dict) else None
        if isinstance(ident, str) and _ID.fullmatch(ident):
            name = item.get("name")
            name = " ".join(name.split())[:160] if isinstance(name, str) else ""
            found.setdefault(ident, {"id": ident, "name": name or ident})
    return sorted(found.values(), key=lambda x: (x["name"].casefold(), x["id"]))
