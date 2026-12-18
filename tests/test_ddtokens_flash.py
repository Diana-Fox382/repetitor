"""Лимит ответа Flash меняется только для подтверждённого сочетания."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core

base = {"base_url":"https://ddtnew.com/v1", "api_format":"openai", "model":"deepseek-v4.1-flash"}

def body(cfg):
    return core.build_request(cfg, "", [], True)[2]

for host in ("ddtnew.com", "apiddt.com"):
    for model in ("deepseek-v4.1-flash", "deepseek/deepseek-v4.1-flash-1214"):
        payload=body(base | {"base_url":f"https://{host}/v1", "model":model})
        assert payload["max_tokens"] == 8192 and "reasoning" not in payload
for cfg in (
    {"base_url":"https://ddtnew.com.example.invalid/v1"},
    {"base_url":"http://ddtnew.com/v1"},
    {"base_url":"https://openrouter.ai/api/v1"},
    {"model":"deepseek-v4-pro"},
    {"api_format":"anthropic"},
):
    assert body(base | cfg)["max_tokens"] == 4096, cfg
for limit in (300,2000,6000,10000):
    assert body(base | {"max_tokens":limit})["max_tokens"] == limit
print("PASS DDTokens Flash only, default limit, explicit overrides, other providers")
