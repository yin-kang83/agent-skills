# -*- coding: utf-8 -*-
"""Self-contained API contract checker for the api-contract-check skill.

Exit codes: 0 = no violations; 1 = violations found; 2 = the record file cannot be
parsed — the reason (with file:line) is printed to stderr, never a bare traceback.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def check_record(r: dict) -> list[dict]:
    out = []

    def bad(code: str, msg: str) -> None:
        out.append({"code": code, "message": msg})

    try:
        text_chars = int(r.get("visible_text_chars") or 0)
    except (TypeError, ValueError):
        text_chars = 0
    if r.get("terminal_event") is True and not r.get("terminal_event_type"):
        bad("C1_TERMINAL_TYPE_MISSING", "terminal_event=true but terminal_event_type is empty")
    if r.get("terminal_event") is not True and not r.get("failure_reason"):
        if text_chars == 0:
            bad("C2_EMPTY_NO_REASON", "no terminal event, empty text, no failure_reason")
        else:
            bad("C3_INCOMPLETE_NO_REASON", "no terminal event, non-empty text, no failure_reason")
    u = r.get("usage", "MISSING")
    if u == "MISSING" or u is None:
        bad("C4_USAGE_MISSING", "usage missing")
    else:
        try:
            if int(u.get("input", -1)) < 0 or int(u.get("output", -1)) < 0:
                bad("C4_USAGE_NEGATIVE", "usage negative")
        except Exception:
            bad("C4_USAGE_BAD_SHAPE", "usage is not {input:int, output:int}")
    if r.get("first_token_s") is not None and r.get("first_token_definition") not in ("any_event", "visible_text"):
        bad("C5_FIRST_TOKEN_UNDEFINED", "first_token_s without definition")
    if r.get("failure_reason") == "max_tokens" and not r.get("finish_reason"):
        bad("C6_MAX_TOKENS_NO_FINISH_REASON", "max_tokens without finish_reason")
    return out


class RecordFormatError(Exception):
    """记录文件格式错误：消息里带文件名、行号和出错原因。"""


def load_records(path: Path) -> list[dict]:
    """逐行解析 JSONL 记录。

    坏行既不静默跳过，也不抛裸 traceback：抛 RecordFormatError，
    消息形如 "<path>:<行号>: JSON 解析失败：<原因>"。
    """
    records: list[dict] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RecordFormatError(
                f"{path}:{lineno}: JSON 解析失败（第 {exc.lineno} 行、第 {exc.colno} 列）：{exc.msg}"
            ) from None
        if not isinstance(obj, dict):
            raise RecordFormatError(
                f"{path}:{lineno}: 每行必须是一个 JSON 对象，实际是 {type(obj).__name__}")
        records.append(obj)
    return records


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()
    try:
        records = load_records(args.path)
    except FileNotFoundError:
        print(f"文件不存在：{args.path}", file=sys.stderr)
        return 2
    except RecordFormatError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    violations = []
    codes: dict[str, int] = {}
    for r in records:
        vs = check_record(r)
        if vs:
            violations.append({"call_id": r.get("call_id"), "violations": vs})
            for v in vs:
                codes[v["code"]] = codes.get(v["code"], 0) + 1
    summary = {"total": len(records), "violating_records": len(violations), "violation_codes": codes, "clean": not violations}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for v in violations:
        for x in v["violations"]:
            print(f"{v['call_id']}\t{x['code']}\t{x['message']}")
    if args.json:
        args.json.write_text(json.dumps({"summary": summary, "violations": violations}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if summary["clean"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
