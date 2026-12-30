<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { withBase } from 'vitepress'
import MmGraphSelect from './MmGraphSelect.vue'
import {
  GROUP_ORDER,
  groupColor,
  rowTeams,
  useCharHonData,
  type HonRow,
} from '../charHonShared'

type NodeKind = 'root' | 'group' | 'team' | 'char'
type Orient = 'R' | 'L' | 'D' | 'V'
type LevelMode = 'group' | 'team' | 'hon' | 'form'
type LayoutType = 'LR' | 'LRB' | 'RL' | 'TB'
// 分支样式 5 种（默认第 1 种 round-elbow 圆角折线括号）
type BranchStyle = 'round-elbow' | 'sharp-elbow' | 'curve' | 'brace' | 'angled'
type ThemeName = 'light' | 'dark' | 'green' | 'paper' | 'purple' | 'mono'

interface MMNode {
  id: string
  kind: NodeKind
  label: string
  x: number
  top: number
  w: number
  h: number
  orient: Orient
  color: string
  count: number
  collapsed: boolean
  multiTeam?: boolean
  otherTeams?: string[]
  teamNames?: string[]
  headH?: number
  noteX?: number
  match?: boolean
  row?: HonRow
}

interface RawLink {
  from: MMNode
  to: MMNode
  color: string
}

interface TreeItem {
  m: MMNode
  children: TreeItem[]
}

interface AnchorNode {
  x: number
  top: number
  w: number
  h: number
  orient: Orient
}

const BRANCH_OPTS: { value: BranchStyle; label: string }[] = [
  { value: 'round-elbow', label: '圆角折线' },
  { value: 'sharp-elbow', label: '直角折线' },
  { value: 'curve', label: '圆弧曲线' },
  { value: 'brace', label: '花括号' },
  { value: 'angled', label: '尖角斜线' },
]

const LAYOUT_OPTS: { value: LayoutType; label: string }[] = [
  { value: 'LR', label: '向右展开' },
  { value: 'LRB', label: '左右双侧' },
  { value: 'RL', label: '向左展开' },
  { value: 'TB', label: '向下展开' },
]

const THEME_OPTS: { value: ThemeName; label: string; bg: string; panel: string; card: string; border: string; root: string; text: string }[] = [
  { value: 'light', label: '清新浅色', bg: '#f3f5f9', panel: '#ffffff', card: '#ffffff', border: '#d5deeb', root: '#3f3785', text: '#1f2937' },
  { value: 'dark', label: '暗夜黑', bg: '#14151f', panel: '#1f202d', card: '#252635', border: '#3c3e54', root: '#6b5ce7', text: '#e5e7eb' },
  { value: 'green', label: '护眼绿', bg: '#e6f1e2', panel: '#f3f8ef', card: '#ffffff', border: '#c6dec2', root: '#3d7a56', text: '#21392a' },
  { value: 'paper', label: '暖纸色', bg: '#f4ede1', panel: '#fbf6ec', card: '#fffdf8', border: '#dfd2bc', root: '#7d5b3b', text: '#3b3125' },
  { value: 'purple', label: '紫夜星空', bg: '#1b1830', panel: '#26213f', card: '#2f294d', border: '#4a4175', root: '#7b5ff0', text: '#ece8ff' },
  { value: 'mono', label: '极简黑白', bg: '#ffffff', panel: '#ffffff', card: '#ffffff', border: '#b5b5b5', root: '#222222', text: '#111111' },
]

const rows = useCharHonData()
const tableHref = withBase('/zh/char-hon.html')

const search = ref('')
const activeGroup = ref('')
const levelMode = ref<LevelMode>('group')
// 纯单节点折叠集合：每个节点的收起状态独立保存，普通点击只翻转该节点自己（一层一层点开）
const collapsedIds = ref<Set<string>>(new Set())

const layoutType = ref<LayoutType>('LR')
const branchStyle = ref<BranchStyle>('round-elbow')
const themeName = ref<ThemeName>('light')

// 新版选项带图形预览与 5 种分支形状，升级存储键避免旧配置覆盖默认「第一个分支样式」
const PREF_KEY = 'escah-char-hon-map-personal-v2'
watch([layoutType, branchStyle, themeName], () => {
  try {
    localStorage.setItem(
      PREF_KEY,
      JSON.stringify({
        layoutType: layoutType.value,
        branchStyle: branchStyle.value,
        themeName: themeName.value,
      }),
    )
  } catch { /* ignore */ }
})

const curBranchLabel = computed(() => BRANCH_OPTS.find((o) => o.value === branchStyle.value)?.label || '')
const curLayoutLabel = computed(() => LAYOUT_OPTS.find((o) => o.value === layoutType.value)?.label || '')
const curTheme = computed(() => THEME_OPTS.find((o) => o.value === themeName.value) || THEME_OPTS[0])

const groupId = (g: string) => `g:${g}`
const teamId = (g: string, t: string) => `gt:${g}:${t}`
const charId = (hon: string, t: string, g: string) => `c:${g}:${t}:${hon}`

// 各层级预设对应的「收起集合」（批量按钮用；平时单点不调用）
function buildLevelSet(mode: LevelMode): Set<string> {
  const next = new Set<string>()
  for (const r of rows.value) {
    for (const t of rowTeams(r)) {
      if (mode === 'group' || mode === 'team') next.add(teamId(r.group, t))
      if (mode === 'group' || mode === 'team' || mode === 'hon') next.add(charId(r.hon, t, r.group))
    }
    if (mode === 'group') next.add(groupId(r.group))
  }
  return next
}

function isCollapsed(id: string, _kind?: NodeKind): boolean {
  return collapsedIds.value.has(id)
}

function charHeaderH(_multi: boolean): number {
  return 46 // 所有卡片头部统一高度，多编队说明同行显示不撑高标题栏
}
function charHeight(row: HonRow, collapsed: boolean, multi = false): number {
  const hh = charHeaderH(multi)
  return collapsed ? hh : hh + row.forms.length * 23 + 10
}

// 完整形态文本（不截断）
function fullFormText(f: { ja: string; zh: string; date: string }): string {
  const zh = f.zh && f.zh !== f.ja ? `【${f.zh}】` : ''
  return `${f.ja}${zh}${f.date ? ' ' + f.date : ''}`
}

let measureCtx: CanvasRenderingContext2D | null = null
function measurePx(text: string, font: string): number {
  if (typeof document !== 'undefined') {
    if (!measureCtx) {
      const c = document.createElement('canvas')
      measureCtx = c.getContext('2d')
    }
    if (measureCtx) {
      measureCtx.font = font
      return measureCtx.measureText(text).width
    }
  }
  // SSR 兜底估算：全角按 12、半角按 7
  let w = 0
  for (const ch of text) w += ch.charCodeAt(0) > 255 ? 12 : 7
  return w
}

// 卡片宽度按最长的「本名 / 形态行」实际像素宽度自适应加宽，保证全部内容完整显示
const CHAR_FONT_NAME = '600 14px "Microsoft YaHei", sans-serif'
const CHAR_FONT_NOTE = '11px "Microsoft YaHei", sans-serif'
const CHAR_FONT_FORM = '12px "Microsoft YaHei", sans-serif'

function noteString(list: string[]): string {
  return `（同时属于：${list.join('、')}）`
}
function measuredNameW(hon: string): number {
  return Math.ceil(measurePx(hon, CHAR_FONT_NAME))
}

function charCardWidth(row: HonRow, curTeam: string): number {
  const nameW = measuredNameW(row.hon)
  const others = rowTeams(row).filter((x) => x !== curTeam)
  // 标题单行宽度：左头像偏移 50 + 本名 + 括号说明 + 右侧圆钮留白
  const headNeed = others.length
    ? 50 + nameW + 8 + measurePx(noteString(others), CHAR_FONT_NOTE) + 50
    : 50 + nameW + 50
  let formNeed = 0
  for (const f of row.forms) {
    formNeed = Math.max(formNeed, measurePx(fullFormText(f), CHAR_FONT_FORM) + 56)
  }
  return Math.max(350, Math.ceil(Math.max(headNeed, formNeed)))
}

function isRowMatch(row: HonRow): boolean {
  const q = search.value.trim().toLowerCase()
  if (!q) return true
  if (row.hon.toLowerCase().includes(q)) return true
  if (row.group.toLowerCase().includes(q)) return true
  if (rowTeams(row).some((t) => t.toLowerCase().includes(q))) return true
  return row.forms.some(
    (f) => f.ja.toLowerCase().includes(q) || (f.zh || '').toLowerCase().includes(q),
  )
}

const groupOrderFiltered = computed(() =>
  activeGroup.value ? GROUP_ORDER.filter((g) => g === activeGroup.value) : GROUP_ORDER,
)

const treeGroups = computed<TreeItem[]>(() => {
  const q = search.value.trim()
  const out: TreeItem[] = []
  for (const g of groupOrderFiltered.value) {
    const gRows = rows.value.filter((r) => r.group === g && (!q || isRowMatch(r)))
    if (!gRows.length) continue
    const gc = isCollapsed(groupId(g), 'group')
    const teamMap = new Map<string, TreeItem>()
    const uniqueHons = new Set<string>()
    for (const r of gRows) {
      uniqueHons.add(r.hon)
      const teams = q ? [rowTeams(r)[0]] : rowTeams(r)
      for (const t of teams) {
        let tItem = teamMap.get(t)
        if (!tItem) {
          const tid = teamId(g, t)
          tItem = {
            m: {
              id: tid, kind: 'team', label: t,
              x: 0, top: 0, w: 206, h: 34, orient: 'R',
              color: groupColor(g), count: 0, collapsed: isCollapsed(tid, 'team'),
            },
            children: [],
          }
          teamMap.set(t, tItem)
        }
        const cid = charId(r.hon, t, g)
        const cc = isCollapsed(cid, 'char')
        tItem.m.count += 1
        if (!tItem.m.collapsed && !gc) {
          const allT = rowTeams(r)
          const multi = allT.length > 1
          const others = allT.filter((x) => x !== t)
          tItem.children.push({
            m: {
              id: cid, kind: 'char', label: r.hon,
              x: 0, top: 0, w: charCardWidth(r, t), h: charHeight(r, cc, multi), orient: 'R',
              color: groupColor(g), count: r.forms.length, collapsed: cc,
              multiTeam: multi, otherTeams: others, teamNames: allT,
              headH: charHeaderH(multi), noteX: 50 + measuredNameW(r.hon) + 8,
              match: !!q, row: r,
            },
            children: [],
          })
        }
      }
    }
    out.push({
      m: {
        id: groupId(g), kind: 'group', label: g,
        x: 0, top: 0, w: 224, h: 42, orient: 'R',
        color: groupColor(g), count: uniqueHons.size, collapsed: gc,
      },
      children: gc ? [] : Array.from(teamMap.values()).map((t) => (t.m.collapsed ? { ...t, children: [] } : t)),
    })
  }
  return out
})

const H_STRIDE = [0, 275, 555, 840]
const V_GAP = { group: 18, team: 8, char: 8 }

function depthOfKind(kind: NodeKind): number {
  return kind === 'root' ? 0 : kind === 'group' ? 1 : kind === 'team' ? 2 : 3
}
function childGapOf(kind: NodeKind): number {
  return kind === 'root' || kind === 'group' ? V_GAP.team : V_GAP.char
}
function measureSubtreeH(it: TreeItem): number {
  if (!it.children.length) return it.m.h
  const s = it.children.reduce((acc, c) => acc + measureSubtreeH(c), 0)
  return s + childGapOf(it.m.kind) * (it.children.length - 1)
}
function measureForestH(items: TreeItem[]): number {
  if (!items.length) return 0
  return items.reduce((acc, it) => acc + measureSubtreeH(it), 0) + V_GAP.group * (items.length - 1)
}

function placeH(
  it: TreeItem,
  cursor: number,
  shiftX: number,
  mirror: boolean,
  parent: MMNode | null,
  rawLinks: RawLink[],
  outNodes: MMNode[],
  sideOrient: Orient,
): number {
  const n = it.m
  const depth = depthOfKind(n.kind)
  n.orient = sideOrient
  const kids = it.children
  let bottom = cursor + n.h
  if (kids.length) {
    let sub = cursor
    kids.forEach((cIt, ci) => {
      sub = placeH(cIt, sub, shiftX, mirror, n, rawLinks, outNodes, sideOrient)
      if (ci < kids.length - 1) sub += childGapOf(n.kind)
    })
    bottom = sub
    n.top = (cursor + bottom) / 2 - n.h / 2
  } else {
    n.top = cursor
  }
  const rawX = H_STRIDE[depth]
  n.x = mirror ? shiftX - rawX - n.w : shiftX + rawX
  if (parent) rawLinks.push({ from: parent, to: n, color: parent.color })
  outNodes.push(n)
  return bottom
}

function placeForestH(
  items: TreeItem[],
  startY: number,
  shiftX: number,
  mirror: boolean,
  parent: MMNode,
  rawLinks: RawLink[],
  outNodes: MMNode[],
  sideOrient: Orient,
): number {
  let cur = startY
  items.forEach((it, i) => {
    cur = placeH(it, cur, shiftX, mirror, parent, rawLinks, outNodes, sideOrient)
    if (i < items.length - 1) cur += V_GAP.group
  })
  return cur - (items.length ? V_GAP.group : 0)
}

// ---- 分支连线计算（真实连线与图形预览共用同一函数） ----
// ---- 向下展开（TB）：根在最上居中 → 一级所属横排在其下方 → 所属下方各级再纵向竖挂（├─ 括号连线） ----
const TB_INDENT = 24
const TB_TOP_GAP = 48
const TB_V_GAP = 12

function measureTBW(it: TreeItem, memo: Map<string, number>): number {
  const hit = memo.get(it.m.id)
  if (hit !== undefined) return hit
  const kids = it.m.collapsed ? [] : it.children
  let maxChildW = 0
  for (const c of kids) maxChildW = Math.max(maxChildW, measureTBW(c, memo))
  const w = kids.length ? Math.max(it.m.w, TB_INDENT + maxChildW) : it.m.w
  memo.set(it.m.id, w)
  return w
}

// 返回该节点块占据的底部 y
function placeTBHanging(
  it: TreeItem,
  leftX: number,
  topY: number,
  parent: MMNode | null,
  topLink: boolean, // true = 与父级横向总线连接(orient D)，false = 竖挂括号连接(orient V)
  memo: Map<string, number>,
  rawLinks: RawLink[],
  outNodes: MMNode[],
): number {
  const n = it.m
  n.orient = topLink ? 'D' : 'V'
  n.x = leftX
  n.top = topY
  if (parent) rawLinks.push({ from: parent, to: n, color: parent.color })
  outNodes.push(n)

  const kids = n.collapsed ? [] : it.children
  if (!kids.length) return n.top + n.h
  let cy = n.top + n.h + TB_V_GAP
  let bottom = n.top + n.h
  kids.forEach((cIt, i) => {
    bottom = placeTBHanging(cIt, leftX + TB_INDENT, cy, n, false, memo, rawLinks, outNodes)
    cy = bottom + (i < kids.length - 1 ? TB_V_GAP : 0)
  })
  return bottom
}

function layoutTBTop(groups: TreeItem[], root: MMNode, rawLinks: RawLink[], outNodes: MMNode[]): number {
  const memo = new Map<string, number>()
  let curX = 0
  const rowTop = root.h + 64
  groups.forEach((g, i) => {
    placeTBHanging(g, curX, rowTop, root, true, memo, rawLinks, outNodes)
    curX += measureTBW(g, memo) + (i < groups.length - 1 ? TB_TOP_GAP : 0)
  })
  const forestW = groups.length ? curX - TB_TOP_GAP : 0
  root.x = forestW / 2 - root.w / 2
  root.top = 0
  root.orient = 'D'
  return forestW
}

function edgeAnchors(p: AnchorNode, c: AnchorNode): [number, number, number, number] {
  if (c.orient === 'V') return [p.x + 16, p.top + p.h, c.x, c.top + c.h / 2]
  if (c.orient === 'D') return [p.x + p.w / 2, p.top + p.h, c.x + c.w / 2, c.top]
  if (c.orient === 'L') return [p.x, p.top + p.h / 2, c.x + c.w, c.top + c.h / 2]
  return [p.x + p.w, p.top + p.h / 2, c.x, c.top + c.h / 2]
}

type Pt = [number, number]
function polyRound(pts: Pt[], r: number): string {
  const f = (v: number) => Math.round(v * 10) / 10
  if (!pts.length) return ''
  let d = `M ${f(pts[0][0])} ${f(pts[0][1])}`
  for (let i = 1; i < pts.length - 1; i++) {
    const p0 = pts[i - 1]
    const p1 = pts[i]
    const p2 = pts[i + 1]
    const v1x = p1[0] - p0[0]
    const v1y = p1[1] - p0[1]
    const v2x = p2[0] - p1[0]
    const v2y = p2[1] - p1[1]
    const l1 = Math.hypot(v1x, v1y) || 1
    const l2 = Math.hypot(v2x, v2y) || 1
    const rr = Math.min(r, l1 / 2, l2 / 2)
    const ax = p1[0] - (v1x / l1) * rr
    const ay = p1[1] - (v1y / l1) * rr
    const bx = p1[0] + (v2x / l2) * rr
    const by = p1[1] + (v2y / l2) * rr
    d += ` L ${f(ax)} ${f(ay)} Q ${f(p1[0])} ${f(p1[1])} ${f(bx)} ${f(by)}`
  }
  const last = pts[pts.length - 1]
  return `${d} L ${f(last[0])} ${f(last[1])}`
}

function edgePath(p: AnchorNode, c: AnchorNode, style: BranchStyle): string {
  const [x1, y1, x2, y2] = edgeAnchors(p, c)
  const f = (v: number) => Math.round(v * 10) / 10
  if (c.orient === 'V') {
    // 纵向缩进树的 ├─ 树线：从父卡底部竖线垂到子卡中线，再横向接入子卡左缘
    if (style === 'round-elbow') return polyRound([[x1, y1], [x1, y2], [x2, y2]], 10)
    if (style === 'sharp-elbow') return `M ${f(x1)} ${f(y1)} L ${f(x1)} ${f(y2)} L ${f(x2)} ${f(y2)}`
    if (style === 'curve') return `M ${f(x1)} ${f(y1)} Q ${f(x1)} ${f(y2)} ${f(x2)} ${f(y2)}`
    if (style === 'angled') {
      const sy1 = y1 + Math.max(8, (y2 - y1) * 0.45)
      return `M ${f(x1)} ${f(y1)} L ${f(x1)} ${f(sy1)} L ${f(x2)} ${f(y2)}`
    }
    // brace 花括号：中段轻微内收的柔和大括号弯
    return `M ${f(x1)} ${f(y1)} C ${f(x1)} ${f(y1 + (y2 - y1) * 0.45)}, ${f(x1 - 6)} ${f(y2 - (y2 - y1) * 0.25)}, ${f(x2 - (x2 - x1) * 0.45)} ${f(y2)} L ${f(x2)} ${f(y2)}`
  }
  const my = (y1 + y2) / 2
  const mx = (x1 + x2) / 2
  const sx = c.orient === 'L' ? -1 : 1
  const sy = y2 >= y1 ? 1 : -1

  if (style === 'round-elbow') {
    const pts: Pt[] = c.orient === 'D'
      ? [[x1, y1], [x1, my], [x2, my], [x2, y2]]
      : [[x1, y1], [mx, y1], [mx, y2], [x2, y2]]
    return polyRound(pts, 16)
  }
  if (style === 'sharp-elbow') {
    const pts: Pt[] = c.orient === 'D'
      ? [[x1, y1], [x1, my], [x2, my], [x2, y2]]
      : [[x1, y1], [mx, y1], [mx, y2], [x2, y2]]
    return `M ${f(x1)} ${f(y1)} L ${f(pts[1][0])} ${f(pts[1][1])} L ${f(pts[2][0])} ${f(pts[2][1])} L ${f(x2)} ${f(y2)}`
  }
  if (style === 'curve') {
    if (c.orient === 'D') {
      const k = Math.max(18, Math.abs(y2 - y1) * 0.5)
      return `M ${f(x1)} ${f(y1)} C ${f(x1)} ${f(y1 + k * sy)}, ${f(x2)} ${f(y2 - k * sy)}, ${f(x2)} ${f(y2)}`
    }
    const k = Math.max(22, Math.abs(x2 - x1) * 0.5) * sx
    return `M ${f(x1)} ${f(y1)} C ${f(x1 + k)} ${f(y1)}, ${f(x2 - k)} ${f(y2)}, ${f(x2)} ${f(y2)}`
  }
  if (style === 'brace') {
    // 花括号形：两端直段 + 中间向中线收拢的 S 小折弯
    if (c.orient === 'D') {
      const cy0 = y1 + (y2 - y1) * 0.36
      const cy1 = y1 + (y2 - y1) * 0.64
      return `M ${f(x1)} ${f(y1)} C ${f(x1)} ${f(y1 + (y2 - y1) * 0.2)}, ${f(x1 + (x2 - x1) * 0.12)} ${f(cy0 - 4 * sy)}, ${f(x1 + (x2 - x1) * 0.28)} ${f(cy0)} C ${f(x1 + (x2 - x1) * 0.45)} ${f(my - 8 * sy)}, ${f(x1 + (x2 - x1) * 0.55)} ${f(my + 8 * sy)}, ${f(x2 - (x2 - x1) * 0.28)} ${f(cy1)} C ${f(x2 - (x2 - x1) * 0.12)} ${f(cy1 + 4 * sy)}, ${f(x2)} ${f(y2 - (y2 - y1) * 0.2)}, ${f(x2)} ${f(y2)}`
    }
    const midOff = (y2 - y1) * 0.16
    return `M ${f(x1)} ${f(y1)} C ${f(x1 + (mx - x1) * 0.7)} ${f(y1)}, ${f(mx - sx * 16)} ${f(my - midOff)}, ${f(mx - sx * 4)} ${f(my)} C ${f(mx + sx * 4)} ${f(my)}, ${f(x2 - (x2 - mx) * 0.7)} ${f(y2)}, ${f(x2)} ${f(y2)}`
  }
  // angled 尖角斜线 V 形：短直柄 + 直线斜段
  if (c.orient === 'D') {
    const sy1 = y1 + sy * Math.min(28, Math.abs(y2 - y1) * 0.28)
    return `M ${f(x1)} ${f(y1)} L ${f(x1)} ${f(sy1)} L ${f(x2)} ${f(y2)}`
  }
  const sx1 = x1 + sx * Math.min(36, Math.abs(x2 - x1) * 0.3)
  return `M ${f(x1)} ${f(y1)} L ${f(sx1)} ${f(y1)} L ${f(x2)} ${f(y2)}`
}

// 分支图形预览：用真实 edgePath 画一个分叉到上下两支的示意（与主画布完全一致）
function branchPreviewPaths(style: BranchStyle): [string, string] {
  const parent: AnchorNode = { x: 4, top: 18, w: 8, h: 8, orient: 'R' }
  const c1: AnchorNode = { x: 52, top: 5, w: 8, h: 8, orient: 'R' }
  const c2: AnchorNode = { x: 52, top: 31, w: 8, h: 8, orient: 'R' }
  return [edgePath(parent, c1, style), edgePath(parent, c2, style)]
}

const layout = computed(() => {
  const groups = treeGroups.value
  const allNodes: MMNode[] = []
  const rawLinks: RawLink[] = []
  const root: MMNode = {
    id: 'root', kind: 'root',
    label: `角色本名分类（${rows.value.length} 名）`,
    x: 0, top: 0, w: 205, h: 50,
    orient: layoutType.value === 'TB' ? 'D' : layoutType.value === 'RL' ? 'L' : 'R',
    color: '#3f3785', count: rows.value.length, collapsed: false,
  }

  if (layoutType.value === 'LRB') {
    const leftItems: TreeItem[] = []
    const rightItems: TreeItem[] = []
    let lh = 0
    let rh = 0
    for (const g of groups) {
      const gh = measureSubtreeH(g) + V_GAP.group
      if (lh <= rh) { leftItems.push(g); lh += gh } else { rightItems.push(g); rh += gh }
    }
    placeForestH(rightItems, -measureForestH(rightItems) / 2, 80, false, root, rawLinks, allNodes, 'R')
    placeForestH(leftItems, -measureForestH(leftItems) / 2, -80, true, root, rawLinks, allNodes, 'L')
    root.x = -root.w / 2
    root.top = -root.h / 2
    allNodes.push(root)
  } else if (layoutType.value === 'TB') {
    layoutTBTop(groups, root, rawLinks, allNodes)
    allNodes.push(root)
  } else {
    const mirror = layoutType.value === 'RL'
    root.x = mirror ? -root.w : 0
    const endY = placeForestH(groups, 0, 0, mirror, root, rawLinks, allNodes, mirror ? 'L' : 'R')
    root.top = endY / 2 - root.h / 2
    allNodes.push(root)
  }

  let x0 = Infinity
  let y0 = Infinity
  let x1 = -Infinity
  let y1 = -Infinity
  for (const n of allNodes) {
    x0 = Math.min(x0, n.x)
    y0 = Math.min(y0, n.top)
    x1 = Math.max(x1, n.x + n.w)
    y1 = Math.max(y1, n.top + n.h)
  }
  if (!allNodes.length) { x0 = 0; y0 = 0; x1 = 200; y1 = 80 }

  const style = branchStyle.value
  const links = rawLinks.map((l, i) => ({
    key: `${l.from.id}->${l.to.id}#${i}`,
    pId: l.from.id,
    cId: l.to.id,
    d: edgePath(l.from, l.to, style),
    color: l.color,
  }))

  return {
    nodes: allNodes,
    links,
    bbox: { x: x0, y: y0, w: Math.max(120, x1 - x0), h: Math.max(80, y1 - y0) },
    shownHonSet: new Set(allNodes.filter((n) => n.kind === 'char').map((n) => n.label)),
  }
})

// ---- 渲染态节点与连线（动画过程中逐帧插值更新，连线跟随卡片一起移动） ----
interface InterpBox { x: number; top: number; w: number; h: number; orient: Orient }
const rNodes = ref<MMNode[]>([])
const rLinks = ref<{ key: string; d: string; color: string }[]>([])

const svgRef = ref<SVGSVGElement | null>(null)
const scale = ref(1)
const tx = ref(30)
const ty = ref(30)
const MIN_SCALE = 0.06
const MAX_SCALE = 2.8

interface Cam { tx: number; ty: number; scale: number }

function buildLinksFromPos(pos: Map<string, InterpBox>, links: { key: string; pId: string; cId: string; color: string }[]) {
  return links.map((l) => {
    const a = pos.get(l.pId)
    const b = pos.get(l.cId)
    return { key: l.key, d: a && b ? edgePath(a, b, branchStyle.value) : '', color: l.color }
  })
}

let animRaf = 0
function stopAnim(): void {
  if (animRaf) cancelAnimationFrame(animRaf)
  animRaf = 0
}

function applySceneImmediate(cam: Cam): void {
  stopAnim()
  tx.value = cam.tx
  ty.value = cam.ty
  scale.value = cam.scale
  rNodes.value = layout.value.nodes.map((n) => ({ ...n }))
  const pos = new Map<string, InterpBox>()
  for (const n of layout.value.nodes) pos.set(n.id, { x: n.x, top: n.top, w: n.w, h: n.h, orient: n.orient })
  rLinks.value = buildLinksFromPos(pos, layout.value.links)
}

function animateSceneTo(cam: Cam, duration = 300): void {
  stopAnim()
  const fromNodes = new Map<string, { x: number; top: number; w: number; h: number }>()
  for (const n of rNodes.value) fromNodes.set(n.id, { x: n.x, top: n.top, w: n.w, h: n.h })
  // 连线父节点旧位置：新出现的节点从父节点当前位置长出来
  const parentOf = new Map<string, string>()
  for (const l of layout.value.links) if (!parentOf.has(l.cId)) parentOf.set(l.cId, l.pId)
  const targetNodes = layout.value.nodes.map((n) => ({ ...n }))
  const linksTpl = layout.value.links
  const cam0: Cam = { tx: tx.value, ty: ty.value, scale: scale.value }
  const t0 = performance.now()

  const step = (now: number) => {
    const k = Math.min(1, (now - t0) / duration)
    const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2
    const lerp = (a: number, b: number) => a + (b - a) * e
    const pos = new Map<string, InterpBox>()
    const cur: MMNode[] = targetNodes.map((tn) => {
      let s = fromNodes.get(tn.id)
      if (!s) {
        const pid = parentOf.get(tn.id)
        const ps = pid ? fromNodes.get(pid) || pos.get(pid) : undefined
        s = ps ? { x: ps.x, top: ps.top, w: ps.w, h: Math.min(ps.h, tn.h) } : { x: tn.x, top: tn.top, w: tn.w, h: tn.h }
      }
      const box = {
        x: lerp(s.x, tn.x),
        top: lerp(s.top, tn.top),
        w: lerp(s.w, tn.w),
        h: lerp(s.h, tn.h),
      }
      pos.set(tn.id, { ...box, orient: tn.orient })
      return { ...tn, ...box }
    })
    tx.value = lerp(cam0.tx, cam.tx)
    ty.value = lerp(cam0.ty, cam.ty)
    scale.value = lerp(cam0.scale, cam.scale)
    rNodes.value = cur
    rLinks.value = buildLinksFromPos(pos, linksTpl)
    if (k < 1) animRaf = requestAnimationFrame(step)
    else animRaf = 0
  }
  animRaf = requestAnimationFrame(step)
}

function animateCameraOnly(cam: Cam, duration = 260): void {
  stopAnim()
  const c0: Cam = { tx: tx.value, ty: ty.value, scale: scale.value }
  const t0 = performance.now()
  const step = (now: number) => {
    const k = Math.min(1, (now - t0) / duration)
    const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2
    tx.value = c0.tx + (cam.tx - c0.tx) * e
    ty.value = c0.ty + (cam.ty - c0.ty) * e
    scale.value = c0.scale + (cam.scale - c0.scale) * e
    if (k < 1) animRaf = requestAnimationFrame(step)
    else animRaf = 0
  }
  animRaf = requestAnimationFrame(step)
}

function fitAllCam(): Cam {
  const svg = svgRef.value
  const cur: Cam = { tx: tx.value, ty: ty.value, scale: scale.value }
  if (!svg) return cur
  const rect = svg.getBoundingClientRect()
  if (rect.width < 20 || rect.height < 20) return cur
  const b = layout.value.bbox
  const pad = 36
  const s = Math.max(MIN_SCALE, Math.min(1, Math.min((rect.width - pad * 2) / b.w, (rect.height - pad * 2) / b.h)))
  return {
    scale: Number(s.toFixed(3)),
    tx: Math.round((rect.width - b.w * s) / 2 - b.x * s),
    ty: Math.round(Math.max(16, (rect.height - b.h * s) / 2) - b.y * s),
  }
}

function fitAll(): void {
  animateCameraOnly(fitAllCam())
}

function focusReadableCam(): Cam {
  const svg = svgRef.value
  const cur: Cam = { tx: tx.value, ty: ty.value, scale: scale.value }
  if (!svg) return cur
  const rect = svg.getBoundingClientRect()
  if (rect.width < 20 || rect.height < 20) return cur
  const b = layout.value.bbox
  if (layoutType.value === 'TB') {
    const ts = rect.width < 640 ? 0.65 : 0.85
    const rootNode = layout.value.nodes.find((n) => n.kind === 'root')
    const rcx = rootNode ? rootNode.x + rootNode.w / 2 : b.x + b.w / 2
    return {
      scale: ts,
      tx: Math.round(rect.width / 2 - rcx * ts),
      ty: Math.round(20 - (rootNode ? rootNode.top : b.y) * ts),
    }
  }
  if (rect.width < 640) {
    if (levelMode.value === 'group') {
      // 手机 1 级总览：整棵（根 + 10 个所属）一屏完整居中放下
      const gs = Math.min(1, (rect.width - 32) / b.w, (rect.height - 40) / b.h)
      return { scale: Number(gs.toFixed(3)), tx: Math.round((rect.width - b.w * gs) / 2 - b.x * gs), ty: Math.round((rect.height - b.h * gs) / 2 - b.y * gs) }
    }
    // 其余层级：以第一个所属卡的中心为横向锚点，首屏正中间直接是可点的卡片，不落进空白缝隙
    const gs = layout.value.nodes.filter((n) => n.kind === 'group')
    const anchor = gs[0]
    const cx = anchor ? anchor.x + anchor.w / 2 : b.x + b.w / 2
    const cy = anchor ? anchor.top + anchor.h / 2 : b.y + 200
    const ms = layoutType.value === 'RL' || layoutType.value === 'LRB' ? 0.65 : 0.72
    return { scale: ms, tx: Math.round(rect.width / 2 - cx * ms), ty: Math.round(rect.height * 0.35 - cy * ms) }
  }
  const s = Math.min(1, Math.max(0.3, (rect.width - 56) / b.w))
  let tX = Math.round((rect.width - b.w * s) / 2 - b.x * s)
  let tY: number
  if (b.h * s <= rect.height - 40) {
    tY = Math.round((rect.height - b.h * s) / 2 - b.y * s)
  } else {
    // 树比一屏高时：直接对准根节点本身（根放在视口左上方），四列都在屏内，向下滚动浏览其余分支
    const rootNode = layout.value.nodes.find((n) => n.kind === 'root')
    const rootTop = rootNode ? rootNode.top : b.y
    tY = Math.round(36 - rootTop * s)
    if (rect.width >= 640) tX = Math.round(48 - b.x * s)
  }
  return { scale: Number(s.toFixed(3)), tx: tX, ty: tY }
}

function focusReadable(): void {
  animateCameraOnly(focusReadableCam())
}

// ---- 层级 / 节点点击：统一设置 pendingCamMode，由 layout 单一 watcher 执行一次平滑过渡 ----
let pendingCamMode: 'keep' | 'fitReadable' | 'fitAll' | 'anchor' = 'fitReadable'
let pendingAnchor: { id: string; prevScreenTop: number; wasCollapsed: boolean; kind: NodeKind } | null = null
let sceneReady = false
let animateNext = true

function setLevel(mode: LevelMode): void {
  pendingCamMode = 'fitReadable'
  animateNext = true
  levelMode.value = mode
  collapsedIds.value = buildLevelSet(mode)
}
function collapseAll(): void {
  setLevel('group')
}

function descendantIds(id: string, kind: NodeKind): string[] {
  if (kind === 'char') return [id]
  const out: string[] = [id]
  for (const r of rows.value) {
    for (const t of rowTeams(r)) {
      const gid = groupId(r.group)
      const tid = teamId(r.group, t)
      if ((kind === 'group' && id === gid) || (kind === 'team' && id === tid)) {
        out.push(tid)
        out.push(charId(r.hon, t, r.group))
      }
    }
  }
  return Array.from(new Set(out))
}

// 普通点击/轻点：只展开或收起当前这一层（一个一个点开）。
// 按住 Ctrl / Shift / Alt 点击：可选快捷方式，把这一支整棵展开到最后级或整支收起。
function toggleNode(id: string, kind: NodeKind, wholeBranch = false): void {
  if (movedPx > 8 || kind === 'root') return
  const next = new Set(collapsedIds.value)
  if (wholeBranch) {
    const ids = descendantIds(id, kind)
    if (isCollapsed(id, kind)) ids.forEach((x) => next.delete(x))
    else ids.forEach((x) => next.add(x))
  } else {
    // Set 语义为「已收起 id 集合」：当前收起则移出集合展开下一层，否则加入集合收起本层
    if (isCollapsed(id, kind)) next.delete(id)
    else next.add(id)
  }
  // 保持当前视角平滑过渡，定位仍锁定在被点击的节点上
  const sRect = svgRef.value ? svgRef.value.getBoundingClientRect() : null
  const prevDisp = rNodes.value.find((n) => n.id === id)
  const prevScreenTop = prevDisp && sRect ? sRect.top + ty.value + prevDisp.top * scale.value : 0
  pendingCamMode = 'anchor'
  pendingAnchor = { id, prevScreenTop, wasCollapsed: isCollapsed(id, kind), kind }
  animateNext = true
  collapsedIds.value = next
}

function anchorCamTarget(info: NonNullable<typeof pendingAnchor>): Cam {
  const cam = focusReadableCam()
  const svg = svgRef.value
  const after = layout.value.nodes.find((n) => n.id === info.id)
  if (!svg || !after) return cam
  const sRect = svg.getBoundingClientRect()
  const headerH = after.kind === 'char' ? (after.headH || after.h) : after.h
  const stageH = sRect.height
  const minTop = 24
  const maxTop = Math.max(minTop + 10, Math.min(stageH * 0.42, stageH - headerH * scale.value - 100))
  let targetClientTop = info.prevScreenTop
  if (info.wasCollapsed && info.kind !== 'char') {
    targetClientTop = Math.min(Math.max(minTop, info.prevScreenTop), Math.max(minTop, stageH * 0.28))
  }
  targetClientTop = Math.min(Math.max(targetClientTop, minTop), maxTop)
  const tY = targetClientTop - sRect.top - after.top * scale.value
  let tX = tx.value
  const curLeft = sRect.left + tx.value + after.x * scale.value
  const curRight = curLeft + after.w * scale.value
  // 手机窄屏：钻取式跟随——展开时把新出现的下一级子节点列推进屏幕内（展开本名卡则让整张卡居中），收起时让父卡回到屏内
  if (sRect.width < 640) {
    if (info.kind === 'char') {
      tX = Math.round(sRect.left + (sRect.width - after.w * scale.value) / 2 - after.x * scale.value)
    } else if (info.wasCollapsed) {
      // 取新露出的下一级列的最小世界 x，把该列推入屏幕左缘留白 18px 处
      const nextKind = info.kind === 'group' ? 'team' : 'char'
      const kids = layout.value.nodes.filter((n) => n.kind === nextKind)
      if (kids.length) {
        const colX = Math.min(...kids.map((k) => k.x))
        tX = Math.round(sRect.left + 18 - colX * scale.value)
      }
    } else {
      // 收起：让父卡左缘回到屏幕左侧留白处，父卡内容居中偏左可读
      tX = Math.round(sRect.left + 20 - after.x * scale.value)
    }
    } else if (curLeft < sRect.left + 16 || curRight > sRect.right - 16) {
    tX = Math.round(sRect.left + Math.min(80, sRect.width * 0.12) - after.x * scale.value)
  }
  return { scale: scale.value, tx: tX, ty: tY }
}

function runSceneSync(): void {
  if (!rows.value.length) return // 数据未就绪不消费镜头模式
  let cam: Cam = { tx: tx.value, ty: ty.value, scale: scale.value }
  if (pendingCamMode === 'fitReadable') cam = focusReadableCam()
  else if (pendingCamMode === 'fitAll') cam = fitAllCam()
  else if (pendingCamMode === 'anchor' && pendingAnchor) cam = anchorCamTarget(pendingAnchor)
  pendingCamMode = 'keep'
  pendingAnchor = null

  if (!sceneReady || !animateNext) {
    animateNext = true
    sceneReady = true
    applySceneImmediate(cam)
    return
  }
  animateSceneTo(cam, 300)
}

// 监听逻辑布局对象变化（层级、节点展开、结构、分支样式、数据等），统一在此驱动场景动画
watch(
  () => layout.value,
  () => runSceneSync(),
  { flush: 'post', immediate: true },
)

function zoomAt(mx: number, my: number, factor: number): void {
  stopAnim()
  const next = Math.max(MIN_SCALE, Math.min(MAX_SCALE, scale.value * factor))
  const wx = (mx - tx.value) / scale.value
  const wy = (my - ty.value) / scale.value
  scale.value = Number(next.toFixed(3))
  tx.value = Math.round(mx - wx * scale.value)
  ty.value = Math.round(my - wy * scale.value)
}
function setScaleAtPoint(cx: number, cy: number, targetScale: number): void {
  stopAnim()
  const next = Math.max(MIN_SCALE, Math.min(MAX_SCALE, Math.round(targetScale * 100) / 100))
  const cur = scale.value
  const wx = (cx - tx.value) / cur
  const wy = (cy - ty.value) / cur
  scale.value = next
  tx.value = Math.round(cx - wx * next)
  ty.value = Math.round(cy - wy * next)
}

// 每级固定 10%（整十档位：40% → 50% → 60%…；缩小 40% → 30%…）
function zoomStepAtPoint(cx: number, cy: number, dir: 1 | -1): void {
  const curPct = scale.value * 100
  const targetPct = dir === 1 ? Math.floor(curPct / 10 + 1e-6) * 10 + 10 : Math.ceil(curPct / 10 - 1e-6) * 10 - 10
  setScaleAtPoint(cx, cy, targetPct / 100)
}

function resetZoom(): void {
  const svg = svgRef.value
  if (!svg) return
  const r = svg.getBoundingClientRect()
  setScaleAtPoint(r.width / 2, r.height / 2, 1)
}

function zoomStepCenter(dir: 1 | -1): void {
  const svg = svgRef.value
  if (!svg) return
  const r = svg.getBoundingClientRect()
  zoomStepAtPoint(r.width / 2, r.height / 2, dir)
}

function onWheel(e: WheelEvent): void {
  const svg = svgRef.value
  if (!svg) return
  stopAnim()
  if (e.ctrlKey || e.metaKey) {
    const r = svg.getBoundingClientRect()
    zoomStepAtPoint(e.clientX - r.left, e.clientY - r.top, e.deltaY < 0 ? 1 : -1)
    return
  }
  if (e.shiftKey) tx.value -= e.deltaX || e.deltaY
  else {
    ty.value -= e.deltaY
    if (e.deltaX) tx.value -= e.deltaX
  }
}

// 多指指针追踪：不调用 setPointerCapture（捕获会把 click 目标改到 svg 导致节点点击失效）
const pointers = new Map<number, { x: number; y: number }>()
const dragging = ref(false)
let startX = 0
let startY = 0
let movedPx = 0
let pinchBase: { dist: number; mx: number; my: number } | null = null

function pinchMetrics(): { dist: number; mx: number; my: number } | null {
  const arr = Array.from(pointers.values())
  if (arr.length < 2) return null
  const a = arr[0]
  const b = arr[1]
  return { dist: Math.hypot(a.x - b.x, a.y - b.y), mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2 }
}

function onPointerDown(e: PointerEvent): void {
  if (e.pointerType === 'mouse' && e.button !== 0 && e.button !== 1) return
  stopAnim()
  if (pointers.size === 0) {
    startX = e.clientX
    startY = e.clientY
    movedPx = 0
  }
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY })
  if (pointers.size >= 2) {
    movedPx = 999 // 多指手势后不触发节点点击
    pinchBase = pinchMetrics()
    dragging.value = true
  }
}

function onWinPointerMove(e: PointerEvent): void {
  if (!pointers.has(e.pointerId)) return
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY })
  if (pointers.size === 1) {
    movedPx = Math.max(movedPx, Math.hypot(e.clientX - startX, e.clientY - startY))
    if (movedPx > 5) {
      dragging.value = true
      const dx = e.clientX - startX
      const dy = e.clientY - startY
      tx.value += dx - (lastAppliedDX || 0)
      ty.value += dy - (lastAppliedDY || 0)
      lastAppliedDX = dx
      lastAppliedDY = dy
    }
  } else if (pointers.size >= 2) {
    const cur = pinchMetrics()
    if (cur && pinchBase && pinchBase.dist > 4) {
      const svg = svgRef.value
      if (svg) {
        const r = svg.getBoundingClientRect()
        // 双指以中点为新中心缩放，并随中点移动平移
        zoomAt(cur.mx - r.left, cur.my - r.top, cur.dist / pinchBase.dist)
        tx.value += cur.mx - pinchBase.mx
        ty.value += cur.my - pinchBase.my
      }
    }
    pinchBase = cur
  }
}

let lastAppliedDX = 0
let lastAppliedDY = 0

function onWinPointerUp(e: PointerEvent): void {
  if (!pointers.has(e.pointerId)) return
  pointers.delete(e.pointerId)
  if (pointers.size === 0) {
    dragging.value = false
    pinchBase = null
    lastAppliedDX = 0
    lastAppliedDY = 0
    window.setTimeout(() => { movedPx = 0 }, 0)
  } else if (pointers.size === 1) {
    pinchBase = null
    const rest = Array.from(pointers.values())[0]
    startX = rest.x
    startY = rest.y
    lastAppliedDX = 0
    lastAppliedDY = 0
    movedPx = 999 // 捏合刚结束时剩余手指移动只平移画布，不误触卡片点击
  }
}

// ---- 快捷键 ----
const searchInputRef = ref<HTMLInputElement | null>(null)
function onKeydown(e: KeyboardEvent): void {
  const tag = (e.target as HTMLElement)?.tagName
  if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') {
    if (e.key === 'Escape') (e.target as HTMLElement).blur()
    return
  }
  if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomStepCenter(1) }
  else if (e.key === '-' || e.key === '_') { e.preventDefault(); zoomStepCenter(-1) }
  else if (e.key === '0') { e.preventDefault(); fitAll() }
  else if (e.key === 'ArrowUp') { e.preventDefault(); ty.value += 60 }
  else if (e.key === 'ArrowDown') { e.preventDefault(); ty.value -= 60 }
  else if (e.key === 'ArrowLeft') { e.preventDefault(); tx.value += 60 }
  else if (e.key === 'ArrowRight') { e.preventDefault(); tx.value -= 60 }
  else if (e.key === '/') { e.preventDefault(); searchInputRef.value?.focus() }
}

function otherTeamNoteText(list: string[]): string {
  return `（同时属于：${list.join('、')}）`
}

// 非节点点击的变化统一只设置镜头意图，由 layout 的 post-watcher 用最新计算后的 layout 执行过渡
watch(layoutType, () => { pendingCamMode = 'fitReadable'; animateNext = true })
watch(activeGroup, (g) => {
  pendingCamMode = 'fitReadable'
  animateNext = true
  if (g) {
    levelMode.value = 'hon'
    collapsedIds.value = buildLevelSet('hon')
  }
})

watch(search, (q) => {
  pendingCamMode = 'fitReadable'
  animateNext = true
  levelMode.value = 'hon'
  // 有搜索词时展开到本名卡一级（形态收起待点）；清空搜索也回到 3 级总览
  collapsedIds.value = buildLevelSet('hon')
  void q
})

let levelSetInited = false
watch(
  () => rows.value.length,
  (n) => {
    if (n > 0 && (!levelSetInited || !sceneReady)) {
      levelSetInited = true
      collapsedIds.value = buildLevelSet(levelMode.value)
      pendingCamMode = 'fitReadable'
      animateNext = false
    }
  },
  { immediate: true },
)

onMounted(() => {
  try {
    const raw = localStorage.getItem(PREF_KEY)
    if (raw) {
      const p = JSON.parse(raw)
      if (LAYOUT_OPTS.some((o) => o.value === p.layoutType)) layoutType.value = p.layoutType
      if (BRANCH_OPTS.some((o) => o.value === p.branchStyle)) branchStyle.value = p.branchStyle
      if (THEME_OPTS.some((o) => o.value === p.themeName)) themeName.value = p.themeName
    }
  } catch { /* ignore */ }
  // 展开层级每次进入/刷新固定从 1 级开始（不从 localStorage 恢复）；折叠集合交给 rows 非空 watcher 构建
  levelMode.value = 'group'
  pendingCamMode = 'fitReadable'
  animateNext = false

  window.addEventListener('keydown', onKeydown)
  window.addEventListener('pointermove', onWinPointerMove)
  window.addEventListener('pointerup', onWinPointerUp)
  window.addEventListener('pointercancel', onWinPointerUp)
  nextTick(() => { if (!sceneReady) runSceneSync() })
})
onUnmounted(() => {
  stopAnim()
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('pointermove', onWinPointerMove)
  window.removeEventListener('pointerup', onWinPointerUp)
  window.removeEventListener('pointercancel', onWinPointerUp)
})
</script>

<template>
  <div class="char-hon-map-page" :data-mm-theme="themeName">
    <header class="mm-toolbar">
      <div class="mm-head-left">
        <div class="mm-brand">
          <span class="mm-logo">导图</span>
          <strong>角色本名分类思维导图</strong>
        </div>
        <a class="mm-back" :href="tableHref"><span class="mm-back-full">← 返回表格</span><span class="mm-back-short">← 返回</span></a>
      </div>
      <div class="mm-search-wrap">
        <input
          ref="searchInputRef"
          v-model="search"
          type="search"
          class="mm-search"
          placeholder="搜索本名 / 形态 / 编队 / 所属"
        />
        <span v-if="search.trim()" class="mm-match-badge">匹配 {{ layout.shownHonSet.size }} 名</span>
      </div>
      <div class="mm-personal-group">
          <label class="mm-field mm-native-select">
            <span>所属</span>
            <select v-model="activeGroup" class="mm-select">
              <option value="">全部所属</option>
              <option v-for="g in GROUP_ORDER" :key="g" :value="g">{{ g }}</option>
            </select>
          </label>

          <!-- 分支形状图形选择 -->
          <MmGraphSelect
            label="分支"
            :model-value="branchStyle"
            :options="BRANCH_OPTS"
            title="个性化分支形状"
            @update:model-value="branchStyle = $event as BranchStyle"
          >
            <template #trigger>
              <span class="mm-trig-branch">
                <svg viewBox="0 0 64 40" width="28" height="18" aria-hidden="true">
                  <path :d="branchPreviewPaths(branchStyle)[0]" fill="none" stroke="currentColor" stroke-width="2.4" />
                  <path :d="branchPreviewPaths(branchStyle)[1]" fill="none" stroke="currentColor" stroke-width="2.4" />
                </svg>
                <span class="mm-trig-txt">{{ curBranchLabel }}</span>
              </span>
            </template>
            <template #option="{ option }">
              <svg viewBox="0 0 64 40" width="48" height="32" aria-hidden="true" class="mm-opt-svg">
                <path :d="branchPreviewPaths(option.value as BranchStyle)[0]" fill="none" stroke="currentColor" stroke-width="2.2" />
                <path :d="branchPreviewPaths(option.value as BranchStyle)[1]" fill="none" stroke="currentColor" stroke-width="2.2" />
                <circle cx="6" cy="22" r="3" fill="currentColor" />
                <circle cx="56" cy="9" r="3" fill="currentColor" />
                <circle cx="56" cy="35" r="3" fill="currentColor" />
              </svg>
              <span>{{ option.label }}</span>
            </template>
          </MmGraphSelect>

          <!-- 结构图形选择 -->
          <MmGraphSelect
            label="结构"
            :model-value="layoutType"
            :options="LAYOUT_OPTS"
            title="个性化结构图"
            @update:model-value="layoutType = $event as LayoutType"
          >
            <template #trigger>
              <svg viewBox="0 0 28 18" width="22" height="14" class="mm-mini-struct" aria-hidden="true">
                <template v-if="layoutType === 'LR'">
                  <rect x="1" y="6" width="5" height="6" rx="1" /><path d="M6 9 H10 M10 4 H24 M10 9 H24 M10 14 H24" fill="none" stroke="currentColor" stroke-width="1.5" />
                </template>
                <template v-else-if="layoutType === 'LRB'">
                  <rect x="11" y="6" width="6" height="6" rx="1" /><path d="M11 9 H4 M17 9 H24 M6 4 V14 M22 4 V14" fill="none" stroke="currentColor" stroke-width="1.4" />
                </template>
                <template v-else-if="layoutType === 'RL'">
                  <rect x="22" y="6" width="5" height="6" rx="1" /><path d="M22 9 H18 M18 4 H4 M18 9 H4 M18 14 H4" fill="none" stroke="currentColor" stroke-width="1.5" />
                </template>
                <template v-else>
                  <rect x="11" y="1" width="6" height="4" rx="1" /><path d="M14 5 V9 M4 9 H24 M4 9 V16 M12 9 V16 M20 9 V16" fill="none" stroke="currentColor" stroke-width="1.4" />
                </template>
              </svg>
              <span class="mm-trig-txt">{{ curLayoutLabel }}</span>
            </template>
            <template #option="{ option }">
              <svg viewBox="0 0 64 40" width="50" height="32" aria-hidden="true" class="mm-opt-svg mm-struct-preview">
                <template v-if="option.value === 'LR'">
                  <rect x="2" y="15" width="12" height="10" rx="2" class="st-root" />
                  <rect x="42" y="3" width="18" height="8" rx="2" class="st-node" />
                  <rect x="42" y="16" width="18" height="8" rx="2" class="st-node" />
                  <rect x="42" y="29" width="18" height="8" rx="2" class="st-node" />
                  <path d="M14 20 H24 V7 H42 M24 20 H42 M24 20 V33 H42" fill="none" stroke="currentColor" stroke-width="1.5" />
                </template>
                <template v-else-if="option.value === 'LRB'">
                  <rect x="25" y="15" width="14" height="10" rx="2" class="st-root" />
                  <rect x="1" y="6" width="14" height="9" rx="2" class="st-node" />
                  <rect x="1" y="25" width="14" height="9" rx="2" class="st-node" />
                  <rect x="49" y="6" width="14" height="9" rx="2" class="st-node" />
                  <rect x="49" y="25" width="14" height="9" rx="2" class="st-node" />
                  <path d="M25 20 H19 V10 H15 M19 20 V29 H15 M39 20 H45 V10 H49 M45 20 V29 H49" fill="none" stroke="currentColor" stroke-width="1.5" />
                </template>
                <template v-else-if="option.value === 'RL'">
                  <rect x="50" y="15" width="12" height="10" rx="2" class="st-root" />
                  <rect x="4" y="3" width="18" height="8" rx="2" class="st-node" />
                  <rect x="4" y="16" width="18" height="8" rx="2" class="st-node" />
                  <rect x="4" y="29" width="18" height="8" rx="2" class="st-node" />
                  <path d="M50 20 H40 V7 H22 M40 20 H22 M40 20 V33 H22" fill="none" stroke="currentColor" stroke-width="1.5" />
                </template>
                <template v-else>
                  <rect x="25" y="1" width="14" height="8" rx="2" class="st-root" />
                  <rect x="2" y="28" width="16" height="10" rx="2" class="st-node" />
                  <rect x="24" y="28" width="16" height="10" rx="2" class="st-node" />
                  <rect x="46" y="28" width="16" height="10" rx="2" class="st-node" />
                  <path d="M32 9 V18 H10 V28 M32 18 V28 M32 18 H54 V28" fill="none" stroke="currentColor" stroke-width="1.5" />
                </template>
              </svg>
              <span>{{ option.label }}</span>
            </template>
          </MmGraphSelect>

          <!-- 主题图形预览选择 -->
          <MmGraphSelect
            label="主题"
            :model-value="themeName"
            :options="THEME_OPTS"
            title="个性化主题"
            @update:model-value="themeName = $event as ThemeName"
          >
            <template #trigger>
              <span
                class="mm-th-mini"
                :style="{ background: curTheme.bg, borderColor: curTheme.border }"
              ><i :style="{ background: curTheme.root }"></i><i :style="{ background: curTheme.card, borderColor: curTheme.border }"></i></span>
              <span class="mm-trig-txt">{{ curTheme.label }}</span>
            </template>
            <template #option="{ option }">
              <span class="mm-th-card-prev" :style="{ background: option.bg as string, borderColor: option.border as string }">
                <span class="mm-th-prev-line" :style="{ background: option.root as string }"></span>
                <span class="mm-th-prev-row">
                  <i :style="{ background: option.root as string }"></i>
                  <i :style="{ background: option.card as string, borderColor: option.border as string }"></i>
                </span>
              </span>
              <span>{{ option.label }}</span>
            </template>
          </MmGraphSelect>
      </div>
    </header>

    <div class="mm-stage">
      <!-- 页面操作菜单：悬浮在思维导图面板右下角 -->
      <div class="mm-float-panel">
        <div class="mm-level-group">
          <button type="button" class="mm-btn-collapse-all" title="全部收起（回到 1 级所属总览）" @click="collapseAll">全部收起</button>
          <span class="mm-level-title">展开到</span>
          <button type="button" :class="{ on: levelMode === 'group' }" title="展开到 1 级：所属" @click="setLevel('group')">1级</button>
          <button type="button" :class="{ on: levelMode === 'team' }" title="展开到 2 级：编队" @click="setLevel('team')">2级</button>
          <button type="button" :class="{ on: levelMode === 'hon' }" title="展开到 3 级：本名" @click="setLevel('hon')">3级</button>
          <button type="button" :class="{ on: levelMode === 'form' }" title="展开到 4 级（最后级）：变身形态" @click="setLevel('form')">4级</button>
        </div>
        <div class="mm-zoom-btns">
          <button type="button" title="缩小 10%（快捷键 -）" @click="zoomStepCenter(-1)">−</button>
          <button type="button" class="mm-zoom-val" title="恢复 100% 原大" @click="resetZoom">{{ Math.round(scale * 100) }}%</button>
          <button type="button" title="放大 10%（快捷键 +）" @click="zoomStepCenter(1)">＋</button>
          <button type="button" class="mm-fit" title="对齐到可读视图" @click="focusReadable">可读视图</button>
          <button type="button" class="mm-fit" title="整棵树缩略显示（快捷键 0）" @click="fitAll">全览</button>
        </div>
        <div class="mm-float-hint">点击逐层展开 · Ctrl/Shift+点展开整支</div>
      </div>
      <svg
        ref="svgRef"
        class="mm-svg"
        :class="{ dragging }"
        @wheel.prevent="onWheel"
        @pointerdown="onPointerDown"
      >
        <g :transform="`translate(${tx}, ${ty}) scale(${scale})`">
          <path
            v-for="l in rLinks"
            :key="l.key"
            :d="l.d"
            fill="none"
            :stroke="l.color"
            stroke-width="1.8"
            stroke-opacity="0.45"
            stroke-linejoin="round"
            stroke-linecap="round"
          />

          <g
            v-for="n in rNodes"
            :key="n.id"
            :transform="`translate(${n.x}, ${n.top})`"
            class="mm-node"
            :class="[`mm-kind-${n.kind}`, { 'is-clickable': n.kind !== 'root' }]"
            @click="n.kind !== 'root' && n.kind !== 'char' && toggleNode(n.id, n.kind, $event.ctrlKey || $event.metaKey || $event.shiftKey)"
          >
            <template v-if="n.kind === 'root'">
              <rect :width="n.w" :height="n.h" rx="12" class="mm-root-box" />
              <text :x="n.w / 2" :y="n.h / 2 + 5" text-anchor="middle" class="mm-root-text">{{ n.label }}</text>
            </template>

            <template v-else-if="n.kind === 'group'">
              <rect :width="n.w" :height="n.h" rx="10" :fill="n.color" class="mm-group-box" />
              <text x="14" :y="n.h / 2 + 5" class="mm-group-text">{{ n.label }}</text>
              <rect :x="n.w - 58" y="9" width="48" height="24" rx="12" fill="rgba(255,255,255,0.24)" />
              <text :x="n.w - 34" :y="n.h / 2 + 4.5" text-anchor="middle" class="mm-group-badge">{{ n.count }}名</text>
              <g
                class="mm-toggle"
                :transform="`translate(${n.orient === 'L' ? 0 : n.w}, ${n.h / 2})`"
                @click.stop="toggleNode(n.id, n.kind, $event.ctrlKey || $event.metaKey || $event.shiftKey)"
              >
                <title>{{ n.collapsed ? '展开下一级（Ctrl/Shift+点击展开整支到最后级）' : '收起本层（Ctrl/Shift+点击收起整支）' }}</title>
                <circle r="11" />
                <text y="4" text-anchor="middle">{{ n.collapsed ? '+' : '−' }}</text>
              </g>
            </template>

            <template v-else-if="n.kind === 'team'">
              <rect :width="n.w" :height="n.h" rx="8" class="mm-team-box" />
              <rect :x="n.orient === 'L' ? n.w - 5 : 0" width="5" :height="n.h" rx="2" :fill="n.color" />
              <text x="13" :y="n.h / 2 + 5" class="mm-team-text">{{ n.label }}</text>
              <text :x="n.w - 30" :y="n.h / 2 + 4.5" text-anchor="middle" class="mm-team-count">{{ n.count }}</text>
              <g
                class="mm-toggle"
                :transform="`translate(${n.orient === 'L' ? 0 : n.w}, ${n.h / 2})`"
                @click.stop="toggleNode(n.id, n.kind, $event.ctrlKey || $event.metaKey || $event.shiftKey)"
              >
                <title>{{ n.collapsed ? '展开下一级（Ctrl/Shift+点击展开整支到最后级）' : '收起本层（Ctrl/Shift+点击收起整支）' }}</title>
                <circle r="10" />
                <text y="3.5" text-anchor="middle">{{ n.collapsed ? '+' : '−' }}</text>
              </g>
            </template>

            <template v-else>
              <rect
                :width="n.w"
                :height="n.h"
                rx="9"
                class="mm-char-box"
                :class="{ 'is-expanded': !n.collapsed }"
                :stroke="n.match ? n.color : undefined"
              />
              <!-- 头部整行只负责展开/收起 -->
              <g
                class="mm-card-head is-clickable"
                @click="toggleNode(n.id, n.kind, $event.ctrlKey || $event.metaKey || $event.shiftKey)"
              >
                <rect x="0" y="0" :width="n.w" :height="n.headH || 46" fill="transparent" />
                <rect x="0" y="0" width="5" :height="n.headH || 46" rx="2" :fill="n.color" />
                <image
                  :href="withBase('/' + (n.row?.avatar || ''))"
                  x="11"
                  :y="((n.headH || 46) - 32) / 2"
                  width="32"
                  height="32"
                  preserveAspectRatio="xMidYMid slice"
                />
                <text x="50" :y="(n.headH || 46) / 2 + 5" class="mm-char-name">{{ n.label }}</text>
                <text v-if="n.multiTeam && n.otherTeams && n.otherTeams.length" :x="n.noteX || 220" :y="(n.headH || 46) / 2 + 5" class="mm-team-note">
                  <title>该角色同时属于：{{ n.otherTeams.join('、') }}</title>
                  {{ otherTeamNoteText(n.otherTeams) }}
                </text>
                <g
                  v-if="n.row && n.row.forms.length"
                  class="mm-toggle"
                  :transform="`translate(${n.w - 20}, ${(n.headH || 46) / 2})`"
                  @click.stop="toggleNode(n.id, n.kind, $event.ctrlKey || $event.metaKey || $event.shiftKey)"
                >
                  <title>{{ n.collapsed ? '展开变身形态' : '收起变身形态' }}</title>
                  <circle r="11" />
                  <text y="4" text-anchor="middle">{{ n.collapsed ? '+' : '−' }}</text>
                </g>
              </g>

              <!-- 形态行不带节点 click 也不 stopPropagation，事件自然冒泡给 document 上的 CharHoverModal -->
              <template v-if="!n.collapsed && n.row">
                <line x1="10" :x2="n.w - 10" :y1="n.headH || 46" :y2="n.headH || 46" class="mm-char-div" />
                <g
                  v-for="(f, fi) in n.row.forms"
                  :key="f.ja"
                  class="mm-form-row"
                  :data-char="f.ja"
                  :transform="`translate(10, ${(n.headH || 46) + 4 + fi * 23})`"
                >
                  <title>{{ f.ja }}{{ f.zh && f.zh !== f.ja ? '【' + f.zh + '】' : '' }} {{ f.date }}（点击查看角色浮窗）</title>
                  <rect :width="n.w - 20" height="21" rx="4" :fill="f.first ? '#fff3d1' : 'transparent'" />
                  <text x="4" y="15" class="mm-form-text">{{ fullFormText(f) }}</text>
                </g>
              </template>
            </template>
          </g>
        </g>
      </svg>

      <div v-if="rows.length > 0 && rNodes.length <= 1 && (search.trim().length > 0 || activeGroup.length > 0)" class="mm-empty">
        没有匹配的角色，换个关键词或选择「全部所属」试试。
      </div>
    </div>
  </div>
</template>

<style>
body:has(.char-hon-map-page) .VPNav,
body:has(.char-hon-map-page) .VPFooter,
body:has(.char-hon-map-page) .escah-site-footer,
body:has(.char-hon-map-page) .VPLocalNav,
body:has(.char-hon-map-page) .escah-sitemenu-btn {
  display: none !important;
}
body:has(.char-hon-map-page) .VPContent,
body:has(.char-hon-map-page) .VPHome,
body:has(.char-hon-map-page) main {
  padding-top: 0 !important;
  margin-top: 0 !important;
  min-height: 0 !important;
}
.VPContent:has(.char-hon-map-page) {
  padding-left: 0 !important;
  padding-right: 0 !important;
}
.vp-doc:has(.char-hon-map-page) {
  max-width: none !important;
  width: 100% !important;
  padding: 0 !important;
  margin: 0 !important;
}
.VPHome:has(.char-hon-map-page),
main:has(.char-hon-map-page) {
  padding: 0 !important;
  margin: 0 !important;
  max-width: none !important;
}

.char-hon-map-page {
  --mm-bg: #f3f5f9;
  --mm-panel: #ffffff;
  --mm-text: #1f2937;
  --mm-muted: #64748b;
  --mm-border: #dbe2ec;
  --mm-card-bg: #ffffff;
  --mm-card-border: #d5deeb;
  --mm-dot: rgba(100, 116, 139, 0.16);
  --mm-root-bg: #3f3785;
  height: 100vh;
  height: 100dvh;
  min-height: 480px;
  display: flex;
  flex-direction: column;
  background: var(--mm-bg);
  color: var(--mm-text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC", "Microsoft YaHei", sans-serif;
  overflow: hidden;
  position: relative;
}
.char-hon-map-page[data-mm-theme="dark"] {
  --mm-bg: #14151f; --mm-panel: #1f202d; --mm-text: #e5e7eb; --mm-muted: #9ca3af;
  --mm-border: #333549; --mm-card-bg: #252635; --mm-card-border: #3c3e54;
  --mm-dot: rgba(255, 255, 255, 0.06); --mm-root-bg: #6b5ce7;
}
.char-hon-map-page[data-mm-theme="green"] {
  --mm-bg: #e6f1e2; --mm-panel: #f3f8ef; --mm-text: #21392a; --mm-muted: #5b7864;
  --mm-border: #c5dcc0; --mm-card-bg: #ffffff; --mm-card-border: #c6dec2;
  --mm-dot: rgba(62, 110, 74, 0.16); --mm-root-bg: #3d7a56;
}
.char-hon-map-page[data-mm-theme="paper"] {
  --mm-bg: #f4ede1; --mm-panel: #fbf6ec; --mm-text: #3b3125; --mm-muted: #7b6b55;
  --mm-border: #e0d3bd; --mm-card-bg: #fffdf8; --mm-card-border: #dfd2bc;
  --mm-dot: rgba(130, 100, 60, 0.14); --mm-root-bg: #7d5b3b;
}
.char-hon-map-page[data-mm-theme="purple"] {
  --mm-bg: #1b1830; --mm-panel: #26213f; --mm-text: #ece8ff; --mm-muted: #ada4d6;
  --mm-border: #3d3663; --mm-card-bg: #2f294d; --mm-card-border: #4a4175;
  --mm-dot: rgba(180, 155, 255, 0.14); --mm-root-bg: #7b5ff0;
}
.char-hon-map-page[data-mm-theme="mono"] {
  --mm-bg: #ffffff; --mm-panel: #ffffff; --mm-text: #111111; --mm-muted: #555555;
  --mm-border: #cfcfcf; --mm-card-bg: #ffffff; --mm-card-border: #b5b5b5;
  --mm-dot: #ececec; --mm-root-bg: #222222;
}

.mm-toolbar {
  flex: 0 0 auto;
  background: var(--mm-panel);
  border-bottom: 1px solid var(--mm-border);
  padding: 7px 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  z-index: 5;
}
.mm-bar-main { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.mm-brand { display: flex; align-items: center; gap: 8px; font-size: 14px; }
.mm-logo {
  display: inline-block; padding: 3px 7px; border-radius: 6px; font-size: 11px;
  color: #fff; background: linear-gradient(135deg, #5a4bd6, #7d6bf0);
}
.mm-back-short { display: none; }
.mm-back { font-size: 12px; display: inline-flex; align-items: center; font-weight: 400; color: #7b6ef0; text-decoration: none; white-space: nowrap; }
.mm-back:hover { text-decoration: underline; }
.mm-search-wrap { display: flex; align-items: center; gap: 8px; flex: 0 1 260px; min-width: 150px; }
.mm-search {
  width: 100%; padding: 5px 10px; font-size: 13px; border: 1px solid var(--mm-border);
  border-radius: 8px; background: var(--mm-bg); color: var(--mm-text); outline: none;
}
.mm-search:focus { border-color: #5a4bd6; }
.mm-match-badge { flex: 0 0 auto; font-size: 12px; color: #7b6ef0; white-space: nowrap; }

.mm-level-group { display: flex; align-items: center; gap: 4px; margin-left: auto; flex-wrap: wrap; }
.mm-level-group button {
  font-size: 13px; font-weight: 400; min-height: 32px; padding: 4px 9px;
  border: 1px solid var(--mm-border); border-radius: 7px;
  background: var(--mm-panel); color: var(--mm-text); cursor: pointer;
  touch-action: manipulation;
}
.mm-level-group button:hover { border-color: #8b7ff0; }
.mm-level-group button.on { background: rgba(90, 75, 214, 0.14); border-color: #5a4bd6; color: #7b6ef0; font-weight: 600; }
.mm-level-group .mm-btn-collapse-all { border-style: dashed; margin-right: 4px; }
.mm-level-title { font-size: 12px; color: var(--mm-muted); }

.mm-bar-sub { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.mm-personal-group { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mm-field { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--mm-muted); }
.mm-select {
  font-size: 13px; min-height: 34px; padding: 3px 8px; border: 1px solid var(--mm-border); border-radius: 8px;
  background: var(--mm-panel); color: var(--mm-text); cursor: pointer; outline: none;
}

.mm-trig-branch { display: inline-flex; align-items: center; gap: 4px; }
.mm-mini-struct rect { fill: currentColor; }
.mm-opt-svg { color: var(--mm-text); }
.mm-struct-preview .st-root { fill: #5a4bd6; }
.mm-struct-preview .st-node { fill: #c7d2fe; }
.mm-struct-preview text { fill: currentColor; }

.mm-th-mini {
  display: inline-flex; flex-direction: column; justify-content: space-between;
  width: 24px; height: 18px; padding: 2px; border: 1px solid; border-radius: 4px;
}
.mm-th-mini i { display: block; height: 5px; border-radius: 1px; border: 1px solid transparent; }
.mm-th-mini i:last-child { width: 14px; margin-left: 6px; }

.mm-th-card-prev {
  display: flex; flex-direction: column; gap: 4px; justify-content: center;
  width: 100%; height: 34px; padding: 4px 6px; border: 1px solid; border-radius: 6px;
}
.mm-th-prev-line { display: block; width: 40%; height: 4px; border-radius: 2px; }
.mm-th-prev-row { display: flex; align-items: center; gap: 3px; }
.mm-th-prev-row i { display: block; height: 8px; width: 16px; border-radius: 2px; }
.mm-th-prev-row i:last-child { width: 34px; border: 1px solid; }

.mm-zoom-btns { display: flex; align-items: center; gap: 5px; }
.mm-hint { font-size: 12px; color: var(--mm-muted); margin-right: 4px; white-space: nowrap; }
.mm-zoom-btns button {
  font-size: 13px; font-weight: 400; min-height: 34px; padding: 3px 9px;
  border: 1px solid var(--mm-border); border-radius: 7px;
  background: var(--mm-panel); color: var(--mm-text); cursor: pointer;
  touch-action: manipulation;
}
.mm-zoom-btns button:hover { border-color: #8b7ff0; }
.mm-zoom-btns .mm-zoom-val { min-width: 52px; text-align: center; }
.mm-zoom-btns .mm-fit { font-size: 12px; }

/* 标题栏固定单行，不换行增高 */
.mm-toolbar {
  flex: 0 0 50px !important;
  height: 50px;
  flex-direction: row !important;
  align-items: center;
  flex-wrap: nowrap !important;
  padding: 5px 12px !important;
  gap: 10px !important;
  overflow-x: auto;
  scrollbar-width: thin;
}
.mm-head-left { display: flex; align-items: center; flex: 0 0 auto; gap: 12px; }
.mm-toolbar .mm-search-wrap { flex: 0 1 260px; min-width: 140px; }
.mm-personal-group {
  margin-left: auto;
  display: flex;
  align-items: center;
  flex-wrap: nowrap !important;
  gap: 8px;
  flex: 0 0 auto;
  overflow-x: visible !important;
}
/* 右下角悬浮操作面板 */
.mm-float-panel {
  position: absolute;
  right: 16px;
  bottom: 16px;
  z-index: 12;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid var(--mm-border);
  border-radius: 12px;
  background: var(--mm-panel);
  color: var(--mm-text);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.14);
}
.mm-float-panel .mm-level-group {
  margin-left: 0;
  justify-content: flex-end;
  flex-wrap: nowrap;
  gap: 4px;
}
.mm-float-panel .mm-zoom-btns {
  justify-content: flex-end;
  gap: 4px;
}
.mm-float-hint {
  font-size: 10px;
  line-height: 1.3;
  text-align: right;
  color: var(--mm-muted);
  white-space: nowrap;
}
.mm-stage {
  flex: 1 1 auto; position: relative; min-height: 0; overflow: hidden;
  background-image: radial-gradient(circle, var(--mm-dot) 1px, transparent 1px);
  background-size: 20px 20px;
}
.mm-svg { width: 100%; height: 100%; display: block; cursor: grab; user-select: none; touch-action: none; -webkit-user-select: none; }
.mm-svg.dragging { cursor: grabbing; }

.mm-root-box { fill: var(--mm-root-bg); }
.mm-root-text { fill: #fff; font-size: 15px; font-weight: 700; }
.mm-group-box { filter: drop-shadow(0 2px 5px rgba(30, 40, 80, 0.12)); }
.mm-group-text { fill: #fff; font-size: 14px; font-weight: 700; }
.mm-group-badge { fill: #fff; font-size: 11px; font-weight: 600; }

.mm-team-box { fill: var(--mm-card-bg); stroke: var(--mm-card-border); stroke-width: 1; }
.mm-team-text { fill: var(--mm-text); font-size: 13px; font-weight: 600; }
.mm-team-count { fill: var(--mm-muted); font-size: 11px; }

.mm-char-box { fill: var(--mm-card-bg); stroke: var(--mm-card-border); stroke-width: 1.2; }
.mm-char-box:hover { stroke: #7c6bf0; }
.mm-char-name { fill: var(--mm-text); font-size: 14px; font-weight: 600; }
.mm-char-div { stroke: var(--mm-border); stroke-width: 1; }

.mm-node.is-clickable { cursor: pointer; }
.mm-toggle { cursor: pointer; }
.mm-toggle circle { fill: var(--mm-panel); stroke: #9fb2cc; stroke-width: 1.2; }
.mm-toggle text { fill: var(--mm-muted); font-size: 13px; font-weight: 700; pointer-events: none; }
.mm-toggle:hover circle { stroke: #5a4bd6; fill: #efecff; }

.mm-team-note { fill: var(--mm-muted); font-size: 11px; font-weight: 400; }

.mm-form-row { cursor: pointer; }
.mm-form-row:hover rect { fill: rgba(90, 75, 214, 0.12) !important; }
.mm-form-text { fill: var(--mm-text); font-size: 12px; font-weight: 400; }

.mm-empty {
  position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
  padding: 14px 22px; border-radius: 10px; background: var(--mm-panel);
  border: 1px solid var(--mm-border); color: var(--mm-muted); font-size: 14px;
}

@media (max-width: 1360px) {
  .mm-hint { display: none; }
}
@media (max-width: 767px) {
  .mm-toolbar {
    display: flex !important;
    flex-direction: row !important;
    flex-wrap: nowrap !important;
    align-items: center !important;
    flex: 0 0 46px !important;
    height: 46px !important;
    padding: 4px 6px !important;
    gap: 5px !important;
    overflow: hidden !important;
  }
  .mm-toolbar .mm-head-left { flex: 0 0 auto !important; display: flex !important; align-items: center; }
  .mm-toolbar .mm-brand { display: none !important; }
  .mm-back-full { display: none !important; }
  .mm-back-short { display: inline !important; }
  .mm-back { font-size: 11px; padding: 3px 2px; white-space: nowrap; display: inline-block; }
  .mm-toolbar .mm-search-wrap { flex: 0 0 64px !important; min-width: 60px !important; width: 64px !important; }
  .mm-search { padding: 3px 5px !important; font-size: 11px !important; min-height: 30px !important; }
  .mm-personal-group {
    display: flex !important; flex-wrap: nowrap !important; align-items: center;
    margin-left: auto !important; gap: 4px !important; flex: 0 0 auto !important; overflow: visible !important;
  }
  .mm-native-select { display: inline-flex !important; flex: 0 0 auto !important; }
  .mm-native-select > span { display: none !important; }
  .mm-select { min-height: 30px !important; padding: 2px 2px !important; font-size: 11px !important; width: 68px !important; }
  .mm-gsel-trigger { min-height: 30px !important; padding: 3px 4px !important; gap: 2px !important; flex: 0 0 auto !important; }
  .mm-gsel-label { display: none !important; }
  .mm-trig-txt { display: none !important; }
  .mm-float-panel { right: 8px; bottom: 8px; padding: 6px 8px; gap: 4px; }
  .mm-float-panel .mm-level-group button { font-size: 11px; min-height: 28px; padding: 2px 6px; }
  .mm-float-panel .mm-zoom-btns button { font-size: 11px; min-height: 28px; padding: 2px 6px; }
  .mm-float-hint { display: none; }
}
</style>
