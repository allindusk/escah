import { defineConfig } from 'vitepress'
import sidebarJa from './generated/sidebar.ja.json'
import sidebarZh from './generated/sidebar.zh.json'
import { fileURLToPath } from 'node:url'
import { dirname, resolve, sep } from 'node:path'
import { existsSync, readFileSync, createReadStream, statSync } from 'node:fs'
import { seoHead, seoTransformPageData, seoTransformHead, LOGO_PATH } from './seo'

// 站点 base：GitHub Pages 为 /escah/，Cloudflare Pages 为 /（CI 用 BASE 环境变量区分）
const BASE = process.env.BASE || '/escah/'

// frag 片段目录（站点正文在此，而非 markdown 内）。
// 注意：VitePress 会把 config.ts 打包到临时目录，import.meta.url 不可靠，
// 故以 process.cwd()（构建/开发时恒为 site 目录）为主，临时目录为辅。
// [搜索功能已禁用] FRAG_DIR 原供搜索索引读取 frag 正文，现已停用，保留备用。
const _fragCandidate = resolve(process.cwd(), '.vitepress', 'frag')
const FRAG_DIR = existsSync(_fragCandidate)
  ? _fragCandidate
  : resolve(dirname(fileURLToPath(import.meta.url)), 'frag')

// [搜索功能已禁用] 以下索引构建逻辑整体停用（搜索已取消）
// function clearTags(s: string): string {
//   return s.replace(/<[^>]*>/g, '')
// }

// 把镜像/普通页面的渲染 HTML 拆成可检索片段（{ anchor, titles, text }）。
// WIKI 原生 <hN> 标题没有锚点 <a href="#...">，需自行生成唯一 anchor，
// 否则同一页面多个片段会得到相同的文档 id（MiniSearch 报 duplicate ID）。
// function slugify(s: string): string {
//   const t = s.trim().toLowerCase().replace(/\s+/g, '-')
//   return t.replace(/[^\w぀-ヿ㐀-鿿-]/g, '') || 'sec'
// }
// [搜索已禁用] function* splitFragSections(...) 停用：
// function* splitFragSections(file: string, html: string): Generator<{ anchor: string; titles: string[]; text: string }> {
//   const cleaned = html
//     .replace(/<script[\s\S]*?<\/script>/gi, '')
//     .replace(/<style[\s\S]*?<\/style>/gi, '')
//   let pageTitle = ''
//   const siH1 = /<div class="search-index"[^>]*>\s*<h1[^>]*>([\s\S]*?)<\/h1>/i.exec(cleaned)
//   if (siH1) pageTitle = clearTags(siH1[1]).trim()
//   if (!pageTitle) {
//     const anyH1 = /<h1[^>]*>([\s\S]*?)<\/h1>/i.exec(cleaned)
//     if (anyH1) pageTitle = clearTags(anyH1[1]).trim()
//   }
//   if (!pageTitle) {
//     const fm = /\/(?:ja|zh)\/([^/]+)\.html$/.exec(file)
//     pageTitle = fm ? fm[1] : file
//   }
//   const withPage = (t: string[]): string[] => {
//     const arr = t.slice()
//     if (pageTitle && arr[arr.length - 1] !== pageTitle) arr.push(pageTitle)
//     return arr
//   }
//   const headingRe = /<h([1-6])\b[^>]*?>(.*?)<\/h\1>/gi
//   const aTagRe = /<a\b[^>]*>[\s\S]*?<\/a>/gi
//   const anchorRe = /<a\b[^>]*?href="#([^"]*)"[^>]*>/i
//   type H = { index: number; level: number; title: string; anchor: string }
//   const heads: H[] = []
//   let m: RegExpExecArray | null
//   while ((m = headingRe.exec(cleaned))) {
//     const inner = m[2]
//     const title = clearTags(inner.replace(aTagRe, '')).trim()
//     const am = anchorRe.exec(inner)
//     heads.push({ index: m.index, level: parseInt(m[1], 10), title, anchor: am ? am[1] : '' })
//   }
//   const used = new Set<string>()
//   const uniq = (base: string, idx: number): string => {
//     let cand = base || `sec-${idx}`
//     let i = 1
//     while (used.has(cand)) cand = `${base || 'sec'}-${i++}`
//     used.add(cand)
//     return cand
//   }
//   if (heads.length === 0) {
//     const text = clearTags(cleaned).replace(/\s+/g, ' ').trim()
//     if (text) yield { anchor: uniq('top', 0), titles: withPage([]), text }
//   } else {
//     const leading = clearTags(cleaned.slice(0, heads[0].index)).replace(/\s+/g, ' ').trim()
//     if (leading) yield { anchor: uniq('top', 0), titles: withPage([]), text: leading }
//     const parentTitles: string[] = []
//     for (let i = 0; i < heads.length; i++) {
//       const cur = heads[i]
//       const end = i + 1 < heads.length ? heads[i + 1].index : cleaned.length
//       const text = clearTags(cleaned.slice(cur.index, end)).replace(/\s+/g, ' ').trim()
//       if (!text) continue
//       parentTitles.length = Math.min(parentTitles.length, cur.level - 1)
//       parentTitles[cur.level - 1] = cur.title
//       const anchor = cur.anchor || uniq(slugify(cur.title), i + 1)
//       yield { anchor, titles: withPage(parentTitles.filter(Boolean)), text }
//     }
//   }
// }

// [搜索已禁用] 镜像页自定义渲染钩子（原供搜索索引收录 frag 正文）已停用：
// // 自定义渲染：镜像页直接返回对应 frag 的 html；其余页回退到默认 markdown 渲染。
// const SEARCH_INDEX_RE = /<div class="search-index"[^>]*>([\s\S]*?)<\/div>/i
// async function renderMirror(_mdSrc: string, env: { relativePath: string }, md: { render: (s: string, e: any) => string }): Promise<string> {
//   const rel = env.relativePath || ''
//   const mm = /^(ja|zh)\/(.+)\.md$/.exec(rel)
//   if (mm) {
//     const locale = mm[1]
//     const slug = mm[2]
//     if (slug !== 'index' && slug !== 'updates') {
//       const fragPath = resolve(FRAG_DIR, `${slug}.${locale}.json`)
//       if (existsSync(fragPath)) {
//         try {
//           const frag = JSON.parse(readFileSync(fragPath, 'utf-8'))
//           if (frag && typeof frag.html === 'string') {
//             let extra = ''
//             try {
//               const si = SEARCH_INDEX_RE.exec(_mdSrc)
//               if (si) extra = `<div class="search-index" style="display:none" aria-hidden="true">${si[1]}</div>`
//             } catch {
//               // 无 search-index 块则跳过
//             }
//             return frag.html + extra
//           }
//         } catch {
//           // 回落默认渲染
//         }
//       }
//     }
//   }
//   return md.render(_mdSrc, env)
// }

// [搜索已禁用] CJK 自定义分词函数 tokenize 已停用：
// // CJK 自定义分词：单字 + bigram，保证中日文检索召回
// function tokenize(text: string): string[] {
//   const CJK_RE = /[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]/
//   const tokens: string[] = []
//   for (const word of text.split(/[\s\-–—/\\,.;:!?()[\]{}<>"'`~@#$%^&*+=|、。・，；：！？「」『』（）]+/)) {
//     if (!word) continue
//     if (CJK_RE.test(word)) {
//       for (const ch of word) tokens.push(ch)
//       for (let i = 0; i < word.length - 1; i++) tokens.push(word.slice(i, i + 2))
//     } else {
//       tokens.push(word.toLowerCase())
//     }
//   }
//   return tokens
// }

// 侧栏各顶层分类默认折叠（由生成器 SIDEBAR_TREE 的 collapsed:true 输出，角色组同样折叠）
// combined 节点（如 "SSR | SR | R"）的 text 内含裸 <a href="/zh/...">，
// VitePress 只给 "link" 字段补 base、不会处理 text 内的 HTML 链接，
// 在 /escah/ base 下会变成 /zh/...（缺前缀）→ 404。这里统一用 withBase 补全。
function applySidebarBase(sidebar: any[]): any[] {
  const base = BASE
  const fixText = (s: string): string =>
    typeof s === 'string'
      ? s.replace(/<a\s+([^>]*?)href="(\/[^"]*)"([^>]*)>/gi,
          (_m, pre: string, href: string, post: string) =>
            `<a ${pre}href="${base}${href.replace(/^\//, '')}"${post}>`)
      : s
  const walk = (nodes: any[]): any[] =>
    (nodes || []).map((n) => {
      const copy = { ...n }
      if (typeof copy.text === 'string') copy.text = fixText(copy.text)
      if (Array.isArray(copy.items)) copy.items = walk(copy.items)
      return copy
    })
  return walk(sidebar)
}

const sidebarJaFixed = applySidebarBase(sidebarJa as any[])
const sidebarZhFixed = applySidebarBase(sidebarZh as any[])

// 仅首页 / 更新记录页需要的生成数据，由 sync-site 写到 .gen-data。
// 在构建期通过 transformPageData 注入各页的 pageData（随该页路由 chunk/HTML 输出），
// 不要改回在 theme 组件里 import：那会把日更时间戳打进全站共用 theme JS，
// 导致任意一页更新时间变化都让全站页面 HTML 与版本号跟着变化。
const GEN_DATA_DIR = resolve(process.cwd(), '.vitepress/theme/.gen-data')
function readGenData(name: string): any {
  try {
    return JSON.parse(readFileSync(resolve(GEN_DATA_DIR, name), 'utf-8'))
  } catch {
    return null
  }
}
function escahTransformPageData(pageData: any): Record<string, any> | undefined {
  const rel = String(pageData?.relativePath || '')
  if (rel === 'zh/index.md' || rel === 'ja/index.md') {
    return {
      escahData: {
        latestSSR: readGenData('latest-ssr.json'),
        latestEvents: readGenData('latest-events.json'),
      },
    }
  }
  if (rel === 'zh/updates.md' || rel === 'ja/updates.md') {
    return {
      escahData: {
        pageTimes: readGenData('page-times.json'),
      },
    }
  }
  if (rel === 'zh/char-hon.md' || rel === 'ja/char-hon.md' || rel === 'zh/char-hon-map.md' || rel === 'ja/char-hon-map.md') {
    return {
      escahData: {
        charHon: readGenData('char-hon.json'),
      },
    }
  }
  return undefined
}

const navJa = [
  { text: 'ホーム', link: '/ja/' },
  { text: '公式ヘルプ', link: '/ja/official-help.html' },
  { text: 'キャラクター', link: '/ja/characters.html' },
  { text: '原WiKi站点', link: 'https://escalationheroines.wikiru.jp/' },
]
const navZh = [
  { text: '首页', link: '/zh/' },
  { text: '官方帮助中心', link: '/zh/official-help.html' },
  { text: '角色一览', link: '/zh/characters.html' },
  { text: '原WiKi站点', link: 'https://escalationheroines.wikiru.jp/' },
]

// 首屏预置阅读布局：theme 的 JS 启动前先按 localStorage 里的偏好挂好 html 类，
// 避免「先按默认宽度渲染、JS 启动后再切换」的闪烁。
// 判定规则必须与 theme/uiPrefs.ts 的 DEFAULT / VER 保持一致：
// 只恢复侧栏/目录收起偏好（标准/超宽切换已移除，正文宽度固定）。
const PREF_BOOT = `(function(){try{var s=localStorage.getItem('escah-ui-prefs');var p=s?JSON.parse(s):null;var el=document.documentElement;if(p){if(p.navCollapsed)el.classList.add('escah-nav-collapsed');if(p.tocCollapsed)el.classList.add('escah-toc-collapsed')}}catch(e){}})()`

// 手机 QQ（X5）顶栏兜底：X5 会把 `env(...)` / `calc(var(...) + env(...))` 判成非法值，
// 且这种“计算时无效”会让后面那条 !important 的高度声明整体失效（不会回退到前一条 56px），
// 结果 .VPNavBar / .title / .content-body 全部按内容撑高、logo 退回原图尺寸越界。
// 这里在 CSS 落地前就把顶栏变量写成**纯 px**，彻底绕开 env/calc 解析；
// 同时挂 class 给 mobile.css 里的 QQ 专属强规则用（不依赖媒体查询，QQ 的“桌面版”视口也生效）。
const NAV_BOOT = `(function(){try{var el=document.documentElement;var ua=navigator.userAgent||'';if(!/(MQQBrowser|QQBrowser)/i.test(ua))return;el.classList.add('escah-qq-nav');var st=el.style;st.setProperty('--escah-safe-top','0px');st.setProperty('--escah-safe-bottom','0px');st.setProperty('--vp-nav-height','56px');st.setProperty('--vp-nav-logo-height','40px');st.setProperty('--escah-localnav-h','0px')}catch(e){}})()`

export default defineConfig({
  base: BASE,
  // dev 模式 vite 的 optimizeDeps 自动扫描在本机环境会陷入预构建卡死（进程常驻、内存飙到 800MB+ 且不监听端口）。
  // 关闭启动期自动扫描入口，改为请求时按需优化，避免 dev server 起不来。
  vite: {
    optimizeDeps: { entries: [] },
    // dev 下浏览器会先请求站点根的 /favicon.ico，而 VitePress dev 的 HTML 骨架里没有
    // <link rel=icon>（正式构建产物才有，head 配置在 dev 是由客户端注入的），Chrome 抢在
    // 注入前就发请求，于是控制台出现一条 404。这里在 dev 直接把图标链接塞进 HTML 骨架，
    // 从源头上不再请求 /favicon.ico；另外兜底一个重定向，防止旧标签页仍按老路径请求。
    plugins: [
      {
        name: 'escah-dev-favicon',
        apply: 'serve',
        transformIndexHtml(html) {
          const tag = `<link rel="icon" type="image/webp" href="${LOGO_PATH}">`
          return html.includes('rel="icon"') ? html : html.replace('</head>', `  ${tag}\n  </head>`)
        },
        configureServer(server) {
          server.middlewares.use((req, res, next) => {
            const url = (req.url || '').split('?')[0]
            // dev 启动时 Vite 会把 publicDir 文件列表缓存在内存；watch.ignored 里排除了
            // **/public/img/**，于是 sync-site 在 dev 运行期间新增的图片不会进入清单，
            // 请求会落到 VitePress 路由回退返回 index.html（页面显示裂图）。这里对 /img/
            // 直接按磁盘实时读取，新图无需重启 dev。
            if ((req.method === 'GET' || req.method === 'HEAD') && /\.(webp|png|jpe?g|gif|svg|avif|ico)$/i.test(url)) {
              let rel = url
              if (rel.startsWith(BASE)) rel = rel.slice(BASE.length)
              else rel = rel.replace(/^\/+/, '')
              if (rel.startsWith('img/')) {
                let decoded = rel
                try { decoded = decodeURIComponent(rel) } catch { /* 非法编码交给后续处理 */ }
                const baseDir = resolve(process.cwd(), 'public', 'img')
                const file = resolve(process.cwd(), 'public', decoded)
                if ((file === baseDir || file.startsWith(baseDir + sep)) && existsSync(file)) {
                  try {
                    const st = statSync(file)
                    if (st.isFile()) {
                      const ext = decoded.slice(decoded.lastIndexOf('.') + 1).toLowerCase()
                      const mime: Record<string, string> = {
                        webp: 'image/webp', png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg',
                        gif: 'image/gif', svg: 'image/svg+xml', avif: 'image/avif', ico: 'image/x-icon',
                      }
                      res.statusCode = 200
                      res.setHeader('Content-Type', mime[ext] || 'application/octet-stream')
                      res.setHeader('Content-Length', st.size)
                      res.setHeader('Cache-Control', 'no-cache')
                      res.setHeader('Last-Modified', st.mtime.toUTCString())
                      if (req.method === 'HEAD') return res.end()
                      const stream = createReadStream(file)
                      stream.on('error', () => {
                        if (!res.headersSent) {
                          res.statusCode = 500
                          res.removeHeader('Content-Length')
                        }
                        if (!res.writableEnded) res.end()
                      })
                      stream.pipe(res)
                      return
                    }
                  } catch { /* 读取失败时回退到后续中间件 */ }
                }
              }
            }
            if (url === '/favicon.ico' || url === `${BASE}favicon.ico`) {
              res.statusCode = 302
              res.setHeader('Location', LOGO_PATH)
              res.end()
              return
            }
            next()
          })
        },
      },
    ],
    // dev 模式：本机 inotify watcher 上限（8192）会被 3600+ 张图瞬间打满，
    // 触发 ENOSPC 直接杀掉 dev server。dist / cache / 图片目录都不需要热更新监听。
    server: {
      // 本机验收时通过隧道域名访问（Host 不是 localhost），Vite 默认会 403 拦掉
      allowedHosts: true,
      watch: {
        ignored: [
          '**/.vitepress/dist/**',
          '**/.vitepress/cache/**',
          '**/public/img/**',
          '**/node_modules/**',
        ],
      },
    },
  },
  // 关掉 VitePress 的「视口内链接全量预取」。实测（2026-11-24）：
  //   · 侧栏一屏能看见 20+ 条链接，打开任意一页就会预取 24 个页面 chunk；
  //   · 单页 chunk 50~70KB（gzip），合计约 1MB；GitHub Pages 国内实测约 20KB/s，
  //     单个预取请求最长要 5s 才下载完；
  //   · 用户点的那一页要排在这 1MB 后面，于是「点了侧栏好几秒不跳转」。
  // 改为按需拉取：只下载真正点开的那一页，配合 RouteLoading 的加载提示。
  router: {
    prefetchLinks: false,
  },
  title: '超昂大戦 Wiki',
  description: '超昂大戦エスカレーションヒロインズ攻略 Wiki 中日双语镜像站',
  ignoreDeadLinks: true,
  // ===== SEO（见 .vitepress/seo.ts）=====
  // head：favicon / robots / og 基础标签 / 站长平台校验 + 首屏宽度模式预置
  head: [
    ...seoHead(),
    // viewport-fit=cover：让 iPhone 刘海/底部横条区的 env(safe-area-inset-*) 真正有值。
    // 不写这一段时 iOS 上这些 env() 恒为 0，mobile.css / MobileToc 里写好的安全区留白全部空转。
    // 覆盖 VitePress 默认的 viewport（它检测到用户自带 viewport 就不再输出默认那条）。
    ['meta', { name: 'viewport', content: 'width=device-width, initial-scale=1, viewport-fit=cover' }],
    ['script', {}, PREF_BOOT],
    ['script', {}, NAV_BOOT],
  ],
  // 每页独立的 meta description（默认取正文首段），并注入仅该页需要的生成数据
  transformPageData(pageData: any) {
    const seo = seoTransformPageData(pageData)
    const extra = escahTransformPageData(pageData)
    return extra ? { ...(seo || {}), ...extra } : seo
  },
  // 每页 canonical / hreflang / og:url / JSON-LD 结构化数据
  transformHead: seoTransformHead,
  locales: {
    root: {
      label: '日本語',
      lang: 'ja-JP',
      link: '/ja/',
      // <title> 模板（只影响 title 标签，不影响顶部站点名）：带上「攻略」二字，
      // 这是本类站点最主要的中日文搜索意图词
      titleTemplate: ':title | 超昂大戦 攻略Wiki',
      themeConfig: {
        siteTitle: '超昂大戦 Wiki',
        nav: navJa,
        sidebar: sidebarJaFixed,
        // 移动端本地导航条（VPLocalNav）上「打开全站页面树」的按钮文案
        sidebarMenuLabel: 'ページ一覧',
        // 默认 outline 关闭：改用自定义树状目录 DocOutline（见 Layout.vue #aside-top）
        outline: false,
        docFooter: { prev: '前のページ', next: '次のページ' },
        lastUpdated: { text: '最終更新' },
        returnToTopLabel: 'トップへ戻る',
        darkModeSwitchLabel: 'ダークモード',
        // 原生明暗开关的 title/无障碍名称（默认是英文 Switch to light/dark theme）
        darkModeSwitchTitle: 'ダークモードに切り替え',
        lightModeSwitchTitle: 'ライトモードに切り替え',
      },
    },
    zh: {
      label: '简体中文',
      lang: 'zh-CN',
      link: '/zh/',
      // 顶栏站名按语言切换（与首页 <h1> 一致）：日文页「超昂大戦」、中文页「超昂大战」
      title: '超昂大战 Wiki',
      // 中文页用简体游戏名 + 「攻略」，匹配中文用户的搜索词（超昂大战 攻略 / wiki）
      titleTemplate: ':title | 超昂大战攻略Wiki',
      themeConfig: {
        // 顶栏站名（VitePress 优先取 themeConfig.siteTitle，其次才是 locale.title）
        siteTitle: '超昂大战 Wiki',
        nav: navZh,
        sidebar: sidebarZhFixed,
        // 移动端本地导航条（VPLocalNav）上「打开全站页面树」的按钮文案
        sidebarMenuLabel: '全站页面',
        // 默认 outline 关闭：改用自定义树状目录 DocOutline（见 Layout.vue #aside-top）
        outline: false,
        docFooter: { prev: '上一页', next: '下一页' },
        lastUpdated: { text: '最后更新' },
        returnToTopLabel: '返回顶部',
        darkModeSwitchLabel: '深色模式',
        // 原生明暗开关的 title/无障碍名称（默认是英文 Switch to light/dark theme）
        darkModeSwitchTitle: '切换到深色模式',
        lightModeSwitchTitle: '切换到浅色模式',
      },
    },
  },
  themeConfig: {
    // 顶部标题左侧 logo：エスカレイヤー头像（public/img，withBase 自动处理双部署 base）
    logo: '/img/63de516dca671d22.webp',
    // 导航栏最右侧 GitHub 图标（官方 mark），点击打开项目仓库
    socialLinks: [
      { icon: 'github', link: 'https://github.com/allindusk/escah' },
    ],
    // 搜索功能已禁用（本地搜索索引构建/分词开销大，且 dev server 启动卡死）
    // search: {
    //   provider: 'local',
    //   options: {
    //     // 镜像页正文在 frag 中，需自定义渲染/分段才能被收录（见文件顶部）。
    //     _render: renderMirror,
    //     locales: {
    //       zh: {
    //         translations: {
    //           button: { buttonText: '搜索', buttonAriaLabel: '搜索' },
    //           modal: {
    //             noResultsText: '没有找到相关结果',
    //             resetButtonTitle: '清除搜索',
    //             footer: { selectText: '选择', navigateText: '切换', closeText: '关闭' },
    //           },
    //         },
    //       },
    //     },
    //     miniSearch: { options: { tokenize, storeFields: ['title', 'titles', 'text'] }, _splitIntoSections: splitFragSections },
    //   },
    // },
  },
})
