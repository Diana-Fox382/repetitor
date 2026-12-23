"""Лимит Flash зависит от модели, а не от поставщика или формата API."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core

base = {"base_url": "https://ddtnew.com/v1", "api_format": "openai", "model": "deepseek-v4.1-flash"}

def body(cfg, stream=True):
    return core.build_request(cfg, "", [], stream)[2]

routes = [
    {"base_url": "https://ddtnew.com/v1", "api_format": "openai"},
    {"base_url": "https://apiddt.com/v1", "api_format": "openai"},
    {"base_url": "https://openrouter.ai/api/v1", "api_format": "openrouter"},
    {"base_url": "https://openrouter.ai/api/v1", "api_format": "openai"},
    {"base_url": "https://proxy.invalid/anthropic", "api_format": "anthropic"},
    {"base_url": "https://api.deepseek.com", "api_format": "openai"},
]
for route in routes:
    for model in ("deepseek-v4.1-flash", "deepseek/deepseek-v4.1-flash-1214",
                  "deepseek/deepseek-v4.1-flash-1017:tee", "deepseek-flash"):
        for stream in (True, False):
            payload = body(base | route | {"model": model}, stream)
            assert payload["max_tokens"] == 8192 and "reasoning" not in payload, route
for model in ("deepseek-v4-pro", "claude-sonnet", "deepseek-v4-flash", "other/deepseek-v4.1-flash"):
    assert body(base | {"model": model})["max_tokens"] == 4096, model
for limit in (300, 2000, 6000, 10000):
    assert body(base | {"max_tokens": limit})["max_tokens"] == limit
print("PASS DDTokens/OpenRouter/DeepSeek/other gateways and both formats; other models and custom limits unchanged")
