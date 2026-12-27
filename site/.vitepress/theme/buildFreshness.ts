/**
 * 页面级版本检查：
 * 构建时每页 HTML 内嵌 <meta name="escah-page-version" content="内容哈希">，
 * 同时产出 /ver/<路径>.ver（内容同哈希），HTML 本身给浏览器缓存（避免每次刷新重下整页）。
 *
 * 页面启动 / 回到前台 / 恢复标签页 / 每 5 分钟时，无缓存拉取本页 .ver（仅十几字节）：
 * - 与本页版本一致：什么都不做，普通刷新直接走本地 HTML 缓存；
 * - 不一致：带 ?_v=<新版本> 导航取新 HTML；新页面加载后预热干净 URL 的缓存并去掉 _v，
 *   这样下一次普通刷新也能直接拿到新版缓存，不会陷入「旧缓存→反复刷新」循环。
 * 30 秒内不重复尝试，避免部署传播瞬间服务端 HTML 与 .ver 不同步时刷新循环。
 * 换新前复用 RouteLoading 提示组件（立即显示），文案明确提示「当前页面发现新版本，正在更新…」。
 */
import { startRouteLoading } from './components/routeLoadingState'
import { saveScrollStateForReload } from './langScroll'

const RELOAD_GUARD_PREFIX = 'escah-build-reload:'
const CHECK_INTERVAL_MS = 5 * 60 * 1000
const RETRY_GUARD_MS = 30 * 1000

function pageVersionUrl(): string {
  const raw = import.meta.env.BASE_URL || '/'
  const base = raw.endsWith('/') ? raw : `${raw}/`
  let path = window.location.pathname
  if (path.startsWith(base)) path = path.slice(base.length)
  else if (path === base.slice(0, -1)) path = ''
  else if (path.startsWith('/')) path = path.slice(1)

  const trailing = path.endsWith('/')
  let rel = path.replace(/\/+$/, '')
  if (rel.endsWith('.html')) rel = rel.slice(0, -5)
  if (!rel) rel = 'index'
  else if (trailing) rel += '/index'
  return `${base}ver/${rel}.ver?t=${Date.now()}`
}

async function fetchRemotePageVersion(): Promise<string | null> {
  try {
    const res = await fetch(pageVersionUrl(), { cache: 'no-store' })
    if (!res.ok) return null
    const text = (await res.text()).trim()
    return /^[0-9a-f]{8,64}$/.test(text) ? text : null
  } catch {
    return null
  }
}

function readLocalPageVersion(): string {
  try {
    const el = document.querySelector<HTMLMetaElement>('meta[name="escah-page-version"]')
    return (el?.content || '').trim()
  } catch {
    return ''
  }
}

/** 带 _v 加载完新版后：把干净 URL 的新 HTML 写进 HTTP 缓存，再移除地址栏参数。 */
async function settleCleanUrl(localId: string): Promise<void> {
  try {
    const u = new URL(window.location.href)
    if (u.searchParams.get('_v') !== localId) return
    u.searchParams.delete('_v')
    try {
      await fetch(u.toString(), { cache: 'reload' })
    } catch {
      /* 预热失败不回滚页面；下次刷新仍会由版本检查兜底 */
    }
    const cur = new URL(window.location.href)
    if (cur.searchParams.get('_v') === localId) {
      cur.searchParams.delete('_v')
      window.history.replaceState(window.history.state, '', cur.pathname + cur.search + cur.hash)
    }
  } catch {
    /* 忽略 */
  }
}

export function initBuildFreshness(): void {
  if (typeof window === 'undefined' || !import.meta.env.PROD) return
  const localId = readLocalPageVersion()
  if (!localId) return
  // 页面级 meta 只属于首次整页加载的文档。VitePress 的站内 SPA 换页不会替换 <head>
  // 里构建时写死的 escah-page-version，继续拿它和别的页面 .ver 比会误判成「发现新版本」并
  // 触发整页刷新；因此这里记住文档所属 pathname，只对当前文档页做版本检查，站内 SPA
  // 换到的页面等下次整页刷新/新标签打开时再按该页自己的 meta 校验。
  const documentPath = window.location.pathname

  void settleCleanUrl(localId)

  let checking = false
  const check = async () => {
    if (checking || document.visibilityState === 'hidden') return
    if (window.location.pathname !== documentPath) return
    checking = true
    try {
      const remote = await fetchRemotePageVersion()
      if (!remote) return
      if (remote === localId) return
      const guardKey = `${RELOAD_GUARD_PREFIX}${documentPath}:${remote}`
      try {
        const last = Number(sessionStorage.getItem(guardKey) || 0)
        if (Date.now() - last < RETRY_GUARD_MS) return
        sessionStorage.setItem(guardKey, String(Date.now()))
      } catch {
        /* 私密模式下 sessionStorage 不可用时仍尝试刷新一次 */
      }
      const u = new URL(window.location.href)
      // 已经带着同一个 _v 目标来过仍拿到旧文档：不再重复弹提示触发定向刷新循环。
      if (u.searchParams.get('_v') === remote) return
      u.searchParams.set('_v', remote)
      // 刷新前先记下当前阅读位置/展开的折叠块，新页面启动后由 langScroll 还原。
      saveScrollStateForReload()
      // 复用站内换页的加载提示组件，立即出现并明确告知是版本变化，避免旧页静默闪一下才换新。
      startRouteLoading({ immediate: true, versionUpdate: true })
      window.location.replace(u.toString())
    } finally {
      checking = false
    }
  }

  window.setTimeout(check, 1200)
  window.addEventListener('pageshow', (e) => { if (e.persisted) check() })
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') check()
  })
  window.setInterval(check, CHECK_INTERVAL_MS)
}