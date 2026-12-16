"""Публичное резюме и текст ответа никогда не перемешиваются."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core


def sse(*objs):
    return (("data: " + json.dumps(obj)).encode() for obj in objs)


def oa(**fields):
    return {"choices": [{"delta": fields}]}


seen, answer_chunks = [], []
r = core.parse_stream(sse(
    oa(reasoning_content="RAW-A", reasoning="RAW-B"),
    oa(reasoning_details=[{"type": "reasoning.text", "text": "RAW-C"},
                          {"type": "reasoning.encrypted", "data": "RAW-D"},
                          {"type": "reasoning.summary", "summary": "Открытое "}]),
    oa(reasoning_summary="резюме", content="<th"),
    oa(content="ink>RAW-E</thi"),
    oa(content="nk>Ответ"),
    oa(content=[{"type": "reasoning", "text": "RAW-F"}, {"type": "text", "text": "."}]),
), "openai", answer_chunks.append, lambda: False, on_reasoning=seen.append)
assert r == ("Ответ.", False), r
assert "".join(answer_chunks) == "Ответ.", answer_chunks
assert seen == ["Открытое ", "резюме"], seen

seen.clear()
r = core.parse_whole({"choices": [{"message": {
    "content": "<think>RAW-G</think>Ответ2",
    "reasoning_summary": [{"type": "summary_text", "text": "Резюме2"}],
    "reasoning_content": "RAW-H"
}}]}, "openai", on_reasoning=seen.append)
assert r == ("Ответ2", False) and seen == ["Резюме2"], (r, seen)

seen.clear()
r = core.parse_stream(sse(
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "RAW-I"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "RAW-J"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "RAW-K"}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "reasoning_summary"}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Резюме3"}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": "Ответ3"}},
), "anthropic", lambda _: None, lambda: False, on_reasoning=seen.append)
assert r == ("Ответ3", False) and seen == ["Резюме3"], (r, seen)

seen.clear()
r = core.parse_whole({"content": [{"type": "thinking", "thinking": "RAW-L"},
                                 {"type": "redacted_thinking", "data": "RAW-M"},
                                 {"type": "thinking_summary", "text": "Резюме4"},
                                 {"type": "text", "text": "Ответ4"}]}, "anthropic", on_reasoning=seen.append)
assert r == ("Ответ4", False) and seen == ["Резюме4"], (r, seen)
assert core.parse_whole({"choices": [{"message": {"content": "Покажи: 2 < 3<think>незакрыто"}}]},
                        "openai") == ("Покажи: 2 < 3", False)
assert core.parse_stream(sse(oa(content="2 "), oa(content="<")), "openai",
                         lambda _: None, lambda: False) == ("2 <", False)
print("fails: 0")
