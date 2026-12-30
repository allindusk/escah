/// <reference types="vite/client" />
/**
 * 表格增强：表头排序、列筛选（多选）、页面内全屏（居中留空）、图像/长文本列适配。
 * 由 MirrorContent.vue 在 v-html 注入后调用（enhanceTables）。
 */
import { charModalStore as charModalStore } from './components/charModalStore'
import charRefs from './charRefs.json'

// 角色名中日别名表：charRefs.nameAliases =「显示名（中文/日文）→ 日文 key」。
// 中文页的「名称」列只显示中文名，但链接 href / data-char 里仍带日文原名，
// 筛选时需要把同一角色的中文名与日文名都并入可搜索文本（见 charNameSearchTokens）。
const CHAR_NAME_ALIASES: Record<string, string> =
  (charRefs as { nameAliases?: Record<string, string> }).nameAliases || {}
const CHAR_NAME_SET = new Set<string>((charRefs as { names?: string[] }).names || [])
// 全量日文名 → 中文名对照（含支援者/NPC/无链接条目，来源 glossary/names.yaml）
const CHAR_NAME_GLOSSARY: Record<string, string> =
  (charRefs as { nameGlossary?: Record<string, string> }).nameGlossary || {}
const CHAR_ALIASES_BY_KEY: Record<string, string[]> = (() => {
  const out: Record<string, string[]> = {}
  for (const [display, key] of Object.entries(CHAR_NAME_ALIASES)) {
    if (!display || !key) continue
    const arr = out[key] || (out[key] = [])
    if (!arr.includes(display)) arr.push(display)
  }
  return out
})()
const CHAR_GLOSSARY_REV: Record<string, string[]> = (() => {
  const out: Record<string, string[]> = {}
  for (const [ja, zh] of Object.entries(CHAR_NAME_GLOSSARY)) {
    if (!ja || !zh || ja === zh) continue
    const arr = out[zh] || (out[zh] = [])
    if (!arr.includes(ja)) arr.push(ja)
  }
  return out
})()

/** 一个名字的等价写法：中文名、日文名、别名（供名称列中日文互查）。 */
function nameNeighbors(name: string): string[] {
  const res: string[] = []
  const zh = CHAR_NAME_GLOSSARY[name]
  if (zh) res.push(zh)
  for (const ja of CHAR_GLOSSARY_REV[name] || []) res.push(ja)
  for (const alias of CHAR_ALIASES_BY_KEY[name] || []) res.push(alias)
  const key = CHAR_NAME_ALIASES[name] || (CHAR_NAME_SET.has(name) ? name : '')
  if (key) {
    res.push(key)
    for (const alias of CHAR_ALIASES_BY_KEY[key] || []) res.push(alias)
  }
  return res
}

/** 从种子名出发扩展所有等价写法（小写、去掉单元格显示文本本身）。 */
function expandNameForms(seeds: string[], baseText: string): string[] {
  const base = baseText.trim().toLowerCase()
  const out = new Set<string>()
  const seen = new Set<string>()
  const queue: string[] = []
  const enqueue = (raw: string) => {
    const t = (raw || '').trim()
    if (!t || seen.has(t)) return
    seen.add(t)
    const tl = t.toLowerCase()
    if (tl && tl !== base) out.add(tl)
    queue.push(t)
  }
  seeds.forEach(enqueue)
  while (queue.length) {
    const cur = queue.shift() as string
    for (const nxt of nameNeighbors(cur)) enqueue(nxt)
  }
  return [...out]
}

/**
 * 单元格里明确的「角色名」种子（不含 glossary 泛化）：
 *  1) 指向角色详情页的链接 href（/zh|ja/characters/<日文名>.html）——支援者/NPC 也在内；
 *  2) 预渲染的 data-char 日文 key；
 *  3) 单元格文本本身经 charRefs 别名表/名单能反查到角色。
 * 用来判定该「名称」列是否真的是角色名列。
 */
function linkedCharNameSeeds(cell: HTMLElement): string[] {
  const seeds: string[] = []
  cell.querySelectorAll('a[href]').forEach((a) => {
    const href = a.getAttribute('href') || ''
    const m = href.match(/(?:^|\/)characters\/([^/?#]+)\.html(?:[?#]|$)/)
    if (!m) return
    let key = m[1]
    try {
      key = decodeURIComponent(key)
    } catch {
      // 非法转义按原文继续
    }
    if (key) seeds.push(key)
  })
  cell.querySelectorAll('[data-char]').forEach((el) => {
    const key = (el.getAttribute('data-char') || '').trim()
    if (key) seeds.push(key)
  })
  const rawName = (cell.textContent || '').trim()
  const mapped = CHAR_NAME_ALIASES[rawName]
  if (mapped) seeds.push(mapped)
  else if (CHAR_NAME_SET.has(rawName)) seeds.push(rawName)
  return seeds
}

/**
 * 名称列单元格的「中日名扩展搜索词」：返回该单元格角色的日文原名与所有中文/日文别名
 * （小写，排除显示文本本身）。中文页只显示中文名，靠链接 href / data-char 拿到日文原名；
 * 无链接的支援者/NPC 条目（如「天都」「M型人造人」）再经 glossary 双向对照补齐。
 */
function charNameSearchTokens(cell: HTMLElement): string[] {
  const rawName = (cell.textContent || '').trim()
  const seeds = linkedCharNameSeeds(cell)
  if (rawName) seeds.push(rawName)
  return expandNameForms(seeds, rawName)
}
/**
 * 表头行块：表格开头“连续的全 th 行”（PukiWiki 双行表头常带 rowspan/colspan）。
 * 必须整块放进 <thead>：rowspan 无法跨 thead/tbody 行组生效，
 * 只搬第一行会把 rowspan=2 的表头拆成两截（错行/错列的根源）。
 */
function headerRowsOf(table: HTMLTableElement): HTMLTableRowElement[] {
  const thead = table.querySelector('thead')
  if (thead) {
    return (Array.from(thead.querySelectorAll('tr')) as HTMLTableRowElement[]).filter(
      (r) => !r.classList.contains('escah-tbl-filter-row')
    )
  }
  const out: HTMLTableRowElement[] = []
  for (const r of Array.from(table.querySelectorAll('tr')) as HTMLTableRowElement[]) {
    const cells = Array.from(r.children)
    const allTh = cells.length > 0 && cells.every((c) => c.tagName === 'TH')
    if (!allTh) break
    out.push(r)
  }
  return out
}

/**
 * 表头网格展开：算出每个 th 的起始叶列号与表格总列数（正确处理 rowspan/colspan）。
 * 供筛选行（每叶列一格）与排序（th→数据列映射）使用。
 */
function headerGrid(headerRows: HTMLTableRowElement[]): {
  colOf: Map<HTMLElement, number>
  totalCols: number
} {
  const occupied: boolean[][] = []
  const colOf = new Map<HTMLElement, number>()
  let totalCols = 0
  headerRows.forEach((row, ri) => {
    occupied[ri] = occupied[ri] || []
    let col = 0
    for (const cell of Array.from(row.children) as HTMLTableCellElement[]) {
      while (occupied[ri][col]) col++
      colOf.set(cell, col)
      const cs = cell.colSpan || 1
      const rs = cell.rowSpan || 1
      for (let r = ri; r < ri + rs; r++) {
        occupied[r] = occupied[r] || []
        for (let c = col; c < col + cs; c++) occupied[r][c] = true
      }
      col += cs
      totalCols = Math.max(totalCols, col)
    }
  })
  return { colOf, totalCols }
}

/** 数据区是否含合并单元格：含则 children[idx] ≠ 列号，排序/筛选/删列全部禁用以免错位。 */
function bodyHasSpans(table: HTMLTableElement): boolean {
  for (const r of dataRows(table)) {
    for (const c of Array.from(r.children) as HTMLTableCellElement[]) {
      if ((c.colSpan || 1) > 1 || (c.rowSpan || 1) > 1) return true
    }
  }
  return false
}

function getBody(table: HTMLTableElement): HTMLTableSectionElement {
  const tb = table.querySelector('tbody')
  return (tb as HTMLTableSectionElement) || (table as unknown as HTMLTableSectionElement)
}

function dataRows(table: HTMLTableElement): HTMLTableRowElement[] {
  const body = getBody(table)
  const filter = table.querySelector('.escah-tbl-filter-row') as HTMLElement | null
  const rows: HTMLTableRowElement[] = []
  body.querySelectorAll('tr').forEach((r) => {
    if (r !== filter) rows.push(r as HTMLTableRowElement)
  })
  return rows
}

/**
 * 规范化表格结构：确保表头在 <thead>、数据在 <tbody>。
 * 否则无 thead 的表格在排序时会把表头行当作数据行一起重排（表头被排序/数据被隐藏）。
 */
function normalizeTable(table: HTMLTableElement): void {
  let thead = table.querySelector('thead') as HTMLTableSectionElement | null
  let tbody = table.querySelector('tbody') as HTMLTableSectionElement | null
  const headerBlock = headerRowsOf(table)
  if (!thead && headerBlock.length > 0) {
    thead = document.createElement('thead')
    for (const r of headerBlock) thead.appendChild(r)
    table.insertBefore(thead, table.firstChild)
  }
  if (!tbody) {
    tbody = document.createElement('tbody')
    Array.from(table.querySelectorAll(':scope > tr')).forEach((r) =>
      tbody!.appendChild(r as HTMLTableRowElement)
    )
    table.appendChild(tbody)
  }
}

function filterRowOf(table: HTMLTableElement): HTMLElement | null {
  return table.querySelector('.escah-tbl-filter-row') as HTMLElement | null
}

function clearSortIndicators(table: HTMLTableElement): void {
  table.querySelectorAll('th').forEach((th) => {
    th.classList.remove('escah-sort-asc', 'escah-sort-desc')
  })
}

function resetOrder(table: HTMLTableElement): void {
  const orig = getOriginalRows(table)
  if (!orig) return
  const body = getBody(table)
  for (const r of orig) body.appendChild(r)
}

function getOriginalRows(table: HTMLTableElement): HTMLTableRowElement[] | null {
  const body = getBody(table)
  let orig = (body as unknown as { _escahOrig?: HTMLTableRowElement[] })._escahOrig
  if (!orig) {
    orig = dataRows(table)
    ;(body as unknown as { _escahOrig?: HTMLTableRowElement[] })._escahOrig = orig
  }
  return orig
}

/** 提取单元格数值（去千分位/单位），仅当整格为数字类时返回数值，否则 null */
function cellNumber(s: string): number | null {
  if (!s) return null
  const m = s.replace(/,/g, '').match(/-?\d+(\.\d+)?/)
  if (!m) return null
  const n = parseFloat(m[0])
  return isNaN(n) ? null : n
}

/**
 * 解析日期文本（PukiWiki 时间戳「2026-10-19 08:09」、「2026/10/19」等），非日期返回 null。
 * 返回年份/月份（供年月筛选）与可比较的时间戳数值（yyyymmddhhmm，含时分——
 * 同一天内往往有多条更新，只比到「日」会让这些行并列、排序结果不稳定）。
 */
const DATE_RE = /^(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?(?:[ T](\d{1,2}):(\d{2}))?/
function dateStamp(s: string): { y: number; m: number; stamp: number } | null {
  const m = s.trim().match(DATE_RE)
  if (!m) return null
  const y = Number(m[1])
  const mo = Number(m[2])
  if (mo < 1 || mo > 12) return null
  const d = m[3] ? Number(m[3]) : 0
  if (d > 31) return null
  const h = m[4] && Number(m[4]) <= 23 ? Number(m[4]) : 0
  const mi = m[5] ? Math.min(Number(m[5]), 59) : 0
  return { y, m: mo, stamp: y * 1e8 + mo * 1e6 + d * 1e4 + h * 100 + mi }
}

function sortByColumn(table: HTMLTableElement, col: number, dir: number): void {
  const body = getBody(table)
  const rows = dataRows(table)
  const textOf = (r: HTMLTableRowElement) => (r.children[col]?.textContent || '').trim()
  const items = rows.map((r) => {
    const text = textOf(r)
    return { r, text, date: dateStamp(text) }
  })
  // 日期列（如「更新记录」的 wiki/镜像时间戳）必须按真实时间比较：
  // 旧逻辑走 cellNumber 只取第一个数字（"2026-10-19 08:09" → 2026），
  // 同一年里各月全部相等 → 点表头排序看起来毫无反应。
  const isDateCol = items.filter((it) => it.date).length >= Math.ceil(items.length * 0.6)
  items.sort((a, b) => {
    if (isDateCol) {
      // 空值（「—」）恒排末尾，与升/降序无关
      if (!a.date && !b.date) return 0
      if (!a.date) return 1
      if (!b.date) return -1
      return (a.date.stamp - b.date.stamp) * dir
    }
    const an = cellNumber(a.text)
    const bn = cellNumber(b.text)
    const cmp = an !== null && bn !== null ? an - bn : a.text.localeCompare(b.text)
    return cmp * dir
  })
  items.forEach((it) => body.appendChild(it.r))
  applyColumnFilters(table)
}

// 预存在表格上的缓存：数据行元素数组 + 每行每列（小写、trim）文本，
// 供 applyColumnFilters 纯内存判断，避免反复 querySelectorAll + 读 textContent 触发强制布局。
// 注意：排序状态绝不能用 `table.col` / `table.dir` 这种名字——`dir` 是 HTMLElement 的
// 反射属性（对应 dir 属性），赋 -1 会被规范化成 ""，导致「第二次点击永远还是升序」。
type TblCache = HTMLTableElement & {
  _escahRows?: HTMLTableRowElement[]
  _escahRowText?: string[][]
  // 多值列（特殊属性）：每行拆成多个独立属性的小写 token，供勾选时按单个属性匹配
  _escahMultiVals?: Map<number, string[][]>
  _escahSortCol?: number
  _escahSortDir?: number
}

/**
 * 拆出单元格内的多个属性值：PukiWiki 的「特殊属性」列用 <br> 分隔多个属性
 * （如「眼镜<br>超昂祭<br>九大神骑」），textContent 会把它们粘成一串，
 * 只能按整串筛选；这里按 <br> 切分为原子属性。
 */
function multiValueTokensOf(cell: HTMLElement | undefined): string[] {
  if (!cell) return []
  const parts: string[] = []
  let cur = ''
  const flush = () => {
    const t = cur.trim()
    if (t) parts.push(t)
    cur = ''
  }
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      cur += node.textContent || ''
    } else if (node.nodeType === Node.ELEMENT_NODE) {
      const el = node as HTMLElement
      if (el.tagName === 'BR') {
        flush()
        return
      }
      for (const child of Array.from(el.childNodes)) walk(child)
    }
  }
  for (const child of Array.from(cell.childNodes)) walk(child)
  flush()
  return Array.from(new Set(parts))
}

/* 多选筛选按钮：图标化（漏斗）+ 右上角计数徽标。
   原来按钮文案「筛选 ▾ / 筛选·N ▾」把窄数字列的列宽下限撑到 ~76px；
   改成图标后按钮宽约 24px，列宽由表头/数据内容决定。完整说明放 aria-label/title。 */
const FILTER_BTN_ICON =
  '<svg class="escah-filter-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">' +
  '<path d="M2 3h12l-4.5 5.3v3.9l-3-1.5V8.3L2 3z" fill="none" stroke="currentColor" stroke-width="1" vector-effect="non-scaling-stroke" stroke-linejoin="round"/>' +
  '</svg><span class="escah-filter-count"></span>'
function setFilterBtnState(btn: HTMLElement, n: number): void {
  btn.classList.toggle('is-active', n > 0)
  const count = btn.querySelector('.escah-filter-count') as HTMLElement | null
  if (count) count.textContent = n > 0 ? String(n) : ''
  const label = n > 0 ? `筛选（已选 ${n} 项）` : '筛选'
  btn.setAttribute('aria-label', label)
  btn.title = n > 0 ? `${label}，点击勾选要保留的值（可多选）` : '点击勾选要保留的值（可多选）'
}

// 行数徽标仅在数据行 ≥15 时显示，避免小表（如 13 行）也挂着「共 N 行」。
const COUNT_MIN_ROWS = 15

/**
 * 行数显示：在「表格全屏 / 表格重置」之后紧跟「共 N 行」，筛选后变成「共 N / M 行」。
 * 数字必须随筛选实时变化 —— 所有会改变行可见性的路径（applyColumnFilters / resetTable）
 * 都必须调用本函数，否则会出现「筛了但数字不动」。
 */
function updateRowCount(table: HTMLTableElement): void {
  // ⚠️ 不能用 table.closest('.escah-tbl')：若 <table> **本身**也带 .escah-tbl（容器 class），
  // closest 会命中自己，于是查不到工具栏里的徽标、行数永远空白。必须从父级往上找真正的容器。
  const container = (table.parentElement?.closest('.escah-tbl') as HTMLElement | null) || null
  const el = container?.querySelector(
    ':scope > .escah-tbl-toolbar > .escah-tbl-count'
  ) as HTMLElement | null
  if (!el) return
  const cache = table as TblCache
  const rows = cache._escahRows || (dataRows(table) as HTMLTableRowElement[])
  const total = rows.length
  // 数据行不足 15 不显示行数（按总行数判断，不随筛选变化，避免徽标忽隐忽现）；
  // 角色详情页合并表也不需要「共 N 行」工具栏。
  if (table.classList.contains('escah-tbl-char') || total < COUNT_MIN_ROWS) {
    el.style.display = 'none'
    el.textContent = ''
    return
  }
  el.style.display = ''
  let shown = 0
  for (const r of rows) if (r.style.display !== 'none') shown++
  el.textContent = shown === total ? `共 ${total} 行` : `共 ${shown} / ${total} 行`
  el.classList.toggle('is-filtered', shown !== total)
}

function applyColumnFilters(table: HTMLTableElement): void {
  const filterRow = filterRowOf(table)
  if (!filterRow) return
  const cache = table as TblCache
  const dataRowEls = cache._escahRows || (dataRows(table) as HTMLTableRowElement[])
  const rowTexts = cache._escahRowText
  const cells = Array.from(filterRow.children) as HTMLElement[]
  // 收集每列激活的筛选条件：
  //  - 多选枚举列（checkbox）：列内取“或”，值用「精确相等」匹配——
  //    否则稀有度 SSR/SR/R 互为子串（"ssr".includes("r") 为真）会互相误匹配。
  //  - 自由文本列（input.escah-col-filter）：值用「子串包含」匹配。
  //  多列之间取“与”：所有列的条件同时满足才显示。
  //  - 日期列（年 / 月下拉）：年、月同时生效（AND），空值表示该级不限。
  type FilterCond =
    | { idx: number; mode: 'exact' | 'substr'; vals: string[] }
    | { idx: number; mode: 'date'; year: string; month: string }
  const active: FilterCond[] = []
  cells.forEach((cell, idx) => {
    if (cell.classList.contains('escah-col-filter-none')) return
    const yearSel = cell.querySelector('select.escah-date-sel[data-part="year"]') as HTMLSelectElement | null
    const monthSel = cell.querySelector('select.escah-date-sel[data-part="month"]') as HTMLSelectElement | null
    if (yearSel && (yearSel.value || (monthSel && monthSel.value))) {
      active.push({ idx, mode: 'date', year: yearSel.value, month: monthSel ? monthSel.value : '' })
      return
    }
    // 下拉打开时 pop 被临时移到 <body>（见 attachPop），故不能只看 cell 内部
    const pop = (cell as any)._escahPop as HTMLElement | null
    const checked = Array.from(
      (pop || cell).querySelectorAll('input[type="checkbox"]:checked')
    ) as HTMLInputElement[]
    const cvals = checked
      .map((c) => (c.value || '').trim().toLowerCase())
      .filter(Boolean)
    if (cvals.length) {
      active.push({ idx, mode: 'exact', vals: cvals })
      return
    }
    const inp = cell.querySelector('input.escah-col-filter') as HTMLInputElement | null
    if (inp && inp.value.trim()) {
      active.push({ idx, mode: 'substr', vals: [inp.value.trim().toLowerCase()] })
    }
  })
  // 先计算每行目标显隐，只有确实有行显隐变化时才隐藏整表做抑制重绘。
  // 排序后也会调用本函数：若显隐没变就不该 brief 隐藏表格（隐藏会让鼠标命中的
  // 元素瞬间变成页面背景，排序点击后 cursor:pointer 会短暂变成默认箭头）。
  const nextShow = dataRowEls.map((r, ri) => {
    if (!active.length) return true
    for (const f of active) {
      const txt =
        rowTexts && rowTexts[ri]
          ? (rowTexts[ri][f.idx] ?? '')
          : ((r.children[f.idx]?.textContent || '').trim().toLowerCase())
      if (f.mode === 'date') {
        // 日期列：年、月逐级比对（该列不是日期或为空 → 不命中）
        const d = dateStamp(txt)
        if (!d) return false
        if (f.year && String(d.y) !== f.year) return false
        if (f.month && String(d.m) !== f.month) return false
      } else if (f.mode === 'exact') {
        // 枚举列：该列值必须精确等于某个勾选项；
        // 多值列（特殊属性）按拆分后的单个属性匹配，命中任意一个即可。
        const multi = cache._escahMultiVals?.get(f.idx)
        if (multi) {
          const tokens = multi[ri] || []
          if (!tokens.some((t) => f.vals.includes(t))) return false
        } else if (!f.vals.includes(txt)) {
          return false
        }
      } else {
        // 自由文本列：该列值包含关键字即命中
        if (!f.vals.some((v) => txt.includes(v))) return false
      }
    }
    return true
  })
  const changed = dataRowEls.some((r, ri) => (r.style.display !== 'none') !== nextShow[ri])
  if (changed) table.style.visibility = 'hidden'
  dataRowEls.forEach((r, ri) => {
    if ((r.style.display !== 'none') !== nextShow[ri]) {
      r.style.display = nextShow[ri] ? '' : 'none'
    }
  })
  updateRowCount(table)
  if (changed) {
    requestAnimationFrame(() => {
      table.style.visibility = ''
    })
  }
}

function resetTable(table: HTMLTableElement): void {
  closeAllFilterPops() // 先把下拉挪回各自格子，下面的 querySelectorAll 才读得到勾选状态
  resetOrder(table)
  clearSortIndicators(table)
  ;(table as TblCache)._escahSortCol = undefined
  ;(table as TblCache)._escahSortDir = undefined
  const filterRow = filterRowOf(table)
  if (filterRow) {
    // 清空多选：取消勾选、复原按钮文字、去掉高亮整格
    filterRow.querySelectorAll('input[type="checkbox"]').forEach((c) => {
      ;(c as HTMLInputElement).checked = false
    })
    filterRow.querySelectorAll('.escah-filter-btn').forEach((b) => {
      setFilterBtnState(b as HTMLElement, 0)
    })
    filterRow.querySelectorAll('input.escah-col-filter').forEach((i) => {
      ;(i as HTMLInputElement).value = ''
    })
    // 日期列的年/月下拉回到「全部」
    filterRow.querySelectorAll('select.escah-date-sel').forEach((s) => {
      ;(s as HTMLSelectElement).value = ''
    })
    filterRow.querySelectorAll('td').forEach((td) => {
      td.classList.remove('escah-filter-active')
    })
  }
  applyColumnFilters(table)
}

/**
 * 日期列筛选控件：年 / 月两级下拉（同级取「且」，空值 = 不限）。
 * 日期列的高基数值（几百个「YYYY-MM-DD HH:MM」）如果走精确多选或「包含」文本框，
 * 用户既没法按年、按月聚合，也得逐位敲字，因此单独做一套年月下拉。
 */
function buildDateFilterCell(
  cell: HTMLElement,
  table: HTMLTableElement,
  years: number[],
  months: number[]
): void {
  const wrap = document.createElement('div')
  wrap.className = 'escah-date-filter'
  const sync = () => {
    const active = Array.from(wrap.querySelectorAll('select')).some(
      (s) => (s as HTMLSelectElement).value !== ''
    )
    cell.classList.toggle('escah-filter-active', active)
    applyColumnFilters(table)
  }
  const mkSel = (part: 'year' | 'month', allLabel: string, opts: { v: string; t: string }[]) => {
    const sel = document.createElement('select')
    sel.className = 'escah-date-sel'
    sel.dataset.part = part
    sel.title = part === 'year' ? '按年份筛选（可与月份叠加）' : '按月份筛选（可与年份叠加）'
    const o0 = document.createElement('option')
    o0.value = ''
    o0.textContent = allLabel
    sel.appendChild(o0)
    for (const o of opts) {
      const op = document.createElement('option')
      op.value = o.v
      op.textContent = o.t
      sel.appendChild(op)
    }
    sel.addEventListener('change', sync)
    sel.addEventListener('click', (e) => e.stopPropagation())
    return sel
  }
  wrap.appendChild(mkSel('year', '全部年', years.map((y) => ({ v: String(y), t: `${y}年` }))))
  wrap.appendChild(mkSel('month', '全部月', months.map((m) => ({ v: String(m), t: `${m}月` }))))
  cell.appendChild(wrap)
}

/**
 * 筛选下拉（多选 checkbox popover）的定位与关闭。
 *
 * ⚠️ 必须用 position:fixed + 手动摆放，不能靠 CSS 的 absolute(top:100%)：
 * 表格被 `.escah-tbl .table-scroll { overflow-x:auto; overflow-y:hidden }` 包裹，
 * 绝对定位的下拉会被这个滚动容器**裁剪**——表现为「下拉内容被下面的单元格挡住/截断」，
 * 全屏模式（.escah-tbl-fs-scroll{overflow:auto}）同理。fixed 定位相对视口，不受祖先裁剪。
 */
function positionFilterPop(pop: HTMLElement, btn: HTMLElement): void {
  pop.style.position = 'fixed'
  pop.style.marginTop = '0px'
  pop.style.left = '0px'
  pop.style.top = '0px'
  const b = btn.getBoundingClientRect()
  const w = pop.offsetWidth
  const h = pop.offsetHeight
  const vw = window.innerWidth
  const vh = window.innerHeight
  const gap = 2
  let left = b.left
  if (left + w > vw - 8) left = Math.max(8, vw - 8 - w)
  let top = b.bottom + gap
  // 下方放不下（贴近视口底部）就翻到按钮上方，保证内容完整可见
  if (top + h > vh - 8 && b.top - gap - h > 8) top = b.top - gap - h
  pop.style.left = `${Math.round(left)}px`
  pop.style.top = `${Math.round(top)}px`
}

/**
 * 打开筛选下拉时的滚动定位：
 * - 有已勾选项（input:checked）：把 DOM 顺序最靠前的一个已选项滚到下拉可视区中部，
 *   让用户打开就能看到自己选了什么，不必从头往下翻；
 * - 无已勾选项：回到顶部（scrollTop = 0）。
 * 直接写 pop.scrollTop（不用 scrollIntoView），避免连带滚动外层页面或横向表格容器。
 */
function scrollFilterPopToChecked(pop: HTMLElement): void {
  const firstChecked = pop.querySelector('input[type="checkbox"]:checked') as HTMLElement | null
  if (!firstChecked) {
    pop.scrollTop = 0
    return
  }
  const item = (firstChecked.closest('.escah-filter-opt') || firstChecked) as HTMLElement
  const popRect = pop.getBoundingClientRect()
  const itemRect = item.getBoundingClientRect()
  const delta =
    (itemRect.top - popRect.top) - (pop.clientHeight / 2 - itemRect.height / 2)
  pop.scrollTop += delta
}

/**
 * 打开时把下拉移进 <body>。**必须**这么做而不能只靠 fixed：
 * 筛选行的 td 是 `position: sticky; z-index: 3`（见 custom.css 吸顶规则），sticky +
 * z-index 会自建层叠上下文，fixed 下拉的 z-index 只在该格内部生效 —— 对外层它整个
 * 就是「z-index:3 的格子」，会被吸顶表头（4）、同级其它筛选格、首列冻结（2）盖住，
 * 表现为「下拉被下面的控件挡住」。移出到 body 后彻底脱离这个上下文。
 */
function attachPop(pop: HTMLElement): void {
  if (pop.parentElement !== document.body) document.body.appendChild(pop)
}

function closeAllFilterPops(): void {
  document.querySelectorAll('.escah-filter-pop.open').forEach((p) => {
    const el = p as HTMLElement
    el.classList.remove('open')
    el.style.position = ''
    el.style.marginTop = ''
    el.style.left = ''
    el.style.top = ''
    // 关掉就挪回原来的格子，保持 DOM 可预期（重置/读值都还在原位）
    const home = (el as any)._escahHome as HTMLElement | null
    if (home && el.parentElement !== home) home.appendChild(el)
  })
}

let popDismissBound = false
function bindPopDismiss(): void {
  if (popDismissBound) return
  popDismissBound = true
  // 位置是打开那一刻算的，页面/表格一滚动就会错位 → 直接收起（比跟随重算稳定）。
  // 但下拉自身列表滚动（pop 有 max-height:auto 内滚）不能触发关闭，否则滚两下就没了。
  window.addEventListener(
    'scroll',
    (e) => {
      const t = e.target as HTMLElement | null
      if (t && typeof t.closest === 'function' && t.closest('.escah-filter-pop')) return
      closeAllFilterPops()
    },
    true
  )
  window.addEventListener('resize', closeAllFilterPops)
  document.addEventListener('click', (e) => {
    const t = e.target as HTMLElement | null
    if (!t || typeof t.closest !== 'function') return closeAllFilterPops()
    // 打开时下拉已挂到 body，故两处都要放行
    if (t.closest('.escah-filter-multi') || t.closest('.escah-filter-pop')) return
    closeAllFilterPops()
  })
}

function buildColumnFilterRow(table: HTMLTableElement): void {
  if (table.querySelector('.escah-tbl-filter-row')) return
  if (bodyHasSpans(table)) return
  const headerRows = headerRowsOf(table)
  if (!headerRows.length) return
  const { colOf, totalCols } = headerGrid(headerRows)
  // 每列的表头文字（用于判定「名称」列强制走搜索框筛选）
  const colHeaderTexts: string[] = Array.from({ length: totalCols }, () => '')
  for (const hr of headerRows) {
    for (const cell of Array.from(hr.children) as HTMLTableCellElement[]) {
      const c = colOf.get(cell)
      if (c !== undefined && !colHeaderTexts[c]) {
        colHeaderTexts[c] = (cell.textContent || '').trim()
      }
    }
  }
  // 角色「名称」列：不枚举几百个角色名做多选，改为搜索框实时筛选（涉及角色一览/各稀有度表等）
  const isNameColumn = (c: number) => /^(名称|名前|名前・レアリティ|名前\(本名\)|キャラ名|角色名)$/.test(colHeaderTexts[c] || '')
  const rows = dataRows(table)
  if (!rows.length || !totalCols) return
  // 判定哪些「名称」列是角色名列（单元格含角色详情页链接 / data-char / 别名表可识别文本）。
  // 只对角色名列并入中日别名；道具名等普通「名称」列保持原样，也不显示「支持中日名」文案。
  const charNameCols: boolean[] = new Array(totalCols).fill(false)
  for (let c = 0; c < totalCols; c++) {
    if (!isNameColumn(c)) continue
    for (const r of rows) {
      const dc = r.children[c] as HTMLElement | undefined
      if (dc && linkedCharNameSeeds(dc).length) {
        charNameCols[c] = true
        break
      }
    }
  }
  // 预存每行每列的小写 trim 文本 + 数据行数组，供 applyColumnFilters 纯内存判定，
  // 避免勾选/取消时反复 querySelectorAll 与读 textContent（后者易触发强制布局）。
  // 角色名「名称」列额外并入该角色的日文名/中文别名，使中文页可按中日文名筛选。
  const rowTexts: string[][] = rows.map((r) => {
    const arr: string[] = []
    for (let c = 0; c < totalCols; c++) {
      const dc = r.children[c] as HTMLElement | undefined
      const raw = (dc?.textContent || '').trim().toLowerCase()
      if (dc && charNameCols[c]) {
        const extra = charNameSearchTokens(dc)
        if (extra.length) {
          arr.push(raw + ' ' + extra.join(' '))
          continue
        }
      }
      arr.push(raw)
    }
    return arr
  })
  ;(table as TblCache)._escahRows = rows as HTMLTableRowElement[]
  ;(table as TblCache)._escahRowText = rowTexts
  const filterRow = document.createElement('tr')
  filterRow.className = 'escah-tbl-filter-row'
  let hasAnyFilter = false
  for (let c = 0; c < totalCols; c++) {
    const cell = document.createElement('td')
    cell.className = 'escah-col-filter-none'
    filterRow.appendChild(cell)
    // 「特殊属性」「编队」列的单元格由 <br> 分隔多个值，筛选选项与匹配都按单个值处理
    const isMultiCol = /特殊属性|编队|編成/.test(colHeaderTexts[c] || '')
    const vals = new Set<string>()
    const rowTokens: string[][] = []
    for (const r of rows) {
      const dc = r.children[c] as HTMLElement | undefined
      if (!dc) {
        rowTokens.push([])
        continue
      }
      if (isMultiCol) {
        const tokens = multiValueTokensOf(dc)
        rowTokens.push(tokens.map((t) => t.toLowerCase()))
        tokens.forEach((t) => vals.add(t))
      } else {
        const t = (dc.textContent || '').trim()
        rowTokens.push([t.toLowerCase()])
        if (t) vals.add(t)
      }
    }
    if (isMultiCol && vals.size > 0) {
      const multiVals = (table as TblCache)._escahMultiVals || new Map<number, string[][]>()
      multiVals.set(c, rowTokens)
      ;(table as TblCache)._escahMultiVals = multiVals
    }
    if (vals.size === 0) continue
    hasAnyFilter = true
    cell.classList.remove('escah-col-filter-none')
    cell.classList.add('escah-col-filter')
    // 日期列（>=60% 的非空值形如 YYYY-MM-DD）→ 年 / 月两级下拉，
    // 比几百个精确日期值的多选（会退化成文本框）更符合「按年按季按月看更新」的需求。
    const years = new Set<number>()
    const months = new Set<number>()
    let nonEmpty = 0
    let dateHit = 0
    for (let ri = 0; ri < rowTexts.length; ri++) {
      const t = rowTexts[ri]?.[c] || ''
      if (!t) continue
      nonEmpty++
      const d = dateStamp(t)
      if (!d) continue
      dateHit++
      years.add(d.y)
      months.add(d.m)
    }
    if (dateHit > 0 && dateHit >= Math.ceil(nonEmpty * 0.6)) {
      buildDateFilterCell(
        cell,
        table,
        [...years].sort((a, b) => b - a),
        [...months].sort((a, b) => a - b)
      )
      continue
    }
    if (vals.size <= 50 && !isNameColumn(c)) {
      // 枚举适中的列 → 多选下拉（checkbox popover，OR 逻辑）
      // 「名称」列除外：角色名再多枚举也用搜索框，见下方 else 分支
      const wrap = document.createElement('div')
      wrap.className = 'escah-filter-multi'
      const btn = document.createElement('button')
      btn.type = 'button'
      btn.className = 'escah-filter-btn'
      btn.innerHTML = FILTER_BTN_ICON
      setFilterBtnState(btn, 0)
      const pop = document.createElement('div')
      pop.className = 'escah-filter-pop'
      // 默认按拼音/本地化字典序；表格显式声明 data-escah-filter-keep-order 时保留数据行首见顺序
      // （如「角色本名分类一览」：所属/编队下拉顺序与正文分组的固有排列保持一致）。
      const sorted = table.hasAttribute('data-escah-filter-keep-order')
        ? [...vals]
        : [...vals].sort((a, b) => a.localeCompare(b))
      sorted.forEach((v) => {
        const label = document.createElement('label')
        label.className = 'escah-filter-opt'
        const cb = document.createElement('input')
        cb.type = 'checkbox'
        cb.value = v
        cb.addEventListener('change', () => {
          const n = pop.querySelectorAll('input[type="checkbox"]:checked').length
          setFilterBtnState(btn, n)
          // 操作后高亮整格（escah-filter-active），让用户一眼看到对哪列做了筛选
          cell.classList.toggle('escah-filter-active', n > 0)
          applyColumnFilters(table)
        })
        label.appendChild(cb)
        label.appendChild(document.createTextNode(' ' + v))
        pop.appendChild(label)
      })
      const toggle = (e: MouseEvent) => {
        e.stopPropagation()
        const open = pop.classList.contains('open')
        closeAllFilterPops()
        if (!open) {
          attachPop(pop) // 先脱离 sticky 单元格的层叠上下文
          pop.classList.add('open')
          positionFilterPop(pop, btn) // 必须在显示之后量尺寸
          scrollFilterPopToChecked(pop) // 有已选项则滚到已选项，否则回顶部
        }
      }
      ;(pop as any)._escahHome = wrap
      ;(cell as any)._escahPop = pop
      btn.addEventListener('click', toggle)
      bindPopDismiss()
      pop.addEventListener('click', (e) => e.stopPropagation())
      wrap.append(btn, pop)
      cell.appendChild(wrap)
    } else {
      // 高基数自由文本列 → “包含”文本框实时筛选
      const isCharNameCol = charNameCols[c]
      const inp = document.createElement('input')
      inp.type = 'text'
      inp.className = 'escah-col-filter'
      inp.placeholder = isCharNameCol ? '支持中日名筛选' : '包含筛选…'
      inp.title = isCharNameCol
        ? '输入关键字，仅显示该列包含此文本的行（角色名支持中文/日文筛选）'
        : '输入关键字，仅显示该列包含此文本的行'
      inp.addEventListener('input', () => {
        cell.classList.toggle('escah-filter-active', inp.value.trim().length > 0)
        applyColumnFilters(table)
      })
      cell.appendChild(inp)
    }
  }
  if (!hasAnyFilter) return
  const lastHeader = headerRows[headerRows.length - 1]
  const thead = lastHeader.parentElement as HTMLElement
  thead.insertBefore(filterRow, lastHeader.nextSibling)
}

function makeSortable(table: HTMLTableElement): void {
  if (bodyHasSpans(table)) return
  const headerRows = headerRowsOf(table)
  if (!headerRows.length) return
  const { colOf } = headerGrid(headerRows)
  const ths = headerRows.flatMap(
    (r) => Array.from(r.children).filter((c) => c.tagName === 'TH') as HTMLTableCellElement[]
  )
  ths.forEach((th) => {
    if (th.classList.contains('escah-no-sort')) return
    if ((th.colSpan || 1) > 1) return
    const idx = colOf.get(th)
    if (idx === undefined) return
    th.classList.add('escah-sortable')
    if (!th.title) th.title = '点击排序'
    else if (!th.title.includes('点击排序')) th.title += '（点击排序）'
    th.addEventListener('click', (e) => {
      e.stopPropagation()
      const cache = table as TblCache
      const cur = cache._escahSortCol
      const c = cache._escahSortDir ?? 0
      let dir: number
      if (cur === idx) dir = c === 1 ? -1 : c === -1 ? 0 : 1
      else dir = 1
      if (dir === 0) {
        resetOrder(table)
        clearSortIndicators(table)
        cache._escahSortCol = undefined
        cache._escahSortDir = undefined
        applyColumnFilters(table)
        return
      }
      clearSortIndicators(table)
      sortByColumn(table, idx, dir)
      th.classList.add(dir === 1 ? 'escah-sort-asc' : 'escah-sort-desc')
      cache._escahSortCol = idx
      cache._escahSortDir = dir
    })
  })
}

/**
 * 标记带 raw 内联 width 的单元格（style="width:..." 或 width 属性）：
 * 1) 打 .escah-raw-width，让 CSS 放开 30vw 的 max-width 上限，按原站 raw 的列宽渲染。
 * 2) 原站是 content-box（width 只管内容宽）+ padding:5px，实际单元格总宽 = width + 10px；
 *    本站全局 box-sizing:border-box，需把像素宽补上左右 padding 的 10px 才能得到相同列宽
 *    （如 raw width:505px 在原站量出来是 515px）。
 * 只用 CSSOM 的 cell.style.width（不会被 min-width 误命中）。
 */
function markRawWidthCells(table: HTMLTableElement): void {
  for (const cell of Array.from(table.querySelectorAll('th, td')) as HTMLElement[]) {
    if (!cell.style.width && !cell.hasAttribute('width')) continue
    cell.classList.add('escah-raw-width')
    const w = cell.style.width
    const m = w && w.match(/^(\d+(?:\.\d+)?)px$/i)
    if (m) cell.style.width = parseFloat(m[1]) + 10 + 'px'
  }
}

/**
 * 标记图像单元格（固定最小宽度保证图片正常显示）与超长文本单元格（限高并加宽）。
 */
function markSpecialColumns(table: HTMLTableElement): void {
  const isCharTable = table.classList.contains('escah-tbl-char')
  for (const row of dataRows(table)) {
    for (const cell of Array.from(row.children) as HTMLElement[]) {
      const img = cell.querySelector('img')
      if (img) {
        const w = parseInt(img.getAttribute('width') || '', 10)
        const mw = Math.max(64, Math.min(isNaN(w) || !w ? 120 : w, 280))
        cell.classList.add('escah-img-col')
        if (!isCharTable) cell.style.minWidth = mw + 'px'
      }
      if ((cell.textContent || '').trim().length > 40) cell.classList.add('escah-long')
    }
  }
}

/**
 * 图标列表竖向堆叠：单元格内容“除图片链接外无其它文字”时
 * （纯图标列表 / 图标+其名称），把图片链接改为竖向排列，避免横排挤一行。
 */
function applyImageStack(table: HTMLTableElement): void {
  for (const cell of Array.from(table.querySelectorAll('td, th')) as HTMLElement[]) {
    const anchors = Array.from(cell.querySelectorAll('a')).filter((a) => a.querySelector('img'))
    if (anchors.length === 0) continue
    const probe = cell.cloneNode(true) as HTMLElement
    // 只移除图片，不能连 <a> 一起移除：像 scenario-order 这种“事件标题链接 + 角色图标”
    // 的单元格，标题文字就在 <a class="source-link"> 里面；把 <a> 删掉会误判成纯图标格，
    // 进而包上 line-height:0 的 .escah-img-row，导致标题所有行叠在一起。
    probe.querySelectorAll('img').forEach((e) => e.remove())
    const rest = (probe.textContent || '').replace(/\s+/g, '')
    if (rest.length === 0) {
      if (anchors.length === 1) {
        cell.classList.add('escah-img-stack')
        continue
      }
      // 2026-11-25 修：多图标**不能**把 display:flex 直接加在 td/th 上。那会把单元格
      // 从 table-cell 变成 flex 容器，表格算法失效（raid-buff-debuff 实测：同一行的
      // 多个单元格重叠、每行图标起止位置各不相同，角色完全不在原站对应的列下）。
      // 改为在单元格内包一层 flex 容器，单元格本身保持 table-cell。
      let wrap = cell.querySelector(':scope > .escah-img-row') as HTMLElement | null
      if (!wrap) {
        wrap = document.createElement('div')
        wrap.className = 'escah-img-row'
        while (cell.firstChild) wrap.appendChild(cell.firstChild)
        // 原站用 <br class="spacer"> 在单元格内强制分行（raid-buff-debuff 的表格 3 个一行）。
        // <br> 在 flex 容器里不占位、不会换行，换成 100% 宽的空占位块才能真正断行。
        wrap.querySelectorAll('br').forEach((br) => {
          const lineBreak = document.createElement('div')
          lineBreak.className = 'escah-img-break'
          br.replaceWith(lineBreak)
        })
        cell.appendChild(wrap)
      }
    }
  }
}

// 全屏状态：移动真实表格容器，保证内容/功能与页面内完全一致
interface FsState {
  container: HTMLElement
  parent: HTMLElement
  next: Node | null
  table: HTMLTableElement
}
let fsState: FsState | null = null

function onFsKey(e: KeyboardEvent): void {
  if (e.key === 'Escape') {
    if (charModalStore.visible) return
    closeFullscreen()
  }
}

// 2026-11-24：冻结区（表头/筛选行/首列）底色改由 CSS 常驻不透明实色，
// 不再在滚动时用内联样式切色——旧实现滚动即变色、停下 150ms 又变回半透明，
// 一滑动就闪，像页面出故障，且半透明期间下层文字透上来糊成一片。
// 这里只保留微信/诊断用的注意事项：不要再给冻结单元格写内联 background。

function openFullscreen(table: HTMLTableElement): void {
  closeFullscreen()
  // 与 updateRowCount 同口径：从父级找容器，不能直接 table.closest('.escah-tbl')——
  // 若表格自身带该 class 会命中自己 → 只把 <table> 搬进全屏层，
  // 丢掉工具栏与 .table-scroll 包裹（全屏后样式/按钮全没）。
  const container =
    (table.parentElement?.closest('.escah-tbl') as HTMLElement | null) ||
    (table.parentElement as HTMLElement | null)
  if (!container) return
  const parent = container.parentNode as HTMLElement
  const next = container.nextSibling
  const overlay = document.createElement('div')
  overlay.className = 'escah-tbl-fs'
  const panel = document.createElement('div')
  panel.className = 'escah-tbl-fs-panel'
  const bar = document.createElement('div')
  bar.className = 'escah-tbl-fs-bar'
  const title = document.createElement('span')
  title.textContent = '表格全屏浏览（页面内）'
  const closeBtn = document.createElement('button')
  closeBtn.className = 'escah-tbl-btn escah-tbl-fs-close'
  closeBtn.textContent = '✕ 关闭'
  closeBtn.title = '关闭全屏（Esc）'
  closeBtn.addEventListener('click', () => closeFullscreen())
  bar.append(title, closeBtn)
  const scroll = document.createElement('div')
  scroll.className = 'escah-tbl-fs-scroll'
  scroll.appendChild(container) // 移动真实表格（含工具栏/排序/筛选），与原表格完全一致
  // ⚠️ 关键（2026-08-02 修复）：全屏时**只**对正文里原本就是 shrink 的表（角色一览类等）
  // 沿用 fixed 布局 + 内联 width:0 兜底，避免列宽回到 auto 与正文不一致。
  // 非 shrink 表（绝大多数普通内容表）正文是 auto + max-content，全屏后应保持不变——
  // 若这里也强加 escah-tbl-shrink + fixed，会被全屏 CSS 的 width:auto!important 破坏，
  // 导致全屏后样式全部错乱（这正是除 characters/ssr/sr/r 外页面全屏错乱的根因）。
  if (table.classList.contains('escah-tbl-shrink')) {
    table.style.tableLayout = 'fixed'
    table.style.minWidth = '0'
    table.style.width = '0' // 同 shrinkColumnsToData：必须 0 而非 auto，否则按内容撑开、<col> 失效
  }
  panel.append(bar, scroll)
  overlay.appendChild(panel)
  overlay.addEventListener('mousedown', (e) => {
    if (e.target === overlay) closeFullscreen()
  })
  document.body.appendChild(overlay)
  fsState = { container, parent, next, table }
  document.addEventListener('keydown', onFsKey)
  // 全屏后字号/列宽与正文不同，表头高度会变；重新测一次，保证筛选行吸顶偏移与表头严丝合缝
  requestAnimationFrame(() => {
    if (fsState && fsState.table === table) measureHeadHeight(table)
  })
}

function closeFullscreen(): void {
  if (charModalStore.mode === 'hover' && charModalStore.visible) charModalStore.close()
  if (fsState) {
    const { container, parent, next, table } = fsState
    // 2026-11-24：冻结底色已交给 CSS（不再有滚动期内联色），只需清掉可能残留的内联背景。
    const root = table.closest('.escah-tbl-fs-scroll')?.querySelector('table') || table
    root.querySelectorAll(
      'thead th, thead .escah-tbl-filter-row td, th:first-child, td:first-child'
    ).forEach((c) => {
      const el = c as HTMLElement
      el.style.removeProperty('background')
      delete el.dataset.escahBg
    })
    // 关键（2026-08-02 修复）：若表格**不是**正文里的 shrink 表（普通内容表），
    // 全屏期间可能被旧版逻辑强加过 escah-tbl-shrink 类 + fixed/width:0 内联样式，
    // 关闭后这张表被移回正文，残留的 fixed 布局会让正文表格同样错乱。
    // 这里对称清理（仅对非 shrink 表），让正文恢复 auto + max-content 布局。
    // shrink 表正文本身就带该 class 与内联 fixed，故不会被误清（用 contains 判断）。
    if (!table.classList.contains('escah-tbl-shrink')) {
      table.classList.remove('escah-tbl-shrink')
      table.style.removeProperty('table-layout')
      table.style.removeProperty('width')
      table.style.removeProperty('min-width')
    }
    if (next) parent.insertBefore(container, next)
    else parent.appendChild(container)
    fsState = null
    // 回到正文后表头高度可能又变，重新测一次
    requestAnimationFrame(() => {
      if (table.isConnected) measureHeadHeight(table)
    })
  }
  const ov = document.querySelector('.escah-tbl-fs')
  if (ov) ov.remove()
  document.removeEventListener('keydown', onFsKey)
}

function toggleFullscreen(table: HTMLTableElement): void {
  if (fsState && fsState.table === table) closeFullscreen()
  else openFullscreen(table)
}

function syncFullBtnFor(
  _container: HTMLElement,
  wrapper: HTMLElement,
  toolbar: HTMLElement,
  btnFull: HTMLElement
): void {
  const overflowing = wrapper.scrollWidth > wrapper.clientWidth + 1
  btnFull.style.display = overflowing ? '' : 'none'
  // 工具栏里有可见的行数徽标，故不再「没按钮就整条隐藏」
  const countEl = toolbar.querySelector('.escah-tbl-count') as HTMLElement | null
  const hasCount = !!countEl && countEl.style.display !== 'none'
  const visible = toolbar.querySelector('button:not([style*="display: none"])')
  toolbar.style.display = hasCount || visible ? '' : 'none'
}

let resizeBound = false
export function syncAllFullBtns(): void {
  document.querySelectorAll('.escah-tbl').forEach((c) => {
    const w = c.querySelector('.table-scroll') as HTMLElement | null
    const t = c.querySelector('.escah-tbl-toolbar') as HTMLElement | null
    const b = c.querySelector('.escah-tbl-full-btn') as HTMLElement | null
    if (w && t && b) syncFullBtnFor(c as HTMLElement, w, t, b)
  })
}
function bindFullBtnResize(): void {
  if (resizeBound) return
  resizeBound = true
  window.addEventListener('resize', syncAllFullBtns)
}

function mkBtn(label: string, title: string, onClick: (e: MouseEvent) => void): HTMLButtonElement {
  const b = document.createElement('button')
  b.className = 'escah-tbl-btn'
  b.textContent = label
  b.title = title
  b.addEventListener('click', (e) => {
    e.stopPropagation()
    onClick(e)
  })
  return b
}

// 列宽按数据最长字符为准的页面（角色一览类，属性多为短数字、表头反而更长）
// 用「前缀匹配」而非精确集合：relativePath 解析出的 slug 可能因目录式路由/
// 大小写等偏差（如 characters/index、Characters）而漏匹配，之前因此 shrink 完全没触发。
// 2026-11-26 补：`list-supporter`（支援者一览）原本漏登记 —— 该页同样是角色头像列表，
// 不 shrink 时手机端头像仍按 80px 原尺寸渲染（用户反馈「支援者页头像很大、NPC 页正常」，
// 因为 mobile.css 的 56px 缩略图规则只作用于 table.escah-tbl-shrink）。
const SHRINK_PREFIXES = ['characters', 'list-ssr', 'list-sr', 'list-r', 'list-npc', 'list-supporter']
// 这 6 个列表页（不含 characters/<角色名> 详情页）的 shrink 列宽额外受 20vw 上限约束（仅桌面）
const COL20_SHRINK_PAGES = new Set(SHRINK_PREFIXES)
function isCol20ShrinkPage(pageSlug?: string): boolean {
  return !!pageSlug && COL20_SHRINK_PAGES.has(pageSlug.toLowerCase())
}
function shouldShrink(pageSlug?: string): boolean {
  if (!pageSlug) return false
  const slug = pageSlug.toLowerCase()
  return SHRINK_PREFIXES.some((p) => slug === p || slug.startsWith(p + '/') || slug.startsWith(p + '-'))
}

/**
 * 列宽按“数据区最长内容”的像素宽为准（忽略表头）：
 * 用 canvas.measureText 按单元格字体量每段文字（按 <br> 取最长行）的宽度，取列最大值 → 写进 <col> 的 width。
 * 表头不参与测量、在 CSS 里 break-all 强制换行，因此列宽完全由数据决定，
 * 长中文表头（如“行动速度”）在窄数据列里自动换行。
 *
 * ⚠️ 列宽生效的两个前提（缺一个都会被打回内容最小宽，名称列 81px）：
 *  1) table-layout:fixed 下「首行单元格的显式 width」优先级高于 <col>，
 *     故必须清掉 <th> 的内联/属性 width（本函数做），且 CSS 里 shrink 表的
 *     th/td 要 width:unset!important（撤掉通用规则的 width:auto!important）。
 *  2) 表格不能被 min-width:100% 拉伸后均分，故内联 min-width:0 + width:auto。
 */
/**
 * 把原站表头里的多行文本收成一行可读标签。
 * - `<br>` 已被替换成 \u0001 标记：两侧都是纯中文时直接拼接（「体<br>力」→「体力」、
 *   「必杀<br>充能<br>量」→「必杀充能量」），否则留一个空格（「体力<br>改进后：」→「体力 改进后：」）。
 * - 原站 wiki 文本里没被排版渲染的 markdown 强调标记会原样显示成星号
 *   （表头里真实存在「**改进后：**」这种），不清理的话吸顶表头看起来像乱码。
 */
function normHeaderLabel(raw: string): string {
  const isCjk = (s: string) => /^[\u3000-\u303f\u4e00-\u9fff\uf900-\ufaff]+$/.test(s)
  const segs = raw
    .replace(/[\s\u3000]+/g, ' ')
    .split('\u0001')
    .map((s) => s.trim())
    .filter(Boolean)
  if (!segs.length) return ''
  let out = segs[0]
  for (let i = 1; i < segs.length; i++) out += (isCjk(segs[i - 1]) && isCjk(segs[i]) ? '' : ' ') + segs[i]
  return out.replace(/\*+/g, '').replace(/[\s\u3000]+/g, ' ').trim()
}

// 列宽测量缓存（每次 enhanceTables 开头清空）：同一页多张表里大量单元格内容相同
// （属性/类型/简写等），按「度量字体 + innerHTML」去重，只给唯一内容建 span 布局。
let colMeasureCache = new Map<string, Map<string, number>>()

// 列宽用 Canvas measureText 直接量文字（不碰 DOM 布局）：
// 角色一览刚挂载时主文档还是脏的，旧方案把每格 innerHTML 塞进隐藏测量盒再读几何，
// 等于强制浏览器立刻对 1 万格巨型表做样式计算 + 布局（单次 150~400ms，且每张表、
// 每个第三方 onMounted 读几何都会再触发一次，累计 1.3s+，刚进页面拖滚动条就「卡住」）。
// 实测单元格内只有 a/span(仅颜色)/br，且旧测量盒挂在 body（不在 .mirror-content 内），
// 链接/标签样式并不参与宽度；用 canvas 按真实单元格字体量每行文字宽再取最大值，
// 与旧 DOM 测量在全部 1058 个唯一内容上误差 < 0.02px，且不进布局管线、0 重排。
interface CanvasMeasurer {
  ctx: CanvasRenderingContext2D
  font: string
}
let canvasMeasurer: CanvasMeasurer | null = null
function getCanvasMeasurer(): CanvasMeasurer {
  if (canvasMeasurer) return canvasMeasurer
  // 从最终生效的 CSS 规则里取正文字体/字号（后出现的覆盖先出现的，与层叠一致），
  // 读 CSSOM 不触发样式计算与布局；取不到再退回站点默认字体栈。
  let family = ''
  let size = ''
  for (const sheet of Array.from(document.styleSheets)) {
    let rules: CSSRuleList
    try {
      rules = (sheet as CSSStyleSheet).cssRules
    } catch {
      continue
    }
    for (let i = 0; i < rules.length; i++) {
      const rule = rules[i] as CSSStyleRule
      if (!rule.style) continue
      const fam = rule.style.getPropertyValue('--vp-font-family-base')
      if (fam) family = fam.replace(/\s+/g, ' ').trim()
      if (rule.selectorText === '.mirror-content') {
        const fs = rule.style.getPropertyValue('font-size')
        if (fs) size = fs.trim()
      }
    }
  }
  const font =
    `400 ${size || '14px'} ` +
    (family || '"Noto Sans", -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif')
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d') as CanvasRenderingContext2D
  ctx.font = font
  canvasMeasurer = { ctx, font }
  return canvasMeasurer
}

/** 模拟 CSS `white-space: nowrap` 的空白折叠（普通空格/Tab/换行合并为一个、行首尾去掉） */
function normMeasureLine(s: string): string {
  return s.replace(/[ \t\n\r\f]+/g, ' ').replace(/^ +| +$/g, '')
}

/** 量节点内文字的最大行宽：<br> 强制换行，其余元素按 inline 文本累加（忽略图片） */
function measureNodeLines(root: Node, ctx: CanvasRenderingContext2D): number {
  const lines: string[] = ['']
  const walk = (n: Node) => {
    if (n.nodeType === 3) {
      lines[lines.length - 1] += (n as Text).nodeValue || ''
      return
    }
    if (n.nodeType !== 1) return
    const el = n as HTMLElement
    if (el.tagName === 'BR') {
      lines.push('')
      return
    }
    if (el.tagName === 'IMG') return
    for (let c = el.firstChild; c; c = c.nextSibling) walk(c)
  }
  for (let c = root.firstChild; c; c = c.nextSibling) walk(c)
  let max = 0
  for (const line of lines) {
    const w = ctx.measureText(normMeasureLine(line)).width
    if (w > max) max = w
  }
  return max
}

function shrinkColumnsToData(table: HTMLTableElement, colCapPx?: number): void {
  if (bodyHasSpans(table)) return
  const rows = dataRows(table)
  if (!rows.length) return
  let ncols = 0
  for (const r of rows) ncols = Math.max(ncols, r.children.length)
  if (!ncols) return

  // PukiWiki 原 HTML 会给 <th> 带内联 width:Npx。挂上 fixed 布局后，
  // 「首行单元格的显式 width」优先级高于 <col> → 内联 width 会直接压掉我们算出的列宽。
  // CSS 的 width:unset!important 管不了内联样式，必须在这里永久清掉（不再恢复）。
  const headerCells = Array.from(table.querySelectorAll('thead th')) as HTMLElement[]
  headerCells.forEach((th) => {
    th.style.removeProperty('width')
    th.removeAttribute('width')
    // 源码层已按每行最多 2 字重排的表头（角色列表四页）：保留 <br> 换行，不执行下面的单行化合并
    if (th.classList.contains('escah-th-pair')) {
      const pairLabel = (th.textContent || '').replace(/\s+/g, ' ').trim()
      if (pairLabel && !th.title) th.title = pairLabel
      return
    }
    // 表头单行化（2026-11-24）：原站部分表头用 <br> 把「攻击力」写成三行，吸顶后
    // 整个表头被撑成 141px 的竖条（截图里像一块紫色大横幅盖住半屏）。这里把表头内的
    // <br> 收成标记符，再按「中文对中文直接拼、整词之间留空格」的规则拼成一行，
    // 配合 CSS 的 nowrap + 省略号，表头稳定一行；完整文字进 title。
    const BR = '\u0001'
    th.querySelectorAll('br').forEach((br) => br.replaceWith(document.createTextNode(BR)))
    th.normalize()
    const label = normHeaderLabel(th.textContent || '')
    if (label) {
      if (!th.title) th.title = label
      // 原站表头常写「　　画像　　」这种全角空格填充：手机上允许折行的列里会折成两行，
      // 表头高度从 33 涨到 57。纯文本表头（没有排序箭头等子元素）直接换成规范文本。
      if (!th.children.length) th.textContent = label
      else
        th.childNodes.forEach((n) => {
          // 带子元素（排序箭头等）的表头不动结构，只把临时标记符清成空格
          if (n.nodeType === 3 && n.nodeValue && n.nodeValue.includes(BR)) n.nodeValue = n.nodeValue.split(BR).join(' ')
        })
    }
  })

  const maxPx = new Array(ncols).fill(0)
  const isImgCol = new Array(ncols).fill(false)
  let imgAttrW = 0

  // 筛选行图标按钮下限：fixed 布局下列宽只认 <col>，必须保证 <col> 至少放得下图标按钮，
  // 否则窄数字列的筛选按钮会溢出、与相邻列重叠（图标化后按钮约 24px，不再用「筛选 ▾」撑宽列）。
  const FILTER_BTN_MIN = 34
  const CELL_PAD = 20 // 单元格 padding 左右之和（5px 10px → 10+10）

  // 图片列先扫一遍（纯 DOM 查询，不触发布局）：列宽取图片自身 width，跳过文本测量。
  // 仅在表里确实有图时才扫，避免大数据表白跑几千次 querySelector。
  if (getBody(table).querySelector('img')) {
    for (const r of rows) {
      for (let c = 0; c < ncols; c++) {
        const cell = r.children[c] as HTMLElement | undefined
        if (!cell) continue
        const img = cell.querySelector('img')
        if (!img) continue
        isImgCol[c] = true
        const w = parseInt(img.getAttribute('width') || '', 10)
        if (!isNaN(w) && w > 0) imgAttrW = Math.max(imgAttrW, Math.min(w, 280))
      }
    }
  }

  // ===== 列宽测量（Canvas 文字测宽，2026-12-24）=====
  // 单元格内容只有文字 / a / span(仅颜色) / br，宽度即「最长一行文字的 advance 宽」。
  // 用 canvas.measureText 按表格真实字体量每行（<br> 断行、空白按 nowrap 规则折叠），
  // 完全不读主文档几何 → 不触发样式计算/布局，也不再把 1 万格页面反复重排。
  // 内容去重（去掉 href 等不影响宽度的属性后唯一内容约 1000 个）并按字体缓存跨表共享。
  const measurer = getCanvasMeasurer()
  const measureFont = measurer.font
  const measureHtml = (html: string) =>
    html.replace(/\s(?:href|src|alt|title)="[^"]*"/g, '')
  let fontCache = colMeasureCache.get(measureFont)
  if (!fontCache) {
    fontCache = new Map()
    colMeasureCache.set(measureFont, fontCache)
  }
  const cellRefs: { html: string; col: number; cell: HTMLElement }[] = []
  for (const r of rows) {
    for (let c = 0; c < ncols; c++) {
      const cell = r.children[c] as HTMLElement | undefined
      if (!cell || isImgCol[c]) continue
      cellRefs.push({ html: measureHtml(cell.innerHTML), col: c, cell })
    }
  }
  const measured = new Set<string>()
  for (const ref of cellRefs) {
    if (fontCache.has(ref.html) || measured.has(ref.html)) continue
    measured.add(ref.html)
    fontCache.set(ref.html, measureNodeLines(ref.cell, measurer.ctx))
  }
  for (const ref of cellRefs) {
    const w = (fontCache.get(ref.html) ?? 0) + CELL_PAD
    if (w > maxPx[ref.col]) maxPx[ref.col] = w
  }
  // 筛选行（thead 内 .escah-tbl-filter-row，enhanceTable 先于 shrink 创建）：
  // 把每列筛选按钮的宽纳入列宽下限，保证图标按钮不被压窄；按钮是 min-width:26px
  // （box-sizing:border-box），筛选行单元格左右内边距+边框 10px，合计 36px（常量，不读几何）。
  const FILTER_BTN_W = 26
  const filterRow = table.querySelector('.escah-tbl-filter-row') as HTMLElement | null
  if (filterRow) {
    for (let c = 0; c < ncols; c++) {
      const cell = filterRow.children[c] as HTMLElement | undefined
      if (!cell) continue
      const btn = cell.querySelector('.escah-filter-btn') as HTMLElement | null
      if (!btn) continue
      const w = FILTER_BTN_W + 10
      if (w > maxPx[c]) maxPx[c] = w
    }
  }

  // 表头单行宽度下限（2026-11-24 新增）：
  // 旧逻辑只按数据宽算列宽、表头允许 break-all 逐字折行，窄数字列里的「体力/攻击力/魔法抗性」
  // 被拆成一字一行，表头行高涨到 200px+，吸顶后压掉半个视口 —— 用户直接反馈「像页面故障」。
  // 这里把「表头单行文字宽」也算进列宽下限，让表头永远一行（放不下就省略号，完整文字进 title）。
  const headRows = headerRowsOf(table).filter((r) => !r.classList.contains('escah-tbl-filter-row'))
  const headCells: { cell: HTMLElement; col: number }[] = []
  if (headRows.length) {
    const covered: boolean[][] = [] // covered[row][col]：被上方 rowspan 占住的格子
    headRows.forEach((r, ri) => {
      const occ = covered[ri] || (covered[ri] = [])
      let col = 0
      for (const cell of Array.from(r.children) as HTMLTableCellElement[]) {
        while (occ[col]) col++
        const colspan = cell.colSpan || 1
        const rowspan = cell.rowSpan || 1
        for (let k = 0; k < colspan; k++) {
          headCells.push({ cell, col: col + k })
          occ[col + k] = true
          if (rowspan > 1) {
            for (let rr = ri + 1; rr < ri + rowspan; rr++) {
              const a = covered[rr] || (covered[rr] = [])
              a[col + k] = true
            }
          }
        }
        col += colspan
      }
    })
    const probe = document.createElement('div')
    for (const { cell, col } of headCells) {
      // 表头完整文字存进 title：列宽不够被省略号截断时，悬停/长按仍能看到全称
      const label = (cell.textContent || '').trim()
      if (label && !cell.title) cell.title = label
      // 每行 2 字的表头保留 <br>：量到的是「最宽一行」的宽度；其余表头是单行纯文本
      let raw = 0
      if (cell.classList.contains('escah-th-pair')) {
        probe.innerHTML = cell.innerHTML
        raw = measureNodeLines(probe, measurer.ctx)
      } else {
        raw = measurer.ctx.measureText(normMeasureLine(cell.textContent || '')).width
      }
      const w = raw + CELL_PAD
      if (w > maxPx[col]) maxPx[col] = w
    }
  }

  const colgroup = document.createElement('colgroup')
  const capPx = colCapPx && colCapPx > 0 ? colCapPx : Infinity
  for (let c = 0; c < ncols; c++) {
    const col = document.createElement('col')
    // 图片列宽度 = 图片显示宽 + 单元格左右 padding/border（CELL_PAD）。
    // 只按图片宽给列宽会把内容盒压得比图片还窄，text-align:center 失效、图片被顶到左侧。
    if (isImgCol[c]) {
      const imgColW = Math.max(110, imgAttrW + CELL_PAD)
      col.style.width = Math.min(imgColW, capPx) + 'px'
    }
    else col.style.width = Math.max(FILTER_BTN_MIN, Math.min(Math.round(maxPx[c]) + 2, capPx)) + 'px'
    colgroup.appendChild(col)
  }
  const old = table.querySelector('colgroup')
  if (old) old.remove()
  table.insertBefore(colgroup, table.firstChild)
  table.classList.add('escah-tbl-shrink')
  // 内联兜底（最高优先级，压过任何 CSS 层叠歧义）：
  // 1) table-layout:fixed —— 列宽严格由 <col> 决定，auto 算法不再按内容撑列。
  // 2) min-width:0 —— 取消 .table-scroll>table 的 min-width:100%，表格不被拉伸到容器宽。
  // 3) width:0 —— ⚠️ 必须是 0，不能是 auto！通用规则是 width:max-content!important，
  //    auto 在 fixed 下仍会退化成「按内容撑开」（实测 2336px > 各 col 之和 2037px），
  //    多出的 299px 会被 fixed 按比例摊派回各列，导致 <col> 形同虚设
  //    （名称列声明 217px 却渲染 81px、角色名折行）。width:0 让表格不主动撑开，
  //    fixed 下宽度自然收敛为各 <col> 之和。
  table.style.tableLayout = 'fixed'
  table.style.minWidth = '0'
  table.style.width = '0'
}

/** 测量表头高度（不含筛选行），供筛选行吸顶时偏移，避免与表头重叠。
 *  用精确值（不向上取整）：ceil 会让筛选行 top 比表头实际高度多出最多 1px，
 *  高 DPR 手机上那 1px 是可见的透底细缝（2026-12-18 手机实测）。 */
function measureHeadHeightValue(table: HTMLTableElement): number {
  const headerRows = headerRowsOf(table)
  let h = 0
  for (const r of headerRows) {
    if (r.classList.contains('escah-tbl-filter-row')) continue
    h += r.getBoundingClientRect().height
  }
  return h
}

function measureHeadHeight(table: HTMLTableElement): void {
  const h = measureHeadHeightValue(table)
  if (h > 0) table.style.setProperty('--escah-thead-h', h.toFixed(2) + 'px')
}

// 表头高度必须读 getBoundingClientRect（强制布局）。若每增强一张表就读一次，前一张表
// 刚做的 DOM 变更会让下一张表的读操作重新布局整页 —— 技能一览这类上百张表的页面，
// 这项「写-读」交替实测占主线程 ~10%。改为先排队、等所有表增强完（DOM 变更收敛）
// 再统一读，全页只多付出一次布局。
const pendingHeadMeasures: HTMLTableElement[] = []
function flushHeadMeasures(): void {
  const list = pendingHeadMeasures.splice(0)
  if (!list.length) return
  // 先纯读：表头高度 + 冻结列决策一次性读完（读操作之间不夹写操作，整页只布局一次）。
  // 再把写入（CSS 变量 / 冻结类名）推迟到下一帧绘制前的 rAF：
  //   ① rAF 在首次绘制之前执行，用户看到的仍是最终样式（无闪烁）；
  //   ② 同一轮挂载里 VitePress 的 useWindowScroll / VPSocialLink 等 onMounted 会读几何，
  //      若我们刚写完就轮到它们读，每次都会被迫再算一遍整页样式（角色一览实测两次共
  //      ~420ms）；推迟到它们之后，这些读取命中已算好的布局，写入随首帧一起结算。
  const heights = list.map(measureHeadHeightValue)
  const plans = list.map(planFrozenColumns)
  const apply = () => {
    for (const t of list) {
      if (!t.isConnected) continue
      t.classList.remove('escah-frozen-1', 'escah-frozen-2', 'escah-frozen-second')
    }
    list.forEach((t, i) => {
      if (!t.isConnected) return
      const h = heights[i]
      if (h > 0) t.style.setProperty('--escah-thead-h', h.toFixed(2) + 'px')
    })
    list.forEach((t, i) => {
      if (!t.isConnected) return
      const plan = plans[i]
      if (plan) applyFrozenPlan(plan)
    })
  }
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(apply)
  else apply()
}

/**
 * 决定要不要冻结「身份列」（首列头像 / 首列名称）。
 * 以前是无条件冻结首列，结果：① 不横向溢出的普通表（详情页 2 列表）也被冻住，没意义还叠层；
 * ② 角色一览的「画像」和「名称」是两列，只冻第一列时名字被压在头像下面、只剩半截字，
 *   看起来就像页面错位。
 * 现在的规则：
 *  - 表格没横向溢出 → 完全不做列冻结（只留表头吸顶）。
 *  - 有溢出 → 冻结 1 列；若第 2 列表头是「名称 / 名前」之类的身份列，
 *    且冻结后仍留出足够宽度给数据列（桌面 ≥ 320px，手机 ≥ 140px），则冻结 2 列。
 *  - 手机（< 960）同样冻结，但把「画像 + 名称」两列压窄（70 + 104px，名称截断省略），
 *    否则 110 + 193 的身份块会吃掉 390 屏宽的 89%，等于没地方看数据。
 */
const IDENT_HEAD_RE = /^(名称|名前|角色名|角色名稱|姓名|caption|name)$/i
const MOBILE_IDENT_COLS: [number, number] = [70, 120]

/** 手机上把身份两列压窄，宽度变化（旋转/回桌面）时恢复原始列宽 */
function applyIdentityWidths(table: HTMLTableElement, narrow: boolean): number[] | null {
  const cols = Array.from(table.querySelectorAll('colgroup > col')) as HTMLElement[]
  if (cols.length < 2) return null
  const widths: number[] = []
  for (let i = 0; i < 2; i++) {
    const col = cols[i]
    if (narrow) {
      if (col.dataset.escahW === undefined) col.dataset.escahW = col.style.width || ''
      const target = MOBILE_IDENT_COLS[i] + 'px'
      // 值没变就别写：写属性会让样式失效，下一张表的宽度读取会被强制重排
      if (col.style.width !== target) col.style.width = target
    } else if (col.dataset.escahW !== undefined) {
      const target = col.dataset.escahW
      if (col.style.width !== target) col.style.width = target
      delete col.dataset.escahW
    }
    const w = parseFloat(col.style.width)
    if (w) widths[i] = w
  }
  return widths.length === 2 ? widths : null
}

/**
 * 跨整行的分隔行（`<td colspan="9">优先1</td>` 这种）不是身份列，不能套冻结列的实色底：
 * 冻结列用的是 `background-color:…!important`，会压掉原站内联的 `background-color:red`，
 * 于是「红底白字」变成「白底白字」——字直接看不见（2026-11-24 用户反馈 buniv-008）。
 * 这里按「起始列 + 跨列数」标记：从第 0 列起、却宽过整个冻结块的单元格打上 .escah-nofreeze，
 * 冻结相关样式全部带 :not(.escah-nofreeze) 排除它（恰好覆盖身份块整宽的合并表头仍保留冻结）。
 */
function markNoFreezeSpans(table: HTMLTableElement, frozenCount: number): void {
  for (const r of Array.from(table.querySelectorAll('tr'))) {
    let col = 0
    for (const cell of Array.from(r.children) as HTMLElement[]) {
      const cs = Number(cell.getAttribute('colspan') || 1)
      cell.classList.toggle('escah-nofreeze', col === 0 && cs > frozenCount)
      col += cs
    }
  }
}

/** 表格真实列数（正确处理 rowspan/colspan；没有全 th 表头时按首行累加）。 */
function tableCols(table: HTMLTableElement): number {
  const { totalCols } = headerGrid(headerRowsOf(table))
  if (totalCols) return totalCols
  const first = dataRows(table)[0]
  if (!first) return 0
  let n = 0
  for (const c of Array.from(first.children) as HTMLTableCellElement[]) n += c.colSpan || 1
  return n
}

interface FrozenPlan {
  table: HTMLTableElement
  identNarrow: boolean
  action: 'none' | 'tooWide' | 'second' | 'first'
  targetW: number
}

/** 只读阶段：决定冻结方式与冻结列宽（不写 DOM，所有表可先批读完再统一写）。 */
function planFrozenColumns(table: HTMLTableElement): FrozenPlan | null {
  const wrap = table.parentElement
  if (!wrap || !wrap.classList.contains('table-scroll')) return null
  // 用户规则（2026-11-26）：**列数 > 10 才冻结列**。
  // 角色详情页的档案表（3 列）、属性表（6 列）这类普通内容表一旦冻结首列，
  // 手机上等于把大半个屏幕钉住，右侧内容被永久遮住 —— 宁可不冻。
  if (tableCols(table) <= 10) return null
  const narrow = window.matchMedia('(max-width: 959px)').matches
  const wrapW = wrap.clientWidth
  const overflows = wrap.scrollWidth > wrapW + 8

  const firstRow = headerRowsOf(table).find((r) => !r.classList.contains('escah-tbl-filter-row'))
  if (!firstRow) return null
  const ths = Array.from(firstRow.children) as HTMLElement[]
  if (ths.length < 2) return null
  const c1 = ths[0] ? (ths[0].textContent || '').replace(/\s+/g, '').trim() : ''
  const c2 = ths[1] ? (ths[1].textContent || '').replace(/\s+/g, '').trim() : ''
  const nameCol = IDENT_HEAD_RE.test(c2) && !IDENT_HEAD_RE.test(c1) // 第 2 列是「名称/名前」身份列
  // 首列是否「画像/头像」列（角色一览类）：这类表只冻第 1 列头像，不再连名称一起冻结
  // （两列冻结占掉 190px / 309px，横向可用空间太少；名称跟着滚走即可）。
  const firstDataCell = dataRows(table)[0]?.children[0] as HTMLElement | undefined
  const imgCol =
    /^(画像|图像|图片|立绘|头像|image|avatar)$/i.test(c1) || !!firstDataCell?.querySelector('img')
  // 单列冻结目标：优先冻结「名称」列（skills / unique-effects 这类 稀有度|名称|… 的表，
  // 冻第 1 列稀有度没有意义）；首列本身就是名称列或头像是第 1 列时冻第 1 列。全站不再冻两列。
  const freezeSecond = !imgCol && nameCol
  const isShrink = table.classList.contains('escah-tbl-shrink')
  const identNarrow = narrow && overflows && isShrink

  // shrink 表列宽直接读 <colgroup> 里已算好的宽度（不开布局）；窄屏时身份列压成固定宽
  const cols = isShrink
    ? (Array.from(table.querySelectorAll('colgroup > col')) as HTMLElement[])
    : []
  const rawColW = (i: number): number => {
    const col = cols[i]
    if (!col) return 0
    const raw = col.dataset.escahW !== undefined ? col.dataset.escahW : col.style.width
    return parseFloat(raw) || 0
  }
  let targetW = 0
  if (freezeSecond) {
    if (identNarrow) targetW = MOBILE_IDENT_COLS[1]
    else if (rawColW(1)) targetW = rawColW(1)
  } else if (identNarrow) {
    targetW = MOBILE_IDENT_COLS[0]
  } else {
    targetW = rawColW(0)
  }

  if (!overflows) {
    return { table, identNarrow, action: 'none', targetW: 0 } // 仍需恢复可能存在的窄屏压宽
  }
  if (!(targetW > 0)) {
    const h = ths[freezeSecond ? 1 : 0]
    const cell = freezeSecond
      ? (dataRows(table)[0]?.children[1] as HTMLElement | undefined) || h
      : (dataRows(table)[0]?.children[0] as HTMLElement | undefined) || h
    targetW = cell ? cell.getBoundingClientRect().width : 0
  }
  let action: FrozenPlan['action'] = 'none'
  if (!(targetW > 0)) action = 'none'
  else if (targetW > wrapW * 0.7) action = 'tooWide' // 冻结列宽到快占满整屏时不要冻结（手机角色详情立绘表教训）
  else if (freezeSecond) action = 'second'
  else action = 'first'
  return { table, identNarrow, action, targetW }
}

/** 写阶段：应用 planFrozenColumns 的决策（全部写操作可在同一批里连续执行）。 */
function applyFrozenPlan(plan: FrozenPlan): void {
  const { table } = plan
  // 列宽先恢复/压窄（角色一览类 shrink 表在手机上仍压窄身份列）
  applyIdentityWidths(table, plan.identNarrow)
  if (plan.action === 'tooWide') {
    table.style.removeProperty('--escah-col1-w')
    return
  }
  if (plan.action === 'second') {
    markFreezeColumnCells(table, 1)
    table.classList.add('escah-frozen-second')
    table.style.removeProperty('--escah-col1-w')
    return
  }
  if (plan.action === 'first') {
    // 用精确值而不是 Math.round：第二列 sticky 的 left 若被向上取整，会与首列宽度拉开
    // 最多 0.5px 的缝，横向滚动时从缝里透出下层数据（border-collapse 时代的老问题之一）。
    table.style.setProperty('--escah-col1-w', `${plan.targetW}px`)
    markNoFreezeSpans(table, 1)
    table.classList.add('escah-frozen-1')
  }
}

function markFrozenColumns(table: HTMLTableElement): void {
  table.classList.remove('escah-frozen-1', 'escah-frozen-2', 'escah-frozen-second')
  const plan = planFrozenColumns(table)
  if (plan) applyFrozenPlan(plan)
}

// 视口宽度变化（跨 960 断点 / 侧栏收放）后重新判定列冻结，避免手机上残留桌面冻结状态
let frozenResizeBound = false
function bindFrozenResize(): void {
  if (frozenResizeBound) return
  frozenResizeBound = true
  let timer: number | undefined
  window.addEventListener('resize', () => {
    if (timer) window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      document.querySelectorAll<HTMLTableElement>('table[data-escah="1"]').forEach((t) => {
        if (!t.isConnected) return
        markFrozenColumns(t)
        measureHeadHeight(t)
      })
    }, 250)
  })
}

/**
 * 给「视觉上处于第 1 列」的单元格打 .escah-left-col（表格外框左边界用）。
 *
 * 不能直接用 CSS `td:first-child`：有 rowspan 跨行时（典型：角色详情页立绘
 * `rowspan=9 colspan=4`），后续行 DOM 里的第一个格子其实从第 5 列开始，却仍匹配
 * `:first-child` → 也画了一条 border-left，与立绘格的 border-right 紧贴成 2px 粗线。
 * 按行展开 rowspan/colspan 网格，只给真正从视觉第 0 列起的格子打标记。
 */
function markLeftEdgeCells(table: HTMLTableElement): void {
  table.querySelectorAll('.escah-left-col').forEach((c) => c.classList.remove('escah-left-col'))
  let group: Element | null = null
  let occ: boolean[][] = []
  let r = 0
  for (const row of Array.from(table.rows)) {
    if (row.parentElement !== group) {
      group = row.parentElement
      occ = []
      r = 0
    }
    const occRow = occ[r] || (occ[r] = [])
    let col = 0
    for (const cell of Array.from(row.cells)) {
      while (occRow[col]) col++
      if (col === 0) cell.classList.add('escah-left-col')
      const rs = Math.max(1, cell.rowSpan || 1)
      const cs = Math.max(1, cell.colSpan || 1)
      for (let dr = 0; dr < rs; dr++) {
        const rr = r + dr
        if (!occ[rr]) occ[rr] = []
        for (let dc = 0; dc < cs; dc++) occ[rr][col + dc] = true
      }
      col += cs
    }
    r++
  }
}

/**
 * 给「视觉上处于指定列」的单元格打 .escah-freeze-cell（冻结第 2 列名称用）。
 * 和 markLeftEdgeCells 一样按 rowspan/colspan 展开视觉网格：只标记从该列起始、
 * 且 colspan=1 的格子（跨列合并单元格无法安全做成单列 sticky）；先清掉旧标记，
 * 排序/筛选重排或旋转屏幕后重算也不会残留。
 */
function markFreezeColumnCells(table: HTMLTableElement, targetCol: number): void {
  table.querySelectorAll('.escah-freeze-cell').forEach((c) => c.classList.remove('escah-freeze-cell'))
  if (targetCol < 0) return
  let group: Element | null = null
  let occ: boolean[][] = []
  let r = 0
  for (const row of Array.from(table.rows)) {
    if (row.parentElement !== group) {
      group = row.parentElement
      occ = []
      r = 0
    }
    const occRow = occ[r] || (occ[r] = [])
    let col = 0
    for (const cell of Array.from(row.cells)) {
      while (occRow[col]) col++
      const rs = Math.max(1, cell.rowSpan || 1)
      const cs = Math.max(1, cell.colSpan || 1)
      if (col === targetCol && cs === 1) cell.classList.add('escah-freeze-cell')
      for (let dr = 0; dr < rs; dr++) {
        const rr = r + dr
        if (!occ[rr]) occ[rr] = []
        for (let dc = 0; dc < cs; dc++) occ[rr][col + dc] = true
      }
      col += cs
    }
    r++
  }
}

const ROW_SELECT_CLASS = 'escah-row-selected'
// 触屏/移动端判定：与 mobile.css 的 767px 断点对齐，并兼容 pointer:coarse / hover:none
const TAP_SELECT_MQ = '(hover: none), (pointer: coarse), (max-width: 767px)'

let tapModeBound = false
/**
 * 给 <html> 挂 .escah-tap-mode：此时行高亮只由 .escah-row-selected 控制，
 * CSS :hover 规则不生效。否则触屏浏览器 tap 后会残留「粘滞 :hover」，
 * 即使 JS 移除了选中类，第二次点击看起来也恢复不了底色
 * （DevTools 手机模拟带鼠标指针时同理，:hover 一直命中）。
 */
function bindTapModeClass(): void {
  if (tapModeBound) return
  tapModeBound = true
  const mq = window.matchMedia(TAP_SELECT_MQ)
  const sync = () => document.documentElement.classList.toggle('escah-tap-mode', mq.matches)
  sync()
  if (typeof mq.addEventListener === 'function') mq.addEventListener('change', sync)
  else mq.addListener?.(sync)
}

/**
 * 移动端没有鼠标悬停，PC 上移开鼠标即可取消高亮；触屏改为「点击数据行选中、
 * 再次点击同一行取消」的单选逻辑（样式见 custom.css 的 .escah-row-selected）。
 * 点击链接/按钮/输入框等交互控件时不做行选中，避免与角色浮窗、排序、筛选冲突。
 */
function bindRowTapSelection(table: HTMLTableElement): void {
  bindTapModeClass()
  if (table.getAttribute('data-escah-tap') === '1') return
  table.setAttribute('data-escah-tap', '1')
  table.addEventListener('click', (e) => {
    if (!window.matchMedia(TAP_SELECT_MQ).matches) return
    const target = e.target as HTMLElement | null
    if (!target) return
    if (target.closest('a, button, input, select, textarea, label, summary, [role="button"], [contenteditable="true"]')) return
    const tr = target.closest('tr') as HTMLTableRowElement | null
    if (!tr || tr.parentElement?.tagName !== 'TBODY' || !table.contains(tr)) return
    const wasSelected = tr.classList.contains(ROW_SELECT_CLASS)
    table.querySelectorAll('tbody > tr.' + ROW_SELECT_CLASS).forEach((r) => r.classList.remove(ROW_SELECT_CLASS))
    if (!wasSelected) tr.classList.add(ROW_SELECT_CLASS)
  })
}

function enhanceTable(table: HTMLTableElement, pageSlug?: string): void {
  if (table.getAttribute('data-escah') === '1') return
  table.classList.add('escah-tbl-table')
  normalizeTable(table)
  getOriginalRows(table)
  const isCharTable = table.classList.contains('escah-tbl-char')
  const smallTable = isCharTable || dataRows(table).length < 20
  // 「冻结行」= 表头吸顶：只在数据行 **超过 20** 时启用（2026-11-26 用户要求）。
  // 角色属性表（10 行）、装备表这类短表滚一下就过去，吸顶反而把内容挡住；
  // 样式见 custom.css 的 `table.escah-sticky-head thead th`。
  table.classList.toggle('escah-sticky-head', !smallTable)
  if (!smallTable) {
    buildColumnFilterRow(table) // 多选筛选（含 OR 逻辑）
    makeSortable(table)
  }
  // 必须在 buildColumnFilterRow 之后：筛选行是后建的，若提前标记会漏掉它的首格左边框
  markLeftEdgeCells(table)
  bindRowTapSelection(table)
  markRawWidthCells(table)
  markSpecialColumns(table)
  applyImageStack(table)
  const doShrink = shouldShrink(pageSlug) && !isCharTable
  if (import.meta.env.DEV) console.log('[escah-tbl] slug=', pageSlug, 'shrink=', doShrink)
  if (doShrink) {
    const capPx =
      isCol20ShrinkPage(pageSlug) && window.matchMedia('(min-width: 768px)').matches
        ? window.innerWidth * 0.2
        : undefined
    shrinkColumnsToData(table, capPx)
  }

  let wrapper = table.parentElement
  if (!wrapper || !wrapper.classList.contains('table-scroll')) {
    wrapper = document.createElement('div')
    wrapper.className = 'table-scroll'
    table.parentNode?.insertBefore(wrapper, table)
    wrapper.appendChild(table)
  }
  const container = document.createElement('div')
  container.className = 'escah-tbl'
  // 页面级列宽上限覆盖：raid-recommended 的长文本列（必杀技/固有效果/简评）试调为 20vw
  if ((pageSlug || '').toLowerCase() === 'raid-recommended') container.classList.add('escah-tbl-col20')
  wrapper.parentNode?.insertBefore(container, wrapper)
  container.appendChild(wrapper)

  const toolbar = document.createElement('div')
  toolbar.className = 'escah-tbl-toolbar'
  // 行数紧跟按钮之后（不要右对齐：表格需横向滚动时，行数在行尾会被挤出可视区）
  const btnFull = mkBtn('表格全屏', '页面内全屏查看（仅在表格超出可视宽度时出现）', () => toggleFullscreen(table))
  btnFull.classList.add('escah-tbl-full-btn')
  toolbar.appendChild(btnFull)
  // 「表格重置」只在表确实具备可排序表头或列筛选行时才显示：
  // 含合并单元格等结构会被 buildColumnFilterRow/makeSortable 整体跳过，
  // 之前仅按行数判断，导致既不能排序也不能筛选的表也挂着无作用的「表格重置」。
  const hasFilterRow = !!table.querySelector('.escah-tbl-filter-row')
  const hasSortable = !!table.querySelector('th.escah-sortable')
  if (!smallTable && (hasFilterRow || hasSortable)) {
    const btnReset = mkBtn('表格重置', '重置排序与筛选（清空多选）', () => resetTable(table))
    toolbar.appendChild(btnReset)
  }
  const countEl = document.createElement('span')
  countEl.className = 'escah-tbl-count'
  toolbar.appendChild(countEl)
  container.insertBefore(toolbar, wrapper)
  updateRowCount(table)

  requestAnimationFrame(() => syncFullBtnFor(container, wrapper, toolbar, btnFull))
  bindFullBtnResize()
  pendingHeadMeasures.push(table)

  table.setAttribute('data-escah', '1')
}

// 真实表格 class 是 PukiWiki 自带的 style_table（全站一致），同时兼容 escah-tbl；
// Vue 组件里手写的表（如更新记录）用 data-escah-enhance 显式开启——
// 不能给 table 挂 .escah-tbl：那是**容器** class，table.closest('.escah-tbl') 会命中自己，
// 导致工具栏/全屏/重置按钮查找全部落空。
/* ---------- 角色详情页主表格合并（2026-12-19） ----------
   原站一个角色由多张相邻 style_table 组成（立绘/档案、基础属性、详细属性、必杀技、固有效果）。
   旧方案保留多表再硬拉同宽，出现表宽参差、详细属性标签被压成竖排等问题。
   这里在增强前把这一组连续 div.ie5 表合并成一张 6 列表格：
   各小节按原逻辑列数用 colspan 映射到 6 列网格（档案 4/1/1、6列属性 1×6、4列详细 1/2/1/2、
   2列技能 1/5），列宽由 fixed 布局均分，图片随单元格自适应缩放。 */
const CHAR_MERGE_COLS = 6

function stripCellWidth(cell: HTMLElement): void {
  cell.style.removeProperty('width')
  cell.style.removeProperty('min-width')
  cell.style.removeProperty('max-width')
  cell.removeAttribute('width')
  if (!cell.getAttribute('style')?.trim()) cell.removeAttribute('style')
}

function tableLogicalCols(table: HTMLTableElement): number {
  const rows = Array.from(table.rows)
  const occ: boolean[][] = []
  let maxCols = 1
  rows.forEach((tr, ri) => {
    occ[ri] = occ[ri] || []
    let col = 0
    for (const cell of Array.from(tr.cells)) {
      while (occ[ri][col]) col++
      const cs = cell.colSpan || 1
      const rs = cell.rowSpan || 1
      for (let rr = ri; rr < ri + rs; rr++) {
        occ[rr] = occ[rr] || []
        for (let cc = col; cc < col + cs; cc++) occ[rr][cc] = true
      }
      col += cs
      if (col > maxCols) maxCols = col
    }
  })
  return maxCols
}

function distributeSpans(total: number, n: number): number[] {
  const base = Math.floor(total / n)
  const rem = total % n
  return Array.from({ length: n }, (_, i) => base + (i < rem ? 1 : 0))
}

function charColSpans(maxCols: number, isProfile: boolean, gridCols: number): number[] {
  if (isProfile && maxCols === 3 && gridCols === 6) return [4, 1, 1]
  if (maxCols === gridCols) return Array.from({ length: maxCols }, () => 1)
  if (gridCols === 6 && maxCols === 4) return [1, 2, 1, 2]
  if (gridCols === 6 && maxCols === 2) return [1, 5]
  return distributeSpans(gridCols, maxCols)
}

function mergeCharacterTables(root: HTMLElement): void {
  if (!isCharDetailPath()) return
  const blocks = Array.from(root.querySelectorAll<HTMLElement>('div.ie5'))
  const byParent = new Map<HTMLElement, HTMLElement[]>()
  for (const el of blocks) {
    const p = el.parentElement
    if (!p) continue
    const arr = byParent.get(p)
    if (arr) arr.push(el)
    else byParent.set(p, [el])
  }
  let group: HTMLElement[] | null = null
  for (const list of byParent.values()) {
    let s = 0
    while (s < list.length) {
      let e = s + 1
      while (e < list.length && list[e - 1].nextElementSibling === list[e]) e++
      const grp = list.slice(s, e)
      if (grp.length >= 1) {
        const firstTable = grp[0].querySelector('table.style_table') as HTMLTableElement | null
        if (firstTable && firstTable.querySelector('td[rowspan]')) {
          group = grp
          break
        }
      }
      s = e
    }
    if (group) break
  }
  if (!group) return

  const tables = group
    .map((el) => el.querySelector('table.style_table') as HTMLTableElement | null)
    .filter((t): t is HTMLTableElement => !!t)
  if (!tables.length) return

  const meta = tables.map((t) => ({ table: t, maxCols: tableLogicalCols(t) }))
  const gridCols = Math.max(CHAR_MERGE_COLS, ...meta.map((m) => m.maxCols))

  const merged = tables[0].cloneNode(false) as HTMLTableElement
  merged.removeAttribute('style')
  merged.removeAttribute('id')
  merged.classList.add('escah-tbl-char')
  const colgroup = document.createElement('colgroup')
  for (let i = 0; i < gridCols; i++) colgroup.appendChild(document.createElement('col'))
  const thead = document.createElement('thead')
  const tbody = document.createElement('tbody')

  meta.forEach(({ table, maxCols }, ti) => {
    const spans = charColSpans(maxCols, ti === 0, gridCols)
    const rows = Array.from(table.rows)
    const occ: boolean[][] = []
    rows.forEach((tr, ri) => {
      occ[ri] = occ[ri] || []
      const cells = Array.from(tr.cells)
      if (!cells.length) return
      const outRow = tr.cloneNode(false) as HTMLTableRowElement
      let col = 0
      for (const cell of cells) {
        while (occ[ri][col]) col++
        const cs = cell.colSpan || 1
        const rs = cell.rowSpan || 1
        for (let rr = ri; rr < ri + rs; rr++) {
          occ[rr] = occ[rr] || []
          for (let cc = col; cc < col + cs; cc++) occ[rr][cc] = true
        }
        const newSpan = spans.slice(col, col + cs).reduce((a, b) => a + b, 0) || 1
        col += cs
        const outCell = cell.cloneNode(true) as HTMLTableCellElement
        stripCellWidth(outCell)
        if (newSpan > 1) outCell.colSpan = newSpan
        else outCell.removeAttribute('colspan')
        outRow.appendChild(outCell)
      }
      if (ti === 0 && ri === 0) thead.appendChild(outRow)
      else tbody.appendChild(outRow)
    })
  })
  merged.appendChild(colgroup)
  if (thead.childElementCount) merged.appendChild(thead)
  merged.appendChild(tbody)
  tables[0].parentNode?.replaceChild(merged, tables[0])
  for (let i = 1; i < group.length; i++) group[i].remove()
}

export function enhanceTables(root: HTMLElement, pageSlug?: string): void {
  colMeasureCache = new Map()
  mergeCharacterTables(root)
  for (const tbl of Array.from(
    root.querySelectorAll('table.style_table, table[data-escah-enhance]')
  )) {
    enhanceTable(tbl as HTMLTableElement, pageSlug)
  }
  // 相邻表格连成一片（角色详情页的 基础属性/详细属性/必杀技/固有效果 原站本就是紧贴的一整块）。
  // 必须在测表头高度/冻结列之前执行：它会改表格 class / colgroup / 行内宽度，放在测量之后
  // 会让已测好的高度和冻结列宽对不上，且再次弄脏样式触发额外整页重排。
  joinAdjacentTables(root, pageSlug)
  // 所有表增强完（DOM 变更收敛）后再统一测表头高度/冻结列，避免「写-读」交替反复重排整页
  flushHeadMeasures()
  bindFrozenResize()
  // bedroom-scenes 等「每个表格前已有 strong 标题」的页面：在正文开头插入一个
  // 表格目录（列出各表标题并锚点跳转）。标题文字直接取表格前已有的 strong，不重复添加。
  if (pageSlug === 'bedroom-scenes') buildTableToc(root)
}

/* ------------------------------------------------------------------ */
/* 相邻表格拼接（2026-11-26）                                            */
/* ------------------------------------------------------------------ */
/**
 * 当前 URL 是否为角色详情页（/ja|zh/characters/<角色名>[.html]）。
 *
 * 为什么不能只看 slug：slug 来自 deriveSlug()，它的 location 正则
 * `/\/(ja|zh)\/([^/]+?)(?:\.html)?$/` 匹配不到带子目录的路径，
 * 而客户端水合时 relativePath 又常为 ''，于是角色页的 pageSlug 实际是空串
 * （控制台 `[escah-tbl] slug=` 后为空可印证）。
 *
 * 为什么不能只靠「变身立绘 / 変身画像」表头：全站 458 个角色页里有 5 个
 * （レジェンド・エスカレイヤー / サイゼル / 天空洞 / エスカアメイズ・ファンタスマ /
 * レジェンドヒロイン【5周年】）的「基本信息」表没有这一行表头，原站直接从立绘 + 名称
 * 开始。缺了这个判据它们就被当成普通页，基础属性/详细属性/必杀技/固有效果 四张表
 * 各按自身内容定宽、宽度五花八门（用户 2026-12-04 反馈）。
 */
function isCharDetailPath(): boolean {
  const path = (typeof window !== 'undefined' && window.location?.pathname) || ''
  return /\/(?:ja|zh)\/characters\/[^/]+(?:\/|\.html)?$/i.test(path)
}

/**
 * 角色详情页的「基础属性 / 详细属性 / 必杀技 / 固有效果」在原站（raw）就是 4 个
 * **紧贴**的 PukiWiki style_table 小节表，每张只带一行 colspan 表头，视觉上像一个整块。
 * 本站每张都被包成 .escah-tbl（0.8em 外边距 + 一整套大按钮工具栏），手机上看起来像被
 * 拆成了 4 块、噪音很大。这里把「同一父节点、元素级相邻」的表串成一组：
 *   · 去掉中间空隙（CSS 里 .escah-tbl:has(+ .escah-tbl-sub) / .escah-tbl-sub）；
 *   · ≤959px 时把后续表的工具栏收敛成「⤢ + 小字行数」，避免 4 组大按钮糊满屏幕。
 * 幂等：路由来回切换时重复调用不会叠加。
 */
function joinAdjacentTables(root: HTMLElement, pageSlug?: string): void {
  const list = Array.from(root.querySelectorAll<HTMLElement>('.escah-tbl'))
  const narrow = window.matchMedia('(max-width: 959px)').matches

  // 两张表在版面里是否紧贴：从 a 出发逐级向上找「下一个兄弟」，命中的块包含 b 即算相邻。
  // （实测结构是 .mirror-content > .ie5 > .escah-tbl ×N —— 两张表各自在独立的 .ie5 里，
  //   所以不能只看 a.nextElementSibling === b。）
  const adjacent = (a: HTMLElement, b: HTMLElement): boolean => {
    let node: HTMLElement | null = a
    while (node && node !== b) {
      const nxt = node.nextElementSibling as HTMLElement | null
      if (nxt) return nxt === b || nxt.contains(b)
      node = node.parentElement
    }
    return false
  }

  const joined = list.map((el, i) => i > 0 && adjacent(list[i - 1], el))

  // 宽度（2026-11-26 最终版）：角色页这组小节表**必须四张同宽**，且「必杀技 / 固有效果」
  // 两表的第一列（名称）、第二列（效果）列宽也要严格一致。
  // 做法全部走 CSS 类 + colgroup（不做任何 px 测量，规避之前「手机宽带到 PC」「超宽被拉满」）：
  //   .escah-tbl-samew → width:100% + table-layout:fixed + max-width:min(100%,688px)
  //   列数 2 的表额外插 <colgroup>（26% / 74%），两表列宽天然相同。
  // 清理旧版本可能留在 DOM 上的 inline 宽度。
  // 是否角色详情页：slug 命中 URL 路径，或页面里存在「变身立绘 / 変身画像」这个
  // **只有角色页才有**的表头（比 rowspan 图片可靠得多 —— raid-formations 的编队表也有
  // rowspan 图片，用那种判断会被误伤成 100%/fixed，图片全叠在一起）。
  const isCharPage =
    (!!pageSlug && pageSlug.includes('characters/')) ||
    isCharDetailPath() ||
    Array.from(root.querySelectorAll('table th')).some((th) =>
      /变身立绘|変身画像|変身立絵/.test((th.textContent || '').trim()),
    )

  const groups: HTMLElement[][] = []
  let acc: HTMLElement[] = []
  list.forEach((el, i) => {
    if (joined[i]) acc.push(el)
    else {
      if (acc.length) groups.push(acc)
      acc = [el]
    }
  })
  if (acc.length) groups.push(acc)

  for (const g of groups) {
    // 角色页：排除「基本信息」表（含 rowspan 立绘图），其余小节表统一宽度
    const members = isCharPage ? g.filter((el) => !el.querySelector('td[rowspan] img')) : []
    for (const el of g) {
      el.classList.toggle('escah-tbl-samew', members.includes(el) && members.length >= 2)
      const t = el.querySelector('table')
      if (!t) continue
      // shrink 表（角色一览类）的行内 width:0 由 CSS 同步兜底，保留不动以免无谓地弄脏样式
      if (!t.classList.contains('escah-tbl-shrink')) {
        t.style.removeProperty('width')
        t.style.removeProperty('max-width')
      }
    }
    if (members.length < 2) continue
    for (const el of members) {
      const t = el.querySelector('table')
      if (!t) continue
      // 必杀技 / 固有效果：2 列表，插 <colgroup> 固定 26% / 74%，两表列宽严格一致
      if (tableCols(t) === 2) {
        t.classList.add('escah-tbl-2col')
        if (!t.querySelector('colgroup')) {
          const cg = document.createElement('colgroup')
          const c1 = document.createElement('col')
          c1.style.width = '26%'
          const c2 = document.createElement('col')
          c2.style.width = '74%'
          cg.append(c1, c2)
          t.insertBefore(cg, t.firstChild)
        }
      }
    }
  }

  list.forEach((el, i) => {
    el.classList.toggle('escah-tbl-sub', joined[i])
    // 组首：自己不是"后续表"、但下一张紧贴自己 → 去掉自身下外边距，两表无缝衔接
    el.classList.toggle('escah-tbl-join-head', !!joined[i + 1])
    const full = el.querySelector<HTMLElement>('.escah-tbl-full-btn')
    if (!full) return
    if (joined[i] && narrow) {
      if (!full.dataset.escahCompact) {
        full.dataset.escahLabel = full.textContent || '表格全屏'
        full.dataset.escahCompact = '1'
      }
      // 用文字而非符号：⤢ 这类箭头字形在部分中文字体里缺字，会显示成空白按钮
      full.textContent = '全屏'
      full.title = '放大表格'
    } else if (full.dataset.escahCompact) {
      full.textContent = full.dataset.escahLabel || '表格全屏'
      delete full.dataset.escahCompact
    }
  })
}

/**
 * 页内表格目录：扫描页面内各表格前已有的 strong 标题（如「SSR角色（常驻）」），
 * 给每张表格容器打锚点 id，并在正文开头注入一个 <nav> 目录，点击平滑跳转。
 * 仅用于「标题已经在表格前面」的页面（bedroom-scenes），不额外新增标题。
 */
function buildTableToc(root: HTMLElement): void {
  const scrolls = Array.from(
    root.querySelectorAll('.table-scroll')
  ) as HTMLElement[]
  if (scrolls.length < 2) return // 单表页没必要做目录

  // 沿 previousElementSibling 链（含逐级父级的兄弟）找第一个含非空 strong 的块
  function titleBefore(scroll: HTMLElement): HTMLElement | null {
    let sib = scroll.previousElementSibling as HTMLElement | null
    while (sib) {
      const st = sib.querySelector('strong')
      if (st && st.textContent && st.textContent.trim()) return st
      sib = sib.previousElementSibling as HTMLElement | null
    }
    let p = scroll.parentElement
    while (p) {
      sib = p.previousElementSibling as HTMLElement | null
      while (sib) {
        const st = sib.querySelector('strong')
        if (st && st.textContent && st.textContent.trim()) return st
        sib = sib.previousElementSibling as HTMLElement | null
      }
      p = p.parentElement
    }
    return null
  }

  const items: { id: string; text: string }[] = []
  scrolls.forEach((scroll, i) => {
    const st = titleBefore(scroll)
    const text = st ? st.textContent!.trim() : `表格 ${i + 1}`
    const id = `escah-tbl-toc-${i + 1}`
    scroll.id = id
    items.push({ id, text })
  })

  if (items.length === 0) return
  // 避免重复注入（enhanceTables 可能被多次调用）
  const existing = root.querySelector('.escah-table-toc')
  if (existing) existing.remove()

  const nav = document.createElement('nav')
  nav.className = 'escah-table-toc'
  const title = document.createElement('p')
  title.className = 'escah-table-toc-title'
  title.textContent = '目录'
  nav.appendChild(title)
  const ul = document.createElement('ul')
  for (const it of items) {
    const li = document.createElement('li')
    const a = document.createElement('a')
    a.href = '#' + it.id
    a.textContent = it.text
    li.appendChild(a)
    ul.appendChild(li)
  }
  nav.appendChild(ul)
  // 插入到正文内容的最前面（mirror-content 首个子节点之前）
  root.insertBefore(nav, root.firstChild)
  // 通知右侧 DocOutline 重建大纲（收集本目录的锚点项）。DocOutline 在挂载时
  // 可能早于本函数执行，故用事件解耦，确保表格目录也出现在右侧目录导航里。
  document.dispatchEvent(new Event('escah:table-toc-built'))
}

export function destroyTables(_el: HTMLElement): void {
  closeFullscreen()
  closeAllFilterPops() // 切页时别留下 fixed 定位的筛选下拉
}
