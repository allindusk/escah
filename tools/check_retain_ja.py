#!/usr/bin/env python3
"""校验「值保留日文」规则在两条产出上确实生效（回归闸门）。

  A) 角色浮窗数据 data/parsed/characters/*.json
     - 保留行的**值**格不得有 zh（前端靠 t 显示日文原文）
     - 标签格译文必须等于词表 char_labels（防止「值被写进标签」的串值事故）
     - 标签格译文不得与同页某个值格的中文相同（串值特征）
  B) 中文详情页 site/zh/characters/*.md 与日文页逐行对照
     - 保留行的值格文本必须与日文页**完全一致**（含声优/画师名与链接文本）

用法：
    python tools/check_retain_ja.py            # 有违规则退出码 1
    python tools/check_retain_ja.py --limit 5  # 只打印前 5 例

规则名单本身在 pipeline/escah_pipeline/retain.py，本脚本只做验收，不定义规则。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from escah_pipeline import config  # noqa: E402
from escah_pipeline import i18n  # noqa: E402
from escah_pipeline.retain import RETAIN_VALUE_LABELS, is_retain_label  # noqa: E402

FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.S)
TAGS = re.compile(r"<[^>]+>")


def norm_text(s: str) -> str:
    return re.sub(r"\s+", "", (s or "")).strip()


def check_popup_json(limit: int) -> list[str]:
    bad: list[str] = []
    char_dir = config.PARSED_CHAR_DIR
    for f in sorted(char_dir.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        value_zh = {
            c.get("zh")
            for sec in (data.get("sections") or {}).values()
            for row in sec.get("rows", [])
            for c in row
            if not c.get("h") and c.get("zh")
        }
        for skey, sec in (data.get("sections") or {}).items():
            for row in sec.get("rows", []):
                head = next((c.get("t", "").strip() for c in row if c.get("h")), "")
                for cell in row:
                    z = cell.get("zh")
                    if not z:
                        continue
                    if cell.get("h"):
                        exp = i18n.char_label_zh(cell.get("t", ""))
                        if exp and z != exp:
                            bad.append(f"[JSON] {f.stem} / {skey} 标签「{cell['t']}」= 「{z}」，词表为「{exp}」")
                        elif not exp and z in value_zh:
                            bad.append(f"[JSON] {f.stem} / {skey} 标签「{cell['t']}」= 「{z}」，与同页某值格译文相同（疑似串值）")
                        continue
                    if is_retain_label(head):
                        bad.append(f"[JSON] {f.stem} 保留行「{head}」的值带了中文：{cell.get('t','')[:20]} -> {z[:20]}")
    return bad[: limit or None]


def _row_labels(path: Path) -> list[tuple[str, list[str]]]:
    """md → [(行标签, [值格文本…])]，只取表格行。"""
    html = FRONT_MATTER.sub("", path.read_text(encoding="utf-8"))
    try:
        from lxml import html as lxml_html

        root = lxml_html.fragment_fromstring(f"<div>{html}</div>")
    except Exception:
        return []
    out: list[tuple[str, list[str]]] = []
    for tr in root.iter("tr"):
        cells = [c for c in tr if isinstance(c.tag, str) and c.tag in ("th", "td")]
        if len(cells) < 2:
            continue
        label_i = next((i for i, c in enumerate(cells) if c.tag == "th"), 0)
        label = norm_text(cells[label_i].text_content())
        out.append((label, [norm_text(c.text_content()) for c in cells[label_i + 1:]]))
    return out


def check_detail_pages(limit: int) -> list[str]:
    bad: list[str] = []
    zh_dir = config.SITE_ZH_DIR / "characters"
    ja_dir = config.SITE_JA_DIR / "characters"
    if not zh_dir.exists() or not ja_dir.exists():
        return ["[HTML] 未找到 site/zh|ja/characters（先跑 sync-site）"]
    for zh in sorted(zh_dir.glob("*.md")):
        ja = ja_dir / zh.name
        if not ja.exists():
            continue
        zrows = _row_labels(zh)
        jrows = _row_labels(ja)
        if len(zrows) != len(jrows):
            bad.append(f"[HTML] {zh.stem} 中日表格行数不一致（{len(zrows)} vs {len(jrows)}），无法逐行核对")
            continue
        for (zlabel, zvals), (jlabel, jvals) in zip(zrows, jrows):
            if not is_retain_label(jlabel):
                continue
            if zvals != jvals:
                bad.append(
                    f"[HTML] {zh.stem} 保留行「{jlabel}」值未保持日文："
                    f"{'/'.join(zvals)[:30]} ≠ {'/'.join(jvals)[:30]}"
                )
    return bad[: limit or None]


def check_label_drift(limit: int) -> list[str]:
    """词表漂移预警：标签里含保留字段名但没被规则识别（如源站把 CV 改成 CV・声優）。

    规则按「标签文本」匹配，源站改写法时规则会静默失效——这里把可疑标签打出来，
    让人确认是要补进 retain.py 还是确实该译。
    """
    warn: list[str] = []
    seen: set[str] = set()
    ja_dir = config.SITE_JA_DIR / "characters"
    if not ja_dir.exists():
        return warn
    for ja in sorted(ja_dir.glob("*.md")):
        for label, _vals in _row_labels(ja):
            if not label or label in seen:
                continue
            seen.add(label)
            if any(k in label for k in RETAIN_VALUE_LABELS) and not is_retain_label(label):
                warn.append(f"[WARN] 可疑标签「{label}」：含保留字段但未匹配，请确认是否补进 retain.py")
    return warn[: limit or None]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    limit = 0
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    bad = check_popup_json(limit) + check_detail_pages(limit)
    warn = check_label_drift(limit)
    for line in warn:
        print(line)
    if not bad:
        print(f"PASS：保留日文规则在浮窗 JSON 与中文详情页上均生效（预警 {len(warn)} 条）")
        return 0
    print(f"FAIL：{len(bad)} 处违规（仅显示 {len(bad)} 条）")
    for line in bad:
        print("  " + line)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
