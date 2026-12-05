"""Счётчик стоимости: токены из ответов обоих форматов, цены, итоги по дням."""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import core  # noqa: E402
import spend  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="rep_spend_"))
fails = 0


def check(name, cond, extra=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


def sse(objs):
    return [("data: " + json.dumps(o)).encode() for o in objs] + [b"data: [DONE]"]


# ------------------------------------------------------------------ токены из ответа
u = {}
text, _ = core.parse_stream(iter(sse([
    {"choices": [{"delta": {"content": "При"}}]},
    {"choices": [{"delta": {"content": "вет"}, "finish_reason": "stop"}]},
    {"choices": [], "usage": {"prompt_tokens": 12000, "completion_tokens": 420,
                              "prompt_tokens_details": {"cached_tokens": 8000}}}])), "openai", lambda d: None, lambda: False, u)
check("OpenAI stream: text and tokens from the last chunk", text == "Привет"
      and u == {"in": 12000, "out": 420, "cached": 8000, "cache_write": 0}, str(u))
u = {}
core.parse_stream(iter(sse([
    {"type": "message_start", "message": {"usage": {"input_tokens": 300, "cache_read_input_tokens": 9000,
                                                    "cache_creation_input_tokens": 1000, "output_tokens": 1}}},
    {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Да"}},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 77}},
    {"type": "message_stop"}])), "anthropic", lambda d: None, lambda: False, u)
check("Anthropic stream: input with cache, output from the last delta", u == {"in": 10300, "out": 77, "cached": 9000,
                                                                              "cache_write": 1000}, str(u))
u = {}
core.parse_stream(iter(sse([{"choices": [{"delta": {"content": "x"}}]}])), "openai", lambda d: None, lambda: False, u)
check("server says nothing about tokens -> nothing", u == {})
u = {}
core.parse_whole({"choices": [{"message": {"content": "ок"}}], "usage": {"prompt_tokens": 50, "completion_tokens": 5,
                                                                         "cost": 0.0012}}, "openai", u)
check("whole answer: tokens, and the provider's own cost kept aside", u["in"] == 50 and u["out"] == 5
      and u["reported_cost"] == 0.0012)
u = {}
core.parse_whole({"content": [{"type": "text", "text": "ок"}], "usage": {"input_tokens": 70, "output_tokens": 9}},
                 "anthropic", u)
check("whole Anthropic answer: tokens", u == {"in": 70, "out": 9, "cached": 0, "cache_write": 0}, str(u))
check("garbage usage is ignored", core.norm_usage("много") == {} and core.norm_usage({"prompt_tokens": "x"}) == {})

cfg = {"api_format": "openai", "base_url": "http://x/v1", "api_key": "k", "model": "m"}
_, _, body = core.build_request(cfg, "s", [core.Turn("user", "q")], True)
check("OpenAI stream asks the server to count tokens", body.get("stream_options") == {"include_usage": True})
_, _, body = core.build_request(cfg, "s", [core.Turn("user", "q")], False)
check("no stream: nothing extra", "stream_options" not in body)
_, _, body = core.build_request(dict(cfg, api_format="anthropic"), "s", [core.Turn("user", "q")], True)
check("Anthropic counts by itself: nothing extra", "stream_options" not in body)
_, _, body = core.build_request(dict(cfg, stream_usage=False), "s", [core.Turn("user", "q")], True)
check("can be switched off in config", "stream_options" not in body)
core.NO_STREAM_USAGE.add("http://x/v1/chat/completions")
_, _, body = core.build_request(cfg, "s", [core.Turn("user", "q")], True)
check("a server that refused it is not asked again", "stream_options" not in body)
core.NO_STREAM_USAGE.clear()

# ------------------------------------------------------------------ цены
check("prices: commas, spaces, defaults", spend.prices({"price_in": "1,5", "price_out": " 12 ", "price_currency": "$"})
      == (1.5, 12.0, 1.5, "$") and spend.prices({}) == (0.0, 0.0, 0.0, "₽"))
check("no prices -> no money, only tokens", spend.cost({"in": 1000, "out": 10}, {}) is None)
c = spend.cost({"in": 12000, "out": 420, "cached": 8000}, {"price_in": 300, "price_out": 1500, "price_cached": 30})
check("cost: fresh input, cached input and output priced apart", abs(c - (4000 * 300 + 8000 * 30 + 420 * 1500) / 1e6) < 1e-9, str(c))
c2 = spend.cost({"in": 12000, "out": 420, "cached": 8000}, {"price_in": 300, "price_out": 1500})
check("unknown cache price counts as normal input (never less than the real sum)",
      abs(c2 - (12000 * 300 + 420 * 1500) / 1e6) < 1e-9)
r = spend.record({"in": 12000, "out": 420, "cached": 8000}, {"price_in": 300, "price_out": 1500})
check("record: tokens, cost, currency", r == {"in": 12000, "out": 420, "cached": 8000, "cost": round(c2, 6), "currency": "₽"}, str(r))
check("record: nothing reported -> None", spend.record({}, {}) is None and spend.record(None, {}) is None)

# ------------------------------------------------------------------ итоги
led = spend.Ledger(WORK / "usage.json")
check("empty ledger", led.totals()["month"]["calls"] == 0)
now = time.time()
led.add(r, now)
led.add(spend.record({"in": 1000, "out": 100}, {}), now)
led.add(spend.record({"in": 500, "out": 50}, {"price_in": 300, "price_out": 1500}), now, kind="mouse")
t = led.totals(now)
check("today: tokens, answers (mouse steps are calls, not answers), money only from priced ones",
      t["today"]["tokens"] == 12420 + 1100 + 550 and t["today"]["answers"] == 2 and t["today"]["calls"] == 3
      and t["today"]["priced"] == 2 and abs(t["today"]["cost"] - round(c2 + (500 * 300 + 50 * 1500) / 1e6, 4)) < 1e-4, str(t))
check("month includes today", t["month"]["tokens"] == t["today"]["tokens"] and 1 <= t["month_index"] <= 12)
last_month = now - 40 * 86400
led.add(spend.record({"in": 999, "out": 1}, {}), last_month)
check("an older month is not counted in this month", led.totals(now)["month"]["tokens"] == t["month"]["tokens"])
data = json.loads((WORK / "usage.json").read_text("utf-8"))
check("usage.json keeps days and the currency, written whole", len(data["days"]) == 2 and data["currency"] == "₽"
      and not list(WORK.glob("*.part")))
(WORK / "usage.json").write_text("{битый", "utf-8")
check("broken file does not break the counter", spend.Ledger(WORK / "usage.json").totals()["today"]["calls"] == 0)
led.add(None)
check("nothing to add -> nothing written", (WORK / "usage.json").read_text("utf-8") == "{битый")

shutil.rmtree(WORK, ignore_errors=True)
print(f"\nfails: {fails}")
sys.exit(1 if fails else 0)
