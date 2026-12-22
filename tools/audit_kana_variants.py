#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全词表平假名/片假名混用审计。

背景
----
WIKI 原文里同一角色/术语可能混写平假名与片假名（例：
`制服ニャンコ` / `制服にゃんこ`、`ユリッペ` / `ゆりっぺ`、
`のーこんぶるま` / `ノーコンブルマ`）。只按一种假名建词表，
另一种写法就会漏查、漏译或出现多种中文译法。

做法
----
1. 读取 glossary 下角色 / 专名 / 术语 / 高频词全部词条；
2. 对含假名的词条生成「平假名 ↔ 片假名」翻转异体；
3. 用 Aho-Corasick 扫描 data/parsed/i18n 全站 ja 文本，
   找出词表里尚未登记的异体写法、出现次数与译文命中率；
4. 输出候选清单供人工结合上下文裁决。

注意
----
这是**审计报告工具**，不自动改词表：短假名词的翻转异体常是普通词
的子串或同音词（如 `こもり` ⊂ `引きこもり`、`りるか` ⊂ `足りるから`、
`うみ` ⊂ `どうみても`、`れいな` ⊂ `きれいな`）。确认是专名/术语后，
再把异体补进对应词表；短且歧义的平假名不要贸然塞进 high_freq
（high_freq 会做渲染期子串替换），应放在 characters/names/terms 的
精确匹配层。

用法
----
    python3 tools/audit_kana_variants.py
    python3 tools/audit_kana_variants.py --all
    python3 tools/audit_kana_variants.py --json /tmp/kana_audit.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import deque
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
GLOSSARY = ROOT / "glossary"
I18N_DIR = ROOT / "data" / "parsed" / "i18n"

HIRA_RANGE = (0x3041, 0x3096)
KATA_RANGE = (0x30A1, 0x30F6)
KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30f6]")
SKIP_RE = re.compile(r"[\n。！？]|\{br\}|^#|^\[|\]|^[（(].*[）)]$")


def flip_kana(text: str) -> str:
    """平假名 ↔ 片假名逐字翻转；汉字、长音符、标点保持不变。"""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if HIRA_RANGE[0] <= code <= HIRA_RANGE[1]:
            out.append(chr(code + 0x60))
        elif KATA_RANGE[0] <= code <= KATA_RANGE[1]:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def add_entry(entries: dict[str, tuple[str, str]], key, value, layer: str) -> None:
    if not isinstance(key, str) or not isinstance(value, str):
        return
    key = key.strip()
    value = value.strip()
    if not key or not value or key in entries:
        return
    entries[key] = (value, layer)


def load_glossary() -> dict[str, tuple[str, str]]:
    """合并所有词表，返回 {日文 key: (中文, 来源层)}。"""
    entries: dict[str, tuple[str, str]] = {}

    def load_yaml(name: str):
        p = GLOSSARY / name
        if not p.exists():
            return {}
        try:
            return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            print(f"[warn] 解析 {name} 失败：{exc}", file=sys.stderr)
            return {}

    # characters.yaml: base/prefix/suffix/alias/given/real/surname
    chars = load_yaml("characters.yaml")
    if isinstance(chars, dict):
        for section, mapping in chars.items():
            if isinstance(mapping, dict):
                for k, v in mapping.items():
                    add_entry(entries, k, v, f"characters.{section}")

    # characters_generated.yaml
    gen = load_yaml("characters_generated.yaml")
    if isinstance(gen, dict) and isinstance(gen.get("names"), dict):
        for k, v in gen["names"].items():
            add_entry(entries, k, v, "characters_generated")

    # names.yaml: names: mapping
    names = load_yaml("names.yaml")
    if isinstance(names, dict):
        inner = names.get("names")
        if isinstance(inner, dict):
            for k, v in inner.items():
                add_entry(entries, k, v, "names")
        else:
            for k, v in names.items():
                if isinstance(v, str):
                    add_entry(entries, k, v, "names")

    # terms.yaml: 各段都是 日→中 映射
    terms = load_yaml("terms.yaml")
    if isinstance(terms, dict):
        for section, mapping in terms.items():
            if isinstance(mapping, dict):
                for k, v in mapping.items():
                    add_entry(entries, k, v, f"terms.{section}")

    # high_freq.yaml
    hf = load_yaml("high_freq.yaml")
    if isinstance(hf, dict) and isinstance(hf.get("high_freq"), dict):
        for k, v in hf["high_freq"].items():
            add_entry(entries, k, v, "high_freq")

    return entries


def iter_i18n_nodes():
    """遍历 data/parsed/i18n 的 (相对路径, 节点路径, ja, zh)。"""
    def walk(obj, path: str = ""):
        if isinstance(obj, dict):
            if isinstance(obj.get("ja"), str) and isinstance(obj.get("zh"), str):
                yield path, obj["ja"], obj["zh"]
            for k, v in obj.items():
                if isinstance(v, (dict, list)):
                    yield from walk(v, (path + "." if path else "") + str(k))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                yield from walk(v, f"{path}[{i}]")

    for p in sorted(I18N_DIR.rglob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        rel = str(p.relative_to(I18N_DIR))
        for node_path, ja, zh in walk(data):
            yield rel, node_path, ja, zh


class AhoCorasick:
    """轻量 Aho-Corasick，避免额外依赖；用于全站 ja 文本一次性扫描。"""

    def __init__(self) -> None:
        self.goto: list[dict[str, int]] = [{}]
        self.fail: list[int] = [0]
        self.out: list[list[int]] = [[]]

    def add(self, word: str, idx: int) -> None:
        state = 0
        for ch in word:
            nxt = self.goto[state].get(ch)
            if nxt is None:
                nxt = len(self.goto)
                self.goto[state][ch] = nxt
                self.goto.append({})
                self.fail.append(0)
                self.out.append([])
            state = nxt
        self.out[state].append(idx)

    def build(self) -> None:
        queue: deque[int] = deque()
        for nxt in self.goto[0].values():
            queue.append(nxt)
        while queue:
            state = queue.popleft()
            for ch, nxt in self.goto[state].items():
                f = self.fail[state]
                while f and ch not in self.goto[f]:
                    f = self.fail[f]
                fail_to = self.goto[f].get(ch)
                if fail_to is None:
                    fail_to = 0
                if fail_to == nxt:
                    fail_to = 0
                self.fail[nxt] = fail_to
                self.out[nxt].extend(self.out[fail_to])
                queue.append(nxt)

    def search(self, text: str):
        state = 0
        for ch in text:
            while state and ch not in self.goto[state]:
                state = self.fail[state]
            state = self.goto[state].get(ch, 0)
            if self.out[state]:
                yield from self.out[state]


def main() -> int:
    parser = argparse.ArgumentParser(description="审计全词表平假名/片假名混用遗漏")
    parser.add_argument("--all", action="store_true", help="输出全部命中候选（默认按未命中译文排序输出前 N 条）")
    parser.add_argument("--limit", type=int, default=80, help="默认输出条目数（--all 时忽略）")
    parser.add_argument("--json", dest="json_path", help="把完整结果另存为 JSON")
    args = parser.parse_args()

    entries = load_glossary()
    variants: dict[str, tuple[str, str, str]] = {}  # variant -> (source key, canonical zh, layer)
    for key, (zh, layer) in entries.items():
        if len(key) > 40 or SKIP_RE.search(key):
            continue
        if not KANA_RE.search(key):
            continue
        variant = flip_kana(key)
        if variant == key or variant in entries or variant in variants:
            continue
        variants[variant] = (key, zh, layer)

    print(f"词表条目：{len(entries)}（含假名可生成异体 {sum(1 for k in entries if KANA_RE.search(k))}）")
    print(f"待审异体：{len(variants)}")

    words = list(variants)
    ac = AhoCorasick()
    for idx, word in enumerate(words):
        ac.add(word, idx)
    ac.build()

    stats = [
        {"count": 0, "files": set(), "hit": 0, "samples": []}
        for _ in words
    ]
    node_count = 0
    ja_chars = 0
    for rel, node_path, ja, zh in iter_i18n_nodes():
        node_count += 1
        ja_chars += len(ja)
        found = set(ac.search(ja))
        if not found:
            continue
        for idx in found:
            st = stats[idx]
            st["count"] += 1
            st["files"].add(rel)
            source_key, canonical, layer = variants[words[idx]]
            if canonical and canonical in zh:
                st["hit"] += 1
            elif len(st["samples"]) < 3:
                st["samples"].append(
                    {"file": rel, "path": node_path, "ja": ja[:120], "zh": zh[:160]}
                )

    print(f"扫描节点：{node_count}（ja 文本约 {ja_chars:,} 字符）")

    rows = []
    for idx, word in enumerate(words):
        st = stats[idx]
        if not st["count"]:
            continue
        source_key, canonical, layer = variants[word]
        miss = st["count"] - st["hit"]
        rows.append(
            {
                "variant": word,
                "source": source_key,
                "canonical": canonical,
                "layer": layer,
                "nodes": st["count"],
                "hit": st["hit"],
                "miss": miss,
                "files": len(st["files"]),
                "samples": st["samples"],
            }
        )

    core_rows = [r for r in rows if not r["layer"].startswith("high_freq")]
    hf_rows = [r for r in rows if r["layer"].startswith("high_freq")]

    # 排序：命中率低（miss 多）优先，其次出现次数多者优先
    def sort_key(r):
        return (-(r["miss"]), -r["nodes"], r["layer"], r["variant"])

    core_rows.sort(key=sort_key)
    hf_rows.sort(key=sort_key)

    print(f"命中候选：{len(rows)}（核心词表 {len(core_rows)}，high_freq {len(hf_rows)}）")

    def emit(title: str, items: list[dict], limit: int | None) -> None:
        print(f"\n=== {title}（{len(items)}）===")
        shown = items if limit is None else items[:limit]
        for r in shown:
            print(
                f"[{r['layer']}] {r['source']} -> {r['canonical']} | "
                f"异体 {r['variant']} | nodes={r['nodes']} hit={r['hit']} miss={r['miss']} files={r['files']}"
            )
            for s in r["samples"][:2]:
                print(
                    f"    {s['file']} {s['path']} | JA: {s['ja'].replace(chr(10), ' ')} | "
                    f"ZH: {s['zh'].replace(chr(10), ' ')}"
                )
        if len(shown) < len(items):
            print(f"... 其余 {len(items) - len(shown)} 条见 --all 或 --json")

    limit = None if args.all else max(0, args.limit // 2 or args.limit)
    if args.all:
        emit("核心词表（角色/专名/术语）", core_rows, None)
        emit("high_freq 高频词（含大量常见词假异体，需人工过滤）", hf_rows, None)
    else:
        emit("核心词表（角色/专名/术语）", core_rows, limit)
        emit("high_freq 高频词（含大量常见词假异体，需人工过滤）", hf_rows, max(0, args.limit - len(core_rows[:limit])) if not limit else limit)

    if args.json_path:
        out = {
            "entries": len(entries),
            "variants": len(variants),
            "nodes": node_count,
            "ja_chars": ja_chars,
            "core": core_rows,
            "high_freq": hf_rows,
        }
        Path(args.json_path).write_text(
            json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"\nJSON 报告已写入：{args.json_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
