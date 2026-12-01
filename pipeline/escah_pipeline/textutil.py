"""日文文本判定的唯一来源。

**新代码不要再自己写 `[ぁ-んァ-ヶ...]` 这类正则**：本项目历史上同一判定被抄了 9 份，
字符范围各不相同（有的漏 `ー`、有的只认片假名、有的不认 `々〆`），已经造成过
「半角假名文本永远不生成 key → 永远不翻译」这类静默故障。

本模块只收敛**语义相同的两份**（`parser_puki` 与 `i18n` 逐字重复的那一对），
并给出命名清晰的入口；语义确实不同的判定（如 `statpages._JP_ONLY` 的日式汉字启发式、
`sitegen._TERM_KANA_RE` 的标题补日文）仍留在原地，但调用方必须写清意图。

已知缺口（**保持现状，改动需单独评估**）：
  · `JA_TEXT_RE` 不含半角假名 `ｦ-ﾟ`：源站确有 `ｽﾀﾐﾅ` 这类行内写法，目前不会被 key 化。
    补齐会一次性新增大量待译文本，属于内容决策，不在纯重构里做。
  · `JA_TEXT_RE` 认 `々〆` 但 `i18n._JA_RESIDUAL_RE` 不认，导致含 `々` 的文本
    「需要翻译、译完又不算残留」；同上，留待专门处理。
"""
from __future__ import annotations

import re

# 「需要翻译」：假名 + 汉字 + 々〆ヵヶ（与 parser_puki / i18n 原定义逐字一致）
JA_TEXT_RE = re.compile(r"[ぁ-んァ-ヶ一-龯々〆ヵヶ]")

# 「含假名」：判「中日同形词是否仍需翻译」「机翻结果是否仍含日文」
KANA_RE = re.compile(r"[ぁ-んァ-ヶ]")


def has_ja_text(text: str | None) -> bool:
    return bool(text and JA_TEXT_RE.search(text))


def has_kana(text: str | None) -> bool:
    return bool(text and KANA_RE.search(text))
