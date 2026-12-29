<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useData, withBase } from 'vitepress'
import { useI18n } from '../i18n'
import charRefs from '../charRefs.json'
import { charModalStore as store, type HoverAnchor } from './charModalStore'
// 角色分段标题 / 字段标签 / 「值保留日文」名单，全部由 build 生成：
//   char_sections / char_labels ← glossary/terms.yaml
//   retain_ja_rows              ← pipeline/escah_pipeline/retain.py（唯一规则源）
// 运行时从 /data/site-terms.json 按需加载，避免日更数据被打进全站共用 theme JS。
interface SiteTerms {
  char_sections?: Record<string, string>
  char_labels?: Record<string, string>
  retain_ja_rows?: string[]
}
const terms = ref<SiteTerms>({})
let termsPromise: Promise<void> | null = null
async function loadTerms(): Promise<void> {
  try {
    const res = await fetch(withBase('/data/site-terms.json'))
    if (!res.ok) return
    const json = (await res.json()) as SiteTerms
    if (json && typeof json === 'object') terms.value = json
  } catch {
    /* 加载失败时回退 JSON 自带的 zh / 日文标签 */
  }
}
function ensureTerms(): Promise<void> {
  if (!termsPromise) termsPromise = loadTerms()
  return termsPromise
}

interface Cell { h: boolean; t: string; zh?: string; cs?: number; rs?: number }
interface Section { label: string; rows: Cell[][] }
interface CharData {
  name: string
  name_zh?: string
  rarity?: string
  icon?: string
  release_date?: string
  sections: Record<string, Section>
}

const SECTION_ORDER = ['プロフィール', '入手方法', '基本ステータス', '詳細ステータス', '必殺技', '固有効果']
// hover 预览只展示轻量分段：头像(头部) + 以下分段；基本ステータス 精简为仅显示 100 级属性
const HOVER_SECTIONS = ['プロフィール', '入手方法', '基本ステータス', '詳細ステータス', '必殺技', '固有効果']
const HOVER_LEFT = ['プロフィール', '入手方法', '基本ステータス', '詳細ステータス']   // 个人档案 + 获取途径 + 基础属性 + 详细属性
const HOVER_RIGHT = ['必殺技', '固有効果']                                  // 必杀技 + 固有效果
const { t, isZh } = useI18n()
const { lang, page } = useData()

const data = ref<CharData | null>(null)
const loading = ref(false)
const loadError = ref(false)
const cache = new Map<string, CharData>()

// 角色浮窗的 document 级事件委托。
// 2026-12-07 从 MirrorContent 上移到这里：任何页面（首页「最新收录 SSR」、更新记录等）
// 只要给元素打 data-char，就得到与镜像正文完全一致的悬停预览 / 点击固定，各页面不必另做方案。
const nameSet = new Set<string>((charRefs as { names?: string[] }).names || [])

function findChar(target: EventTarget | null): string | null {
  let node = target as HTMLElement | null
  while (node && node !== document.body) {
    // 支援者/NPC 用 data-char-off 隔断，绝不继承外层抽卡角色的浮窗
    if (node.dataset?.charOff !== undefined) return null
    const c = node.dataset?.char
    // 只认真实角色卡 key（charRefs.names）：没有 /data/char/<key>.json 的伪 key 不弹空壳浮窗
    if (c) return nameSet.has(c) ? c : null
    node = node.parentElement
  }
  return null
}

function onCharOver(e: MouseEvent): void {
  const name = findChar(e.target)
  if (name) {
    const el = (e.target as HTMLElement).closest('[data-char]') as HTMLElement
    const r = el.getBoundingClientRect()
    store.showHover(name, {
      left: r.left,
      top: r.top,
      right: r.right,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
      mx: e.clientX,
      my: e.clientY,
      // 表格里「画像」和「名称」是两列：避让右边界扩到该行冻结身份块的右缘，
      // 否则浮窗会紧贴头像右侧、把同一行的角色名盖掉。
      safeRight: (function () {
        const tr = el.closest('tr') as HTMLTableRowElement | null
        const tbl = tr ? (tr.closest('table') as HTMLTableElement | null) : null
        if (!tr || !tbl) return r.right
        let right = r.right
        if (tbl.classList.contains('escah-frozen-2') && tr.children[1]) {
          right = Math.max(right, (tr.children[1] as HTMLElement).getBoundingClientRect().right)
        } else if (tbl.classList.contains('escah-frozen-second')) {
          const fz = tr.querySelector('.escah-freeze-cell') as HTMLElement | null
          if (fz) right = Math.max(right, fz.getBoundingClientRect().right)
        } else if (tbl.classList.contains('escah-frozen-1') && tr.children[0]) {
          right = Math.max(right, (tr.children[0] as HTMLElement).getBoundingClientRect().right)
        }
        return right
      })(),
    })
  } else if (store.mode === 'hover' && store.visible) {
    store.scheduleHide()
  }
}

// 鼠标在同一锚点内移动时刷新真实坐标，避免浮窗按旧位置摆放又盖住光标
function onCharMove(e: MouseEvent): void {
  if (!store.visible || store.mode !== 'hover') return
  const name = findChar(e.target)
  if (!name || name !== store.name) return
  const a = store.anchor
  if (!a) return
  if (e.clientX === a.mx && e.clientY === a.my) return
  store.updateHoverPointer(e.clientX, e.clientY)
}

// 点击角色引用：不跳转，改为固定（pin）浮窗（全部信息、居中、可拖动）
function onCharClick(e: MouseEvent): void {
  const name = findChar(e.target)
  if (!name) return
  // 仍带 href 的普通超链接优先跳转（其内部恰好出现的角色名不劫持）；
  // 角色卡片自身带 data-char，走下面的固定浮窗。
  const a = (e.target as HTMLElement).closest('a') as HTMLAnchorElement | null
  if (a && a.getAttribute('href') && !a.hasAttribute('data-char')) return
  e.preventDefault()
  e.stopPropagation()
  store.pin(name)
}

// 角色详情页地址：左键点击只弹浮窗，「打开完整详情页」/ 鼠标中键才走这里
function detailUrl(name: string): string {
  const prefix = lang.value.startsWith('zh') ? 'zh' : 'ja'
  return withBase(`/${prefix}/characters/${encodeURIComponent(name)}.html`)
}

// 中键点击角色引用：与左键（弹浮窗）区分，直接在新标签页打开角色详情页。
// · click 事件只对应左键，中键走 auxclick；
// · 中键按下会让浏览器进入「自动滚动」模式（页面中间出现十字箭头），
//   所以在 mousedown 阶段拦掉默认行为；auxclick 照常触发。
function onCharAuxClick(e: MouseEvent): void {
  if (e.button !== 1) return
  const name = findChar(e.target)
  if (!name) return
  e.preventDefault()
  e.stopPropagation()
  window.open(detailUrl(name), '_blank', 'noopener,noreferrer')
}

function onCharMiddleDown(e: MouseEvent): void {
  if (e.button === 1 && findChar(e.target)) e.preventDefault()
}

/* 固定（pinned）窗是「透明遮罩」状态：遮罩 pointer-events:none，页面照常可点。
   这种状态下点浮窗外面的空白/正文应当收起浮窗（用户 2026-12-07 要求），
   但下面三种 click 不能算「点外部」：
     1) 点在浮窗内部（按钮、表格、选文字）——浮窗自己处理；
     2) 点的是另一个角色引用——交给 onCharClick 直接切换角色，避免先关再开；
     3) 从浮窗内部按下、拖到外面松开时浏览器仍会补发一次 click（拖动 = 移动浮窗，
        不是关窗），所以用 mousedown 的落点判断。 */
let downInsideModal = false

function onDocMouseDown(e: MouseEvent): void {
  downInsideModal = !!(e.target as HTMLElement | null)?.closest?.('.char-modal')
}

function onDocClickOutside(e: MouseEvent): void {
  const downInside = downInsideModal
  downInsideModal = false   // 只跟紧挨着的这一次 click 配对，防止上次拖动留下的 true 吞掉键盘点击
  if (!store.visible || store.mode !== 'pinned' || !store.pinned) return
  const t = e.target as HTMLElement | null
  if (!t) return
  if (t.closest('.char-modal, .char-modal-mask')) return
  if (downInside) return
  if (findChar(t)) return
  store.close()
}


// 中文站标题：桌面端显示「中文名（日文名）」，手机端折成两行（译名 / 本名）。
// 2026-11-26：原先把两者拼成一个字符串，窄屏放不下就整体折行，长名字会占三行、
// 把头部撑高；现在拆成两个 span，由 CSS 决定「同一行带括号」还是「上下两行」。
const nameZh = computed(() => {
  const d = data.value
  if (isZh() && d && d.name_zh) return d.name_zh
  return store.name
})
const nameJa = computed(() => {
  const d = data.value
  if (!isZh() || !d || !d.name_zh) return ''
  return d.name_zh === store.name ? '' : store.name
})

// 拖动状态
const dragging = ref(false)
const dragOffset = { dx: 0, dy: 0 }

const modalStyle = computed(() => {
  if (store.x !== null && store.y !== null) {
    return { left: store.x + 'px', top: store.y + 'px', transform: 'none' }
  }
  return { left: '50%', top: '50%', transform: 'translate(-50%, -50%)' }
})

/* 手机端这个浮窗会被 mobile.css 改造成整屏 sheet（pinned 模式），
   打开期间锁住整页滚动，否则 iOS 上背景页会跟着手指一起滚。
   样式见 mobile.css 的 html.escah-sheet-open。 */
const SHEET_OPEN_CLASS = 'escah-sheet-open'
watch(
  () => store.visible && store.mode === 'pinned',
  (open) => {
    if (typeof document === 'undefined') return
    const isPhone = window.matchMedia('(max-width: 767px)').matches
    document.documentElement.classList.toggle(SHEET_OPEN_CLASS, open && isPhone)
  },
  { immediate: true },
)

// 2026-11-24 重写：旧版把「鼠标点 mx/my」当成避让对象，浮窗紧贴鼠标右侧 12px 放置。
// 但触发它的是一整块锚点（头像 + 右侧角色名，宽 100~300px），所以浮窗虽然没压住指针，
// 却把旁边的名字/头像压住了（用户截图里浮窗直接盖在自己的头像与名字上）。
// 现在一律以「锚点矩形」为避让对象：优先整体放在锚点右侧，其次左侧，再其次正下方/上方。
const hoverEl = ref<HTMLElement | null>(null)
const hoverX = ref(0)
const hoverY = ref(0)
// 浮窗尺寸上限：不再写死 680px / 84vh，改为按「锚点周围实际可用空间」动态计算
// （见 placeHover）。固定宽度会把两栏各压到 ~320px，必杀技/固有效果长文本被迫
// 折行过多 → 行数暴涨；再叠加固定 84vh 高度，最后几行直接被 overflow:hidden 裁掉，
// 看上去就是「信息展示不全」。
const HOVER_MIN_SIDE = 460   // 侧边窄于这个宽度就不值得贴（会变成细长条）
const HOVER_MAX_W = 950      // 小浮窗保持紧凑（原 1180 宽屏下留白太多），同时保证长文本排完不超高
const hoverMaxW = ref(0)
const hoverMaxH = ref(0)
const hoverStyle = computed(() => {
  const s: Record<string, string> = { left: hoverX.value + 'px', top: hoverY.value + 'px' }
  if (hoverMaxW.value > 0) s.maxWidth = hoverMaxW.value + 'px'
  if (hoverMaxH.value > 0) s.maxHeight = hoverMaxH.value + 'px'
  return s
})

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

// 必杀技/固有效果两表：按名称列实际最长文字测量统一宽度。
// - 小浮窗（hover）：名称/效果两列都按最长文本行自适应，窗口随内容收缩；
// - 固定浮窗（pinned）：名称列同样按内容自适应（不再固定 16.7%），效果列吃满剩余宽度。
function fitSkillColumns(): void {
  const hoverTables = Array.from(document.querySelectorAll<HTMLTableElement>('.char-hover .escah-skill-table'))
  const modalTables = Array.from(document.querySelectorAll<HTMLTableElement>('.char-modal .escah-skill-table'))
  const tables = [...hoverTables, ...modalTables]
  if (!tables.length) return
  const ctx = document.createElement('canvas').getContext('2d')
  if (!ctx) return
  let nameW = 0
  let effectW = 0
  for (const table of tables) {
    for (const row of Array.from(table.querySelectorAll('tbody tr'))) {
      const cells = Array.from(row.children) as HTMLElement[]
      cells.forEach((cell, i) => {
        const cs = getComputedStyle(cell)
        ctx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`
        const pad = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight) + 2
        let mw = 0
        for (const line of (cell.textContent || '').split(/\r?\n/)) {
          mw = Math.max(mw, ctx.measureText(line.trim()).width)
        }
        const w = mw + pad
        if (i === 0) nameW = Math.max(nameW, w)
        else if (i === 1) effectW = Math.max(effectW, w)
      })
    }
  }
  if (!nameW) return
  const namePx = Math.round(Math.max(64, Math.min(nameW, 180)))
  // 手机端固定浮窗（整屏 sheet）：名称列按详情页的 1/6 比例收紧，把宽度让给效果列；
  // 桌面端固定浮窗才按实测最长名称 px 自适应。
  if (window.matchMedia('(max-width: 767px)').matches) {
    for (const table of modalTables) {
      table.style.width = ''
      const cols = table.querySelectorAll<HTMLElement>('colgroup col')
      if (cols[0]) cols[0].style.width = ''
      if (cols[1]) cols[1].style.width = ''
    }
    return
  }
  // 固定浮窗：只固定名称列 px，效果列保持 auto 吃满右列剩余宽度
  for (const table of modalTables) {
    table.style.width = ''
    const cols = table.querySelectorAll<HTMLElement>('colgroup col')
    if (cols[0]) cols[0].style.width = namePx + 'px'
    if (cols[1]) cols[1].style.width = ''
  }
  // 小浮窗：两列都按内容 px 计算，窗口宽度随内容收缩
  if (hoverTables.length && effectW) {
    const maxHover = parseFloat(hoverEl.value?.style.maxWidth || '') || HOVER_MAX_W
    const rightMax = Math.max(250, maxHover - 24 - 16 - 330)
    const eff = Math.max(120, Math.min(effectW, rightMax - namePx))
    const total = Math.round(namePx + eff)
    for (const table of hoverTables) {
      table.style.width = total + 'px'
      const cols = table.querySelectorAll<HTMLElement>('colgroup col')
      if (cols[0]) cols[0].style.width = namePx + 'px'
      if (cols[1]) cols[1].style.width = Math.round(eff) + 'px'
    }
  }
}

async function placeHover() {
  const el = hoverEl.value
  if (!el) return
  const vw = window.innerWidth
  const vh = window.innerHeight
  const gap = 12      // 浮窗与锚点之间的间隙
  const pad = 8       // 与视口边缘的间隙
  const a = store.anchor as HoverAnchor | null

  // ---- 0) 先按锚点周围可用空间定宽/高上限，再量真实尺寸 ----
  // 上限只取决于锚点几何（与浮窗内容无关），所以可以先写进样式再测量。
  const aR0 = a ? Math.max(a.right ?? a.left + a.width, a.safeRight ?? 0) : 0
  const aB0 = a ? (a.bottom ?? a.top + a.height) : 0
  const sideRoom = a ? Math.max(vw - pad - (aR0 + gap), a.left - gap - pad) : 0
  // 侧边够宽才贴边；否则宁可铺满视口宽度放到锚点上方/下方（同样不遮锚点）。
  const useSide = !!a && sideRoom >= HOVER_MIN_SIDE
  const cap = Math.round(Math.max(
    useSide ? Math.min(sideRoom, HOVER_MAX_W) : Math.min(vw - pad * 2, HOVER_MAX_W),
    240,
  ))
  // 高度：贴边放置时整屏可用高度都能用（不再固定 84vh，矮屏笔记本上 731px 的内容
  // 在 84vh 里会被裁掉最后几行）；改放上下方时只能占锚点上方/下方那一条，必须按
  // 该条的高度收，否则浮窗会反过来盖住锚点。
  const roomBelow = vh - pad - (aB0 + gap)
  const roomAbove = a ? a.top - gap - pad : 0
  const maxH = Math.round(Math.max(
    Math.min(useSide || !a ? vh - pad * 2 : Math.max(roomBelow, roomAbove), vh - pad * 2),
    240,
  ))
  if (hoverMaxW.value !== cap || hoverMaxH.value !== maxH) {
    hoverMaxW.value = cap
    hoverMaxH.value = maxH
    await nextTick()   // 等 max-width / max-height 生效并重排后再测量
  }
  fitSkillColumns()
  await nextTick()

  // ⚠️ 测量前先把浮窗挪到左上角：浮窗是 shrink-to-fit，宽度会被「当前 left 到视口
  // 右缘」的可用空间卡住。若沿用上一次的 left 直接量，量到的宽度会偏窄；按这个偏
  // 窄宽度算出的位置落地后，可用空间变大 → 浮窗重新变宽 → 压住锚点（实测 700px
  // 视口下出现过）。这里同一帧内挪开再量，量完立刻写回最终坐标。
  el.style.left = '0px'
  el.style.top = '0px'
  const r = el.getBoundingClientRect()
  const w = r.width
  const h = r.height

  const maxLeft = Math.max(pad, vw - pad - w)
  const maxTop = Math.max(pad, vh - pad - h)

  // 无锚点（点击固定窗）：居中，交给 modalStyle 之外的默认位置
  if (!a) {
    hoverX.value = Math.round((vw - w) / 2)
    hoverY.value = Math.round((vh - h) / 2)
    el.style.left = hoverX.value + 'px'
    el.style.top = hoverY.value + 'px'
    return
  }

  const aL = a.left
  const aR = aR0
  const aT = a.top
  const aB = a.bottom ?? a.top + a.height
  const mx = a.mx
  const my = a.my

  const spaceRight = vw - pad - (aR + gap)
  const spaceLeft = (aL - gap) - pad

  let left: number
  let top: number

  // ---- 1) 水平：整块贴到锚点右侧 / 左侧（优先更宽敞的一侧）----
  if (spaceRight >= w && (spaceRight >= spaceLeft || spaceLeft < w)) {
    left = aR + gap
    top = clamp(aT - 4, pad, maxTop) // 与锚点顶端对齐（略上移 4px 观感更自然）
  } else if (spaceLeft >= w) {
    left = aL - gap - w
    top = clamp(aT - 4, pad, maxTop)
  } else {
    // ---- 2) 两侧都放不下（窄屏或超长名字）：放到锚点下方 / 上方，水平对齐锚点中心 ----
    left = clamp((aL + aR) / 2 - w / 2, pad, maxLeft)
    const below = aB + gap
    const above = aT - gap - h
    if (below <= maxTop) top = below
    else if (above >= pad) top = above
    else top = clamp(aT - 4, pad, maxTop)
  }
  left = clamp(left, pad, maxLeft)

  // ---- 3) 硬校验：绝不与锚点矩形相交（含 gap 缓冲）----
  const hitsAnchor = (l: number, t: number) =>
    l < aR + gap && l + w > aL - gap && t < aB + gap && t + h > aT - gap
  if (hitsAnchor(left, top)) {
    const below = aB + gap
    const above = aT - gap - h
    let placed = false
    if (below <= maxTop) {
      top = below
      placed = true
    } else if (above >= pad) {
      top = above
      placed = true
    }
    if (!placed) {
      // 上下也放不下（浮窗比剩余空间还高）：靠更宽的一侧水平边缘，宁可贴边也不压锚点
      left = spaceRight >= spaceLeft ? clamp(aR + gap, pad, maxLeft) : clamp(aL - gap - w, pad, maxLeft)
      top = clamp(aT, pad, maxTop)
    }
  }

  left = clamp(left, pad, maxLeft)
  top = clamp(top, pad, maxTop)

  // ---- 4) 最后一道：不盖住鼠标指针本身（鼠标可能停在名字右端/行内其它位置）----
  if (mx >= left - 4 && mx <= left + w + 4 && my >= top - 4 && my <= top + h + 4) {
    const below = my + gap
    const above = my - gap - h
    if (below <= maxTop) top = clamp(below, pad, maxTop)
    else if (above >= pad) top = clamp(above, pad, maxTop)
  }

  hoverX.value = Math.round(left)
  hoverY.value = Math.round(top)
  // 必须直接写回：上面为了测量把 left/top 临时改成了 0，若这次算出的坐标与上次相同，
  // Vue 认为绑定值没变就不会重写 style，浮窗会卡在左上角。
  el.style.left = hoverX.value + 'px'
  el.style.top = hoverY.value + 'px'
}

// 浮窗可见（hover 模式）时：渲染出真实尺寸后再定位（loading 小尺寸与加载后大尺寸都要重定位）
watch(
  () => [store.visible, store.mode, store.anchor],
  async () => {
    if (store.visible && store.mode === 'hover') {
      await nextTick()
      placeHover()
    }
  },
)

// 数据异步加载完成后浮窗会变大，必须按真实尺寸重新定位（初始只在 loading 小尺寸跑过一次）
watch(
  () => [data.value, loading.value, store.visible, store.mode],
  async () => {
    if (store.visible && store.mode === 'hover') {
      await nextTick()
      placeHover()
    }
  },
)

function onHoverViewportChange() {
  if (store.visible && store.mode === 'hover') placeHover()
  else if (store.visible && store.mode === 'pinned') fitSkillColumns()
}

/* 手机端固定窗头部要完整显示「译名 + 稀有度徽标」和「本名」：
   名字过长时按 0.5px 递减字号直到整串放得下（而不是被省略号截断），最小 10px。
   桌面端不处理——头部空间足够，保持统一字号（同时清掉手机端残留的内联字号）。 */
const NAME_MIN_FONT = 10

function fitName(el: HTMLElement | null, min: number): void {
  if (!el) return
  el.style.fontSize = '' // 先还原 CSS 基准字号，避免上一次缩过头的值影响本次测量
  let size = parseFloat(getComputedStyle(el).fontSize) || 14
  let guard = 40 // 15px → 10px 只需 10 步，留足余量防死循环
  // nowrap + overflow:hidden 下：scrollWidth = 文本宽度，clientWidth = 可用宽度
  while (el.scrollWidth > el.clientWidth + 0.5 && size > min && guard-- > 0) {
    size -= 0.5
    el.style.fontSize = `${size}px`
  }
}

function fitMobileNames(): void {
  const title = document.querySelector<HTMLElement>('.char-modal-header .title')
  const zh = document.querySelector<HTMLElement>('.char-modal-header .name-zh')
  const ja = document.querySelector<HTMLElement>('.char-modal-header .name-ja')
  const badge = document.querySelector<HTMLElement>('.char-modal-header .rarity-badge')
  if (!window.matchMedia('(max-width: 767px)').matches) {
    for (const el of [zh, ja]) if (el) el.style.fontSize = ''
    return
  }
  if (!title) return
  /* 译名要和同一行的稀有度徽标一起量：徽标宽度固定，译名吃掉剩下的部分。
     只按「自己盒子宽度」量会让徽标先被折到下一行，再按折行后的整行宽度算，永远量不准。 */
  if (zh) {
    zh.style.fontSize = ''
    const badgeW = badge ? badge.getBoundingClientRect().width : 0
    const gap = parseFloat(getComputedStyle(title).columnGap) || 6
    const room = title.clientWidth - badgeW - gap
    let size = parseFloat(getComputedStyle(zh).fontSize) || 15
    let guard = 40
    while (zh.scrollWidth > room + 0.5 && size > NAME_MIN_FONT && guard-- > 0) {
      size -= 0.5
      zh.style.fontSize = `${size}px`
    }
  }
  // 本名独占一行，按自身可用宽度量即可
  fitName(ja, NAME_MIN_FONT)
}

// 在「人物档案」(プロフィール) 末尾追加「实装日期」一行：
// 数据取角色 JSON 顶层 release_date（原样，可能为空）；中文站标签显示「实装日期」，日文站显示「実装日」。
function withReleaseRow(rows: Cell[][]): Cell[][] {
  const d = data.value
  if (!d || !d.sections['プロフィール']) return rows
  // 実装日为空**不是**缺数据：一覧表该列留空 = 开服时即已实装的角色，
  // 空值本身携带含义，因此这一行必须照常显示（值留白），不能隐藏。
  const dateVal = d.release_date ?? ''
  const row: Cell[] = [
    { h: true, t: '実装日', zh: '实装日期' },
    { h: false, t: dateVal, zh: dateVal },
  ]
  return [...rows, row]
}

// 必杀技 / 固有效果：浮窗里按详情页表格样式展示（标题行放进表内、名称:效果 = 1:5）
function isSkillSection(key: string): boolean {
  return key === '必殺技' || key === '固有効果'
}

// 小浮窗 / 固定浮窗都不展示「SDキャラ / SD形象」整块：
// 既过滤标题行，也过滤紧随其后的 SD 图片/报错行（直到下一个带 h 标题的行为止）。
function withoutSDRow(rows: Cell[][]): Cell[][] {
  const out: Cell[][] = []
  let skipSDValue = false
  for (const row of rows) {
    const first = row && row[0]
    const isHeader = !!(first && first.h)
    if (isHeader) {
      const label = (first.t || '').trim()
      const labelZh = (first.zh || '').trim()
      skipSDValue = /^SD(キャラ|形象)?$/i.test(label) || /^SD(キャラ|形象)?$/i.test(labelZh)
      if (skipSDValue) continue
    } else if (skipSDValue) {
      continue
    }
    out.push(row)
  }
  return out
}

const allSections = computed(() => {
  if (!data.value) return []
  return SECTION_ORDER.filter((k) => data.value!.sections[k]).map((k) => {
    const sec = data.value!.sections[k]
    return {
      key: k,
      label: sec.label,
      rows: k === 'プロフィール' ? withReleaseRow(withoutSDRow(sec.rows)) : sec.rows,
    }
  })
})

// 星阶成长说明：如「基本ステータス(⭐︎1時点)※⭐︎1つ増加毎に+50%、⭐︎5で⭐︎1時点の3倍」
// 这是分段「标题」里附加的说明，占空间大。小浮窗（hover 预览）隐藏，放大固定窗再显示。
// 固定窗要显示时，整句按中文角色页的既有口径翻译（见下方 STAR_NOTE_ZH）。
const STAR_NOTE_JA = '(⭐︎1時点)※⭐︎1つ増加毎に+50%、⭐︎5で⭐︎1時点の3倍'
const STAR_NOTE_ZH = '（★1时点）※★每增加1颗则+50%，★5时为★1时点的3倍'

function stripStarNote(label: string): string {
  const i = label.indexOf('(⭐︎1時点)')
  if (i < 0) return label
  return label.slice(0, i).trim()
}

// 小浮窗去除「フレーバーテキスト」行（成人简介，镜像站不需要）：
// 它在プロフィール 内以「单行 th(cs>=2) 表头」+「紧随其值行」出现。
function cleanHoverRows(rows) {
  const out = []
  let skipNext = false
  for (let i = 0; i < rows.length; i++) {
    if (skipNext) { skipNext = false; continue }
    const row = rows[i]
    const first = row[0]
    if (first && first.h && (first.cs || 1) >= 2 && row.length === 1) {
      const next = rows[i + 1]
      const nextFirst = next && next[0]
      const hasValue = nextFirst && !nextFirst.h
      if (!hasValue) continue                                  // 独立子标题（如 SDキャラ 空行）→ 丢弃
      if ((first.t || '').trim() === 'フレーバーテキスト') { skipNext = true; continue }  // 表头 + 值行一起丢弃
    }
    out.push(row)
  }
  return out
}

// 小浮窗的基础属性：只保留表头 + 100 级那一行（其余等级隐藏），避免 11 行等级数据撑爆小浮窗
function simplifyBasicStatus(rows) {
  if (!rows.length) return rows
  const header = rows[0]
  const lv100 = rows.find((r) => r[0] && !r[0].h && (r[0].t || '').trim() === '100')
  if (!lv100) return rows
  return [header, lv100]
}

// hover 预览仅展示指定分段（剔除フレーバーテキスト；并从小浮窗分段标题剔除星阶成长说明；基础属性仅留 100 级）
const hoverSections = computed(() =>
  allSections.value
    .filter((s) => HOVER_SECTIONS.includes(s.key))
    .map((s) => {
      let rows = cleanHoverRows(s.rows)
      if (s.key === '基本ステータス') rows = simplifyBasicStatus(rows)
      return { ...s, label: stripStarNote(s.label), rows }
    })
)

// 左栏：个人档案 + 获取途径 + 基础属性 + 详细属性；右栏：必杀技 + 固有效果
const hoverLeft = computed(() => hoverSections.value.filter((s) => HOVER_LEFT.includes(s.key)))
const hoverRight = computed(() => hoverSections.value.filter((s) => HOVER_RIGHT.includes(s.key)))

// 三列分配（固定窗用）：档案+获取 / 基础+详细属性 / 必杀技+固有效果
const columns = computed(() => {
  const cols: { [k: number]: typeof allSections.value } = { 0: [], 1: [], 2: [] }
  const colOf = (key: string) =>
    key === 'プロフィール' || key === '入手方法' ? 0 : key === '基本ステータス' || key === '詳細ステータス' ? 1 : 2
  for (const s of allSections.value) cols[colOf(s.key)].push(s)
  return [cols[0], cols[1], cols[2]]
})

// 这些「行标签」的值是固有名词（本名 / 声优 / 画师），项目要求保留日文原名。
// 名单来自 site-terms.json（retain.py 生成）；标签本身仍按词表翻译（CV→声优）。
function normLabel(text: string): string {
  return (text || '').normalize('NFKC').replace(/[\s\u3000]+/g, '').replace(/[:：]+$/, '')
}
const retainJaRows = computed(() => new Set((terms.value.retain_ja_rows || []).map(normLabel)))

function rowKeepsJa(row: Cell[] | undefined): boolean {
  const head = row && row[0]
  if (!head || !head.h) return false
  const key = normLabel(head.t || '')
  // 与后端 retain.is_retain_label 同口径：允许「CV（声優）」这类括注
  const rows = retainJaRows.value
  return rows.has(key) || rows.has(key.replace(/\([^()]*\)$/, ''))
}

// 标签格译文：词表 char_labels 优先，其次才用 JSON 里的 zh。
// 兜住「值被误写进标签」这类脏数据（历史事故：CV 标签显示成「情人节」）。
function labelText(cell: Cell): string {
  if (!isZh()) return cell.t
  const map = terms.value.char_labels || {}
  return map[cell.t] || cell.zh || cell.t
}

function cellText(cell: Cell, row?: Cell[]): string {
  if (cell.h) return labelText(cell)
  if (row && rowKeepsJa(row)) return cell.t
  return isZh() ? cell.zh || cell.t : cell.t
}

function charSectionZh(label: string): string {
  if (!isZh()) return label
  const map = terms.value.char_sections || {}
  if (map[label]) return map[label]
  // 带星阶说明的「基本ステータス(⭐︎1時点)※…」：基础名查表 + 说明按中文角色页口径整体翻译，
  // 否则前缀能翻、后半句仍会露日文（用户 2026-12-07 反馈）。
  if (label.endsWith(STAR_NOTE_JA)) {
    const base = label.slice(0, -STAR_NOTE_JA.length)
    if (map[base]) return map[base] + STAR_NOTE_ZH
  }
  for (const key of SECTION_ORDER) {
    if (label.startsWith(key) && map[key]) return map[key] + label.slice(key.length)
  }
  return label
}

/* 角色 JSON 的加载。
   旧版有三个会「卡在加载中/串数据」的坑（用户 2026-12-13 反馈同一页偶发）：
     1. 缓存命中的分支直接 return，没把上一次未完成请求留下的 loading 清掉
        → 悬停一个已缓存的角色也一直显示「加载中…」；
     2. 并发请求共用 loading/loadError，A 的失败会让正在显示 B 的浮窗报「加载失败」；
     3. 慢的旧请求回来时会覆盖新请求的状态。
   现在：同一角色只发一次请求（pending 去重）；只有「最后一次」请求能写状态（loadSeq）；
   缓存命中立即清掉 loading/error；请求超过 12s 主动 abort，宁可报错也不无限转圈。 */
const pending = new Map<string, Promise<CharData>>()
const LOAD_TIMEOUT = 12000
let loadSeq = 0

function fetchChar(name: string): Promise<CharData> {
  const hit = pending.get(name)
  if (hit) return hit
  const ctrl = new AbortController()
  const timer = window.setTimeout(() => ctrl.abort(), LOAD_TIMEOUT)
  const p = (async () => {
    try {
      const res = await fetch(withBase(`/data/char/${encodeURIComponent(name)}.json`), {
        signal: ctrl.signal,
      })
      if (!res.ok) throw new Error(String(res.status))
      const json = (await res.json()) as CharData
      cache.set(name, json)
      return json
    } finally {
      window.clearTimeout(timer)
    }
  })()
  pending.set(name, p)
  p.then(
    () => pending.delete(name),
    () => pending.delete(name),
  )
  return p
}

async function load(name: string) {
  const seq = ++loadSeq
  const cached = cache.get(name)
  if (cached) {
    void ensureTerms()
    data.value = cached
    loading.value = false
    loadError.value = false
    return
  }
  data.value = null
  loading.value = true
  loadError.value = false
  try {
    const [json] = await Promise.all([fetchChar(name), ensureTerms()])
    if (seq !== loadSeq) return // 期间又切了角色：结果作废，状态归最新那次请求管
    data.value = json
  } catch {
    if (seq !== loadSeq) return
    loadError.value = true
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

// 名字变化或浮窗重新可见时都（重新）加载，避免切角色时内容残留旧数据
watch(
  () => [store.name, store.visible] as const,
  ([name, vis]) => {
    if (name && vis) load(name)
  },
)

// 固定窗出现 / 换角色 / 数据到达后，按可用宽度重算名字字号（手机端才生效）
watch(
  () => [store.visible, store.mode, data.value] as const,
  async ([vis, mode]) => {
    if (!vis || mode !== 'pinned') return
    await nextTick()
    fitMobileNames()
    fitSkillColumns()
  },
)

// 路由切换到别的页面时收起浮窗：浮窗是 Teleport 到 body 的固定层，不会随页面切换自动消失
// （用户 2026-12-13 反馈 PC 端按返回翻了页、浮窗还挂在顶部）。用 close(true)：此时不要再
// back()，否则会把刚发生的导航撤销掉。
watch(
  () => page.value.relativePath,
  () => {
    if (store.visible) store.close(true)
  },
)

/** 浮窗里的「详情」链接被点击时，在捕获阶段立刻关闭浮窗（不阻止默认导航）。
 *  移动端上该链接会触发页面跳转，如果只靠 Vue 冒泡 @click / 路由 watcher 关闭，
 *  会出现「底下页面已经跳走了、浮窗还盖在上面看不到」的情况；捕获阶段先关最稳。 */
function onFullpageClickCapture(e: MouseEvent): void {
  const t = e.target as HTMLElement | null
  if (!t?.closest?.('.char-modal-actions a.fullpage')) return
  store.close(true)
  document.documentElement.classList.remove(SHEET_OPEN_CLASS)
}

function onMaskClick() {
  store.close()
}
function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') store.close()
}
function onModalEnter() {
  if (store.mode === 'pinned') store.cancelHide()
}
function onModalLeave() {
  if (store.mode === 'pinned') store.scheduleHide()
}
/** 固定浮窗内的滚轮只作用于浮窗正文，不能让滚轮穿透去滚动背后的页面。
 *  浮窗正文不可滚动（内容不满一屏）或已到顶/到底时，阻止浏览器链式滚动页面；
 *  滚轮落在标题栏等非滚动区时，手动转给正文滚动。 */
function onModalWheel(e: WheelEvent) {
  if (store.mode !== 'pinned') return
  const body = (e.currentTarget as HTMLElement).querySelector<HTMLElement>('.char-modal-body')
  if (!body) return
  const canScroll = body.scrollHeight > body.clientHeight + 1
  if (!body.contains(e.target as Node)) {
    e.preventDefault()
    if (canScroll) body.scrollTop += e.deltaY * (e.deltaMode === 1 ? 16 : 1)
    return
  }
  if (!canScroll) {
    e.preventDefault()
    return
  }
  const atTop = body.scrollTop <= 0 && e.deltaY < 0
  const atBottom = body.scrollTop + body.clientHeight >= body.scrollHeight - 1 && e.deltaY > 0
  if (atTop || atBottom) e.preventDefault()
}
function startDrag(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (!store.pinned || target.closest('button, a')) return
  // 标题是可选中的文本（.title，见 custom.css）：从标题上按下不启动拖动。
  // 拖动必须 preventDefault()，它会吃掉 mousedown 的默认行为 → 选区根本起不来，
  // 用户点标题只能拖窗、无法复制角色名。拖动改由 header 其余区域（头像/提示/空白）承担。
  if (target.closest('.title')) return
  dragging.value = true
  const rect = (e.currentTarget as HTMLElement).parentElement!.getBoundingClientRect()
  dragOffset.dx = e.clientX - rect.left
  dragOffset.dy = e.clientY - rect.top
  e.preventDefault()
}
function onDrag(e: MouseEvent) {
  if (!dragging.value) return
  store.setPos(e.clientX - dragOffset.dx, e.clientY - dragOffset.dy)
}
function stopDrag() {
  dragging.value = false
}

onMounted(() => {
  void ensureTerms()
  document.addEventListener('keydown', onKeydown)
  document.addEventListener('mousemove', onDrag)
  document.addEventListener('mouseup', stopDrag)
  // 全站角色浮窗委托（首页/更新记录/镜像正文统一走这一套，见上方说明）
  document.addEventListener('mouseover', onCharOver)
  document.addEventListener('mousemove', onCharMove)
  document.addEventListener('click', onCharClick)
  window.addEventListener('click', onFullpageClickCapture, true)
  document.addEventListener('auxclick', onCharAuxClick)
  document.addEventListener('mousedown', onCharMiddleDown)
  document.addEventListener('mousedown', onDocMouseDown)
  document.addEventListener('click', onDocClickOutside)
  window.addEventListener('resize', onHoverViewportChange)
  window.addEventListener('resize', fitMobileNames)
  // 返回键拦截在 charModalStore.ts 模块求值时装好（早于 VitePress 路由），这里不用再挂
  window.addEventListener('scroll', onHoverViewportChange, true)
})
onUnmounted(() => {
  window.removeEventListener('resize', onHoverViewportChange)
  window.removeEventListener('resize', fitMobileNames)
  window.removeEventListener('scroll', onHoverViewportChange, true)
})
onUnmounted(() => {
  document.removeEventListener('keydown', onKeydown)
  document.removeEventListener('mousemove', onDrag)
  document.removeEventListener('mouseup', stopDrag)
  document.removeEventListener('mouseover', onCharOver)
  document.removeEventListener('mousemove', onCharMove)
  document.removeEventListener('click', onCharClick)
  window.removeEventListener('click', onFullpageClickCapture, true)
  document.removeEventListener('auxclick', onCharAuxClick)
  document.removeEventListener('mousedown', onCharMiddleDown)
  document.removeEventListener('mousedown', onDocMouseDown)
  document.removeEventListener('click', onDocClickOutside)
  document.documentElement.classList.remove(SHEET_OPEN_CLASS)
})

const detailHref = computed(() => detailUrl(store.name))

const avatarSrc = computed(() => (data.value?.icon ? withBase(`/${data.value.icon}`) : ''))
</script>

<template>
  <Teleport to="body">
    <template v-if="store.visible">
      <!-- ===== 固定大窗（点击角色名/头像触发）：全部信息、居中、可拖动、带遮罩 ===== -->
      <template v-if="store.mode === 'pinned'">
        <div class="char-modal-mask" :class="{ transparent: store.pinned }" @click="onMaskClick"></div>
        <div class="char-modal" :style="modalStyle" @mouseenter="onModalEnter" @mouseleave="onModalLeave" @wheel="onModalWheel">
          <div class="char-modal-header" :style="{ cursor: store.pinned ? 'move' : 'default' }" @mousedown="startDrag">
            <img v-if="avatarSrc" class="char-avatar" :src="avatarSrc" :alt="store.name" loading="lazy" />
            <!-- 稀有度徽标放在标题内、紧跟译名：手机端「译名 + 徽标」同一行、本名第二行；
                 桌面端用 flex order 把它排到本名之后（见 custom.css）。 -->
            <span class="title"
              ><span class="name-zh">{{ nameZh }}</span
              ><span v-if="data?.rarity" class="rarity-badge" :class="data.rarity">{{ data.rarity }}</span
              ><span v-if="nameJa" class="name-ja">{{ nameJa }}</span></span
            >
            <span class="spacer"></span>
            <span v-if="store.pinned" class="hint">{{ t('modal.dragHint') }}</span>
            <div class="char-modal-actions">
              <!-- 手机端要和其他内容挤在同一行，故另给一个短文案（见 mobile.css） -->
              <a class="fullpage" :href="detailHref" target="_blank" rel="noopener noreferrer" :title="t('modal.fullPage')" @click="store.close(true)"
                ><span class="label-long">{{ t('modal.fullPage') }}</span><span class="label-short">{{ t('modal.fullPageShort') }}</span></a
              >
              <button class="close" @click="store.close()">{{ t('modal.close') }}</button>
            </div>
          </div>
          <div class="char-modal-body">
            <div v-if="loading" class="char-modal-loading">{{ t('modal.loading') }}</div>
            <div v-else-if="loadError" class="char-modal-error">{{ t('modal.error') }}</div>
            <div v-else-if="data" class="sections">
              <div v-for="(col, ci) in columns" :key="ci" class="column">
                <div v-for="sec in col" :key="sec.key" class="section">
                  <h5>{{ charSectionZh(sec.label) }}</h5>
                  <table
                    :class="{
                      'escah-skill-table': isSkillSection(sec.key),
                      'escah-label-table': sec.key === 'プロフィール' || sec.key === '詳細ステータス',
                    }"
                  >
                    <colgroup v-if="isSkillSection(sec.key)">
                      <col class="escah-skill-col-name" />
                      <col class="escah-skill-col-effect" />
                    </colgroup>
                    <tbody>
                      <tr v-for="(row, ri) in sec.rows" :key="ri">
                        <component
                          :is="cell.h ? 'th' : 'td'"
                          v-for="(cell, i) in row"
                          :key="i"
                          :colspan="cell.cs"
                          :rowspan="cell.rs"
                          :class="{ 'long-text': cellText(cell, row).length > 60 }"
                          >{{ cellText(cell, row) }}</component
                        >
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- ===== hover 预览小窗：头像 + 4 个分段，贴着名字/头像，不遮挡 ===== -->
      <template v-else>
        <div class="char-hover" ref="hoverEl" :style="hoverStyle" @mouseenter="onModalEnter" @mouseleave="onModalLeave">
          <div class="char-hover-header">
            <img v-if="avatarSrc" class="char-avatar" :src="avatarSrc" :alt="store.name" loading="lazy" />
            <span class="title"><span class="name-zh">{{ nameZh }}</span><span v-if="nameJa" class="name-ja">{{ nameJa }}</span></span>
            <span v-if="data?.rarity" class="rarity-badge" :class="data.rarity">{{ data.rarity }}</span>
          </div>
          <div class="char-hover-body">
            <div v-if="loading" class="char-modal-loading">{{ t('modal.loading') }}</div>
            <div v-else-if="loadError" class="char-modal-error">{{ t('modal.error') }}</div>
            <template v-else-if="data">
              <div class="hover-col">
                <section v-for="sec in hoverLeft" :key="sec.key" class="section">
                  <h5>{{ charSectionZh(sec.label) }}</h5>
                  <table
                    :class="{
                      'escah-skill-table': isSkillSection(sec.key),
                      'escah-label-table': sec.key === 'プロフィール' || sec.key === '詳細ステータス',
                    }"
                  >
                    <colgroup v-if="isSkillSection(sec.key)">
                      <col class="escah-skill-col-name" />
                      <col class="escah-skill-col-effect" />
                    </colgroup>
                    <tbody>
                      <tr v-for="(row, ri) in sec.rows" :key="ri">
                        <component
                          :is="cell.h ? 'th' : 'td'"
                          v-for="(cell, i) in row"
                          :key="i"
                          :colspan="cell.cs"
                          :rowspan="cell.rs"
                          :class="{ 'long-text': cellText(cell, row).length > 60 }"
                          >{{ cellText(cell, row) }}</component
                        >
                      </tr>
                    </tbody>
                  </table>
                </section>
              </div>
              <div class="hover-col">
                <section v-for="sec in hoverRight" :key="sec.key" class="section">
                  <h5>{{ charSectionZh(sec.label) }}</h5>
                  <table
                    :class="{
                      'escah-skill-table': isSkillSection(sec.key),
                      'escah-label-table': sec.key === 'プロフィール' || sec.key === '詳細ステータス',
                    }"
                  >
                    <colgroup v-if="isSkillSection(sec.key)">
                      <col class="escah-skill-col-name" />
                      <col class="escah-skill-col-effect" />
                    </colgroup>
                    <tbody>
                      <tr v-for="(row, ri) in sec.rows" :key="ri">
                        <component
                          :is="cell.h ? 'th' : 'td'"
                          v-for="(cell, i) in row"
                          :key="i"
                          :colspan="cell.cs"
                          :rowspan="cell.rs"
                          :class="{ 'long-text': cellText(cell, row).length > 60 }"
                          >{{ cellText(cell, row) }}</component
                        >
                      </tr>
                    </tbody>
                  </table>
                </section>
              </div>
              <div class="char-hover-hint">{{ t('modal.clickToPin') }}</div>
            </template>
          </div>
        </div>
      </template>
    </template>
  </Teleport>
</template>

<style scoped>
.column { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.section { min-width: 0; }
.char-modal-header .char-avatar {
  width: 48px; height: 48px; border-radius: 6px;
  object-fit: cover; border: 1px solid var(--vp-c-divider, #e2e2e3);
  flex: 0 0 auto;
}
/* hover 预览小窗 */
.char-hover {
  position: fixed;
  z-index: 260;            /* 高于表格页面内全屏(250)，使全屏表格里的角色也能正常显示悬停预览 */
  /* 首帧兜底：真实宽/高上限由 placeHover() 按锚点周围可用空间写成内联 max-width /
     max-height（侧边够宽就贴边用满那一侧，否则铺满视口宽度放到锚点上下）。写死
     680px / 84vh 会让两栏各只剩 ~320px，长文本折行过多再被高度裁掉。 */
  max-width: min(680px, 94vw);
  background: var(--vp-c-bg, #fff);
  color: var(--vp-c-text-1, #1b1b1f);
  border: 1px solid var(--vp-c-divider, #e2e2e3);
  border-radius: 10px;
  box-shadow: 0 8px 30px rgba(0, 0, 0, 0.18);
  padding: 10px 12px;
  pointer-events: none; /* 不拦截鼠标，离开名字/头像即消失 */
  font-size: 14px;            /* 与页面正文（.mirror-content 14px）保持一致 */
  max-height: 84vh;           /* 首帧兜底，真实上限由 placeHover() 写内联 max-height */
  overflow: hidden;           /* 小浮窗一页展示完，不出现滚轮 */
}
.char-hover-header {
  display: flex; align-items: center; gap: 8px; margin-bottom: 0;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--vp-c-divider, #e2e2e3);
}
.char-hover-header .char-avatar {
  width: 48px; height: 48px; border-radius: 6px; object-fit: cover; flex: 0 0 auto;
  border: 1px solid var(--vp-c-divider, #e2e2e3);
}
.char-hover-header .title { font-weight: 600; font-size: 14px; }
/* 桌面端：译名＋本名排在同一行，用括号包住本名（与旧版「中文名（日文名）」观感一致） */
.char-modal-header .title .name-ja::before,
.char-hover-header .title .name-ja::before { content: '（'; }
.char-modal-header .title .name-ja::after,
.char-hover-header .title .name-ja::after { content: '）'; }
.char-hover-body {
  display: grid;
  /* 左列（档案/获取/基础/详细）固定紧凑 330px；右列（必杀技/固有效果）按文字实际宽度自适应 */
  grid-template-columns: 330px auto;
  gap: 16px;
  padding-top: 4px;
  align-items: start;
}
.char-hover-body > .char-modal-loading,
.char-hover-body > .char-modal-error,
.char-hover-body > .char-hover-hint { grid-column: 1 / -1; }
.hover-col { min-width: 0; }
.char-hover-body .section { margin-bottom: 10px; }
.char-hover-body .section h5 {
  margin: 0 0 4px; padding: 4px 10px; font-size: 14px; font-weight: 700;
  color: var(--vp-c-text-1);
  /* 与正文 h3 小节标题（以及固定窗）同款：淡紫底块 + 左竖条 + 右侧圆角 */
  background: var(--escah-grad-soft);
  border-left: 3px solid var(--escah-purple);
  border-radius: 0 6px 6px 0;
}
.char-hover-body table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14px;
}
.char-hover-body th,
.char-hover-body td {
  border: 1px solid var(--escah-tbl-grid);
  padding: 3px 7px;
  text-align: left;
  vertical-align: top;
  word-break: break-word;
}
.char-hover-body th {
  background: var(--vp-c-bg-soft, #f6f6f7);
  font-weight: 600;
  white-space: nowrap;
}
/* 单元格文本里的 \n = 原 wiki 的换行（浮窗 zh 由 i18n 块级译文带出排版）。
   pre-line：保留换行、合并多余空白、超长仍自动折行（不会横向溢出）。 */
.char-hover-body td,
.char-modal-body td { white-space: pre-line; }
.char-hover-body td.long-text { white-space: pre-line; }
/* 必杀技 / 固有效果：标题仍用各段统一的 h5 块；固定浮窗列宽按详情页 1:5，
   小浮窗由 fitHoverSkillColumns 按字符实际宽度设置 col 宽度并自适应窗宽 */
.escah-skill-table { table-layout: fixed; width: 100%; }
.escah-skill-table .escah-skill-col-name { width: 16.6667%; }
.char-hover-body .escah-skill-table { width: auto; }
.char-hover-body .escah-skill-table th,
.char-hover-body .escah-skill-table td,
.char-modal-body .escah-skill-table th,
.char-modal-body .escah-skill-table td { text-align: center; }
.char-hover-body .escah-skill-table th,
.char-modal-body .escah-skill-table th {
  /* 表头白底；下方数据行统一灰底 → 白(表头)/灰(所有数据行) */
  background: var(--vp-c-bg-soft);
  font-weight: 600;
}
/* 数据行统一灰底（不再白灰交替）：表头行在 tbody 里占第 1 行（th），
   所有数据行 td 都铺 --vp-c-bg 的灰底 */
.char-hover-body .escah-skill-table tbody td,
.char-modal-body .escah-skill-table tbody td { background: var(--vp-c-bg); }
/* 个人档案 / 详细属性标签列按内容收紧（小浮窗与固定浮窗统一） */
.escah-label-table th:first-child,
.escah-label-table th:nth-child(3) { width: 1%; white-space: nowrap; }
.char-hover-hint {
  margin-top: 8px; font-size: 14px; font-weight: 700;
  color: var(--vp-c-brand-1, #3451b2);
  text-align: center; opacity: 1;
  background: var(--vp-c-bg-soft, #f6f6f7);
  border-radius: 6px; padding: 6px 8px;
}
</style>
