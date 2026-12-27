// 页内锚点跳转的统一实现（右侧大纲 DocOutline / 正文 MirrorContent 共用）。
//
// 2026-11-25 修：wiki 的页内目录与右侧大纲经常指向 **PukiWiki region 折叠块里的标题**
// （如 raid-buff-debuff 的 #content_1_5、#content_1_9：h4 在 .rgn-content 内，
// 该容器初始 style="display:none"）。目标元素此时高度为 0，直接 scrollIntoView /
// scrollTo 等于"点了没反应"，用户看到的就是目录跳不过去。
// 因此跳转前先把目标所在的所有折叠祖先展开，再滚动。
//
// 2026-12-01 重构：把「跳转后每 75ms 无条件 scrollTo、连刷 16 次」的旧做法整体换掉。
//   旧做法的三个硬伤：
//     ① 时长是拍脑袋的：布局 50ms 就稳定时白刷 1.2s，1.3s 才变化时又够不着；
//     ② 与「页面到底变没变」无关，纯定时器驱动，天生脆弱；
//     ③ 无条件跟用户抢滚动位置 —— 点完目录立刻往下滚，每滚 150px 就被拉回 150px，
//        观感就是"正文被向上回滚一段距离"（真实滚轮实测复现）。
//   现在的规则（pinTo）：
//     · 每 40ms 量一次目标位置，**只有偏差 > 1px 才写 scrollTo**，不偏就一个字节都不写；
//     · 窗口最多 1.2s，覆盖折叠块展开、表格工具栏按钮显隐、字体/图片撑高等迟到布局；
//     · 任何用户输入（滚轮 / 触摸 / 按键 / 按下指针）立即终止，绝不抢滚动；
//     · 目标已被路由换掉或移除（isConnected=false）立即终止，避免误滚新页面；
//     · 因此不再需要「50ms 跳一次 + 500ms 再盲跳一次」的双保险（旧 scrollToCurrentHash）。
//
// 2026-11-26 补：折叠块里的表格在增强时 `display:none`（宽度 0），全屏/重置按钮被判为
// 「不需要」而隐藏；展开后要像手动点开一样重算按钮可见性，否则跳过去看不到「表格全屏」。
// 现在这一步放在定位之前（下一帧）执行，避免按钮显隐晚于定位、把刚对好的标题顶走。
import { syncAllFullBtns } from './tableEnhancer'

/** 应用 region 展开/折叠视觉状态（与 MirrorContent._syncRgn 等价）。 */
export function applyRgnExpanded(container: HTMLElement, expanded: boolean): void {
  container.classList.toggle('expanded', expanded)
  const desc = container.querySelector('.rgn-description') as HTMLElement | null
  const content = container.querySelector('.rgn-content') as HTMLElement | null
  const plus = container.querySelector('.plus-icon') as HTMLElement | null
  const minus = container.querySelector('.minus-icon') as HTMLElement | null
  if (desc) desc.style.display = expanded ? 'none' : 'block'
  if (content) content.style.display = expanded ? 'block' : 'none'
  if (plus) plus.style.display = expanded ? 'none' : 'block'
  if (minus) minus.style.display = expanded ? 'block' : 'none'
}

/** 记录当前页所有折叠块（.rgn-container）的展开状态，按文档顺序排列。 */
export function captureRegionStates(root: ParentNode = document): boolean[] {
  const rgns = Array.from(root.querySelectorAll<HTMLElement>('.vp-doc .rgn-container'))
  return rgns.map((r) => r.classList.contains('expanded'))
}

/**
 * 把记录下来的折叠块展开状态还原到新页面（切语言后调用）。
 * 中日两版页面结构同源（.rgn-container 数量与顺序一致），数量不一致时不硬套，避免错位。
 */
export function restoreRegionStates(states: boolean[] | undefined, root: ParentNode = document): boolean {
  if (!states || !states.length) return false
  const rgns = Array.from(root.querySelectorAll<HTMLElement>('.vp-doc .rgn-container'))
  if (!rgns.length || rgns.length !== states.length) return false
  let changed = false
  rgns.forEach((r, i) => {
    const want = !!states[i]
    if (r.classList.contains('expanded') !== want) {
      applyRgnExpanded(r, want)
      changed = true
    }
  })
  if (changed && typeof window !== 'undefined') {
    // 通知按需加载的组件（推文/视频嵌入）加载已展开区域
    window.dispatchEvent(new Event('escah:rgn-expanded'))
  }
  return changed
}

/** 记录 official-help 分类卡片（.escah-panel-help）的展开状态。 */
export function captureHelpCardStates(root: ParentNode = document): boolean[] {
  const cards = Array.from(root.querySelectorAll<HTMLElement>('.vp-doc .escah-panel-help'))
  return cards.map((c) => !c.classList.contains('is-collapsed'))
}

/** 还原 official-help 分类卡片展开状态（按文档顺序，数量不一致不硬套）。 */
export function restoreHelpCardStates(states: boolean[] | undefined, root: ParentNode = document): boolean {
  if (!states || !states.length) return false
  const cards = Array.from(root.querySelectorAll<HTMLElement>('.vp-doc .escah-panel-help'))
  if (!cards.length || cards.length !== states.length) return false
  let changed = false
  cards.forEach((card, i) => {
    const wantOpen = !!states[i]
    const collapsed = card.classList.contains('is-collapsed')
    if (collapsed === wantOpen) {
      card.classList.toggle('is-collapsed', !wantOpen)
      const toggle = card.querySelector(':scope > h2.escah-panel-toggle') as HTMLElement | null
      if (toggle) toggle.setAttribute('aria-expanded', String(wantOpen))
      changed = true
    }
  })
  return changed
}

/** 展开目标元素所在的所有折叠 region（PukiWiki .rgn-container），返回是否有展开动作。 */
export function expandRgnAncestors(el: HTMLElement): boolean {
  let changed = false
  let cur: HTMLElement | null = el.parentElement
  while (cur && !cur.classList.contains('mirror-content')) {
    if (
      cur.classList.contains('rgn-container') &&
      !cur.classList.contains('expanded')
    ) {
      const content = cur.querySelector('.rgn-content') as HTMLElement | null
      const desc = cur.querySelector('.rgn-description') as HTMLElement | null
      // 目标在「折叠时的说明文字」里：展开会把它藏起来（display:none），反而找不到目标。
      // 这类目标本身是可见的，不需要展开，直接跳过这一层继续往上找外层 region。
      if (content && !(desc && desc.contains(el))) {
        applyRgnExpanded(cur, true)
        changed = true
      }
    }
    // official-help 分类卡片默认折叠：跳转目标在其内部时先展开分类
    if (cur.classList.contains('escah-panel-help') && cur.classList.contains('is-collapsed')) {
      cur.classList.remove('is-collapsed')
      const toggle = cur.querySelector(':scope > h2.escah-panel-toggle') as HTMLElement | null
      if (toggle) toggle.setAttribute('aria-expanded', 'true')
      changed = true
    }
    cur = cur.parentElement
  }
  // 通知按需加载的组件（如推文嵌入）折叠块已被展开，补做加载
  if (changed && typeof window !== 'undefined') {
    window.dispatchEvent(new Event('escah:rgn-expanded'))
  }
  return changed
}

/** 目标标题距视口顶部应处的偏移（避开固定导航栏）。 */
function desiredTop(): number {
  const nav = document.querySelector('.VPNav') as HTMLElement | null
  const navH = nav ? nav.getBoundingClientRect().height : 0
  return navH + 10
}

/* ------------------------------------------------------------------ */
/* 定位                                                                */
/* ------------------------------------------------------------------ */

/**
 * 用户是否已经自己滚动过页面（滚轮 / 触摸 / 键盘 / 按下指针）。
 *
 * ⚠️ 只认显式输入信号，不认 scroll 事件 —— 定位自己也会触发 scroll，用 scroll 判断会自锁。
 */
let userMoved = false
let intentBound = false
function trackUserIntent(): void {
  if (intentBound) return
  intentBound = true
  const mark = () => {
    userMoved = true
  }
  window.addEventListener('wheel', mark, { passive: true })
  window.addEventListener('touchstart', mark, { passive: true })
  window.addEventListener('pointerdown', mark, { passive: true })
  window.addEventListener('keydown', mark)
}

/** 定位窗口上限：覆盖首屏字体/图片/表格宽度的迟到重排，再长只是浪费。 */
const PIN_MAX_MS = 1200

/** 复核间隔：40ms 足够让迟到布局"看得见地"被纠回来，又不会把滚动写成连续动画。 */
const PIN_STEP_MS = 40

/** 连续点击不同目录项时只保留最后一次定位（后一次作废前一次的窗口） */
let pinToken = 0

/**
 * 作废当前正在进行的定位循环（语言切换恢复阅读位置时调用）。
 * 否则「带 #hash 打开新页」触发的锚点定位会与 langScroll 的块级定位同时写 scrollTo，
 * 两边互相拉扯最多 1.2s。
 */
export function cancelAnchorPin(): void {
  pinToken += 1
}

/**
 * 把目标钉到「导航栏下方 10px」处。
 *
 * 先量偏差，偏了才即时 scrollTo（不用 smooth：动画期间连续点击会互相打断、且难以纠偏）；
 * 之后在窗口内每隔 40ms 复核，只有被迟到布局顶走了才再纠一次。位置稳定时不做任何写操作。
 *
 * ⚠️ 复核用 setTimeout 而不是 requestAnimationFrame：rAF 在窗口被遮挡/未出帧时会被浏览器
 * 整体冻结（实测某 webview 里 6 分钟只跑 1 帧），冻结期间发生的重排就再也纠不回来；
 * 定时器即使不画帧也照常触发，代价只是每 40ms 读一次 rect（无写操作时几乎零成本）。
 */
function pinTo(target: HTMLElement): void {
  trackUserIntent()
  // 新一轮定位：之前（上一个锚点 / 上一次跳转）的用户输入不再作废本次定位
  userMoved = false
  const token = (pinToken += 1)
  const offset = desiredTop()
  const deadline = performance.now() + PIN_MAX_MS
  const step = () => {
    if (token !== pinToken || userMoved || !target.isConnected) return
    const delta = target.getBoundingClientRect().top - offset
    if (Math.abs(delta) > 1) {
      window.scrollTo({ top: Math.max(0, (window.scrollY || 0) + delta), behavior: 'auto' })
    }
    if (performance.now() < deadline) window.setTimeout(step, PIN_STEP_MS)
  }
  step()
}

/**
 * 定位前的准备：让「表格全屏 / 重置」按钮先按真实宽度算完显隐。
 * ① 折叠块刚展开时表格还量不到宽度（display:none → 0），必须重算，否则跳过去没有「表格全屏」；
 * ② 读 scrollWidth 会强制一次布局，刚好也是 pinTo 需要的最终布局；
 * ③ 图片/字体落地还可能改变溢出判定，展开过的再补一次（幂等，只动按钮显隐，不动滚动位置）。
 */
function settleTables(expanded: boolean): void {
  syncAllFullBtns()
  if (expanded) window.setTimeout(syncAllFullBtns, 800)
}

/** 解析锚点 id → 元素：先按原文查，再按 decodeURIComponent 查。
 *
 * wiki 正文里的页内目录（official-help 的 .oh-toc 等）链接是**百分号编码**的
 * （`#%E5%85%B3%E4%BA%8E...`），而标题 id 是解码后的原文。各组件各自
 * `getElementById(href.slice(1))` 时永远查不到 → 点目录没反应。
 * 这里是全站唯一的锚点解析入口（DocOutline / MobileToc / MirrorContent 共用）。
 */
export function resolveAnchorEl(id: string): HTMLElement | null {
  if (!id) return null
  const direct = document.getElementById(id)
  if (direct) return direct
  try {
    const dec = decodeURIComponent(id)
    if (dec !== id) return document.getElementById(dec)
  } catch {
    /* 非法转义：按原文处理 */
  }
  return null
}

/** 评论区折叠状态（跨语言切换时按标题顺序 + id 还原） */
export interface CommentSectionState {
  /** 评论区标题 id（缺失时为生成 id；用于优先匹配） */
  id: string
  /** 标题在页面 .escah-cmt-heading 序列中的序号（结构同源时的兜底） */
  index: number
  open: boolean
}

/** 记录当前页所有已初始化评论区的展开/折叠状态。 */
export function captureCommentStates(root: ParentNode = document): CommentSectionState[] {
  const heads = Array.from(root.querySelectorAll<HTMLElement>('.escah-cmt-heading[aria-controls]'))
  return heads.map((h, index) => ({
    id: h.id || '',
    index,
    open: h.getAttribute('aria-expanded') === 'true',
  }))
}

/** 展开/收起某评论区标题对应的所有 .pcomment，并同步标题无障碍属性与提示文案。 */
export function setCommentSectionOpen(heading: HTMLElement, open: boolean): boolean {
  const ids = (heading.getAttribute('aria-controls') || '').split(/\s+/).filter(Boolean)
  const doc = heading.ownerDocument
  let changed = false
  for (const id of ids) {
    const pc = doc.getElementById(id)
    if (pc && pc.classList.contains('pcomment')) {
      const isOpen = pc.classList.contains('escah-cmt-open')
      if (isOpen !== open) {
        pc.classList.toggle('escah-cmt-open', open)
        changed = true
      }
    }
  }
  heading.setAttribute('aria-expanded', open ? 'true' : 'false')
  const explicit = open ? heading.dataset.cmtLabelOpen : heading.dataset.cmtLabelClose
  if (explicit) {
    heading.title = explicit
  } else {
    // 兜底：初始化前（或旧 DOM 未写 data 属性）按标题现有文案双向替换
    const t = heading.title || ''
    heading.title = open
      ? t.replace('点击展开评论', '点击收起评论').replace('クリックでコメントを表示', 'クリックでコメントを閉じる')
      : t.replace('点击收起评论', '点击展开评论').replace('クリックでコメントを閉じる', 'クリックでコメントを表示')
  }
  return changed
}

/** 把记录下来的评论区状态还原到新页面（切语言后调用）。 */
export function restoreCommentStates(
  states: CommentSectionState[] | undefined,
  root: ParentNode = document,
): boolean {
  if (!states || !states.length) return false
  const heads = Array.from(root.querySelectorAll<HTMLElement>('.escah-cmt-heading[aria-controls]'))
  if (!heads.length) return false
  const byId = new Map<string, HTMLElement>()
  for (const h of heads) if (h.id) byId.set(h.id, h)
  let changed = false
  const used = new Set<HTMLElement>()
  for (const st of states) {
    // 先按序号匹配（再核对 id），结构对不上时再按 id 兜底
    let h: HTMLElement | undefined
    const at = st.index >= 0 && st.index < heads.length ? heads[st.index] : undefined
    if (at && (!st.id || at.id === st.id)) h = at
    if (!h && st.id) h = byId.get(st.id)
    if (!h || used.has(h)) continue
    used.add(h)
    if (setCommentSectionOpen(h, st.open)) changed = true
  }
  return changed
}

/** 若锚点指向评论区标题或评论内部，先展开被折叠的 .pcomment。 */
export function expandCommentTarget(target: HTMLElement): boolean {
  const headings = Array.from(
    document.querySelectorAll<HTMLElement>('.escah-cmt-heading[aria-controls]'),
  )
  let heading: HTMLElement | null = target.closest('.escah-cmt-heading') as HTMLElement | null
  if (!heading) {
    const pc = target.closest('.pcomment') as HTMLElement | null
    if (pc && pc.id) {
      heading =
        headings.find((h) =>
          (h.getAttribute('aria-controls') || '').split(/\s+/).includes(pc.id),
        ) || null
    }
  }
  if (!heading) return false
  return setCommentSectionOpen(heading, true)
}

/** 滚动到指定 id 的标题（必要时先展开折叠块）。返回目标是否存在。 */
export function scrollToAnchor(id: string): boolean {
  if (!id) return false
  const target = resolveAnchorEl(id)
  if (!target) {
    if (typeof history.replaceState === 'function') {
      history.replaceState(null, '', '#' + id)
    }
    return false
  }

  expandCommentTarget(target)
  const expanded = expandRgnAncestors(target)
  settleTables(expanded)
  pinTo(target)

  if (typeof history.replaceState === 'function') {
    // 写回真实 id（可能是解码后的形式），避免地址栏与页面锚点不一致
    history.replaceState(null, '', '#' + target.id)
  }
  return true
}

/**
 * 带 #hash 直接打开页面时（或刷新 / 浏览器前进后退），同样先展开再定位。
 * 正文是挂载后注入的：目标暂时不存在就短暂重试 —— 用户一动手就放弃，绝不把人拽走。
 */
export function scrollToCurrentHash(): void {
  if (typeof window === 'undefined') return
  const raw = (window.location.hash || '').replace(/^#/, '')
  if (!raw) return
  let id = raw
  try {
    id = decodeURIComponent(raw)
  } catch {
    /* 保持原样 */
  }
  trackUserIntent()
  // 本次定位开始：清掉上一页遗留的用户输入标记（否则新页的 hash 定位会被直接跳过）
  userMoved = false
  let tries = 0
  const attempt = () => {
    if (userMoved) return
    const target = document.getElementById(id)
    if (!target) {
      if (tries++ < 20) window.setTimeout(attempt, 100)
      return
    }
    expandCommentTarget(target)
    settleTables(expandRgnAncestors(target))
    pinTo(target)
  }
  attempt()
}
