# -*- coding: utf-8 -*-
"""离线测试：文本标签抽取 + 双门禁（不联网、不依赖外部服务）。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
SCRIPT = SKILL / "scripts" / "extract_tags.py"
EXAMPLES = SKILL / "examples"

sys.path.insert(0, str(SCRIPT.parent))
import extract_tags  # noqa: E402


def run(text_file: Path, out_dir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--text", str(text_file),
         "--topics", str(EXAMPLES / "topics.json"), "--out", str(out_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )


def test_sample_passes_both_gates(tmp_path):
    result = run(EXAMPLES / "sample_exam_text.txt", tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    tags = [json.loads(line) for line in (tmp_path / "tags.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert tags, "应至少命中一个标签"
    names = {item["tag"] for item in tags}
    assert {"收入确认", "租赁", "合并报表"} <= names
    assert all(item["source"] == "sample_exam_text.txt" for item in tags)
    record = json.loads((tmp_path / "verify_record.json").read_text(encoding="utf-8"))
    assert record["pass"] is True


def test_empty_text_fails_clean_verify(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    result = run(empty, tmp_path / "out")
    assert result.returncode == 2
    assert "clean-verify" in result.stdout


def test_no_keyword_text_fails_pre_ingest(tmp_path):
    unrelated = tmp_path / "unrelated.txt"
    unrelated.write_text("这是一段与主题无关的合成文本，用于测试门禁。", encoding="utf-8")
    result = run(unrelated, tmp_path / "out")
    assert result.returncode == 2
    assert "pre-ingest" in result.stdout


# 第二道门禁必须有鉴别力：不能对"无法回指来源"的标签恒放行
def test_pre_ingest_verify_blocks_unbackreferenceable_tag():
    source_text = (EXAMPLES / "sample_exam_text.txt").read_text(encoding="utf-8")
    source = "sample_exam_text.txt"

    # 1) source 对得上，但标签内容在原文里根本不存在 -> 必须拦住
    fabricated = [{"tag": "凭空捏造的标签", "count": 99, "source": source,
                   "reliability": "auto_match_unverified"}]
    result = extract_tags.pre_ingest_verify(fabricated, source, source_text)
    assert result["pass"] is False
    assert any("source 不可回指" in problem for problem in result["problems"])

    # 2) source 指向别的文件 -> 必须拦住
    other = [{"tag": "收入确认", "count": 3, "source": "别的文件.txt", "evidence": "履约义务"}]
    result = extract_tags.pre_ingest_verify(other, source, source_text)
    assert result["pass"] is False
    assert any("source 不可回指" in problem for problem in result["problems"])

    # 3) 诚实标签（evidence 能在原文里找到）-> 放行
    honest = [{"tag": "收入确认", "count": 1, "source": source, "evidence": "履约义务"}]
    result = extract_tags.pre_ingest_verify(honest, source, source_text)
    assert result["pass"] is True


def test_verify_tags_cli_blocks_tampered_tags(tmp_path):
    out_dir = tmp_path / "out"
    assert run(EXAMPLES / "sample_exam_text.txt", out_dir).returncode == 0
    tags = [json.loads(line) for line in (out_dir / "tags.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]
    assert tags
    tags[0] = dict(tags[0], tag="凭空捏造的标签", evidence="原文里根本不存在的词")
    tampered = tmp_path / "tags_tampered.jsonl"
    tampered.write_text("\n".join(json.dumps(t, ensure_ascii=False) for t in tags) + "\n",
                        encoding="utf-8")
    verify = subprocess.run(
        [sys.executable, str(SCRIPT), "--text", str(EXAMPLES / "sample_exam_text.txt"),
         "--out", str(tmp_path / "out2"), "--verify-tags", str(tampered)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert verify.returncode == 2
    assert "source 不可回指" in verify.stdout
