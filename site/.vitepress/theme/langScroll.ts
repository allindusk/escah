/**
 * 语言切换后的滚动位置恢复（2026-12-08 改为「块级锚点」）。
 *
 * 中文页 /ja 页是**同一份 frag 的两个译文**，块级结构一一对应：实测 328 对页面的
 * h1~h6 / p / li / dt / dd / pre / blockquote / table / tr / td / th / ul / ol / dl /
 * .rgn-container 序列完全一致，运行时 DOM（含表格增强插入的筛选行）也一致。
 * 因此可以比「第几个标题」恢复得更细：
 *
 *   1. 点击跨语言链接时，记下**视口顶部所在的那个块**（段落 / 列表项 / 表格行 /
 *      单元格…），以及它在该标题章节内的序号、视口顶部落在块内的相对位置（0~1）；
 *   2. 新页渲染完成后（正文是 v-html，落下得比较晚，所以要重试等待），
 *      找到同序号的块，滚到「块顶部 + 相对位置 × 块高」；
 *   3. 结构对不上时逐级退化：先按标题序号 + 旧像素偏移，最后按整页进度比例。
 *
 * 为什么用「块内相对位置」而不是固定像素：中日译文段落长度不同（中文通常更短），
 * 同一段里的固定像素会偏到下一段；按比例则仍落在同一段内。表格行/单元格高度相近，
 * 比例恢复与像素恢复几乎等价。
 *
 * 另外解决旧实现的两个盲区：
 *   · 正文开头（第一个标题之前）没有「上方标题」，旧实现只能按整页比例跳；
 *   · 标题下面一大段内容时，旧实现只有像素偏移，标题被移动后会偏。
 *
 * 只在「同 slug 换语言」时生效：普通站内跳转不动；语言链接即便带着 #锚点（VitePress 自带
 * 语言菜单会拼上当前 hash）也照常按段落恢复，并把这个已失效的 hash 清掉，避免新页先按
 * 旧章节跳一次（观感就是「切语言回到页首」）。
 */
import {
  cancelAnchorPin,
  captureCommentStates,
  captureHelpCardStates,
  captureRegionStates,
  expandCommentTarget,
  expandRgnAncestors,
  restoreCommentStates,
  restoreHelpCardStates,
  restoreRegionStates,
  type CommentSectionState,
} from './anchorNav'
import { syncAllFullBtns } from './tableEnhancer'

const KEY = 'escah:lang-scroll'
const BASE = (import.meta.env.BASE_URL || '/').replace(/\/+$/, '')

/**
 * 可作锚点的块级元素。刻意**不含裸 div**：表格增强会往单元格里插 .escah-img-row 等
 * div，包一层就多一个块，块序号会漂；.rgn-container 只认这一个类名。
 *
 * 含 tr / td / th 是为了让长表格里的位置也能落到「同一行」——只锚到 table 顶部时，
 * 中日两版表头换行/行高不同，像素偏移会差出好几行。已知局限：手动排序会移动 tbody 里
 * 的 tr（行数不变），切语言后是「同一序号的行」而非同一角色；排序状态本来就不跨页保留。
 */
const BLOCK_SEL =
  'h1,h2,h3,h4,h5,h6,p,li,dt,dd,pre,blockquote,table,tr,td,th,ul,ol,dl,.rgn-container'

type Payload = {
  /** 目标路由（base 之后的形式，如 /ja/characters.html） */
  to: string
  /** 视口上方最近标题在整页标题序列中的下标（-1 = 第一个标题之前） */
  heading: number
  /** 该标题的层级，用于校验结构是否对得上 */
  level: string
  /** 视口顶部相对该标题顶部的像素偏移（旧字段，现用于「块找不到」时的兜底） */
  offset: number
  /** 锚点块在所属章节内的序号（章节以标题所在块为第 0 个） */
  block?: number
  /** 锚点块的标签名，用于校验 */
  blockTag?: string
  /** 视口顶部在锚点块内的相对位置（0~1，块高为 0 时无意义） */
  frac?: number
  /** 视口顶部相对锚点块顶部的像素偏移（frac < 0 即「视口在块上方」时用它，不做比例缩放） */
  blockOffset?: number
  /** 整页进度（0~1），结构完全对不上时的兜底 */
  ratio: number
  /** 切换前各评论区的展开/折叠状态（按标题顺序/id 还原） */
  comments?: CommentSectionState[]
  /** 切换前各折叠块（.rgn-container）的展开状态（按文档顺序；中日结构同源） */
  regions?: boolean[]
  /** official-help 分类卡片展开状态 */
  helpCards?: boolean[]
  /** 同页版本更新刷新时保留原 #hash（语言切换时属于旧章节 hash，需要清掉） */
  keepHash?: boolean
  at: number
}

/** 把 pathname 拆成 { lang, rest }；非 /zh|ja 前缀返回 null */
function splitLocale(pathname: string): { lang: string; rest: string } | null {
  const p = pathname.startsWith(BASE) ? pathname.slice(BASE.length) : pathname
  const m = /^\/(zh|ja)(\/.*)?$/.exec(p)
  if (!m) return null
  return { lang: m[1], rest: m[2] || '/' }
}

/** 正文块序列（按文档顺序），语言切换后靠它对齐 */
function blockList(): HTMLElement[] {
  const doc = document.querySelector('.vp-doc')
  if (!doc) return []
  return Array.from(doc.querySelectorAll<HTMLElement>(BLOCK_SEL))
}

const isHeading = (el: HTMLElement) => /^H[1-6]$/.test(el.tagName)

/** 标题在块序列里的下标（标题本身也是块） */
function headingPositions(list: HTMLElement[]): number[] {
  const out: number[] = []
  for (let i = 0; i < list.length; i++) if (isHeading(list[i])) out.push(i)
  return out
}

function maxScroll(): number {
  return Math.max(0, document.documentElement.scrollHeight - window.innerHeight)
}

function snapshot(to: string): Payload | null {
  const list = blockList()
  if (!list.length) return null
  const y = window.scrollY

  // 找「视口顶部所在」的块：文档顺序里最后一个「可见且顶部不高于视口顶部」的块。
  // 折叠 region 里的块（display:none）宽高恒为 0，必须跳过，否则它们会把锚点拉到页首。
  // 嵌套块顶部常常相同（td 与它里面的 p），取最后一个 = 最深的那个，恢复最准。
  let ai = -1
  let firstVisible = -1
  for (let i = 0; i < list.length; i++) {
    const r = list[i].getBoundingClientRect()
    if (r.width === 0 && r.height === 0) continue
    if (firstVisible < 0) firstVisible = i
    if (r.top + y <= y + 2) ai = i
  }
  // 整页还在顶部、正文第一块落在视口下方：锚到第一块，偏移为负（恢复时会被夹到 0）
  if (ai < 0) ai = firstVisible
  if (ai < 0) return null

  const anchor = list[ai]
  const aRect = anchor.getBoundingClientRect()
  const aTop = aRect.top + y
  const aH = aRect.height

  const hps = headingPositions(list)
  let hi = -1
  for (let k = 0; k < hps.length; k++) if (hps[k] <= ai) hi = k
  const startPos = hi >= 0 ? hps[hi] : 0
  const hEl = hi >= 0 ? list[startPos] : null
  const hTop = hEl ? hEl.getBoundingClientRect().top + y : 0

  return {
    to,
    heading: hi,
    level: hEl ? hEl.tagName : '',
    offset: hEl ? y - hTop : y,
    block: ai - startPos,
    blockTag: anchor.tagName,
    // 极少数情况下视口顶部在块上方（页面顶部）或块下方（下一块被折叠）：夹到 [-1, 2]，
    // 恢复时再按新块高换算，不会算出离谱位置。
    frac: aH > 0 ? Math.max(-1, Math.min(2, (y - aTop) / aH)) : 0,
    blockOffset: y - aTop,
    ratio: maxScroll() > 0 ? y / maxScroll() : 0,
    comments: captureCommentStates(),
    regions: captureRegionStates(),
    helpCards: captureHelpCardStates(),
    at: Date.now(),
  }
}

/** 正在执行「语言切换/版本刷新」的阅读状态还原：此时不要让 #hash 自动定位来抢滚动。 */
let restoringScroll = false

export function isScrollRestoreActive(): boolean {
  return restoringScroll
}

/** 读取当前还没被还原流程消费的阅读状态（用于 MirrorContent 判断要不要跳过 hash 定位）。 */
export function hasPendingScrollRestore(): boolean {
  try {
    const raw = sessionStorage.getItem(KEY)
    if (!raw) return false
    const p = JSON.parse(raw) as Payload
    if (Date.now() - p.at > 120_000) return false
    const cur = splitLocale(location.pathname)
    return !!cur && p.to === `/${cur.lang}${cur.rest}`
  } catch {
    return false
  }
}

/** 版本更新触发整页刷新前调用：记录当前页的折叠状态与阅读位置，供新页面加载后恢复。 */
export function saveScrollStateForReload(): boolean {
  if (typeof window === 'undefined') return false
  const cur = splitLocale(location.pathname)
  if (!cur) return false
  const p = snapshot(`/${cur.lang}${cur.rest}`)
  if (!p) return false
  p.keepHash = true
  try {
    sessionStorage.setItem(KEY, JSON.stringify(p))
    return true
  } catch {
    return false
  }
}

/** 用户自己动了页面就不要再校正（避免抢走用户操作） */
let moved = false
function watchUserScroll() {
  moved = false
  const stop = () => {
    moved = true
    window.removeEventListener('wheel', stop)
    window.removeEventListener('touchstart', stop)
    window.removeEventListener('pointerdown', stop)
    window.removeEventListener('keydown', stop)
  }
  window.addEventListener('wheel', stop, { passive: true })
  window.addEventListener('touchstart', stop, { passive: true })
  window.addEventListener('pointerdown', stop, { passive: true })
  window.addEventListener('keydown', stop)
}

function jumpTo(y: number) {
  const target = Math.max(0, Math.min(y, maxScroll()))
  window.scrollTo({ top: target, behavior: 'auto' })
}

/** 新一轮定位作废旧的一轮，避免两次 apply 的校正循环互相拉扯 */
let pinToken = 0

/* 还原后延迟布局（推文/视频卡片异步加载、图片加载、表格增强）会把锚点块顶走：
   在还原后的短时间内观察正文高度变化，变了就重新钉一次；用户一动就停。 */
let layoutObserver: ResizeObserver | null = null
let layoutObsTimer: number | null = null
function stopLayoutObserver() {
  if (layoutObserver) {
    layoutObserver.disconnect()
    layoutObserver = null
  }
  if (layoutObsTimer !== null) {
    window.clearTimeout(layoutObsTimer)
    layoutObsTimer = null
  }
}
function observeLayout(p: Payload) {
  stopLayoutObserver()
  if (typeof ResizeObserver === 'undefined') return
  const target = document.querySelector('.vp-doc')
  if (!target) return
  let scheduled = false
  layoutObserver = new ResizeObserver(() => {
    if (moved || scheduled) return
    scheduled = true
    window.setTimeout(() => {
      scheduled = false
      if (moved) return
      const cur = splitLocale(location.pathname)
      if (!cur || `/${cur.lang}${cur.rest}` !== p.to) {
        stopLayoutObserver()
        return
      }
      apply(p)
    }, 60)
  })
  layoutObserver.observe(target)
  // 最多观察 8 秒：覆盖推文接口较慢（但未超时）才返回的情形；之后即使再变也不抢滚动
  layoutObsTimer = window.setTimeout(stopLayoutObserver, 8000)
}

/**
 * 把 target 钉在「target 顶部 + offset()」处，最多 1.8s。
 * 只写有偏差的帧（图片/字体/表格迟到的重排会把目标顶走，稳定后一个字节都不写）。
 */
function pinTo(target: HTMLElement, offset: () => number) {
  const token = (pinToken += 1)
  const deadline = performance.now() + 1800
  const step = () => {
    if (token !== pinToken || moved || !target.isConnected) return
    const r = target.getBoundingClientRect()
    // 目标不可见（display:none）时 rect 恒为 (0,0)：再按「scrollY + 偏移」算，
    // 每一帧都会把页面往下推一截（实测 1.8s 能跑出 2000px）。直接停手。
    if (r.width === 0 && r.height === 0) return
    const want = r.top + window.scrollY + offset()
    if (Math.abs(want - window.scrollY) > 1) jumpTo(want)
    if (performance.now() < deadline) window.setTimeout(step, 40)
  }
  step()
}

function apply(p: Payload) {
  if (moved) return
  const list = blockList()
  if (!list.length) return
  const hps = headingPositions(list)

  // ① 先定位章节：标题序号 + 层级都要对得上，否则整页比例兜底
  let startPos = 0
  let headingEl: HTMLElement | null = null
  if (p.heading >= 0) {
    if (p.heading < hps.length && list[hps[p.heading]].tagName === p.level) {
      startPos = hps[p.heading]
      headingEl = list[startPos]
    } else {
      jumpTo(p.ratio * maxScroll())
      return
    }
  }

  // ② 再找章节内的锚点块：序号对不上时在章节内就近找同标签块
  let target: HTMLElement | null = null
  if (typeof p.block === 'number' && p.block >= 0) {
    const secEnd = (() => {
      const next = p.heading >= 0 ? hps[p.heading + 1] : hps[0]
      return next === undefined ? list.length : next
    })()
    const at = startPos + p.block
    const cand = list[at]
    if (cand && cand.tagName === p.blockTag) {
      target = cand
    } else {
      for (let d = 1; d < 60 && !target; d++) {
        const lo = at - d
        const hi = at + d
        if (lo >= startPos && lo < list.length && list[lo].tagName === p.blockTag) target = list[lo]
        else if (hi < secEnd && list[hi].tagName === p.blockTag) target = list[hi]
      }
    }
  }

  // ③ 块找不到：退回旧行为（标题 + 像素偏移），再不行整页比例
  const fallback = () => {
    if (headingEl && headingEl.getClientRects().length > 0) {
      pinTo(headingEl, () => p.offset)
      return
    }
    jumpTo(p.ratio * maxScroll())
  }
  if (!target) {
    fallback()
    return
  }

  // ④ 目标若在**收起的** region 内容里（height=0），先展开再定位；展开会让表格工具栏的
  //    「全屏/重置」按钮需要重算，否则跳过去看不到按钮。
  //    ⚠️ 只在目标真的不可见时展开：折叠态下 .rgn-description 里的说明文字是可见的，
  //    它也挂在 .rgn-container 下，无条件展开会把说明文字藏起来、锚点直接失效。
  if (target.getClientRects().length === 0) {
    const cmtOpened = expandCommentTarget(target)
    const rgnOpened = expandRgnAncestors(target)
    if (cmtOpened || rgnOpened) syncAllFullBtns()
    // 展开后仍然量不到（空内容 / 该 region 本来就展开着而目标在隐藏的说明区）→ 退回标题
    if (target.getClientRects().length === 0) {
      fallback()
      return
    }
  }

  const frac = typeof p.frac === 'number' ? p.frac : 0
  const px = typeof p.blockOffset === 'number' ? p.blockOffset : p.offset
  pinTo(target, () => {
    // 视口在块上方（页面顶部的空白区）时不能用比例：那段空白与块自身高度无关，
    // 按比例换算会被另一种语言的标题/段落高度放大（实测 y=0 会变成 y=65）。
    if (frac < 0) return px
    const h = target!.getBoundingClientRect().height
    return h > 0 ? frac * h : px
  })
}

/**
 * ⚠️ 真实点击时，click 事件跑到我们（document 捕获）这里之前，VitePress 已经在 window
 * 捕获阶段 preventDefault 并调了 router.go()；go() 开头是 `await onBeforeRouteChange`，
 * 这个微任务会在两个 capture 监听器之间执行完 → history.pushState 已把 location 换成
 * **新语言**的路径。此时再拿 location.pathname 判断「是不是同 slug 换语言」，就会看到
 * `cur.lang === next.lang` 而直接 return，阅读位置根本没记录（症状：切语言回页首）。
 *
 * 合成事件 element.click() 不经过这个微任务时序，所以用脚本点击测试是测不出来的 ——
 * 必须在 pointerdown / keydown（导航发生之前）就把当前路径记下来。
 */
let preNavPath = ''
let preNavAt = 0

function rememberPreNavPath(e: Event) {
  const a = (e.target as HTMLElement | null)?.closest?.('a') as HTMLAnchorElement | null
  preNavPath = a ? location.pathname : ''
  preNavAt = Date.now()
}

/**
 * 捕获「同页换语言」的点击。只记一次，点击后 VitePress 会自己 push 到目标路由。
 */
export function initLangScroll() {
  document.addEventListener('pointerdown', rememberPreNavPath, true)
  // 老内核（X5 / 旧 WebView）没有 pointerdown 时用 mousedown 兜底
  document.addEventListener('mousedown', rememberPreNavPath, true)
  // 键盘激活（链接聚焦时按 Enter）没有 pointerdown，keydown 同样早于 go()
  window.addEventListener('keydown', rememberPreNavPath, true)

  document.addEventListener(
    'click',
    (e: MouseEvent) => {
      // 先把 pointerdown/keydown 记下的「切换前」路径取走（见 rememberPreNavPath），
      // 任何一次 click 都消费掉，免得留到下一次点击被误用。
      const navPath = preNavPath && Date.now() - preNavAt < 5000 ? preNavPath : ''
      preNavPath = ''
      // ⚠️ 不能拦 e.defaultPrevented：VitePress 的路由拦截在 window 捕获阶段就先
      // preventDefault 了站内链接，等我们（document 捕获）跑到时它已经是 true。
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
      const a = (e.target as HTMLElement | null)?.closest?.('a') as HTMLAnchorElement | null
      if (!a || a.target === '_blank') return
      const href = a.getAttribute('href')
      if (!href || href.startsWith('#')) return
      let url: URL
      try {
        url = new URL(href, location.href)
      } catch {
        return
      }
      if (url.origin !== location.origin) return
      // 真实点击时 location 已经是新路径了，必须用 pointerdown 记下的旧路径
      const cur = splitLocale(navPath || location.pathname)
      const next = splitLocale(url.pathname)
      if (!cur || !next || cur.lang === next.lang || next.rest !== cur.rest) return
      // ⚠️ 目标链接可能带 #hash（VitePress 自带语言菜单会拼上当前 hash）：只按 pathname
      // 记录阅读位置，不能因为它有 hash 就放弃——否则切语言时新页会按旧 hash 跳章节
      // （用户从别处滚过来的话就是「跳回页首」）。LangToggle 已不拼 hash。
      const p = snapshot(`/${next.lang}${next.rest}`)
      if (!p) return
      try {
        sessionStorage.setItem(KEY, JSON.stringify(p))
      } catch {
        /* 隐私模式下写不进去就算了 */
      }
    },
    true,
  )
}

/**
 * 路由变化后调用：如果这次跳转正是被记录的语言切换，就恢复滚动位置。
 * 正文晚到 → 轮询等它落地（最多 ~1s）；表格增强等迟到结构可能改变块序号，
 * 再补一次 re-apply（token 会让前一轮的校正循环自动作废）。
 */
export function restoreLangScroll(routePath: string) {
  stopLayoutObserver()
  restoringScroll = false
  let p: Payload | null = null
  try {
    const raw = sessionStorage.getItem(KEY)
    if (raw) p = JSON.parse(raw) as Payload
  } catch {
    p = null
  }
  if (!p) return
  if (Date.now() - p.at > 120_000) {
    sessionStorage.removeItem(KEY)
    return
  }
  // VitePress 的 route.path 是**带 base** 的（/escah/ja/xxx.html），而且 hash、search
  // 也会被拼进 path（router.js 的 normalizeHref = pathname + search + hash），
  // 跟 payload 里的纯路径比对前必须剥掉，否则「带 #锚点切语言」永远匹配不上、直接不恢复。
  const routeNoBaseRaw = routePath.startsWith(BASE) ? routePath.slice(BASE.length) || '/' : routePath
  const routeNoBase = routeNoBaseRaw.split('#')[0].split('?')[0] || '/'
  if (p.to !== routeNoBase) {
    // 这次跳转不是那次语言切换（用户又点了别处），记录作废，别在另页乱恢复
    sessionStorage.removeItem(KEY)
    return
  }
  sessionStorage.removeItem(KEY)
  watchUserScroll()
  restoringScroll = true
  window.setTimeout(() => { restoringScroll = false }, 3000)

  // 语言链接可能带着「上一个章节」的 #hash。位置改由块级锚点恢复，旧 hash 只会让新页
  // 先跳到旧章节、并让 reload 回到错误位置，这里直接清掉；同时作废可能已经启动的
  // 页内锚点定位循环（它只在 hash 非空时才跑，但清 hash 可能晚于它启动）。
  // 版本更新刷新是同页刷新，原来的 #hash 有意义，keepHash 时保留地址栏锚点。
  cancelAnchorPin()
  if (location.hash && !p.keepHash) {
    try {
      history.replaceState(null, '', location.pathname + location.search)
    } catch {
      /* 个别环境禁 replaceState，忽略 */
    }
  }

  let tries = 0
  const run = () => {
    const doc = document.querySelector('.vp-doc')
    const mirror = document.querySelector<HTMLElement>('.mirror-content')
    // 等正文渲染 + MirrorContent.processEl（含评论区初始化）完成后再还原，
    // 否则新页评论区仍处于默认折叠态、块序号/高度都对不上。
    const ready = !mirror || mirror.dataset.escahReadyPath === location.pathname
    if ((!doc || (doc.textContent || '').trim().length < 20 || !ready) && tries++ < 20) {
      window.setTimeout(run, 80)
      return
    }
    const rgnChanged = restoreRegionStates((p as Payload).regions)
    const helpChanged = restoreHelpCardStates((p as Payload).helpCards)
    const cmtChanged = restoreCommentStates((p as Payload).comments)
    if (rgnChanged || helpChanged || cmtChanged) {
      syncAllFullBtns()
      requestAnimationFrame(() => syncAllFullBtns())
    }
    apply(p as Payload)
    observeLayout(p as Payload)
    window.setTimeout(() => apply(p as Payload), 400)
    window.setTimeout(() => apply(p as Payload), 1100)
  }
  run()
}
