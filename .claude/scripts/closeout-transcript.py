#!/usr/bin/env python3
"""Read one session JSONL for close-out. No session discovery, export or receipt writes."""
import argparse
import json
from pathlib import Path
import re
import sys


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def envelope(value):
    # Like park-review.py decoded_json, unwrap only envelopes, never a text leaf.
    for _ in range(4):
        if not isinstance(value, str):
            break
        value = json.loads(value, object_pairs_hook=unique_keys)
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


def records(path):
    with path.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            try:
                row = envelope(raw.decode("utf-8"))
                if row.get("type") in ("response_item", "event_msg"):
                    row["payload"] = envelope(row.get("payload"))
            except (ValueError, RecursionError):
                raise ValueError(f"incomplete or invalid JSON envelope at line {line}") from None
            yield line, row


def identifier(value):
    return isinstance(value, str) and bool(value.strip())


DELIVERY_KEYS = ("promptId", "message_id", "uuid")

# Only recognise envelopes at the start of a block. A quoted tag in prose is data.
NOTICE = re.compile(
    r"^\s*(?:\[Request interrupted by user(?: for tool use)?\]$|"
    r"<(?:task-notification|teammate-message|peer-message|subagent_notification|"
    r"system-reminder|local-command-(?:stdout|stderr|caveat)|command-(?:name|message)|"
    r"environment_context|instructions|skill|harness-notification)(?:\s|>))", re.I)


def human_text(content):
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("missing prompt")
    texts = []
    for block in blocks:
        if not isinstance(block, dict):
            raise ValueError("unsupported prompt block")
        kind = block.get("type")
        if kind in ("tool_result", "image", "input_image"):
            continue
        text = block.get("text")
        if kind not in ("text", "input_text") or not isinstance(text, str):
            raise ValueError("unsupported prompt block")
        if NOTICE.match(text.rstrip()):
            continue
        if text.lstrip().startswith("<"):
            raise ValueError("unknown wrapper or literal markup")
        texts.append(text)
    text = "\n".join(texts)
    return text if text.strip() else None


def user_turn(row):
    """Follow queued_user_prompt and parse_codex_session, retaining original text."""
    kind = row.get("type")
    if kind == "user":
        body, field = row.get("message"), "content"
    elif kind == "queue-operation" and row.get("operation") == "enqueue":
        kind, body, field = "enqueue", row, "content"
    elif kind == "attachment":
        body, field = row.get("attachment"), "prompt"
        if isinstance(body, dict) and body.get("type") != "queued_command":
            return
        kind = "queued_command"
    elif kind in ("event_msg", "response_item"):
        body = row["payload"]
        if kind == "event_msg" and body.get("type") == "user_message":
            field = "message"
        elif kind == "response_item" and body.get("type") == "message" and body.get("role") == "user":
            field = "content"
        else:
            return
    else:
        return
    if not isinstance(body, dict):
        raise ValueError("missing message body")
    for part in (row, body):
        if any(part.get(flag) for flag in ("isMeta", "isCompactSummary", "isSidechain")):
            return
        origin = part.get("origin", {})
        if not isinstance(origin, dict):
            raise ValueError("unknown origin")
        source = origin.get("kind", "human")
        if source in ("peer", "task", "task-notification", "coordinator", "system", "harness"):
            return
        if source != "human":
            raise ValueError("unknown origin")
        if part.get("commandMode", "prompt") != "prompt":
            return
    if kind == "queued_command" and "commandMode" not in body:
        raise ValueError("missing queued command mode")
    if body.get("role", "user") != "user":
        return
    content = body.get(field)
    if kind == "response_item":
        meta = body.get("internal_chat_message_metadata_passthrough")
        kinds = meta.get("content_item_kinds") if isinstance(meta, dict) else None
        if not isinstance(content, list) or not isinstance(kinds, list) or len(kinds) != len(content):
            raise ValueError("untagged or mismatched user blocks")
        content = [block for block, tag in zip(content, kinds) if tag == "user.text"]
        if not content:
            return
    text = human_text(content)
    if text is None:
        return
    # A session, turn, timestamp or matching text cannot identify a delivery.
    for key in DELIVERY_KEYS:
        ids = [part[key] for part in (row, body) if key in part]
        if ids:
            if not identifier(ids[0]) or any(value != ids[0] for value in ids):
                raise ValueError("invalid or conflicting delivery ID")
            return kind, text, (key, ids[0])
    return kind, text, None


def turns(path):
    found, uncertain, deliveries = [], [], {}
    for line, row in records(path):
        try:
            turn = user_turn(row)
        except ValueError as exc:
            uncertain.append({"line": line, "reason": str(exc)})
            continue
        if turn is None:
            continue
        kind, text, identity = turn
        item = {"line": line, "kind": kind, "text": text}
        if identity:
            key, value = identity
            item[key] = value
            deliveries.setdefault(identity, []).append(item)
        found.append(item)
    # Coalesce only distinct representations of the same identified message.
    omit = set()
    for group in deliveries.values():
        if len(group) == 1:
            continue
        forms = {item["kind"] for item in group}
        compatible = forms <= {"enqueue", "queued_command", "user"} or forms <= {"event_msg", "response_item"}
        if compatible and len(forms) == len(group) and len({item["text"] for item in group}) == 1:
            group[0]["mirrors"] = [item["line"] for item in group[1:]]
            omit.update(group[0]["mirrors"])
        else:
            for item in group:
                omit.add(item["line"])
                uncertain.append({"line": item["line"], "reason": "conflicting delivery ID"})
    retained = [item for item in found if item["line"] not in omit]
    # Text can suggest a mirror for inspection, never establish one.
    seen = {}
    for item in retained:
        previous = seen.get(item["text"])
        if previous and previous["kind"] != item["kind"]:
            if not any(key in item and key in previous for key in DELIVERY_KEYS):
                uncertain.append({"line": item["line"], "reason": "possible mirror without shared ID",
                                  "other_line": previous["line"]})
        seen[item["text"]] = item
    return {"turns": retained,
            "uncertain": sorted(uncertain, key=lambda item: item["line"])}


# Native families and block layout from park-review.py tool_events/result_id.
PAIRS = {"tool_use": "tool_result", "function_call": "function_call_output",
         "custom_tool_call": "custom_tool_call_output"}
TOOL_TYPES = (*PAIRS, *PAIRS.values())


def tool_events(row):
    """Yield native calls and returns, never parsing user prose or tool output as events."""
    value = row["payload"] if row.get("type") == "response_item" else row
    if value.get("type") in TOOL_TYPES:
        yield None, None, value
    elif value.get("type") in ("user", "assistant", "message"):
        message = value.get("message", value)
        if isinstance(message, dict) and isinstance(message.get("content"), list):
            role = message.get("role", value.get("type"))
            for block, event in enumerate(message["content"], 1):
                if isinstance(event, dict) and event.get("type") in TOOL_TYPES:
                    yield block, role, event


def tool_pair(path, wanted):
    if not identifier(wanted):
        raise ValueError("missing tool ID")
    pair = {}
    for line, row in records(path):
        for block, role, event in tool_events(row):
            kind = event["type"]
            key = {"tool_use": "id", "tool_result": "tool_use_id"}.get(kind, "call_id")
            if event.get(key) != wanted:
                continue
            side = "call" if kind in PAIRS else "result"
            if block is not None and role != ("assistant" if side == "call" else "user"):
                raise ValueError(f"ambiguous tool role at line {line}")
            if side in pair:
                raise ValueError(f"ambiguous {side} at lines {pair[side + '_line']} and {line}")
            if side == "result" and "call" not in pair:
                raise ValueError(f"incomplete pair, result without prior call at line {line}")
            pair[side] = event
            pair[side + "_line"] = line
            if block is not None:
                pair[side + "_block"] = block
    if "result" not in pair:
        missing = "result" if "call" in pair else "call and result"
        raise ValueError(f"incomplete pair, missing {missing}")
    call, result = pair["call"], pair["result"]
    if PAIRS[call["type"]] != result["type"]:
        raise ValueError("ambiguous pair, mismatched tool families")
    inputs = "arguments" if call["type"] == "function_call" else "input"
    outputs = "content" if result["type"] == "tool_result" else "output"
    if not identifier(call.get("name")) or call.get(inputs) is None or result.get(outputs) is None:
        raise ValueError("incomplete tool name, input or output")
    return pair


def span(pair, selector):
    """Select an exact string leaf, including inside JSON-encoded function arguments."""
    value = pair
    for depth, key in enumerate(selector.split(".")):
        if isinstance(value, list) and key.isdecimal() and int(key) < len(value):
            value = value[int(key)]
        elif isinstance(value, dict) and key in value:
            value = value[key]
        else:
            raise ValueError("missing span")
        if depth == 1 and selector.startswith("call.arguments."):
            value = envelope(value)
    if not isinstance(value, str):
        raise ValueError("span must select text")
    return value.encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", required=True, type=Path)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("turns", help="ordered user turns and uncertain line references")
    tool = modes.add_parser("tool", help="one original call/result pair with 1-based locations")
    tool.add_argument("id")
    tool.add_argument("--span", help="emit only this text field, e.g. result.content.0.text (zero-based)")
    args = parser.parse_args()
    try:
        if args.mode == "turns":
            data = turns(args.transcript)
        else:
            data = tool_pair(args.transcript, args.id)
            if args.span is not None:
                sys.stdout.buffer.write(span(data, args.span))
                return
        print(json.dumps(data))
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
