/**
 * 侧栏 / 目录的「悬停才出现」滚动条，带 0.5s 淡入淡出。
 *
 * 为什么要自己画：原生滚动条的 `scrollbar-color` / `::-webkit-scrollbar-thumb`
 * 只能「瞬间切换」，CSS 没法对它们做 transition，所以想淡入淡出就必须自己画一个。
 *
 * 做法：
 *   1. 用 CSS 把两侧容器（.VPSidebar / .escah-doc-outline）的原生滚动条藏掉；
 *   2. 这里为每个容器创建一根 position: fixed 的滑块（挂在 body 上，不随内容滚动），
 *      按容器的 rect + scrollTop 计算位置与长度；
 *   3. 容器 mouseenter / mouseleave 时给滑块加/去 .is-on，透明度过渡 0.5s；
 *   4. 滑块可拖动（原生滚动条藏了，不然只能滚轮）。
 */
const HOSTS = ['.VPSidebar', '.escah-doc-outline'] as const
const THUMB_MIN = 28
const THUMB_W = 6
const FADE_MS = 500

interface Ctl {
  host: HTMLElement
  bar: HTMLElement
  hover: boolean
  /** 淡出动画期间保留 pointer-events，避免鼠标刚移到滑块上就被判成「离开」 */
  liveTimer?: number
}

const ctls: Ctl[] = []
let listenersBound = false

function bindWindow() {
  if (listenersBound) return
  listenersBound = true
  const refresh = () => ctls.forEach(sync)
  window.addEventListener('resize', refresh)
  window.addEventListener('scroll', refresh, { passive: true })
}

function ensure(host: HTMLElement): Ctl {
  const exist = ctls.find((c) => c.host === host)
  if (exist) return exist

  const bar = document.createElement('div')
  bar.className = 'escah-sb'
  document.body.appendChild(bar)

  const ctl: Ctl = { host, bar, hover: false }
  ctls.push(ctl)

  host.addEventListener('mouseenter', () => {
    ctl.hover = true
    sync(ctl)
  })
  host.addEventListener('mouseleave', () => {
    ctl.hover = false
    sync(ctl)
  })
  host.addEventListener('scroll', () => sync(ctl), { passive: true })

  // 滑块贴在容器外侧，鼠标从容器移上去时会先触发 host 的 mouseleave；
  // 这里让「指针在滑块上」也算作悬停，否则一靠近滑块它就淡出、也没法拖。
  bar.addEventListener('mouseenter', () => {
    ctl.hover = true
    sync(ctl)
  })
  bar.addEventListener('mouseleave', () => {
    ctl.hover = false
    sync(ctl)
  })

  // 拖动滑块（pointer capture 保证拖出滑块也能继续跟手）
  bar.addEventListener('pointerdown', (e) => {
    e.preventDefault()
    const startY = e.clientY
    const startTop = host.scrollTop
    const ratio = host.scrollHeight / Math.max(1, host.clientHeight)
    const onMove = (ev: PointerEvent) => {
      host.scrollTop = startTop + (ev.clientY - startY) * ratio
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  })

  return ctl
}

function sync(c: Ctl) {
  const { host, bar } = c
  const sh = host.scrollHeight
  const ch = host.clientHeight
  // 内容不足一屏 → 不需要滚动条
  if (sh <= ch + 4) {
    setOn(c, false)
    return
  }
  const rect = host.getBoundingClientRect()
  // 容器不可见（手机抽屉收起等）→ 不显示
  if (rect.right <= 0 || rect.left >= window.innerWidth || rect.width === 0) {
    setOn(c, false)
    return
  }
  const h = Math.max(THUMB_MIN, Math.round((ch * ch) / sh))
  const travel = Math.max(0, rect.height - h)
  const maxScroll = Math.max(1, sh - ch)
  const top = rect.top + travel * Math.min(1, host.scrollTop / maxScroll)

  // 滑块要按「卡片外缘」定位，不是按滚动内容 host 的外缘：
  // 右栏 host 是 .escah-doc-outline，它比卡片 .aside-container 窄 11px（左右各 10px padding），
  // 用 host.right+3 会让滑块落进卡片内部、看着像「内侧滚动条」。
  // 右栏取 .aside-container 的右缘，左栏 host(.VPSidebar) 本身就是卡片外缘。
  const edgeEl =
    host.classList.contains('escah-doc-outline')
      ? (host.closest('.VPDoc .aside-container') as HTMLElement | null)
      : null
  const edgeRight = edgeEl ? edgeEl.getBoundingClientRect().right : rect.right
  let left = edgeRight + 3
  if (left + THUMB_W > window.innerWidth - 2) left = window.innerWidth - THUMB_W - 2
  if (left < 2) left = 2

  bar.style.top = `${Math.round(top)}px`
  bar.style.height = `${h}px`
  bar.style.left = `${Math.round(left)}px`
  bar.style.right = 'auto'
  setOn(c, c.hover)
}

/** 显隐：.is-on 控制透明度；.is-live 在这 0.5s 内仍可接收指针（可继续拖 / 重新悬停） */
function setOn(c: Ctl, on: boolean) {
  c.bar.classList.toggle('is-on', on)
  if (c.liveTimer) {
    window.clearTimeout(c.liveTimer)
    c.liveTimer = undefined
  }
  if (on) {
    c.bar.classList.add('is-live')
  } else {
    c.liveTimer = window.setTimeout(() => {
      c.bar.classList.remove('is-live')
      c.liveTimer = undefined
    }, FADE_MS)
  }
}

/** 给页面上所有滚动容器补滑块（新容器出现时调用，幂等） */
function ensureHosts() {
  HOSTS.forEach((sel) => {
    document.querySelectorAll<HTMLElement>(sel).forEach((el) => ensure(el))
  })
  // 清掉已经不在页面上的（SPA 切页会重建 aside）
  for (const c of [...ctls]) {
    if (!c.host.isConnected) {
      c.bar.remove()
      ctls.splice(ctls.indexOf(c), 1)
    }
  }
  // 兜底：HMR 换过模块后旧实例留下的孤立滑块
  document.querySelectorAll<HTMLElement>('.escah-sb').forEach((el) => {
    if (!ctls.some((c) => c.bar === el)) el.remove()
  })
}

/** 首次挂载 / 路由切换后调用：补滑块 + 刷新位置 */
export function initOverlayScrollbars() {
  bindWindow()
  ensureHosts()
  ctls.forEach(sync)
}

/** 布局变化（图片加载、目录展开、滚动）后刷新；顺带补上新出现的容器 */
export function refreshOverlayScrollbars() {
  ensureHosts()
  ctls.forEach(sync)
}

export { FADE_MS }
