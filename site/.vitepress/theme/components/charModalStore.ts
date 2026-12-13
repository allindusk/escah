import { reactive } from 'vue'

let hideTimer: number | undefined

/* ---------- 「返回」= 收起固定浮窗（2026-12-13 用户反馈） ----------
   固定窗打开时按浏览器返回（手机：系统返回/侧滑；PC：返回按钮/鼠标侧键），
   用户预期是「先关掉浮窗」，而不是离开当前页面、浮窗还挂着。做法：
     · 打开固定窗时先记下滚动位置，再 pushState 一个占位条目（URL 不变）；
     · 用户按返回 → popstate → 只关窗、原地不动（滚动位置也保持）；
     · 用户点关闭/遮罩/Esc → 主动 back() 掉占位条目，并「消费」掉这次 popstate。
   关键：这次 popstate 要在 VitePress 路由处理之前被吃掉（head 里的 MODAL_BOOT
   调 onCharModalPopState 返回 true 就 stopImmediatePropagation），
   否则路由会 loadPage() 重渲染当前页、还会把滚动位置重置成顶部。 */
let historyEntry = false
let ignorePop = false
let savedScrollY = 0

function pushEntry(): void {
  if (historyEntry) return
  savedScrollY = window.scrollY
  // 记到当前条目上：万一这次 popstate 最终还是交给路由（例如浮窗没开），也能回到原位置
  window.history.replaceState(
    { ...(window.history.state || {}), scrollPosition: savedScrollY },
    '',
  )
  window.history.pushState({ ...(window.history.state || {}), escahCharModal: true }, '')
  historyEntry = true
}

function dropEntry(): void {
  if (!historyEntry) return
  historyEntry = false
  ignorePop = true
  window.history.back()
}

/** 只复位浮窗状态，不碰历史记录（历史由调用方决定） */
function resetModal(): void {
  charModalStore.visible = false
  charModalStore.mode = 'hover'
  charModalStore.anchor = null
  charModalStore.pinned = false
  charModalStore.x = null
  charModalStore.y = null
}

/** 关窗后再落回原来的滚动位置：等这一帧渲染完、手机的 sheet 滚动锁也解除 */
function restoreScroll(): void {
  const y = savedScrollY
  requestAnimationFrame(() => requestAnimationFrame(() => window.scrollTo(0, y)))
}

/**
 * popstate 处理：返回 true 表示「这次返回已被浮窗消费」，调用方（head 里的
 * MODAL_BOOT）会 stopImmediatePropagation，VitePress 路由就不会重载页面。
 */
export function onCharModalPopState(): boolean {
  if (ignorePop) {
    // 我们自己 back() 掉占位条目：浮窗早已关闭，只需要别让路由重载、并保持滚动位置
    ignorePop = false
    historyEntry = false
    restoreScroll()
    return true
  }
  if (!historyEntry) return false
  historyEntry = false
  resetModal()
  restoreScroll()
  return true
}

/* 模块求值时就装监听：theme 模块比 VitePress 路由的 createRouter() 先执行，
   因此这个 popstate 监听排在路由那个之前；我们返回 true 时 stopImmediatePropagation()
   就能让路由「这一下完全不处理」——不 loadPage、不重渲染、也不去改滚动位置。
   HMR 会重新求值本模块，所以只装一次，处理函数用 window 上的引用更新。 */
if (typeof window !== 'undefined') {
  const w = window as unknown as {
    __escahPopHandler?: () => boolean
    __escahPopInstalled?: boolean
  }
  w.__escahPopHandler = onCharModalPopState
  if (!w.__escahPopInstalled) {
    w.__escahPopInstalled = true
    window.addEventListener('popstate', (e: PopStateEvent) => {
      if (w.__escahPopHandler?.() === true) e.stopImmediatePropagation()
    })
  }
}

export interface HoverAnchor {
  left: number
  top: number
  right: number
  bottom: number
  width: number
  height: number
  mx: number
  my: number
  /* 可选：锚点所在「身份块」的右边界（角色一览里 = 画像列 + 名称列的右缘）。
     浮窗定位时以它为右边界，避免把同一行的角色名压在浮窗下面。 */
  safeRight?: number
}

/**
 * 角色详情悬浮窗全局状态。
 * 两种模式：
 *  - 'hover'  ：鼠标悬停在正文里的角色名/头像上时，贴着锚点显示的小预览窗
 *              （仅 5 项信息，不遮名字/头像，移出后自动消失）。
 *  - 'pinned' ：点击角色名/头像触发的固定大窗（全部信息、居中、可拖动、带遮罩与菜单栏）。
 */
export const charModalStore = reactive({
  visible: false,
  mode: 'hover' as 'hover' | 'pinned',
  name: '',
  // 居中默认位置；固定并拖动后使用显式坐标
  x: null as number | null,
  y: null as number | null,
  // hover 模式的锚点（触发元素的视口矩形），用于把预览窗贴在名字/头像旁边
  anchor: null as HoverAnchor | null,
  // 固定窗是否处于「可拖动 + 透明遮罩」状态（与旧版 pinned 语义一致）
  pinned: false,

  showHover(name: string, anchor: HoverAnchor) {
    window.clearTimeout(hideTimer)
    // 固定窗被悬停预览取代：把占位历史条目退掉，避免之后按返回「白按一次」
    dropEntry()
    this.name = name
    this.mode = 'hover'
    this.anchor = anchor
    this.pinned = false
    this.x = null
    this.y = null
    this.visible = true
  },
  // 鼠标在同一锚点内移动时刷新光标坐标（锚点矩形不变），
  // 让浮窗定位始终基于当前光标位置，避免用过期坐标摆放而盖住鼠标。
  updateHoverPointer(mx: number, my: number) {
    if (!this.anchor) return
    this.anchor = { ...this.anchor, mx, my }
  },
  pin(name?: string) {
    window.clearTimeout(hideTimer)
    if (name) this.name = name
    this.mode = 'pinned'
    this.anchor = null
    this.pinned = true
    this.x = null
    this.y = null
    this.visible = true
    // 手机端：占一个历史条目，让系统返回只关浮窗（见文件顶部说明）
    pushEntry()
  },
  scheduleHide() {
    if (this.mode === 'pinned') return
    window.clearTimeout(hideTimer)
    hideTimer = window.setTimeout(() => {
      if (this.mode !== 'pinned') this.visible = false
    }, 200)
  },
  cancelHide() {
    window.clearTimeout(hideTimer)
  },
  /**
   * 关闭固定窗。
   * viaNavigation=true 表示「要跳到别的页面」（如浮窗里的「详情」按钮）：
   * 此时不要 back()，否则会把刚发生的跳转撤销掉；占位条目留在历史里，
   * 从新页面返回时落到本页即可（popstate 里 historyEntry 已复位，不会误关）。
   */
  close(viaNavigation = false) {
    window.clearTimeout(hideTimer)
    this.visible = false
    this.mode = 'hover'
    this.anchor = null
    this.pinned = false
    this.x = null
    this.y = null
    if (viaNavigation) historyEntry = false
    else dropEntry()
  },
  setPos(x: number, y: number) {
    this.x = x
    this.y = y
  },
})
