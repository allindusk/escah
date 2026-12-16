"""翻译记忆（TM）：同一段日文 → 同一句中文，跨页 / 跨期复用。

为什么要它（2026-12-11 用户要求）：
  活动页每期"换皮不换骨"——活动概要、TIPS、チップボーナス、交换所、任务说明、
  报酬表头这些段落几乎逐字重复，只有活动名、日期、BOSS 名、掉率在变。
  如果每期都从零译，既慢又容易把同一句话译出几种说法。

三条设计约束：
  1. **索引不落盘**：真值就是 `data/parsed/i18n/*.json`（已入库），每次现建。
     不额外维护索引文件 —— 避免"索引与真值不同步"这类最难查的问题（全站 10 万级
     条目现建约 2 秒，比同步成本低得多）。
  2. **精确命中自动填**：日文原文（压掉空白后）完全一致才复用译文，保证同一句在
     全站只有一种译法。
  2b. **数字槽位模板（2026-12-16 用户批准）**：日文去掉数字后的骨架完全相同、
     且原译文里的阿拉伯数字与日文逐位字符串一致（顺序、个数、写法都相同）时，
     才把原译文当作模板，按位置替换新数字后自动填。典型如「宝箱 x10 → 宝箱x10」
     可安全套出「宝箱 x1 → 宝箱x1」「宝箱 x15 → 宝箱x15」。
     以下情况**一律不自动套**，只留在 tm-report 候选里：原译文数字被改写成汉字
     （4回転→四回转）、合并/改格式（x10,000→x10000）、数量对不上或原文含全角数字。
  3. **只填空译**：已有 zh 一律不动（人工精修过的译文优先级最高）。

推荐用法（活动页每期）：
    local-sync                     # 新页 build，zh 全空
    python3 -m escah_pipeline.cli i18n tm-apply --pages event-001 --apply
    python3 -m escah_pipeline.cli i18n tm-report --pages event-001   # 剩下的 + 近似候选
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict

from . import i18n
from .logutil import get_logger

log = get_logger()

_WS_RE = re.compile(r"[\s\u3000]+")
_NUM_RE = re.compile(r"[0-9０-９]+(?:[.．，,][0-9０-９]+)?")
# 数字槽位模板只看半角阿拉伯数字串；全角数字/汉字数字都不进模板，避免改写风险
_NUM_AR = re.compile(r"[0-9]+")
_TPL_PH = "\x00"
# 太短的条目不入库：单个助词/数字/符号复用没有意义，还会把噪声扩散到全站
_MIN_LEN = 2


def norm(text: str) -> str:
    """比较用的规范形：压掉换行与全角空格，去首尾空白（不做 NFKC，避免把原文改样）。"""
    return _WS_RE.sub(" ", (text or "")).strip()


def norm_nums(text: str) -> str:
    """数字占位化，用于找「只差数字/日期」的近似句（只做候选，不自动套用）。"""
    return _NUM_RE.sub("0", norm(text))


def _skeleton(text: str) -> str:
    """半角数字串 → 占位符；其余（含全角数字）原样保留。"""
    return _NUM_AR.sub(_TPL_PH, norm(text))


def _digits(text: str) -> "list[str]":
    return _NUM_AR.findall(text or "")


class Memory:
    """ja → zh 索引。exact 精确命中；numeric 数字占位后的近似命中（仅候选）。"""

    def __init__(self) -> None:
        self._exact: "dict[str, Counter]" = defaultdict(Counter)
        self._numeric: "dict[str, Counter]" = defaultdict(Counter)
        # 数字槽位模板：ja 骨架 → Counter(zh 模板原文)；只收 ja/zh 数字序列逐位一致的条目
        self._templates: "dict[str, Counter]" = defaultdict(Counter)
        self.pairs = 0

    def add(self, ja: str, zh: str) -> None:
        j, z = norm(ja), (zh or "").strip()
        if not j or not z or j == z or len(j) < _MIN_LEN:
            return
        self._exact[j][z] += 1
        self._numeric[norm_nums(j)][z] += 1
        self.pairs += 1
        jn, zn = _digits(j), _digits(z)
        # 严格条件：至少 1 个半角数字；日文与译文的数字序列逐位相同（顺序+写法+个数）
        # → 说明译者就是按位照抄数字，此时同一骨架换数字才可安全套用。
        if jn and jn == zn:
            self._templates[_skeleton(j)][z] += 1

    def exact(self, ja: str) -> "str | None":
        c = self._exact.get(norm(ja))
        if not c:
            return None
        # 同一句出现多种译法时取最高频；并列取更长的（更完整的那个）
        return max(c.items(), key=lambda kv: (kv[1], len(kv[0])))[0]

    def template(self, ja: str) -> "str | None":
        """数字槽位模板复用：骨架相同且模板数字逐位忠实，按位置替换成新数字。

        返回 None = 没有可用模板（调用方应留在待译/候选里，不要硬套）。
        """
        j = norm(ja)
        nums = _digits(j)
        if not nums:
            return None
        c = self._templates.get(_skeleton(j))
        if not c:
            return None
        # 多个模板时取最高频（并列取更长），与 exact 的策略一致
        for z, _cnt in sorted(c.items(), key=lambda kv: (kv[1], len(kv[0])), reverse=True):
            if len(_digits(z)) != len(nums):
                continue                      # 双保险：模板槽位数必须与原文一致
            it = iter(nums)
            out = _NUM_AR.sub(lambda _m: next(it), z).strip()
            if out and out != j:
                return out
        return None

    def fuzzy(self, ja: str) -> "str | None":
        """近似候选（数字已占位）。命中时**必须人工核对数字**，不可直接写回。"""
        c = self._numeric.get(norm_nums(ja))
        if not c:
            return None
        best = max(c.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        if best == self.exact(ja):
            return None
        return best

    def __len__(self) -> int:
        return len(self._exact)


def build_memory(extra_slugs: "list[str] | None" = None) -> Memory:
    """从全站 i18n JSON 建索引（含块级整句与节点级条目）。"""
    mem = Memory()
    files = sorted(i18n.I18N_DIR.rglob("*.json"))
    for p in files:
        if p.name.endswith(".template.html"):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 单个坏文件不影响索引
            continue
        if not isinstance(data, dict):
            continue
        blocks = data.get("_blocks") or {}
        for k, v in data.items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict):
                mem.add(v.get("ja") or "", v.get("zh") or "")
        if isinstance(blocks, dict):
            for _bid, b in blocks.items():
                if isinstance(b, dict):
                    mem.add(b.get("ja") or "", b.get("zh") or "")
    if extra_slugs:
        for slug in extra_slugs:
            data = i18n.load_entries(slug)
            for k, v in (data or {}).items():
                if k.startswith("_") or not isinstance(v, dict):
                    continue
                mem.add(v.get("ja") or "", v.get("zh") or "")
            for _bid, b in ((data or {}).get("_blocks") or {}).items():
                if isinstance(b, dict):
                    mem.add(b.get("ja") or "", b.get("zh") or "")
    log.info("[tm] 索引 %d 条唯一日文（源 %d 个 i18n 文件）", len(mem), len(files))
    return mem


def _all_slugs() -> "list[str]":
    out = []
    for p in sorted(i18n.I18N_DIR.rglob("*.json")):
        rel = p.relative_to(i18n.I18N_DIR).with_suffix("")
        out.append(str(rel).replace("\\", "/"))
    return out


def _unfilled(entries: dict) -> "list[tuple[str, dict]]":
    """页内仍为空的条目（块优先：块有 zh 就跳过它的子 key）。"""
    out: "list[tuple[str, dict]]" = []
    blocks = entries.get("_blocks") or {}
    covered: "set[str]" = set()
    for _bid, b in (blocks or {}).items():
        if not isinstance(b, dict):
            continue
        if (b.get("zh") or "").strip():
            covered.update(b.get("keys") or [])
            continue
        if (b.get("ja") or "").strip():
            out.append((f"_{_bid}", b))
    for k, v in entries.items():
        if k.startswith("_") or not isinstance(v, dict):
            continue
        if k in covered:
            continue
        if not (v.get("zh") or "").strip() and (v.get("ja") or "").strip():
            out.append((k, v))
    return out


def apply(slugs: "list[str] | None" = None, dry_run: bool = True,
          min_gain: int = 1) -> dict:
    """把精确命中的译文填进空条目。返回统计（写盘前 dry_run=True 只统计）。"""
    mem = build_memory()
    targets = slugs or _all_slugs()
    report = {"pages": {}, "filled_total": 0, "missing_total": 0, "dry_run": dry_run}
    for slug in targets:
        entries = i18n.load_entries(slug)
        if not entries:
            continue
        filled_b = filled_k = filled_t = 0
        blocks = entries.get("_blocks") or {}

        def lookup(ja: str) -> "str | None":
            """先精确，再数字槽位模板；模板命中单独计数。"""
            nonlocal filled_t
            z = mem.exact(ja)
            if z:
                return z
            z = mem.template(ja)
            if z:
                filled_t += 1
            return z

        for _bid, b in (blocks or {}).items():
            if not isinstance(b, dict):
                continue
            if (b.get("zh") or "").strip():
                continue
            zh = lookup(b.get("ja") or "")
            if not zh:
                continue
            b["zh"] = zh
            filled_b += 1
            # 子 key 一并补：让 JSON 自洽（渲染以块为准，但缺 key 会让「待译」反复冒出来）
            for k in b.get("keys") or []:
                e = entries.get(k)
                if isinstance(e, dict) and not (e.get("zh") or "").strip():
                    z = lookup(e.get("ja") or "")
                    if z:
                        e["zh"] = z
                        filled_k += 1
        for k, v in entries.items():
            if k.startswith("_") or not isinstance(v, dict):
                continue
            if (v.get("zh") or "").strip():
                continue
            zh = lookup(v.get("ja") or "")
            if zh:
                v["zh"] = zh
                filled_k += 1
        remaining = len(_unfilled(entries))
        gain = filled_b + filled_k
        report["filled_total"] += gain
        report["filled_templates"] = report.get("filled_templates", 0) + filled_t
        report["missing_total"] += remaining
        if gain or remaining:
            report["pages"][slug] = {
                "filled_blocks": filled_b, "filled_keys": filled_k,
                "filled_templates": filled_t,
                "remaining": remaining,
            }
            log.info("[tm] %s：复用 %d 条（块 %d / 节点 %d，其中数字模板 %d），仍待译 %d 条",
                     slug, gain, filled_b, filled_k, filled_t, remaining)
        if gain >= min_gain and not dry_run:
            i18n._save_entries(slug, entries)  # noqa: SLF001 同包内复用写盘实现
    log.info("[tm] 合计复用 %d 条（其中数字槽位模板 %d 条）%s", report["filled_total"],
             report.get("filled_templates", 0), "（dry-run 未写盘）" if dry_run else "")
    return report


def report(slugs: "list[str] | None" = None, limit: int = 200) -> dict:
    """列出仍待译条目 + 近似候选（只读，不写盘）。供人工快速过一遍。"""
    mem = build_memory()
    targets = slugs or _all_slugs()
    out: dict = {"pages": {}, "exact_available": 0, "fuzzy_available": 0}
    for slug in targets:
        entries = i18n.load_entries(slug)
        if not entries:
            continue
        rows = []
        for key, v in _unfilled(entries):
            ja = v.get("ja") or ""
            ex = mem.exact(ja)
            tpl = None if ex else mem.template(ja)
            fz = mem.fuzzy(ja)
            if ex:
                out["exact_available"] += 1
            if tpl:
                out["template_available"] = out.get("template_available", 0) + 1
            if fz:
                out["fuzzy_available"] += 1
            rows.append({
                "key": key,
                "ja": norm(ja),
                "exact": ex or "",
                "template": tpl or "",
                "fuzzy": fz or "",
            })
        if rows:
            out["pages"][slug] = rows
            print(f"\n== {slug}：待译 {len(rows)} 条（可精确复用 {sum(1 for r in rows if r['exact'])} / "
                  f"数字模板 {sum(1 for r in rows if r.get('template'))} / "
                  f"近似候选 {sum(1 for r in rows if r['fuzzy'])}）")
            for r in rows[:limit]:
                mark = "精确" if r["exact"] else ("模板" if r.get("template") else ("近似" if r["fuzzy"] else "待译"))
                hint = r["exact"] or r.get("template") or r["fuzzy"]
                print(f"  [{mark}] {r['key']}｜{r['ja'][:70]}" + (f"\n        → {hint[:80]}" if hint else ""))
    return out
