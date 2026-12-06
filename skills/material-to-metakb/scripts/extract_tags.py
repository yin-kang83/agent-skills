# -*- coding: utf-8 -*-
"""文本标签抽取 + 双门禁演示（离线、无外部依赖；仅合成样例）。

用法：
  python extract_tags.py --text sample.txt --topics topics.json --out outdir

流程：读取 → CJK 清洗 → 第一道核验（字符变化/非空）→ 标签匹配 → 第二道核验（标签非空/来源可回指）
→ 输出 tags.jsonl / clean_report.json / clean_verify.json / verify_record.json。

第二道核验要求每条标签都带 evidence 锚点（命中的原文关键词），并核对该锚点确实出现在
来源原文中——否则标签「声称来自 source」但无法真正回指，门禁一律拦住。

退出码：0 PASS；2 FAIL（门禁未通过）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
PUNCT_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：、（）])")


def normalize(text: str) -> tuple[str, list[str]]:
    ops: list[str] = []
    cleaned = CJK_GAP.sub("", text)
    if cleaned != text:
        ops.append("collapse_cjk_spaces")
    cleaned2 = PUNCT_GAP.sub("", cleaned)
    if cleaned2 != cleaned:
        ops.append("collapse_cjk_punct_spaces")
    cleaned3 = re.sub(r"[ \t]+", " ", cleaned2).strip()
    if cleaned3 != cleaned2:
        ops.append("collapse_whitespace")
    return cleaned3, ops


def clean_verify(raw: str, cleaned: str) -> dict:
    change = 1 - (len(cleaned) / max(1, len(raw)))
    ok = bool(cleaned.strip()) and change <= 0.30
    return {"pass": ok, "chars_raw": len(raw), "chars_clean": len(cleaned),
            "shrink_ratio": round(change, 4), "rule": "非空且清洗收缩≤30%"}


def _norm(text: str) -> str:
    """去掉全部空白，用于逐字比对（清洗只删空白，不会改动其它字符）。"""
    return re.sub(r"\s+", "", text)


def pre_ingest_verify(tags: list[dict], source: str, source_text: str | None = None) -> dict:
    """第二道门禁：每条标签都必须能回指到本次处理的来源文件。

    - 来源标识与本次处理的来源不一致 → 不可回指；
    - 缺 evidence 锚点 → 不可回指（无法定位原文）；
    - evidence 锚点在来源原文里查不到 → 不可回指（标签内容无从核对）。

    source_text 传入来源原文时，锚点会被真正核对到原文上；不传则只做前两项检查。
    """
    problems = []
    if not tags:
        problems.append("标签为空")
    haystack = _norm(source_text) if source_text is not None else None
    for item in tags:
        tag = item.get("tag") or "<空标签>"
        if not item.get("tag") or not item.get("source"):
            problems.append("标签缺少 tag/source")
            continue
        if item.get("source") != source:
            problems.append(f"source 不可回指：{tag}（来源 {item.get('source')!r} ≠ 本次来源 {source!r}）")
            continue
        evidence = item.get("evidence")
        if not evidence:
            problems.append(f"source 不可回指：{tag}（缺 evidence 锚点，无法定位原文）")
            continue
        if haystack is not None and _norm(evidence) not in haystack:
            problems.append(f"source 不可回指：{tag}（证据锚点 {evidence!r} 未在来源原文中出现）")
    return {"pass": not problems, "problems": problems}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", required=True)
    parser.add_argument("--topics", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--verify-tags", default=None,
                        help="只核验已有的 tags.jsonl（第二道门禁），不重新抽取")
    args = parser.parse_args()
    if args.topics is None and args.verify_tags is None:
        parser.error("需要 --topics（抽取标签）或 --verify-tags（只核验已有标签）")

    text_path = Path(args.text)
    raw = text_path.read_text(encoding="utf-8")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.verify_tags:
        tags = [json.loads(x) for x in Path(args.verify_tags).read_text(encoding="utf-8").splitlines()
                if x.strip()]
        gate2 = pre_ingest_verify(tags, text_path.name, raw)
        (out_dir / "verify_record.json").write_text(
            json.dumps({"pass": gate2["pass"], "problems": gate2["problems"],
                        "sample": tags[:5]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        if not gate2["pass"]:
            print("[FAIL] pre-ingest verify 未通过：", gate2["problems"])
            return 2
        print(f"[PASS] verify-only tags={len(tags)} -> {out_dir}")
        return 0

    topics = json.loads(Path(args.topics).read_text(encoding="utf-8"))
    cleaned, ops = normalize(raw)

    report = {"source": text_path.name, "ops": ops,
              "sha256": hashlib.sha256(cleaned.encode("utf-8")).hexdigest()}
    (out_dir / "clean_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    gate1 = clean_verify(raw, cleaned)
    (out_dir / "clean_verify.json").write_text(
        json.dumps(gate1, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not gate1["pass"]:
        print("[FAIL] clean-verify 未通过，禁止进入结构化")
        return 2

    tags = []
    for tag, keywords in topics.items():
        matched = [word for word in keywords if cleaned.count(word)]
        count = sum(cleaned.count(word) for word in matched)
        if count:
            tags.append({"tag": tag, "count": count, "source": text_path.name,
                         "evidence": matched[0],
                         "reliability": "auto_match_unverified"})
    tags.sort(key=lambda item: (-item["count"], item["tag"]))
    with (out_dir / "tags.jsonl").open("w", encoding="utf-8") as fh:
        for item in tags:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    gate2 = pre_ingest_verify(tags, text_path.name, raw)
    (out_dir / "verify_record.json").write_text(
        json.dumps({"pass": gate2["pass"], "problems": gate2["problems"],
                    "sample": tags[:5]}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    if not gate2["pass"]:
        print("[FAIL] pre-ingest verify 未通过：", gate2["problems"])
        return 2
    print(f"[PASS] tags={len(tags)} -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
