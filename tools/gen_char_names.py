# -*- coding: utf-8 -*-
"""角色名生成器（命令行外壳）：实现已移入 pipeline/escah_pipeline/char_names.py。

生成表 glossary/characters_generated.yaml 现在由 `sync-site` / `parse` 自动刷新，
本脚本只用于「手动重算 + 打印一致性报告」（排查角色名问题时看冲突/未拆解清单）。

用法：python tools/gen_char_names.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
sys.stdout.reconfigure(encoding="utf-8")

from escah_pipeline import char_names, config  # noqa: E402


def main() -> int:
    table = char_names.build_table()
    if table is None:
        print("glossary/characters.yaml 缺失或为空，未生成。")
        return 1
    changed = char_names.regenerate(table)

    rows, missing, conflicts = table["rows"], table["missing"], table["conflicts"]
    groups = {}
    for ja, base, zh, _how in rows:
        if base:
            groups.setdefault(base, []).append((ja, zh))
    rep = [
        f"角色 {len(table['names'])} / 基名 {len(groups)}",
        f"\n=== 一致性冲突 {len(conflicts)} ===",
    ]
    for base, bz, f, z in conflicts:
        rep.append(f"基名 {base}={bz}\t{f} -> {z}")
    rep.append(f"\n=== 未拆解（用现有 name_zh 兜底）{len(missing)} ===")
    for ja, rest, cur in missing:
        rep.append(f"{ja}\trest={rest}\tzh={cur or '-'}")
    (config.ROOT / "tools" / "_char_name_report.txt").write_text("\n".join(rep), encoding="utf-8")

    print("\n".join(rep[:45]))
    print(f"\n{'已更新' if changed else '无变化'}"
          f" glossary/characters_generated.yaml（{len(table['names'])} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
