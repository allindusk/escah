"""页面中文名的唯一来源：页面标题 / 侧栏 / 站内链接显示名共用。

历史问题（2026-12 审查发现）：同一份 `glossary/terms.yaml: page_titles`（601 条）
被三处各自读取、各自兜底，其中 `i18n._build_page_slug_zh` 引用了不存在的
`_load_glossary()` 与 `load_registry().SLUG_MAP`，异常被 `except Exception: pass`
吞掉 → 601 条页名**从未生效**，站内链接显示名一直退回 i18n 译文/日文原名，
与页面标题不一致。

现在统一：
  · `titles()`         —— terms.yaml 的 page_titles + page_titles_missing.yaml（前者优先）
  · `title_for(name)`  —— 单页标题（含「メインクエスト/…」规则）
  · `slug_titles()`    —— slug → 中文名（供站内链接显示名），核心导航页有内置兜底
  · `name_for_href()`  —— 由 href 反查站内页中文名（非站内页返回 None）
"""
from __future__ import annotations

import yaml

from . import config
from .logutil import get_logger

log = get_logger()

# 核心导航页兜底（terms.yaml 缺条目时仍能显示中文名）；page_titles 优先于本表
_SLUG_FALLBACK: dict[str, str] = {
    "faq": "常见问题",
    "gacha": "扭蛋",
    "characters": "角色一览",
    "list-ssr": "SSR角色一览",
    "list-sr": "SR角色一览",
    "list-r": "R角色一览",
    "raid": "Raid",
    "battle": "战斗",
    "equipment": "装备一览",
    "awakening": "觉醒强化",
    "main-quest": "主线关卡",
    "b-universe": "B宇宙",
    "shop": "商店",
    "item": "道具一览",
    "mission": "任务一览",
    "event": "活动一览",
    "term-map": "日中用语对照表",
    "bedroom-scenes": "寝室场景一览",
    "artists": "原画索引",
    "voice-actors": "声优一览",
}

_TITLES: "dict[str, str] | None" = None
_SLUG_TITLES: "dict[str, str] | None" = None
_NAME_TITLES: "dict[str, str] | None" = None
_NAME_TITLES_KEY: "tuple | None" = None


def _read_yaml(path) -> dict:
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as err:  # noqa: BLE001 词表损坏不应阻断构建
        log.warning("[pagetitles] 读取 %s 失败：%s", path.name, err)
        return {}


def titles() -> "dict[str, str]":
    """日文页名 → 中文页名（terms.yaml 优先，page_titles_missing.yaml 仅补缺）。"""
    global _TITLES
    if _TITLES is not None:
        return _TITLES
    extra = _read_yaml(config.GLOSSARY_FILE.parent / "page_titles_missing.yaml")
    main = _read_yaml(config.GLOSSARY_FILE).get("page_titles") or {}
    merged = {k: v for k, v in extra.items() if isinstance(v, str) and v}
    merged.update({k: v for k, v in main.items() if isinstance(v, str) and v})
    _TITLES = merged
    return merged


def _character_titles() -> "dict[str, str]":
    """角色名表兜底（characters_generated + names.yaml），避免新角色漏写 page_titles 就回退日文。"""
    global _NAME_TITLES, _NAME_TITLES_KEY
    base = config.GLOSSARY_FILE.parent
    paths = [base / "characters_generated.yaml", base / "names.yaml"]
    key = tuple((str(p), p.stat().st_mtime_ns if p.exists() else 0) for p in paths)
    if _NAME_TITLES is not None and key == _NAME_TITLES_KEY:
        return _NAME_TITLES
    merged: dict[str, str] = {}
    for p in paths:
        d = _read_yaml(p).get("names") or {}
        merged.update({k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and k and v})
    _NAME_TITLES = merged
    _NAME_TITLES_KEY = key
    return merged


def title_for(name: str) -> "str | None":
    """单页中文名；词表缺条目时，角色页自动回退角色名表，仍无则 None。"""
    t = titles().get(name)
    if t:
        return t
    # 主线关卡页：WIKI 用「メインクエスト/…」，中文统一「主线关卡/…」（sitegen 历史规则）
    if name.startswith("メインクエスト/"):
        return "主线关卡/" + name[len("メインクエスト/"):]
    t = _character_titles().get(name)
    if t and t != name:
        return t
    return None


def slug_titles() -> "dict[str, str]":
    """slug → 中文页名（站内链接显示名用）。核心导航页兜底 + page_titles 覆盖。"""
    global _SLUG_TITLES
    if _SLUG_TITLES is not None:
        return _SLUG_TITLES
    from .registry import SLUG_MAP  # 函数内导入：registry 依赖 config/imgx，避免模块级循环

    m = dict(_SLUG_FALLBACK)
    for ja, zh in titles().items():
        slug = SLUG_MAP.get(ja)
        if slug:
            m[slug] = zh
    for ja, zh in _character_titles().items():
        slug = SLUG_MAP.get(ja)
        if slug and slug not in m:
            m[slug] = zh
    _SLUG_TITLES = m
    return m


def name_for_href(href: str) -> "str | None":
    """href 指向站内镜像页时返回该页中文名；外链 / 纯锚点 / 非 .html 返回 None。"""
    if not href:
        return None
    if href.startswith("http://") or href.startswith("https://"):
        return None
    base = href.split("#", 1)[0].rstrip("/").split("/")[-1]
    if not base.endswith(".html"):
        return None
    return slug_titles().get(base[:-5])
