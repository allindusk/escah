/**
 * PukiWiki 镜像页里的推文嵌入（blockquote.twitter-tweet）由站点自行渲染。
 *
 * 原站靠 Twitter 的 widgets.js 把 <blockquote class="twitter-tweet"> 变成卡片，
 * 镜像站剥离了脚本且从不加载 widgets.js；即使加载，X 的 embed 接口也常被墙/限流，
 * 展开后只剩一个空 blockquote。这里改为在客户端按需（展开折叠块时）拉取
 * api.fxtwitter.com 的推文 JSON，用站内样式渲染卡片，并把成功结果缓存在
 * localStorage；拿不到（删除/404/超时/网络错误）或链接本身缺 ID 时，绝不留下空白，
 * 而是给出「请前往原站点查看」的提示与可点击链接（原推文 / wiki 原页 / 官方账号）。
 */
type TwLocale = 'ja' | 'zh'

export interface TwCtx {
  locale: TwLocale
  sourceUrl?: string
}

type TwData = {
  url: string
  text: string
  createdAt: number
  author: { name: string; screenName: string; avatar: string }
  photos: string[]
  likes: number | null
  retweets: number | null
}

type TwResult =
  | { status: 'ok'; data: TwData }
  | { status: 'notfound' }
  | { status: 'fail'; reason: TwFailReason }

type TwFailReason =
  | { kind: 'timeout'; ms: number }
  | { kind: 'network'; detail: string }
  | { kind: 'http'; status: number }
  | { kind: 'bad-response' }

const CACHE_PREFIX = 'escah:tw:v1:'
const CACHE_TTL_MS = 7 * 24 * 3600 * 1000
const FAIL_TTL_MS = 60 * 1000
const FETCH_TIMEOUT_MS = 12000
const MAX_CONCURRENT = 4

const STRINGS: Record<TwLocale, Record<string, string>> = {
  zh: {
    loading: '正在加载推文…',
    failPrefix: '推文加载失败：',
    notfound: '该推文不存在、已被删除或不可查看（HTTP 404），请前往原站点查看。',
    missing: '该处推文链接不完整（缺少推文 ID），请前往原站点查看。',
    timeout: '请求超时（{ms} 秒内未收到响应），请前往原站点查看。',
    network: '网络请求失败（可能被当前网络环境拦截或 DNS 解析失败），请前往原站点查看。',
    http: '接口返回 HTTP {status}{hint}，请前往原站点查看。',
    http429Hint: '（请求过于频繁）',
    http5xxHint: '（服务暂时不可用）',
    httpOtherHint: '（请求被拒绝或异常）',
    badResponse: '接口返回的数据格式异常，请前往原站点查看。',
    retry: '重试',
    viewTweet: '查看原推文 ↗',
    viewSource: '前往原站点 ↗',
    viewAccount: '官方 X 账号 ↗',
    openInX: '在 X 上查看 ↗',
  },
  ja: {
    loading: 'ツイートを読み込み中…',
    failPrefix: 'ツイートの読み込みに失敗しました：',
    notfound: 'このツイートは存在しないか、削除・非公開になっています（HTTP 404）。元サイトでご確認ください。',
    missing: 'ツイートのリンクが不完全です（ツイート ID がありません）。元サイトでご確認ください。',
    timeout: 'リクエストがタイムアウトしました（{ms} 秒以内に応答なし）。元サイトでご確認ください。',
    network: 'ネットワーク要求に失敗しました（ネットワーク環境でブロックされたか DNS 解決失敗の可能性）。元サイトでご確認ください。',
    http: 'API が HTTP {status}{hint} を返しました。元サイトでご確認ください。',
    http429Hint: '（リクエスト過多）',
    http5xxHint: '（サービス一時停止）',
    httpOtherHint: '（リクエスト拒否または異常）',
    badResponse: 'API の応答データを解析できませんでした。元サイトでご確認ください。',
    retry: '再試行',
    viewTweet: '元のツイートを見る ↗',
    viewSource: '元サイトを見る ↗',
    viewAccount: '公式 X アカウント ↗',
    openInX: 'X で見る ↗',
  },
}

/* ---------------- 并发控制 ---------------- */
let active = 0
const waiting: (() => void)[] = []
function schedule<T>(task: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const run = () => {
      active++
      task().then(resolve, reject).finally(() => {
        active--
        const next = waiting.shift()
        if (next) next()
      })
    }
    if (active < MAX_CONCURRENT) run()
    else waiting.push(run)
  })
}

/* ---------------- 缓存与去重 ---------------- */
const memCache = new Map<string, TwData>()
const failCache = new Map<string, { at: number; result: TwResult }>()
const inflight = new Map<string, Promise<TwResult>>()

function readCache(id: string): TwData | null {
  const mem = memCache.get(id)
  if (mem) return mem
  try {
    const raw = localStorage.getItem(CACHE_PREFIX + id)
    if (!raw) return null
    const obj = JSON.parse(raw) as { t?: number; d?: TwData }
    if (!obj || !obj.d || typeof obj.t !== 'number') return null
    if (Date.now() - obj.t > CACHE_TTL_MS) {
      localStorage.removeItem(CACHE_PREFIX + id)
      return null
    }
    memCache.set(id, obj.d)
    return obj.d
  } catch {
    return null
  }
}

function writeCache(id: string, data: TwData) {
  memCache.set(id, data)
  try {
    localStorage.setItem(CACHE_PREFIX + id, JSON.stringify({ t: Date.now(), d: data }))
  } catch {
    /* 隐私模式 / 配额满：仅用内存缓存 */
  }
}

/* ---------------- 文案 / 工具 ---------------- */
function ctxFromEl(el: HTMLElement): TwCtx {
  const root = el.closest('.mirror-content') as HTMLElement | null
  return {
    locale: root?.dataset.twLocale === 'ja' ? 'ja' : 'zh',
    sourceUrl: root?.dataset.twSource || undefined,
  }
}
function t(ctx: TwCtx, key: keyof (typeof STRINGS)['zh']): string {
  return STRINGS[ctx.locale][key] || STRINGS.zh[key]
}
function el(tag: string, cls?: string): HTMLElement {
  const n = document.createElement(tag)
  if (cls) n.className = cls
  return n
}
function safeHttpUrl(u: unknown): string {
  if (typeof u !== 'string') return ''
  try {
    const url = new URL(u)
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.toString() : ''
  } catch {
    return ''
  }
}
function link(href: string, label: string, cls = 'escah-tw-link'): HTMLAnchorElement {
  const a = document.createElement('a')
  a.className = cls
  a.href = href
  a.target = '_blank'
  a.rel = 'noopener noreferrer'
  a.textContent = label
  return a
}
function fmtDate(ts: number): string {
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return ''
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
function sizedPhoto(url: string, size: 'medium' | 'small' | 'large'): string {
  const safe = safeHttpUrl(url)
  if (!safe) return ''
  try {
    const u = new URL(safe)
    if (/(^|\.)twimg\.com$/i.test(u.hostname)) u.searchParams.set('name', size)
    return u.toString()
  } catch {
    return safe
  }
}

/* ---------------- 数据抓取 ---------------- */
function normalizeTweet(raw: any, fallbackUrl: string): TwData | null {
  if (!raw || typeof raw.text !== 'string') return null
  const author = raw.author || {}
  const media = raw.media || {}
  const photos: string[] = []
  const seen = new Set<string>()
  const pushPhoto = (u: unknown) => {
    const s = safeHttpUrl(u)
    if (s && !seen.has(s) && photos.length < 4) {
      seen.add(s)
      photos.push(s)
    }
  }
  if (Array.isArray(media.photos)) media.photos.forEach((p: any) => pushPhoto(p?.url))
  else if (Array.isArray(media.all)) media.all.filter((m: any) => m?.type === 'photo').forEach((p: any) => pushPhoto(p?.url))
  if (photos.length === 0 && Array.isArray(media.videos)) {
    media.videos.slice(0, 1).forEach((v: any) => pushPhoto(v?.thumbnail_url))
  }
  return {
    url: safeHttpUrl(raw.url) || fallbackUrl,
    text: raw.text,
    createdAt: typeof raw.created_timestamp === 'number' ? raw.created_timestamp * 1000 : Date.parse(raw.created_at || '') || 0,
    author: {
      name: typeof author.name === 'string' ? author.name : '',
      screenName: typeof author.screen_name === 'string' ? author.screen_name : '',
      avatar: safeHttpUrl(author.avatar_url),
    },
    photos,
    likes: typeof raw.likes === 'number' ? raw.likes : null,
    retweets: typeof raw.retweets === 'number' ? raw.retweets : null,
  }
}

async function fetchTweet(id: string, fallbackUrl: string): Promise<TwResult> {
  const ctrl = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    ctrl.abort()
  }, FETCH_TIMEOUT_MS)
  try {
    // 用 /i/status/<id> 纯 ID 入口：按 /<用户名>/status/<id> 查某些账号（大小写/改名）
    // fxtwitter 会误报 404，纯 ID 入口更稳。
    const api = `https://api.fxtwitter.com/i/status/${encodeURIComponent(id)}`
    let res: Response
    try {
      res = await fetch(api, { signal: ctrl.signal })
    } catch (e: any) {
      if (timedOut || e?.name === 'AbortError') {
        return { status: 'fail', reason: { kind: 'timeout', ms: Math.round(FETCH_TIMEOUT_MS / 1000) } }
      }
      return { status: 'fail', reason: { kind: 'network', detail: String(e?.message || e || '') } }
    }
    if (res.status === 404) return { status: 'notfound' }
    if (!res.ok) return { status: 'fail', reason: { kind: 'http', status: res.status } }
    let json: any
    try {
      json = await res.json()
    } catch {
      return { status: 'fail', reason: { kind: 'bad-response' } }
    }
    if (json?.code === 404) return { status: 'notfound' }
    if (json?.code === 200 && json.tweet) {
      const data = normalizeTweet(json.tweet, fallbackUrl)
      if (data) return { status: 'ok', data }
    }
    return { status: 'fail', reason: { kind: 'bad-response' } }
  } finally {
    clearTimeout(timer)
  }
}

function getTweet(id: string, fallbackUrl: string): Promise<TwResult> {
  const cached = readCache(id)
  if (cached) return Promise.resolve({ status: 'ok', data: cached })
  const failed = failCache.get(id)
  if (failed && Date.now() - failed.at < FAIL_TTL_MS) {
    return Promise.resolve(failed.result)
  }
  const existing = inflight.get(id)
  if (existing) return existing
  const p = schedule(() => fetchTweet(id, fallbackUrl))
    .catch((e: any) => ({
      status: 'fail',
      reason: { kind: 'network', detail: String(e?.message || e || '') },
    }) as TwResult)
    .then((r) => {
      inflight.delete(id)
      if (r.status === 'ok') writeCache(id, r.data)
      else failCache.set(id, { at: Date.now(), result: r })
      return r
    })
  inflight.set(id, p)
  return p
}

/* ---------------- 渲染 ---------------- */
function renderLoading(host: HTMLElement, ctx: TwCtx, tweetUrl: string) {
  host.dataset.twState = 'loading'
  host.textContent = ''
  const box = el('div', 'escah-tw-loading')
  const msg = el('span', 'escah-tw-loading-msg')
  msg.textContent = t(ctx, 'loading')
  box.appendChild(msg)
  const links = el('span', 'escah-tw-loading-links')
  links.appendChild(link(tweetUrl, t(ctx, 'openInX')))
  box.appendChild(links)
  host.appendChild(box)
}

function renderText(target: HTMLElement, text: string) {
  const TOKEN = /(https?:\/\/[^\s]+)|(#[\p{L}\p{N}_]+)|(@[A-Za-z0-9_]+)/gu
  let last = 0
  const trailing = /[)\]}）】」。、,.!?！？]+$/
  for (const m of text.matchAll(TOKEN)) {
    const idx = m.index ?? 0
    if (idx > last) target.appendChild(document.createTextNode(text.slice(last, idx)))
    if (m[1]) {
      let raw = m[1]
      let tail = ''
      const tm = raw.match(trailing)
      if (tm) {
        tail = tm[0]
        raw = raw.slice(0, -tail.length)
      }
      const href = safeHttpUrl(raw)
      if (href) target.appendChild(link(href, raw, 'escah-tw-inline-link'))
      else target.appendChild(document.createTextNode(raw))
      if (tail) target.appendChild(document.createTextNode(tail))
    } else if (m[2]) {
      const tag = m[2].slice(1)
      target.appendChild(link(`https://x.com/hashtag/${encodeURIComponent(tag)}`, m[2], 'escah-tw-inline-link'))
    } else if (m[3]) {
      target.appendChild(link(`https://x.com/${encodeURIComponent(m[3].slice(1))}`, m[3], 'escah-tw-inline-link'))
    }
    last = idx + m[0].length
  }
  if (last < text.length) target.appendChild(document.createTextNode(text.slice(last)))
}

function renderCard(host: HTMLElement, ctx: TwCtx, data: TwData) {
  host.dataset.twState = 'ok'
  host.textContent = ''
  const card = el('article', 'escah-tw-card')

  const head = el('header', 'escah-tw-head')
  const avatar = el('span', 'escah-tw-avatar')
  if (data.author.avatar) {
    avatar.style.backgroundImage = `url("${data.author.avatar.replace(/"/g, '%22')}")`
  } else {
    avatar.textContent = (data.author.name || data.author.screenName || 'X').slice(0, 1)
  }
  head.appendChild(avatar)
  const who = el('div', 'escah-tw-who')
  const name = el('span', 'escah-tw-name')
  name.textContent = data.author.name || data.author.screenName
  who.appendChild(name)
  if (data.author.screenName) {
    const handle = el('span', 'escah-tw-handle')
    handle.textContent = `@${data.author.screenName}`
    who.appendChild(handle)
  }
  head.appendChild(who)
  head.appendChild(link(data.url, 'X', 'escah-tw-xlink'))
  card.appendChild(head)

  const body = el('div', 'escah-tw-text')
  renderText(body, data.text)
  card.appendChild(body)

  if (data.photos.length) {
    const media = el('div', `escah-tw-media escah-tw-media-n${data.photos.length}`)
    data.photos.forEach((u) => {
      const img = document.createElement('img')
      img.className = 'escah-tw-photo'
      img.loading = 'lazy'
      img.decoding = 'async'
      img.referrerPolicy = 'no-referrer'
      img.alt = ''
      img.src = sizedPhoto(u, 'medium') || u
      media.appendChild(img)
    })
    card.appendChild(media)
  }

  const foot = el('footer', 'escah-tw-foot')
  const time = document.createElement('time')
  if (data.createdAt) {
    const d = new Date(data.createdAt)
    time.dateTime = d.toISOString()
    time.textContent = fmtDate(data.createdAt)
  }
  foot.appendChild(time)
  if (data.likes != null || data.retweets != null) {
    const stats = el('span', 'escah-tw-stats')
    const parts: string[] = []
    if (data.retweets != null) parts.push(`↻ ${data.retweets}`)
    if (data.likes != null) parts.push(`♥ ${data.likes}`)
    stats.textContent = parts.join('  ')
    foot.appendChild(stats)
  }
  foot.appendChild(link(data.url, t(ctx, 'viewTweet')))
  card.appendChild(foot)

  host.appendChild(card)
}

function failMessage(ctx: TwCtx, reason: TwFailReason): string {
  const s = (msg: string) => msg.replace(/\{(\w+)\}/g, (_, k) => {
    if (k === 'ms') return String((reason as any).ms ?? '')
    if (k === 'status') return String((reason as any).status ?? '')
    if (k === 'hint') {
      const status = (reason as any).status as number
      return t(ctx, status === 429 ? 'http429Hint' : status >= 500 ? 'http5xxHint' : 'httpOtherHint')
    }
    return ''
  })
  let body: string
  switch (reason.kind) {
    case 'timeout': body = t(ctx, 'timeout'); break
    case 'network': body = t(ctx, 'network'); break
    case 'http': body = t(ctx, 'http'); break
    case 'bad-response': body = t(ctx, 'badResponse'); break
    default: body = ''
  }
  return t(ctx, 'failPrefix') + s(body)
}

function renderFallback(host: HTMLElement, ctx: TwCtx, kind: 'fail' | 'notfound' | 'missing', tweetUrl: string, message: string) {
  host.dataset.twState = kind
  host.textContent = ''
  const box = el('div', 'escah-tw-fallback')
  const msg = el('div', 'escah-tw-fallback-msg')
  msg.textContent = message
  box.appendChild(msg)

  const links = el('div', 'escah-tw-links')
  if (tweetUrl) links.appendChild(link(tweetUrl, kind === 'missing' ? t(ctx, 'viewAccount') : t(ctx, 'viewTweet')))
  if (ctx.sourceUrl) links.appendChild(link(ctx.sourceUrl, t(ctx, 'viewSource')))
  if (kind === 'fail') {
    const retry = document.createElement('button')
    retry.type = 'button'
    retry.className = 'escah-tw-retry'
    retry.textContent = t(ctx, 'retry')
    retry.addEventListener('click', (e) => {
      e.preventDefault()
      const id = host.dataset.twId
      if (!id) return
      failCache.delete(id)
      void loadTweet(host, id, host.dataset.twUrl || '', ctx)
    })
    links.appendChild(retry)
  }
  if (links.childNodes.length) box.appendChild(links)
  host.appendChild(box)
}

async function loadTweet(host: HTMLElement, id: string, tweetUrl: string, ctx: TwCtx) {
  renderLoading(host, ctx, tweetUrl)
  const res = await getTweet(id, tweetUrl)
  if (!host.isConnected) return
  if (res.status === 'ok') {
    renderCard(host, ctx, res.data)
  } else if (res.status === 'notfound') {
    host.dataset.twError = 'notfound'
    renderFallback(host, ctx, 'notfound', tweetUrl, t(ctx, 'notfound'))
  } else {
    host.dataset.twError = res.reason.kind
    renderFallback(host, ctx, 'fail', tweetUrl, failMessage(ctx, res.reason))
  }
}

function isVisibleInFoldedRegion(host: HTMLElement): boolean {
  // 折叠块可多层嵌套（如「插画等」外层里再套每张插画的小 region），
  // 必须所有祖先 region 都已展开才触发加载。
  const rc = host.closest('.rgn-content') as HTMLElement | null
  if (!rc) return true
  if (!rc.closest('.rgn-container')) {
    return rc.style.display !== 'none' && getComputedStyle(rc).display !== 'none'
  }
  let cur: HTMLElement | null = host.parentElement
  while (cur && !cur.classList.contains('mirror-content')) {
    if (cur.classList.contains('rgn-container') && !cur.classList.contains('expanded')) return false
    cur = cur.parentElement
  }
  return true
}

/** 让指定子树内所有尚未加载、且当前已展开可见的推文开始加载（可重复调用）。 */
export function hydrateTwitterEmbeds(container: HTMLElement | Document | null) {
  if (!container) return
  const root = container instanceof Document ? container : container
  root.querySelectorAll<HTMLElement>('.escah-tw[data-tw-state="idle"]').forEach((host) => {
    if (!isVisibleInFoldedRegion(host)) return
    const id = host.dataset.twId
    if (!id) return
    host.dataset.twState = 'loading'
    void loadTweet(host, id, host.dataset.twUrl || '', ctxFromEl(host))
  })
}

/** 把页面里的 blockquote.twitter-tweet 全部替换为受控占位节点，并触发已展开区域的加载。 */
export function initTwitterEmbeds(root: HTMLElement, ctx: TwCtx) {
  root.dataset.twLocale = ctx.locale
  if (ctx.sourceUrl) root.dataset.twSource = ctx.sourceUrl
  else delete root.dataset.twSource

  root.querySelectorAll<HTMLElement>('blockquote.twitter-tweet').forEach((bq) => {
    if (bq.closest('.escah-tw')) return
    const anchors = Array.from(bq.querySelectorAll<HTMLAnchorElement>('a[href]'))
    let href = anchors.map((a) => a.getAttribute('href') || '').find(Boolean) || ''
    if (!href) {
      const txt = (bq.textContent || '').trim()
      if (/^https?:\/\//i.test(txt)) href = txt.split(/\s+/)[0]
    }
    const host = el('div', 'escah-tw')
    const status = href.match(/(?:twitter\.com|x\.com)\/([^/?#]+)\/status\/(\d+)/i)
    if (status) {
      const user = status[1]
      const id = status[2]
      const tweetUrl = `https://x.com/${user}/status/${id}`
      host.dataset.twUser = user
      host.dataset.twId = id
      host.dataset.twUrl = tweetUrl
      host.dataset.twState = 'idle'
      const loading = el('div', 'escah-tw-loading')
      const msg = el('span', 'escah-tw-loading-msg')
      msg.textContent = t(ctx, 'loading')
      loading.appendChild(msg)
      const links = el('span', 'escah-tw-loading-links')
      links.appendChild(link(tweetUrl, t(ctx, 'openInX')))
      loading.appendChild(links)
      host.appendChild(loading)
    } else {
      // 原 wiki 收集时只留下账号主页（如 .../escah_pr/status/ 无推文 ID），无法定位具体推文：
      // 直接给出提示，并尽量链到账号主页 / wiki 原页，绝不留空白。
      const acct = href.match(/(?:twitter\.com|x\.com)\/([A-Za-z0-9_]+)/i)
      const accountUrl = acct ? `https://x.com/${acct[1]}` : ''
      host.dataset.twState = 'missing'
      renderFallback(host, ctx, 'missing', accountUrl, t(ctx, 'missing'))
    }
    bq.replaceWith(host)
  })

  hydrateTwitterEmbeds(root)
}

/* 折叠块可能由锚点跳转（anchorNav）或其它途径展开：收到事件后补一次加载 */
if (typeof window !== 'undefined' && !(window as any).__escahTwRgnBound) {
  ;(window as any).__escahTwRgnBound = true
  window.addEventListener('escah:rgn-expanded', () => {
    document.querySelectorAll<HTMLElement>('.mirror-content').forEach((r) => hydrateTwitterEmbeds(r))
  })
}
