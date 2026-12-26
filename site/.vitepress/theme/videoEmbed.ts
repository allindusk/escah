/**
 * PukiWiki 镜像页里的外链视频嵌入（原站 netvideo 插件 / YouTube iframe）渲染。
 *
 * 上游 raw 的 iframe 在解析期被剥离（安全原因），现在 parser 会把白名单视频平台的
 * iframe 降级为 <div class="escah-video-embed" data-embed-src="…"> 占位节点。
 * 这里在展开折叠块时把占位节点升级为：
 *   · YouTube：缩略图 + 点击播放（点击后才插入 youtube-nocookie iframe，避免首屏外链与
 *     被墙时的空白），并始终给出「在 YouTube 观看」外链；
 *   · 缩略图加载失败/超时会提示具体原因，并给出前往 YouTube/原站点的链接与重试按钮；
 *   · 其它平台：点击加载内嵌 iframe + 外链兜底。
 * 与 twitterEmbed.ts 保持一致：按需加载、嵌套折叠块全部展开后才触发、绝不留空白。
 */
type VideoLocale = 'ja' | 'zh'

interface VideoCtx {
  locale: VideoLocale
  sourceUrl?: string
}

const THUMB_TIMEOUT_MS = 8000

// 与解析期 parser_puki._EMBED_IFRAME_HOSTS 保持一致：仅允许这些平台的 https 地址
// 进入 iframe src（纵深防御，避免 data-embed-src 被篡改后注入任意站点）。
const EMBED_IFRAME_HOSTS = new Set([
  'www.youtube-nocookie.com', 'youtube-nocookie.com',
  'www.youtube.com', 'youtube.com', 'm.youtube.com',
  'player.nicovideo.jp', 'www.nicovideo.jp',
  'player.vimeo.com', 'www.dailymotion.com',
  'player.bilibili.com', 'www.bilibili.com',
])

const STRINGS: Record<VideoLocale, Record<string, string>> = {
  zh: {
    preparing: '正在准备视频…',
    loadingThumb: '正在加载视频缩略图…',
    play: '点击播放',
    watchOnYoutube: '在 YouTube 观看 ↗',
    openExternal: '在新窗口打开 ↗',
    thumbTimeout: '视频缩略图加载超时（{ms} 秒内未响应），请前往 YouTube 或原站点观看。',
    thumbError: '视频缩略图加载失败（可能被当前网络环境拦截），请前往 YouTube 或原站点观看。',
    retry: '重试',
    tryPlay: '仍尝试加载播放器',
    embedTitle: '点击加载内嵌播放器',
    loadPlayer: '加载播放器',
    genericVideo: '内嵌视频',
    badEmbed: '该视频的嵌入地址不受支持，请前往原视频页面观看。',
    videoPage: '打开视频页面 ↗',
    iframeTitle: '嵌入视频播放器',
  },
  ja: {
    preparing: '動画を準備中…',
    loadingThumb: '動画サムネイルを読み込み中…',
    play: 'クリックで再生',
    watchOnYoutube: 'YouTube で見る ↗',
    openExternal: '新しいウィンドウで開く ↗',
    thumbTimeout: 'サムネイルの読み込みがタイムアウトしました（{ms} 秒以内に応答なし）。YouTube または元サイトでご覧ください。',
    thumbError: 'サムネイルを読み込めませんでした（ネットワーク環境でブロックされた可能性）。YouTube または元サイトでご覧ください。',
    retry: '再試行',
    tryPlay: 'それでもプレーヤーを読み込む',
    embedTitle: 'クリックで埋め込みプレーヤーを読み込む',
    loadPlayer: 'プレーヤーを読み込む',
    genericVideo: '埋め込み動画',
    badEmbed: 'この動画の埋め込み URL はサポートされていません。元の動画ページでご覧ください。',
    videoPage: '動画ページを開く ↗',
    iframeTitle: '埋め込み動画プレーヤー',
  },
}

function t(ctx: VideoCtx, key: string, vars?: Record<string, string | number>): string {
  let s = STRINGS[ctx.locale][key] || STRINGS.zh[key] || key
  if (vars) s = s.replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''))
  return s
}

function ctxFromEl(el: HTMLElement): VideoCtx {
  const root = el.closest('.mirror-content') as HTMLElement | null
  return {
    locale: root?.dataset.twLocale === 'ja' ? 'ja' : 'zh',
    sourceUrl: root?.dataset.twSource || undefined,
  }
}

function el(tag: string, cls?: string): HTMLElement {
  const n = document.createElement(tag)
  if (cls) n.className = cls
  return n
}

function safeHttpUrl(u: string): string {
  try {
    const url = new URL(u)
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.toString() : ''
  } catch {
    return ''
  }
}

function safeEmbedUrl(u: string): string {
  const safe = safeHttpUrl(u)
  if (!safe) return ''
  try {
    const p = new URL(safe)
    if (p.protocol !== 'https:') return ''
    if (!EMBED_IFRAME_HOSTS.has(p.hostname.toLowerCase())) return ''
    return p.toString()
  } catch {
    return ''
  }
}

function link(href: string, label: string, cls = ''): HTMLAnchorElement {
  const a = document.createElement('a')
  if (cls) a.className = cls
  a.href = href
  a.target = '_blank'
  a.rel = 'noopener noreferrer'
  a.textContent = label
  return a
}

function youtubeId(src: string): string {
  const m = src.match(/(?:youtube(?:-nocookie)?\.com\/(?:embed|shorts|v)\/|youtu\.be\/)([A-Za-z0-9_-]{6,})/i)
  return m ? m[1] : ''
}

function youtubeWatchUrl(id: string): string {
  return `https://www.youtube.com/watch?v=${encodeURIComponent(id)}`
}

function watchUrlFor(src: string, platform: string): string {
  if (platform === 'youtube') {
    const id = youtubeId(src)
    return id ? youtubeWatchUrl(id) : src
  }
  const nico = src.match(/nicovideo\.jp\/watch\/(sm\d+)/i) || src.match(/thumb_watch\/(sm\d+)/i)
  if (nico) return `https://www.nicovideo.jp/watch/${nico[1]}`
  return src
}

function isVisibleInFoldedRegion(host: HTMLElement): boolean {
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

function setFallbackLayout(host: HTMLElement, on: boolean) {
  const box = host.closest('.netvideo-responsive') as HTMLElement | null
  if (!box) return
  if (on) {
    if (box.dataset.vOrigPad === undefined) box.dataset.vOrigPad = box.style.paddingBottom || ''
    box.classList.add('is-fallback')
  } else {
    box.classList.remove('is-fallback')
    if (box.dataset.vOrigPad !== undefined) {
      box.style.paddingBottom = box.dataset.vOrigPad
      delete box.dataset.vOrigPad
    }
  }
}

function ensureCaption(wrap: HTMLElement | null, links: { href: string; label: string }[]) {
  if (!wrap) return
  const existing = wrap.querySelector(':scope > .escah-video-caption') as HTMLElement | null
  if (existing) existing.remove()
  const cap = el('div', 'escah-video-caption')
  links.forEach((l) => {
    if (safeHttpUrl(l.href)) cap.appendChild(link(l.href, l.label))
  })
  if (cap.childNodes.length) wrap.appendChild(cap)
}

function loadIframe(host: HTMLElement, ctx: VideoCtx, iframeSrc: string, externalUrl: string, platform: string) {
  const src = safeEmbedUrl(iframeSrc)
  if (!src) {
    const links = [
      { href: externalUrl, label: t(ctx, 'videoPage') },
      ...(ctx.sourceUrl ? [{ href: ctx.sourceUrl, label: ctx.locale === 'ja' ? '元サイトを見る ↗' : '前往原站点 ↗' }] : []),
    ]
    renderFallback(host, ctx, t(ctx, 'badEmbed'), links, [])
    return
  }
  const wrap = host.closest('.netvideo-wrap') as HTMLElement | null
  setFallbackLayout(host, false)
  host.dataset.vState = 'playing'
  host.textContent = ''
  const iframe = document.createElement('iframe')
  iframe.src = src
  iframe.title = t(ctx, 'iframeTitle')
  iframe.loading = 'eager'
  iframe.referrerPolicy = 'no-referrer-when-downgrade'
  iframe.setAttribute('allow', 'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen')
  iframe.setAttribute('allowfullscreen', '')
  host.appendChild(iframe)
  const links = [
    { href: externalUrl, label: platform === 'youtube' ? t(ctx, 'watchOnYoutube') : t(ctx, 'openExternal') },
    ...(ctx.sourceUrl ? [{ href: ctx.sourceUrl, label: ctx.locale === 'ja' ? '元サイトを見る ↗' : '前往原站点 ↗' }] : []),
  ]
  ensureCaption(wrap, links)
}

function renderFallback(
  host: HTMLElement,
  ctx: VideoCtx,
  message: string,
  links: { href: string; label: string }[],
  actions: { label: string; onClick: () => void }[],
) {
  host.dataset.vState = 'error'
  setFallbackLayout(host, true)
  host.textContent = ''
  const box = el('div', 'escah-video-fallback')
  const msg = el('div', 'escah-video-fallback-msg')
  msg.textContent = message
  box.appendChild(msg)
  const row = el('div', 'escah-video-links')
  links.forEach((l) => {
    if (safeHttpUrl(l.href)) row.appendChild(link(l.href, l.label))
  })
  actions.forEach((a) => {
    const btn = document.createElement('button')
    btn.type = 'button'
    btn.className = 'escah-video-btn'
    btn.textContent = a.label
    btn.addEventListener('click', (e) => {
      e.preventDefault()
      a.onClick()
    })
    row.appendChild(btn)
  })
  if (row.childNodes.length) box.appendChild(row)
  host.appendChild(box)
}

function renderYouTubePreview(host: HTMLElement, ctx: VideoCtx, id: string, src: string) {
  const watch = youtubeWatchUrl(id)
  const wrap = host.closest('.netvideo-wrap') as HTMLElement | null
  ensureCaption(wrap, [])
  setFallbackLayout(host, false)
  host.dataset.vState = 'loading-thumb'
  host.textContent = ''

  const preview = el('div', 'escah-video-preview')
  const thumbUrl = `https://i.ytimg.com/vi/${encodeURIComponent(id)}/hqdefault.jpg`
  const img = document.createElement('img')
  img.className = 'escah-video-thumb'
  img.alt = ''
  img.referrerPolicy = 'no-referrer'
  img.src = thumbUrl
  preview.appendChild(img)

  const play = document.createElement('button')
  play.type = 'button'
  play.className = 'escah-video-play'
  play.setAttribute('aria-label', t(ctx, 'play'))
  const icon = el('span', 'escah-video-play-icon')
  icon.textContent = '▶'
  play.appendChild(icon)
  const label = el('span', 'escah-video-play-label')
  label.textContent = t(ctx, 'play')
  play.appendChild(label)
  play.addEventListener('click', (e) => {
    e.preventDefault()
    window.clearTimeout(timer)
    loadIframe(host, ctx, `https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}?autoplay=1&rel=0`, watch, 'youtube')
  })
  preview.appendChild(play)
  preview.appendChild(link(watch, t(ctx, 'watchOnYoutube'), 'escah-video-watch'))
  host.appendChild(preview)

  let settled = false
  const fail = (reason: 'network' | 'timeout') => {
    if (settled || !host.isConnected || host.dataset.vState !== 'loading-thumb') return
    settled = true
    window.clearTimeout(timer)
    const msg = t(ctx, reason === 'timeout' ? 'thumbTimeout' : 'thumbError', { ms: Math.round(THUMB_TIMEOUT_MS / 1000) })
    host.dataset.vError = reason
    const links = [
      { href: watch, label: t(ctx, 'watchOnYoutube') },
      ...(ctx.sourceUrl ? [{ href: ctx.sourceUrl, label: ctx.locale === 'ja' ? '元サイトを見る ↗' : '前往原站点 ↗' }] : []),
    ]
    renderFallback(host, ctx, msg, links, [
      { label: t(ctx, 'retry'), onClick: () => renderYouTubePreview(host, ctx, id, src) },
      { label: t(ctx, 'tryPlay'), onClick: () => loadIframe(host, ctx, `https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}?autoplay=1&rel=0`, watch, 'youtube') },
    ])
  }
  const timer = window.setTimeout(() => fail('timeout'), THUMB_TIMEOUT_MS)
  img.addEventListener('load', () => {
    if (settled) return
    settled = true
    window.clearTimeout(timer)
    if (host.isConnected && host.dataset.vState === 'loading-thumb') host.dataset.vState = 'ready'
  }, { once: true })
  img.addEventListener('error', () => {
    if (host.dataset.vState === 'loading-thumb') fail('network')
  }, { once: true })
}

function renderGeneric(host: HTMLElement, ctx: VideoCtx, src: string, platform: string) {
  const watch = watchUrlFor(src, platform)
  const links = [
    { href: watch, label: t(ctx, 'videoPage') },
    ...(ctx.sourceUrl ? [{ href: ctx.sourceUrl, label: ctx.locale === 'ja' ? '元サイトを見る ↗' : '前往原站点 ↗' }] : []),
  ]
  renderFallback(host, ctx, `${t(ctx, 'genericVideo')}：${platform}`, links, [
    { label: t(ctx, 'loadPlayer'), onClick: () => loadIframe(host, ctx, src, watch, platform) },
  ])
}

function hydrateOne(host: HTMLElement, ctx: VideoCtx) {
  const src = safeHttpUrl(host.dataset.embedSrc || '')
  if (!src) return
  const platform = host.dataset.embedPlatform || 'generic'
  host.dataset.vState = 'loading'
  host.textContent = t(ctx, 'loadingThumb')
  if (platform === 'youtube' && youtubeId(src)) {
    renderYouTubePreview(host, ctx, youtubeId(src), src)
  } else {
    renderGeneric(host, ctx, src, platform)
  }
}

/** 展开折叠块等场景下，让当前可见的未初始化视频占位开始渲染。 */
export function hydrateVideoEmbeds(container: HTMLElement | Document | null) {
  if (!container) return
  container.querySelectorAll<HTMLElement>('.escah-video-embed[data-embed-src][data-v-state="idle"]').forEach((host) => {
    if (!isVisibleInFoldedRegion(host)) return
    hydrateOne(host, ctxFromEl(host))
  })
}

/** 把页面里的视频占位节点置为待加载状态，并在已展开区域立即渲染。 */
export function initVideoEmbeds(root: HTMLElement, ctx: VideoCtx) {
  root.dataset.twLocale = ctx.locale
  if (ctx.sourceUrl) root.dataset.twSource = ctx.sourceUrl
  else delete root.dataset.twSource
  root.querySelectorAll<HTMLElement>('.escah-video-embed[data-embed-src]').forEach((host) => {
    if (host.dataset.vInit === '1') return
    host.dataset.vInit = '1'
    host.dataset.vState = 'idle'
    host.textContent = t(ctx, 'preparing')
  })
  hydrateVideoEmbeds(root)
}

if (typeof window !== 'undefined' && !(window as any).__escahVideoRgnBound) {
  ;(window as any).__escahVideoRgnBound = true
  window.addEventListener('escah:rgn-expanded', () => {
    document.querySelectorAll<HTMLElement>('.mirror-content').forEach((r) => hydrateVideoEmbeds(r))
  })
}
