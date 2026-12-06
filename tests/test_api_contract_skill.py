# -*- coding: utf-8 -*-
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "api-contract-check"


def test_skill_files_exist():
    for name in ["SKILL.md", "scripts/check_records.py", "examples/records.sample.jsonl", "references/record-schema.md"]:
        assert (SKILL / name).exists(), name


def test_skill_has_usage_boundaries():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "When NOT to use" in text
    assert "Data boundary" in text


def test_checker_detects_bad_records():
    out = subprocess.run(
        [sys.executable, str(SKILL / "scripts" / "check_records.py"), str(SKILL / "examples" / "records.sample.jsonl")],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert out.returncode == 1
    assert "C2_EMPTY_NO_REASON" in out.stdout
    assert "C4_USAGE_MISSING" in out.stdout
    assert "C6_MAX_TOKENS_NO_FINISH_REASON" in out.stdout


def test_checker_reports_bad_line_with_line_number(tmp_path):
    """坏行要给出带行号与出错原因的可读错误，不能是裸 traceback。"""
    good = json.dumps({"call_id": "good-1", "terminal_event": True, "terminal_event_type": "stop",
                       "visible_text_chars": 10, "usage": {"input": 1, "output": 2}},
                      ensure_ascii=False)
    bad = tmp_path / "records_bad.jsonl"
    bad.write_text(good + "\n" + '{"call_id": "bad-json", "terminal_e\n' + good + "\n",
                   encoding="utf-8")
    out = subprocess.run(
        [sys.executable, str(SKILL / "scripts" / "check_records.py"), str(bad)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert out.returncode == 2
    assert "Traceback" not in out.stderr
    assert ":2:" in out.stderr, out.stderr          # 指出坏行行号
    assert "JSON" in out.stderr and "records_bad.jsonl" in out.stderr
