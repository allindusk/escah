# -*- coding: utf-8 -*-
"""生成式角色名表：glossary/characters.yaml → glossary/characters_generated.yaml。

角色名三层（单向）：
  glossary/characters.yaml   人工维护的「形态基名 / 前缀 / 后缀 / 别名」
  → 本模块拼出每个角色形态的中文名
  → glossary/characters_generated.yaml（names: {日文名: 中文名}）
  → i18n 渲染期专名替换 + 角色浮窗 JSON 的 name_zh

历史教训：这段逻辑原先只在 tools/gen_char_names.py 里，**没有任何流程自动调用**。
2026-12-05 新增「聖夜ヴィアール」（写进 characters.yaml）时没人重跑，
生成表停在 12-03 → i18n.name_zh() 返回 None → 角色浮窗的 name_zh 缺失 →
浮窗标题只剩日文名（用户反馈）。现在 sync-site / parse 会自动重跑，
表过期这种事不会再静默发生（见 sitegen.sync_site、chara.extract_all_characters）。
"""
from __future__ import annotations

import json

import yaml

from . import config
from .logutil import get_logger

log = get_logger()

_CFG_FILE = config.ROOT / "glossary" / "characters.yaml"
_OUT_FILE = config.ROOT / "glossary" / "characters_generated.yaml"
CHAR_DIR = config.PARSED_CHAR_DIR

# 与人工手改区分：删掉这行头部会被下次 regenerate() 覆盖回来
_HEADER = (
    "# 自动生成，请勿手改。改 glossary/characters.yaml 后重跑 sync-site"
    "（或 tools/gen_char_names.py）即可。\n"
)


def build_table() -> "dict | None":
    """按 characters.yaml 的 alias/base/prefix/suffix 拼出全部角色形态名。

    返回 {names, rows, missing, conflicts}；characters.yaml 缺失/为空时返回 None。
    rows 供 tools/gen_char_names.py 打印报告。
    """
    if not _CFG_FILE.exists():
        return None
    cfg = yaml.safe_load(_CFG_FILE.read_text(encoding="utf-8")) or {}
    base = cfg.get("base") or {}
    # 过长的「前缀」几乎都是整名误录进 prefix 段，会把基名切碎 → 只收 <=8 字
    pre = {k: v for k, v in (cfg.get("prefix") or {}).items() if len(k) <= 8}
    suf = cfg.get("suffix") or {}
    alias = cfg.get("alias") or {}
    # 短称呼补全：本名姓氏 / 名字 / 本名全名（供评论与 WIKI 非全名引用）
    surname = cfg.get("surname") or {}
    given = cfg.get("given") or {}
    real = cfg.get("real") or {}
    if not base:
        return None
    pre_sorted = sorted(pre, key=len, reverse=True)
    suf_sorted = sorted(suf, key=len, reverse=True)

    out: "dict[str, str]" = {}
    rows: "list[tuple[str, str, str, str]]" = []
    missing: "list[tuple[str, str, str]]" = []
    sources: "list[tuple[str, str]]" = []
    seen: "set[str]" = set()
    for p in sorted(CHAR_DIR.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 单个坏文件不该阻断生成
            continue
        ja = d.get("name") or p.stem
        sources.append((ja, d.get("name_zh") or ""))
        seen.add(ja)
    # 角色浮窗 JSON 只给 SSR/SR/R 生成；支援者/NPC 等不生成 JSON，但仍要进
    # 专名替换表（页面标题/正文里的译名用），所以从注册表把剩余角色名补进来，
    # 再走同一套 base/prefix/suffix 拼名逻辑。
    try:
        from .registry import load_registry

        for e in load_registry():
            if e.get("category") != "character-detail":
                continue
            ja = e.get("name") or ""
            if ja and ja not in seen:
                sources.append((ja, ""))
                seen.add(ja)
    except Exception:  # noqa: BLE001 注册表不可用时退回只读已有 JSON
        pass
    for ja, cur in sources:
        if ja in alias:
            out[ja] = alias[ja]
            rows.append((ja, "", alias[ja], "alias"))
            continue
        if ja in base:
            out[ja] = base[ja]
            rows.append((ja, ja, base[ja], "base"))
            continue
        rest, pre_zh, suf_zh = ja, "", ""
        for x in pre_sorted:
            if ja.startswith(x) and len(ja) > len(x):
                pre_zh, rest = pre[x], ja[len(x):]
                break
        for x in suf_sorted:
            if rest.endswith(x) and len(rest) > len(x):
                suf_zh, rest = suf[x], rest[: len(rest) - len(x)]
                break
        if rest in base:
            out[ja] = pre_zh + base[rest] + suf_zh
            rows.append((ja, rest, out[ja], "compose"))
        else:
            if cur:
                out[ja] = cur
            missing.append((ja, rest, cur))
            rows.append((ja, rest, cur, "fallback"))

    # 将 base 中未出现在角色页的短名（如变身基名/核心名）以及姓氏、名字、
    # 本名全名也并入替换表；保持角色页结果优先，不覆盖已拼出的形态名。
    for sec in (base, surname, given, real):
        for k, v in sec.items():
            if not k or not v or len(k) < 2:
                continue
            out.setdefault(k, v)
    # 形态前缀/后缀也进入专名替换表（供非全名的变身称呼与残留日文前缀还原）
    for k, v in {**pre, **suf}.items():
        if not k or not v or len(k) < 2:
            continue
        out.setdefault(k, v)

    # 一致性校验：同一基名的所有形态，译名里必须含基名译法
    groups: "dict[str, list[tuple[str, str]]]" = {}
    for ja, b, zh, _how in rows:
        if b:
            groups.setdefault(b, []).append((ja, zh))
    conflicts: "list[tuple[str, str, str, str]]" = []
    for b, forms in groups.items():
        bz = base.get(b) or ""
        if not bz:
            continue
        for f, z in forms:
            if z and bz not in z:
                conflicts.append((b, bz, f, z))
    return {"names": out, "rows": rows, "missing": missing, "conflicts": conflicts}


def regenerate(table: "dict | None" = None) -> bool:
    """重算并落盘 characters_generated.yaml；内容没变就不写（避免白改 mtime）。

    mtime 是 chara 增量提取的依赖之一：无谓地重写会让每次构建都全量重提取 450 个角色。
    返回 True 表示文件真的变了 —— 调用方必须随之 i18n.reload_name_glossary()。
    """
    if table is None:
        table = build_table()
    if table is None:
        return False
    text = _HEADER + yaml.safe_dump(
        {"names": table["names"]}, allow_unicode=True, sort_keys=True, width=200
    )
    try:
        if _OUT_FILE.exists() and _OUT_FILE.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    _OUT_FILE.write_text(text, encoding="utf-8")
    log.info(
        "角色名表已更新：%d 条（未拆解 %d，一致性冲突 %d）→ %s",
        len(table["names"]), len(table["missing"]), len(table["conflicts"]),
        _OUT_FILE.relative_to(config.ROOT).as_posix(),
    )
    return True
