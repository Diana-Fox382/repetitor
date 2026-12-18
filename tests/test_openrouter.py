"""Каталог, настройки и транспорт OpenRouter, без реальных ключей."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connections
import core
import openrouter_catalog as catalog


class TestOpenRouter(unittest.TestCase):
    def result(self, status, contents=None):
        r = MagicMock(status_code=status)
        r.json.return_value = contents
        r.__enter__.return_value = r
        return r

    def test_catalog_keeps_only_text_with_vision_first(self):
        with patch.object(catalog.requests, "get", return_value=self.result(200, {"data": [
            {"id": "org/text", "name": "A Text", "architecture": {"output_modalities": ["text"]}},
            {"id": "org/vision:free", "name": "Z Vision", "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "org/vision:free", "name": "Duplicate"},
            {"id": "<fake>"},
            {"id": "org/nochat", "architecture": {"output_modalities": ["image"]}},
        ]})) as g:
            result = catalog.models("fixture-key")
        self.assertEqual([m["id"] for m in result], ["org/vision:free", "org/text"])
        self.assertEqual([m["images"] for m in result], [True, False])
        self.assertEqual(g.call_args.args[0], connections.OPENROUTER_URL + "/models/user")
        self.assertEqual(g.call_args.kwargs["headers"]["Authorization"], "Bearer fixture-key")
        self.assertFalse(g.call_args.kwargs["allow_redirects"])
        self.assertEqual(g.call_args.kwargs["params"]["output_modalities"], "text")

    def test_flash_direct_answers_are_limited_to_openrouter_route(self):
        base = {"base_url": connections.OPENROUTER_URL, "api_format": "openrouter", "api_key": "fixture"}
        for model in ("deepseek/deepseek-v4.1-flash", "deepseek/deepseek-v4.1-flash-1214",
                      "deepseek/deepseek-v4.1-flash-1017:tee"):
            for stream in (True, False):
                _, _, body = core.build_request(base | {"model": model}, "", [], stream)
                self.assertEqual(body["reasoning"], {"effort": "none"})
                self.assertEqual(body["max_tokens"], 4096)
        _, _, body = core.build_request(base | {"model": "deepseek/deepseek-v4-pro"}, "", [], True)
        self.assertNotIn("reasoning", body)
        proxy = dict(base, api_format="openai", base_url="https://proxy.invalid/v1",
                     model="deepseek/deepseek-v4.1-flash-1214")
        _, _, body = core.build_request(proxy, "", [], True)
        self.assertNotIn("reasoning", body)

    def test_page_two_and_safe_errors(self):
        with patch.object(catalog, "_LIMIT", 2), patch.object(catalog.requests, "get", side_effect=[
            self.result(200, {"data": [{"id": "org/first"}, {"id": "org/second"}]}),
            self.result(200, {"data": [{"id": "org/third"}]}),
        ]) as g:
            self.assertEqual(len(catalog.models("fixture-key")), 3)
            self.assertEqual(g.call_args.kwargs["params"]["offset"], 2)
        for status in [301, 401, 403, 429, 500]:
            with patch.object(catalog.requests, "get", return_value=self.result(status, "fixture-key")):
                with self.assertRaisesRegex(ValueError, "OpenRouter") as error:
                    catalog.models("fixture-key")
                self.assertNotIn("fixture-key", str(error.exception))

    def test_key_and_models_stay_separate(self):
        cfg = connections.load({"base_url": "https://example.invalid/v1", "api_key": "external", "model": "ext/vision"})
        orig = cfg["active_profile"]
        self.assertEqual(connections.openrouter_saved_key(cfg, orig), "")
        form = {"base_url": connections.OPENROUTER_URL, "api_format": "openrouter", "api_key": "fixture-or"}
        with self.assertRaisesRegex(ValueError, "отдельное"):
            connections.save(cfg, form | {"profile_id": orig})
        new = connections.save(cfg, form)
        self.assertEqual(core.needs_setup(new), True)
        pid = new["active_profile"]
        self.assertEqual(connections.openrouter_saved_key(new, pid), "fixture-or")
        new = connections.save(new, form | {"api_key": "", "profile_id": pid, "model": "org/vision", "model_name": "Имя", "price_in": 2})
        again = connections.save(new, form | {"api_key": "", "profile_id": pid, "model": "org/vision", "catalog_pick": True})
        self.assertEqual(len(again["connection_profiles"]), 2)
        self.assertEqual(len(again["connection_profiles"][1]["models"]), 1)
        self.assertEqual(connections.fields(again)["model_name"], "Имя")
        self.assertEqual(connections.fields(again)["price_in"], 2)
        url, headers, body = core.build_request(again, "Урок", [core.Turn("user", "Вопрос")], False)
        self.assertEqual(url, connections.OPENROUTER_URL + "/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer fixture-or")
        self.assertEqual(body["model"], "org/vision")
        with self.assertRaises(core.ApiError):
            core.build_request(again | {"base_url": "https://evil.invalid/"}, "", [], False)
        self.assertEqual(connections.select(again, orig)["api_key"], "external")


if __name__ == "__main__":
    unittest.main()
