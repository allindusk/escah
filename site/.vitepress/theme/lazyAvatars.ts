/**
 * 角色头像受控懒加载（列表页快速拖动不卡）。
 *
 * 原生 `loading="lazy"` 只决定「要不要加载」，不限制「同时加载多少」：
 * 角色一览有 450 张头像，快速拖过整页时浏览器会在一秒内触发 350+ 张请求，
 * 响应集中回来后又集中解码/绘制，单帧掉到 140–220ms，表现为拖动时「卡一下」。
 *
 * 这里接管列表头像（img[data-avatar]）的加载节奏：
 *  - 距视口 600px 内才进入队列（约提前 5 行）；
 *  - 同时最多 6 张在加载；
 *  - 快速拖动经过但已离开视口附近的排队项直接取消，不浪费加载；
 *  - 首屏视口内的头像保持原生加载（不接管，避免首屏空白/闪一下）。
 *
 * 未接管/无 JS 时仍是原生 loading="lazy"，SSR 静态 HTML 行为不变。
 */

const PLACEHOLDER =
  'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='
const MAX_CONCURRENT = 6
const ROOT_MARGIN_PX = 600
// 图片需在视口附近停留这么久才真正开始加载：快速拖动时每行只停留 1~3 帧（约 50ms），
// 定时器会在离开时被清掉，不会被加载；停下/慢滚时停留超过 DWELL_MS 才排队。
const DWELL_MS = 100
const MAX_SCAN = 6000

type LazyState = 'wait' | 'queued' | 'loading' | 'done'

let observer: IntersectionObserver | null = null
let queue: HTMLImageElement[] = []
let inFlight = new Set<HTMLImageElement>()
let visible = new Set<HTMLImageElement>()
let dwellTimers = new Map<HTMLImageElement, number>()
let generation = 0

function setState(img: HTMLImageElement, state: LazyState): void {
  img.dataset.escahLazyState = state
}

/** 占位中（不可见/排队中）返回 true：此时 src 是占位图，不应参与原图尺寸修正/灯箱 */
export function isAvatarLazyPending(img: HTMLImageElement): boolean {
  const st = img.dataset.escahLazyState
  return st === 'wait' || st === 'queued'
}

function removeFromQueue(img: HTMLImageElement): void {
  const i = queue.indexOf(img)
  if (i >= 0) queue.splice(i, 1)
}

function loadNow(img: HTMLImageElement, gen: number): void {
  const src = img.dataset.lazySrc
  if (!src) {
    setState(img, 'done')
    return
  }
  setState(img, 'loading')
  inFlight.add(img)
  const done = () => {
    if (gen !== generation) return
    inFlight.delete(img)
    // 失败也标 done：避免反复重试/占满并发槽位
    setState(img, 'done')
    pump()
  }
  img.addEventListener('load', done, { once: true })
  img.addEventListener('error', done, { once: true })
  const srcset = img.dataset.lazySrcset
  const sizes = img.dataset.lazySizes
  delete img.dataset.lazySrc
  delete img.dataset.lazySrcset
  delete img.dataset.lazySizes
  if (srcset) {
    img.setAttribute('srcset', srcset)
    if (sizes) img.setAttribute('sizes', sizes)
  }
  img.setAttribute('src', src)
}

function pump(): void {
  const gen = generation
  while (inFlight.size < MAX_CONCURRENT && queue.length) {
    const img = queue.shift() as HTMLImageElement
    if (!img.isConnected || img.dataset.escahLazyState !== 'queued') continue
    loadNow(img, gen)
  }
}

/** SPA 切页 / v-html 更新时断开旧观察器（旧图元随节点移除，不需要还原） */
export function destroyLazyAvatars(): void {
  generation++
  observer?.disconnect()
  observer = null
  for (const t of dwellTimers.values()) window.clearTimeout(t)
  dwellTimers.clear()
  visible.clear()
  queue = []
  inFlight = new Set()
}

/** 扫描 root 内头像并接管视口外的加载节奏（幂等，route/html 更新后可重复调用） */
export function setupLazyAvatars(root: HTMLElement): void {
  destroyLazyAvatars()
  if (typeof IntersectionObserver === 'undefined') return

  const gen = generation
  const vh = window.innerHeight || 900
  const imgs = Array.from(
    root.querySelectorAll<HTMLImageElement>('img[data-avatar]')
  ).slice(0, MAX_SCAN)
  const toObserve: HTMLImageElement[] = []

  for (const img of imgs) {
    // 已由动画媒体模块管理 / 没有尺寸属性（占位会塌陷）/ 已加载或已开始加载的不动
    if (img.hasAttribute('data-anim-src')) continue
    if (!img.hasAttribute('width') || !img.hasAttribute('height')) continue
    if (img.dataset.escahLazyState) continue
    if (img.complete && img.naturalWidth > 0) continue
    const realSrc = img.getAttribute('src')
    if (!realSrc || realSrc === PLACEHOLDER) continue

    // 首屏视口附近（含上下 600px）保持原生 loading=lazy：不接管，避免首屏空白/闪烁
    const r = img.getBoundingClientRect()
    if (r.width > 0 && r.height > 0 && r.bottom > -ROOT_MARGIN_PX && r.top < vh + ROOT_MARGIN_PX) {
      continue
    }

    // 接管：保存原 src 并换成透明占位图（width/height 属性保住布局，行高不抖）
    setState(img, 'wait')
    img.dataset.lazySrc = realSrc
    const srcset = img.getAttribute('srcset')
    if (srcset) {
      img.dataset.lazySrcset = srcset
      img.removeAttribute('srcset')
    }
    const sizes = img.getAttribute('sizes')
    if (sizes) {
      img.dataset.lazySizes = sizes
      img.removeAttribute('sizes')
    }
    img.removeAttribute('loading')
    img.setAttribute('src', PLACEHOLDER)
    toObserve.push(img)
  }
  if (!toObserve.length) return

  observer = new IntersectionObserver(
    (entries) => {
      if (gen !== generation) return
      for (const e of entries) {
        const img = e.target as HTMLImageElement
        const st = img.dataset.escahLazyState
        if (st === 'done' || st === 'loading') continue
        if (e.isIntersecting) {
          visible.add(img)
          if (st === 'wait' && !dwellTimers.has(img)) {
            const timer = window.setTimeout(() => {
              dwellTimers.delete(img)
              if (gen !== generation) return
              if (!visible.has(img)) return
              if (img.dataset.escahLazyState !== 'wait') return
              setState(img, 'queued')
              queue.push(img)
              pump()
            }, DWELL_MS)
            dwellTimers.set(img, timer)
          }
        } else {
          visible.delete(img)
          const timer = dwellTimers.get(img)
          if (timer !== undefined) {
            window.clearTimeout(timer)
            dwellTimers.delete(img)
          }
          if (img.dataset.escahLazyState === 'queued') {
            // 快速拖动已经滑过：取消排队，等真正停下/再看回来时再加载
            setState(img, 'wait')
            removeFromQueue(img)
          }
        }
      }
      pump()
    },
    { root: null, rootMargin: `${ROOT_MARGIN_PX}px 0px ${ROOT_MARGIN_PX}px 0px`, threshold: 0 }
  )
  toObserve.forEach((img) => observer?.observe(img))
}
