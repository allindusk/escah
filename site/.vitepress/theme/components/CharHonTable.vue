<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { withBase } from 'vitepress'
import MirrorContent from './MirrorContent.vue'
import {
  GROUP_ORDER,
  groupRank,
  rowTeams,
  useCharHonData,
  type HonRow,
} from '../charHonShared'

const mapHref = withBase('/zh/char-hon-map.html')
const panelRef = ref<HTMLElement | null>(null)
const rows = useCharHonData()

// ---- 快捷筛选：直接驱动 tableEnhancer 原生列筛选 checkbox，与漏斗下拉/行数徽标/重置完全同步 ----
const COL_GROUP = 3
const COL_TEAM = 4
const selGroups = ref<string[]>([])
const selTeams = ref<string[]>([])
const teamOptions = computed<string[]>(() =>
  Array.from(new Set(rows.value.flatMap(rowTeams))),
)

function findTable(): HTMLElement | null {
  return (
    (panelRef.value?.querySelector('table.hon-no-row-hover') as HTMLElement | null) ||
    (document.querySelector('table.hon-no-row-hover') as HTMLElement | null)
  )
}

function popOfCol(colIdx: number): HTMLElement | null {
  const tbl = findTable()
  const fr = tbl?.querySelector('tr.escah-tbl-filter-row') as HTMLElement | null
  const cell = fr?.children[colIdx] as (HTMLElement & { _escahPop?: HTMLElement }) | undefined
  return cell?._escahPop || null
}

function checkedValuesOf(colIdx: number): string[] {
  const pop = popOfCol(colIdx)
  if (!pop) return []
  return Array.from(
    pop.querySelectorAll('input[type="checkbox"]:checked'),
  ).map((el) => (el as HTMLInputElement).value)
}

function syncFromNative(): void {
  selGroups.value = checkedValuesOf(COL_GROUP)
  selTeams.value = checkedValuesOf(COL_TEAM)
}

function applyQuickSet(colIdx: number, values: string[]): boolean {
  const pop = popOfCol(colIdx)
  if (!pop) return false
  const boxes = Array.from(pop.querySelectorAll('input[type="checkbox"]')) as HTMLInputElement[]
  if (!boxes.length) return false
  const wanted = new Set(values)
  for (const cb of boxes) cb.checked = wanted.has(cb.value)
  boxes[0].dispatchEvent(new Event('change', { bubbles: true }))
  syncFromNative()
  return true
}

function toggleQuick(kind: 'grp' | 'team', value: string): void {
  if (kind === 'grp') {
    const next = selGroups.value.includes(value)
      ? selGroups.value.filter((v) => v !== value)
      : [...selGroups.value, value]
    if (applyQuickSet(COL_GROUP, next)) selGroups.value = next
  } else {
    const next = selTeams.value.includes(value)
      ? selTeams.value.filter((v) => v !== value)
      : [...selTeams.value, value]
    if (applyQuickSet(COL_TEAM, next)) selTeams.value = next
  }
}

function clearQuick(kind: 'grp' | 'team'): void {
  if (kind === 'grp') {
    if (applyQuickSet(COL_GROUP, [])) selGroups.value = []
  } else {
    if (applyQuickSet(COL_TEAM, [])) selTeams.value = []
  }
}

function reapplyQuick(): void {
  if (selGroups.value.length) applyQuickSet(COL_GROUP, selGroups.value)
  if (selTeams.value.length) applyQuickSet(COL_TEAM, selTeams.value)
  syncFromNative()
}

function onDocChange(e: Event): void {
  const t = e.target as HTMLElement | null
  if (t && t.matches?.('.escah-filter-pop input[type="checkbox"]')) {
    syncFromNative()
  }
}

function onDocClick(e: MouseEvent): void {
  const t = e.target as HTMLElement | null
  const btn = t?.closest?.('.escah-tbl-toolbar .escah-tbl-btn')
  if (btn && (btn.textContent || '').includes('重置')) {
    window.setTimeout(syncFromNative, 0)
  }
}

onMounted(() => {
  document.addEventListener('change', onDocChange)
  document.addEventListener('click', onDocClick, true)
  nextTick(syncFromNative)
})

onUnmounted(() => {
  document.removeEventListener('change', onDocChange)
  document.removeEventListener('click', onDocClick, true)
})

function esc(s: string): string {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

// 直接产出与原站 PukiWiki 一致的 style_table 标记，交给 MirrorContent 走全站统一处理：
// char-ref 角色浮窗标签、data-avatar 头像标记、enhanceTables（工具栏/排序/按列筛选/吸顶/网格线）。
const tableHtml = computed<string>(() => {
  const list = rows.value
  if (!list.length) return ''
  const headCls: Record<string, string> = {
    变身形态: ' hon-forms-th',
    所属: ' hon-grp-th',
    编队: ' hon-team-th',
  }
  const headHtml = ['头像', '本名', '变身形态', '所属', '编队']
    .map((h) => `<th class="style_th${headCls[h] || ''}">${esc(h)}</th>`)
    .join('')

  const body = list
    .map((row) => {
      const base = row.forms.find((f) => f.first) || row.forms[0]
      const avatarHtml = base
        ? `<a href="/escah/zh/characters/${encodeURIComponent(base.ja)}.html"><img class="hon-avatar-img" alt="${esc(base.ja)}_icon.png" height="100" loading="lazy" src="/${esc(row.avatar)}" title="${esc(base.ja)}" width="100"/></a>`
        : ''
      const gi = groupRank(row.group)
      const formsHtml = row.forms
        .map((f) => {
          const zhPart = f.zh && f.zh !== f.ja ? `<span class="hon-fc-zh">【${esc(f.zh)}】</span>` : ''
          const datePart = f.date ? `<span class="hon-fc-date">${esc(f.date)}</span>` : ''
          const cls = f.first ? 'hon-fc hon-fc-first' : 'hon-fc'
          return (
            `<div class="${cls}" data-char="${esc(f.ja)}" title="${esc(f.ja)}">` +
            `<span class="hon-fc-ja">${esc(f.ja)}</span>` +
            zhPart +
            datePart +
            '</div>'
          )
        })
        .join('')
      const teamList = rowTeams(row)
      const teamText = teamList.map(esc).join('<br>')
      const teamTip = teamList.join(' / ')
      return (
        `<tr><td class="style_td hon-avatar-td" style="text-align:center;">${avatarHtml}</td>` +
        `<td class="style_td"><span class="hon-tag hon-tag-hon hon-g-${gi}">${esc(row.hon)}</span></td>` +
        `<td class="style_td hon-forms-td">${formsHtml}</td>` +
        `<td class="style_td hon-grp-td"><span class="hon-tag hon-tag-grp hon-g-${gi}">${esc(row.group)}</span></td>` +
        `<td class="style_td hon-team-td"${teamTip ? ` title="${esc(teamTip)}"` : ''}>${teamText}</td></tr>`
      )
    })
    .join('')

  const cols =
    '<colgroup>' +
    '<col class="hon-avatar-col">' +
    '<col style="width:170px">' +
    '<col style="width:570px">' +
    '<col style="width:148px">' +
    '<col style="width:145px">' +
    '</colgroup>'
  return `<table class="style_table hon-no-row-hover" data-escah-enhance="1" data-escah-filter-keep-order="1">${cols}<thead><tr>${headHtml}</tr></thead><tbody>${body}</tbody></table>`
})


watch(tableHtml, () => {
  nextTick(() => {
    window.setTimeout(reapplyQuick, 30)
  })
})
</script>

<template>
  <div class="char-hon-root">
    <section v-if="tableHtml" class="escah-panel char-hon-note">
      <p>本页由AI分析分类，依据为角色的最初变身形态。本页无日文版。<a class="char-hon-map-link" :href="mapHref" target="_blank" rel="noopener noreferrer">【点击此处打开思维导图版】</a></p>
    </section>
    <section ref="panelRef" v-if="tableHtml" class="escah-panel char-hon-panel">
      <div class="char-hon-quick" aria-label="快捷筛选">
        <div class="quick-row">
            <div class="quick-chips" :class="{ 'has-grp-sel': selGroups.length > 0 }">
            <button
              type="button"
              class="quick-chip quick-chip-plain"
              :class="{ active: selGroups.length === 0 }"
              @click="clearQuick('grp')"
            >全部所属</button>
            <button
              v-for="(g, gi) in GROUP_ORDER"
              :key="g"
              type="button"
              class="hon-tag hon-tag-grp hon-quick-grp"
              :class="[`hon-g-${gi}`, { 'is-on': selGroups.includes(g) }]"
              @click="toggleQuick('grp', g)"
            >{{ g }}</button>
          </div>
        </div>
        <div class="quick-row">
            <div class="quick-chips">
            <button
              type="button"
              class="quick-chip quick-chip-plain"
              :class="{ active: selTeams.length === 0 }"
              @click="clearQuick('team')"
            >全部编队</button>
            <button
              v-for="t in teamOptions"
              :key="t"
              type="button"
              class="quick-chip quick-chip-plain"
              :class="{ active: selTeams.includes(t) }"
              @click="toggleQuick('team', t)"
            >{{ t }}</button>
          </div>
        </div>
      </div>
      <MirrorContent :html="tableHtml" />
    </section>
  </div>
</template>

<!-- 非 scoped：表格「页面内全屏」会把表格移到 body 下，类名规则仍需生效 -->
<style>
/* 桌面（≥768px）头像 100×100（与角色一览等列表页一致）；≤767px 交给全站 img[data-avatar] 56px 适配规则，头像列同步收窄 */
col.hon-avatar-col {
  width: 120px;
}
@media (min-width: 768px) {
  table.escah-tbl-table img.hon-avatar-img {
    width: 100px;
    height: 100px;
    max-width: 100px;
  }
}
@media (max-width: 767px) {
  col.hon-avatar-col {
    width: 70px;
  }
  /* markSpecialColumns 按 width 属性内联写入 min-width:100px，窄屏覆盖回适配宽度 */
  .escah-tbl table.escah-tbl-table td.hon-avatar-td,
  table.escah-tbl-table th.hon-avatar-th {
    min-width: 66px !important;
  }
}
/* 本页单元格统一靠上：头像不做垂直居中，只水平居中，与「本名」同顶（不受全站垂直 middle 影响） */
.escah-tbl table.escah-tbl-table.hon-no-row-hover tbody > tr > td {
  vertical-align: top;
}
/* 本页表格关闭悬停行 / 选中行变色（奇偶行各自保持原斑马底色；全屏模式同样生效） */
.escah-tbl table.escah-tbl-table.hon-no-row-hover tbody > tr:hover > td,
.escah-tbl table.escah-tbl-table.hon-no-row-hover tbody > tr.escah-row-selected > td {
  background-color: var(--tbl-row-bg) !important;
  background-image: none !important;
}
.escah-tbl table.escah-tbl-table.hon-no-row-hover tbody > tr:nth-child(even):hover > td,
.escah-tbl table.escah-tbl-table.hon-no-row-hover tbody > tr:nth-child(even).escah-row-selected > td {
  background-color: var(--tbl-row-alt) !important;
}
/* 变身形态列固定 570px（盖过全站增强表 td/th 的 max-width:30vw / 移动端 58vw） */
table.escah-tbl-table th.hon-forms-th,
table.escah-tbl-table td.hon-forms-td {
  max-width: 570px;
}
/* 所属 / 编队 列宽按 9 个字（14px 字号下 9×14=126px 文字 + 左右 9px 内边距 + 1px 边框 = 145px）。
   所属色签另留一点余量。 */
table.escah-tbl-table th.hon-grp-th,
table.escah-tbl-table td.hon-grp-td {
  width: 148px;
  max-width: 148px;
  padding-left: 6px;
  padding-right: 6px;
}
table.escah-tbl-table th.hon-team-th,
table.escah-tbl-table td.hon-team-td {
  width: 145px;
  max-width: 145px;
}

/* ---- 本名 / 所属 同步色签（无色条）：同一所属同色，淡彩底 + 细描边 + 彩色文字 ---- */
.hon-tag {
  display: inline-block;
  border: 1px solid var(--bd);
  border-radius: 6px;
  background: var(--bg);
  color: var(--fg);
  box-sizing: border-box;
}
.hon-tag-hon {
  padding: 4px 9px;
  font-size: 14px;
  font-weight: 400;
  line-height: 1.4;
}
.hon-tag-grp {
  padding: 3px 6px;
  font-size: 14px;
  font-weight: 400;
  line-height: 1.4;
  white-space: nowrap;
}
.hon-g-0 { --fg: #1d7260; --bg: #e6f2ef; --bd: #aed5cc; }
.dark .hon-g-0 { --fg: #69b19f; --bg: #1c2e36; --bd: #255c58; } /* 异界战士 */
.hon-g-1 { --fg: #9e521c; --bg: #faefe6; --bd: #f0c9ad; }
.dark .hon-g-1 { --fg: #e1975f; --bg: #392928; --bd: #804c2e; } /* 现界战士 */
.hon-g-2 { --fg: #bb3731; --bg: #f9e9e8; --bd: #ecb8b5; }
.dark .hon-g-2 { --fg: #e08d88; --bg: #38222c; --bd: #7a3439; } /* 想破闪忍 */
.hon-g-3 { --fg: #4F46E5; --bg: #ecebfc; --bd: #c0bcf6; }
.dark .hon-g-3 { --fg: #9e99f1; --bg: #242449; --bd: #3d3a92; } /* 久世闪忍 */
.hon-g-4 { --fg: #0b6e89; --bg: #e1f2f6; --bd: #a6d7e3; }
.dark .hon-g-4 { --fg: #5ab5cb; --bg: #193041; --bd: #1a5f79; } /* 天界神骑 */
.hon-g-5 { --fg: #2265bb; --bg: #e5eefa; --bd: #b1cdf1; }
.dark .hon-g-5 { --fg: #7aaae7; --bg: #1d2b47; --bd: #28508c; } /* 地上神骑 */
.hon-g-6 { --fg: #af2c88; --bg: #f7e8f2; --bd: #e4b3d6; }
.dark .hon-g-6 { --fg: #d68cc0; --bg: #34203b; --bd: #702d66; } /* 魔女NAU伊丽莎白派 */
.hon-g-7 { --fg: #8e32e2; --bg: #f3e9fd; --bd: #d8b6f7; }
.dark .hon-g-7 { --fg: #c089f3; --bg: #2f214a; --bd: #5f3095; } /* 魔女NAU齐格弗里德派 */
.hon-g-8 { --fg: #b73659; --bg: #faeaee; --bd: #f0b9c7; }
.dark .hon-g-8 { --fg: #e688a0; --bg: #3a2234; --bd: #803452; } /* 魔女NAU维多利亚派 */
.hon-g-9 { --fg: #5e6b2a; --bg: #ebeee0; --bd: #ccd3b0; }
.dark .hon-g-9 { --fg: #a2ae6d; --bg: #2b2f2b; --bd: #525c37; } /* 魔女其他归类：橄榄绿，避开编队灰色 */

/* ---- 变身形态卡片：宽度贴合内容，初始形态金边米黄，其余浅蓝灰普通卡 ---- */
.hon-fc {
  display: block;
  width: fit-content;
  max-width: 100%;
  padding: 4px 10px;
  margin: 0 0 5px;
  border: 1px solid #d5e3f4;
  border-radius: 8px;
  background: #fbfdff;
  line-height: 1.45;
  cursor: pointer;
  box-sizing: border-box;
}
.hon-fc:hover {
  border-color: #9ec2ec;
  background: #f0f6ff;
}
.hon-fc.hon-fc-first {
  border-color: #e8c578;
  background: #fffdf4;
}
.hon-fc.hon-fc-first .hon-fc-ja,
.hon-fc.hon-fc-first .hon-fc-zh {
  color: #8a6414;
}
.hon-fc.hon-fc-first:hover {
  border-color: #d8a83e;
  background: #fff7df;
}
.hon-fc-ja {
  font-size: 14px;
  font-weight: 400;
  color: #243e5e;
}
.hon-fc-zh {
  margin-left: 4px;
  font-size: 14px;
  font-weight: 400;
  color: #2f4c70;
}
.hon-fc-date {
  margin-left: 6px;
  font-size: 11px;
  font-weight: 400;
  color: #9aa7b8;
  white-space: nowrap;
}
.dark .hon-fc {
  border-color: var(--vp-c-border);
  background: var(--vp-c-bg-soft);
}
.dark .hon-fc:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-bg-elv);
}
.dark .hon-fc-ja {
  color: var(--vp-c-text-1);
}
.dark .hon-fc-zh {
  color: var(--vp-c-text-2);
}
.dark .hon-fc.hon-fc-first {
  border-color: #b89344;
  background: rgba(184, 147, 68, 0.14);
}
.dark .hon-fc.hon-fc-first .hon-fc-ja,
.dark .hon-fc.hon-fc-first .hon-fc-zh {
  color: #e8c878;
}

/* ---- 顶部说明、卡片与表上方的快捷筛选 ---- */
/* 独立说明卡：卡片外观与正文卡片一致，文字沿用站点正文段落样式（不改字号/颜色） */
.vp-doc .char-hon-note {
  background: var(--vp-c-bg-soft);
  border: 1px solid var(--escah-border);
  border-radius: 14px;
  box-shadow: 0 2px 10px rgba(25, 30, 60, 0.06);
  padding: 14px 22px;
  margin: 18px 0 14px;
}
.vp-doc .char-hon-note p {
  margin: 0;
}
.vp-doc .char-hon-map-link {
  margin-left: 10px;
  font-size: inherit;
  font-weight: 400;
  white-space: nowrap;
}
.vp-doc .char-hon-panel {
  background: var(--vp-c-bg-soft);
  border: 1px solid var(--escah-border);
  border-radius: 14px;
  box-shadow: 0 2px 10px rgba(25, 30, 60, 0.06);
  padding: 20px 22px;
  margin: 0 0 18px;
}
/* 浅薰衣草灰底色：与下方白色表格底（--vp-c-bg）拉开层次 */
.char-hon-quick {
  margin: 0 0 14px;
  padding: 12px 14px;
  border: 1px solid var(--escah-tbl-grid);
  border-radius: 10px;
  background: transparent;
}
.dark .char-hon-quick {
  background: transparent;
}
.quick-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}
.quick-row + .quick-row {
  margin-top: 10px;
}
.quick-chips {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
/* 全部 / 编队按钮：白底 + 全站网格线色描边，在浅色底栏上分隔清楚 */
.quick-chip {
  font-size: 14px;
  font-weight: 400;
  line-height: 1.4;
  padding: 3px 10px;
  border: 1px solid var(--escah-tbl-grid);
  border-radius: 6px;
  background: var(--vp-c-bg);
  color: var(--vp-c-text-1);
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.quick-chip:hover {
  border-color: var(--escah-purple);
}
.quick-chip.active {
  background: var(--escah-grad-soft);
  border-color: var(--escah-purple);
  color: var(--escah-purple);
}
/* 所属按钮：与表格内所属色签完全一致；有选中时选中项加深描边、未选中变淡 */
button.hon-quick-grp {
  font-family: inherit;
  cursor: pointer;
  transition: border-color 0.15s, opacity 0.15s, box-shadow 0.15s;
}
button.hon-quick-grp:hover {
  border-color: var(--fg);
}
.quick-chips.has-grp-sel .hon-quick-grp {
  opacity: 0.42;
}
.quick-chips.has-grp-sel .hon-quick-grp.is-on {
  opacity: 1;
  border-color: var(--fg);
  box-shadow: inset 0 0 0 1px var(--fg);
}
@media (max-width: 767px) {
  .vp-doc .char-hon-note { padding: 12px 14px; margin: 12px 0 10px; }
  .vp-doc .char-hon-panel { padding: 14px 12px; margin: 0 0 14px; }
  .char-hon-quick { padding: 10px; }
  .quick-row { flex-direction: column; gap: 6px; }
  .quick-label { padding-top: 0; flex: none; }
}
</style>
