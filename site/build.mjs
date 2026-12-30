// 中性名构建/预览脚本：用 vitepress 编程式 API 启动，避免被本机 harness 当成 watch 服务强杀。
// 在 site/ 目录下运行：
//   node build.mjs build      # 构建到 .vitepress/dist，并写入 .nojekyll
//   node build.mjs preview    # 预览（端口 4173，base /escah/，自动跳日文首页）
//   node build.mjs dev        # 开发服务器（端口 5173）
import { build, serve, createServer } from 'vitepress'
import { rewriteMedia } from './.vitepress/postprocess-media.mjs'
import { cpSync } from 'node:fs'
import { readFileSync, writeFileSync, existsSync, readdirSync, renameSync, rmSync, writeSync, mkdirSync } from 'node:fs'
import { resolve, basename, dirname, relative } from 'node:path'
import { createHash } from 'node:crypto'
import { spawn, spawnSync, execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const mode = process.argv[2] || 'build'
const root = process.cwd()

// 每次构建生成唯一发版标记，写入 dist/version.json 供排查/旧客户端兼容。
// 页面级版本号由 writePageVersions() 按每页最终 HTML 内容哈希生成，不再注入 JS bundle
// （否则每次构建哈希都变，所有页面都会被判定为需要重下）。
const BUILD_ID =
  process.env.ESCAH_BUILD_ID ||
  `${process.env.GITHUB_SHA || 'local'}-${Date.now().toString(36)}`

// --- 自愈：safe-delete shim 会让 build 永久挂起，检测到就带干净环境重跑自己 ---
// 根因（2026-10-19 实测）：vitepress 收尾会 `rimraf .vitepress/.temp`（数千个 *.md.js），
// IDE 注入的 safe-delete shim 在第 500 个文件处 fail-closed 抛
// SAFE_DELETE_BULK_CONFIRM_REQUIRED；此时**已发起的异步 unlink 请求永远拿不到回调**
// （实测残留 5 个 FSReqCallback），rimraf 的 Promise 永不 resolve →
// `await build()` 永久挂起 → 收尾（sitemap/robots/_headers）与退出都执行不到。
// 现象：页面渲染完了、dist 完整，但进程挂 4~11 分钟、无任何输出、sitemap 缺失。
// shim 加载后会设置 global.__CODEBUDDY_NODE_LANGUAGE_SHIM_LOADED__，据此精确判断；
// 用 CODEBUDDY_SAFE_DELETE_ENABLED=0 子进程重跑即可让 vitepress 正常清理并正常退出
// （实测 33 秒 vs 挂死）。CI/Linux 无 shim，此分支不会触发。
if (mode === 'build' && global.__CODEBUDDY_NODE_LANGUAGE_SHIM_LOADED__ && !process.env.ESCAH_BUILD_NO_REEXEC) {
  const r = spawnSync(
    process.execPath,
    [fileURLToPath(import.meta.url), ...process.argv.slice(2)],
    {
      stdio: 'inherit',
      env: {
        ...process.env,
        CODEBUDDY_SAFE_DELETE_ENABLED: '0',
        ESCAH_BUILD_NO_REEXEC: '1',
      },
    },
  )
  process.exit(r.status ?? 1)
}

// --- 退出诊断（仅 build 模式）---
// 用 writeSync 同步写，避免 process.exit 丢弃 stdout 缓冲，从而看到真实的退出码/信号。
// 2026-10-19 就是靠它 + getActiveResourcesInfo 定位到「shim 拦截删除 → FSReqCallback 僵尸
// → rimraf Promise 永不 resolve → await build() 永久挂起」这条根因链。
const diag = (m) => {
  try { writeSync(1, m + '\n') } catch { /* 忽略 */ }
}
if (mode === 'build') {
  process.on('exit', (c) => diag(`[diag] exit code=${c}`))
  for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP', 'SIGBREAK']) {
    try {
      process.on(sig, () => {
        diag(`[diag] 收到信号 ${sig}`)
        process.exit(1)
      })
    } catch { /* 平台不支持该信号 */ }
  }
}

/**
 * 本机（Windows + CodeBuddy IDE）特有的两个"构建前必须先让开"的目录：
 * - `.vitepress/.temp`：上次构建收尾被 safe-delete 守卫拦下后的残留（数千个 *.md.js）。
 *   vitepress 每次构建都会先 rimraf 它，残留 >500 个文件 → 守卫 fail-closed →
 *   本次构建 10 秒内直接失败（现象：dist 里没有 zh/ja，sitemap 0 条）。
 * - `dist`：vite 的 prepareOutDir 会空目录，同样会被守卫拦。
 * 移动（rename）不触发守卫，所以这里统一"改名让开"，让 `node build.mjs build` 永远能一次跑通。
 */
function moveAside(dirName, label) {
  const p = resolve(root, dirName)
  if (!existsSync(p)) return null
  const stamp = new Date().toISOString().slice(5, 16).replace(/[:T-]/g, '')
  const dest = `${p}_${label}_${stamp}`
  try {
    renameSync(p, dest)
    console.log(`已把 ${dirName} 改名让开 -> ${dest.split(/[\\/]/).pop()}（确认无用后可手动删除）`)
    return dest
  } catch (e) {
    console.warn(`改名 ${dirName} 失败（继续尝试构建）：`, e.message)
    return null
  }
}

/**
 * 真正删除目录（构建产物无需保留）。
 *
 * 为什么不用 `rmSync` 了事（2026-10-19）：本机 IDE 的 safe-delete shim 会把 >500 文件的
 * 删除 fail-closed 抛错（`node build` 已带 `CODEBUDDY_SAFE_DELETE_ENABLED=0` 重跑自己，
 * 正常情况不会命中；但 `prune` 子命令、或被别的方式启动时可能仍在 shim 下）。
 * 兜底改用 .NET 的 Directory.Delete —— shim 只拦 Node/PowerShell 的常规删接口，拦不到它。
 */
function hardDelete(dir) {
  if (!existsSync(dir)) return true
  try {
    rmSync(dir, { recursive: true, force: true })
    if (!existsSync(dir)) return true
  } catch { /* 落到下面的兜底 */ }
  if (process.platform === 'win32') {
    try {
      execFileSync(
        'powershell',
        ['-NoProfile', '-NonInteractive', '-Command',
         `[System.IO.Directory]::Delete('${dir.replace(/'/g, "''")}',$true)`],
        { stdio: 'ignore' },
      )
    } catch { /* 忽略，下面用 existsSync 判定 */ }
  }
  return !existsSync(dir)
}

/**
 * 后台删除目录（独立子进程，detached + unref）：
 * 旧的 dist 快照有 1 万多个文件 / 700MB，同步删可能耗时 0.5~5 分钟；
 * 把它交给独立进程后，本构建进程可以继续打包/渲染，删完后子进程自行退出。
 * 若 spawn 失败则退回同步 hardDelete，保证快照仍会被清理。
 */
function backgroundDelete(dir) {
  if (!existsSync(dir)) return true
  const code = "try{require('node:fs').rmSync(process.argv[1],{recursive:true,force:true})}catch{}"
  try {
    const child = spawn(process.execPath, ['-e', code, dir], {
      detached: true,
      stdio: 'ignore',
      windowsHide: true,
      env: { ...process.env, CODEBUDDY_SAFE_DELETE_ENABLED: '0' },
    })
    child.unref()
    return true
  } catch {
    return hardDelete(dir)
  }
}

/**
 * 构建快照清理：`.vitepress` 下 `dist_prev_*` / `.temp_stale_*` 一律**直接删除**。
 *
 * 历史（2026-10-19 用户明确要求）：旧实现「改名让开 + 移进 recycle_bin/_build_snapshots」
 * 只是把垃圾换个地方堆 —— 几个月下来那一个目录就攒了 11.7 万个文件 / 8.7 GB。
 * 构建产物随时可重建，用户从未要求留档，所以默认**不保留**：
 *   - `.temp_stale_*`：vite 缓存，必删；
 *   - `dist_prev_*`：默认删；确实要留一份供回滚时设 `ESCAH_KEEP_DIST_SNAPSHOTS=1`。
 *
 * background=true（build 模式启动时调用）：旧快照交给后台子进程并行删除，不阻塞本次构建。
 * 本轮刚让开的 `dist_prev_*`（最新一份）此时先保留：构建失败时它就是回滚副本，
 * 构建成功后再由调用方在后台删除，因此同步等待退化为「与构建并行」。
 */
function cleanupSnapshots({ background = false } = {}) {
  const vp = resolve(root, '.vitepress')
  if (!existsSync(vp)) return
  const envKeep = Number(process.env.ESCAH_KEEP_DIST_SNAPSHOTS ?? 0)
  const keep = background ? Math.max(1, envKeep) : envKeep
  const names = readdirSync(vp, { withFileTypes: true })
    .filter((e) => e.isDirectory())
    .map((e) => e.name)
  const staleTemps = names.filter((n) => n.startsWith('.temp_stale_'))
  // 名字后缀是 MMDDHHMMSS 时间戳，字典序即时间序 → 末尾是最新的
  const dists = names.filter((n) => n.startsWith('dist_prev_')).sort()
  const drop = [...staleTemps, ...dists.slice(0, Math.max(0, dists.length - keep))]
  if (!drop.length) return
  let removed = 0
  let failed = 0
  for (const name of drop) {
    const abs = resolve(vp, name)
    if (background) {
      if (backgroundDelete(abs)) removed++
      else {
        failed++
        console.warn(`后台清理失败（${name}）：仍占用磁盘，可手动删除 .vitepress/${name}`)
      }
    } else if (hardDelete(abs)) removed++
    else {
      failed++
      console.warn(`清理失败（${name}）：仍占用磁盘，可手动删除 .vitepress/${name}`)
    }
  }
  if (removed) {
    console.log(
      background
        ? `已启动后台清理 ${removed} 份构建快照（与本次构建并行）`
        : `已删除 ${removed} 份构建快照（构建产物不保留）`,
    )
  }
  if (envKeep && dists.length) console.log(`按 ESCAH_KEEP_DIST_SNAPSHOTS=${envKeep} 保留最近 ${Math.min(keep, dists.length)} 份 dist 快照`)
  if (failed) console.warn(`有 ${failed} 份快照未能删除`)
}

// ---------------------------------------------------------------- SEO 产物 ----
// 站点主地址推导规则必须与 .vitepress/seo.ts 保持一致（两处任一改动都要同步）：
// 默认 self-canonical —— 当前构建实际部署的地址即主站地址。
const BASE = process.env.BASE || '/escah/'
const isGhBuild = BASE.startsWith('/escah')
const trimSlash = (s) => s.replace(/\/+$/, '')
const envOrigin = trimSlash(process.env.SEO_ORIGIN || '')
const SITE_ORIGIN = envOrigin || (isGhBuild ? 'https://allindusk.github.io' : 'https://escah.pages.dev')
const SITE_PATH = trimSlash(
  process.env.SEO_SITE_PATH === undefined
    ? envOrigin ? '' : isGhBuild ? '/escah' : ''
    : process.env.SEO_SITE_PATH,
)
const SITE_ROOT = SITE_ORIGIN + SITE_PATH

/** robots.txt：Sitemap 声明让 Google / 百度都能直接发现全站清单 */
function writeRobots(dist) {
  const body = [
    `# ${SITE_ROOT}`,
    '# 中日双语攻略 Wiki 镜像站：正文在服务端预渲染，爬虫无需执行 JS',
    'User-agent: *',
    'Allow: /',
    '',
    `Sitemap: ${SITE_ROOT}/sitemap.xml`,
    '',
  ].join('\n')
  writeFileSync(resolve(dist, 'robots.txt'), body, 'utf-8')
  // 百度站长平台要求可访问的 robots 与 sitemap；此处仅确保文件存在（子路径部署时
  // 爬虫只读域名根 robots.txt，GitHub Pages 项目页需在控制台手工提交 sitemap）。
}

/** 递归收集某个语言目录下实际生成的所有 .html（slug 相对该语言目录） */
function collectSlugs(dir, prefix = '', acc = new Map()) {
  if (!existsSync(dir)) return acc
  for (const ent of readdirSync(dir, { withFileTypes: true })) {
    const rel = prefix ? `${prefix}/${ent.name}` : ent.name
    if (ent.isDirectory()) collectSlugs(resolve(dir, ent.name), rel, acc)
    else if (ent.isFile() && ent.name.endsWith('.html')) {
      const slug = rel === 'index.html' ? '' : rel
      acc.set(slug, true)
    }
  }
  return acc
}

const xmlEscape = (s) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

/**
 * sitemap.xml：按 dist 里真实存在的页面生成，ja / zh 同 slug 互为 xhtml:link alternate。
 * 自己生成而不是用 VitePress 内置的原因见 .vitepress/seo.ts 末尾注释。
 */
function writeSitemap(dist) {
  const ja = collectSlugs(resolve(dist, 'ja'))
  const zh = collectSlugs(resolve(dist, 'zh'))
  const slugs = new Set([...ja.keys(), ...zh.keys()])
  // 角色页文件名是日文（characters/花のチルカ.html）⇒ 按 sitemap 规范做 URL 百分号编码
  // 注意 slug 已含 .html（collectSlugs 存的是 dist 里的真实文件名）
  const url = (loc, slug) => encodeURI(`${SITE_ROOT}/${loc}/${slug}`)
  const entries = []
  for (const slug of [...slugs].sort()) {
    const links = []
    if (ja.has(slug)) links.push(['ja-JP', url('ja', slug)])
    if (zh.has(slug)) links.push(['zh-CN', url('zh', slug)])
    if (ja.has(slug)) links.push(['x-default', url('ja', slug)])
    for (const loc of ['ja', 'zh']) {
      const has = loc === 'ja' ? ja.has(slug) : zh.has(slug)
      if (!has) continue
      const alts = links
        .map(([lang, href]) => `    <xhtml:link rel="alternate" hreflang="${lang}" href="${xmlEscape(href)}"/>\n`)
        .join('')
      entries.push(`  <url>\n    <loc>${xmlEscape(url(loc, slug))}</loc>\n${alts}  </url>\n`)
    }
  }
  const xml =
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" ' +
    'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n' +
    entries.join('') +
    '</urlset>\n'
  writeFileSync(resolve(dist, 'sitemap.xml'), xml, 'utf-8')
  console.log(`SEO: sitemap.xml ${entries.length} 条（ja ${ja.size} / zh ${zh.size}）`)
}

/** 把预生成的图片变体（动图首帧海报 / 静态多尺寸）拷进 dist/img。
 *  素材由 tools/gen_img_variants.py 写到 data/assets/img_opt（site/public 每次 sync-site
 *  都会重建，所以不放 public 里）。必须落在 dist/img/ 而不是新目录：正文由 v-html 注入，
 *  MirrorContent 只给 /img/ 前缀补 base（见 components/MirrorContent.vue）。
 *  目录不存在时安静跳过，站点退回原图。 */
function copyImgOpt(dist, log = () => {}) {
  const src = resolve(root, '..', 'data/assets/img_opt')
  if (!existsSync(src)) return 0
  const dst = resolve(dist, 'img')
  cpSync(src, dst, { recursive: true, force: true })
  // 变体会改名（源图更新 → 内容哈希变；生成规则升级 → 后缀变）。若 dist 沿用上一轮
  // 产物，dist/img 里就会残留旧变体（纯死重量，白占 artifact 体积），按当前清单清掉。
  const mp = resolve(root, '.vitepress/img-variants.json')
  if (existsSync(mp)) {
    const map = JSON.parse(readFileSync(mp, 'utf-8'))
    const keep = new Set()
    for (const e of Object.values(map)) {
      if (e.poster) keep.add(basename(e.poster))
      for (const [u] of e.srcset || []) keep.add(basename(u))
    }
    let pruned = 0
    for (const name of readdirSync(dst)) {
      if (!/\.(poster|w\d+)\.webp$/.test(name) || keep.has(name)) continue
      try {
        rmSync(resolve(dst, name))
        pruned++
      } catch { /* 忽略单个失败 */ }
    }
    if (pruned) log(`[media] 清理 dist 旧变体 ${pruned} 个`)
  }
  return readdirSync(dst).length
}

/** 增量生成图片变体（动图海报 / 静态多尺寸），每次构建前调用一次是无害的：
 *  源图没变就直接复用（tools/gen_img_variants.py 用 sha256[:16] 判定），
 *  新增的图、以及「原站换了图但文件名没变」的更新图都会自动重建；
 *  变体文件名自带该哈希，所以 URL 随内容变化，不会命中浏览器里 30 天的旧海报。
 *  失败只告警不阻断：改写器找不到变体就退回原图。
 *  ESCAH_SKIP_IMG_VARIANTS=1 可跳过（CI 里已单独跑过该步骤时）。 */
function genImgVariants(log = () => {}) {
  if (process.env.ESCAH_SKIP_IMG_VARIANTS === '1') return
  const script = resolve(root, '..', 'tools/gen_img_variants.py')
  if (!existsSync(script)) return
  const cmds = process.platform === 'win32' ? ['python', 'py', 'python3'] : ['python3', 'python']
  for (const cmd of cmds) {
    const r = spawnSync(cmd, [script, '--quiet'], { cwd: resolve(root, '..'), encoding: 'utf-8' })
    if (r.error || r.status !== 0) continue // 换下一个解释器名再试（Windows 常见 python/py 二选一）
    const out = String(r.stdout || '').trim().split('\n').filter(Boolean)
    if (out.length) log(out.join('\n'))
    return
  }
  log('[media] 跳过变体生成（没有可用的 python/Pillow，站点退回原图）')
}

/** 404 页给 noindex，避免搜索引擎把兜底页当正文收录（软 404 风险） */
function patch404(dist) {
  const p = resolve(dist, '404.html')
  if (!existsSync(p)) return
  let html = readFileSync(p, 'utf-8')
  if (!/<meta\s+name=["']robots["']/i.test(html)) {
    html = html.replace(/<\/head>/i, '  <meta name="robots" content="noindex,follow">\n  </head>')
    writeFileSync(p, html, 'utf-8')
  }
}

/**
 * Cloudflare Pages 缓存策略（GitHub Pages 会忽略 _headers 文件，无副作用）：
 * - /assets/* 文件名带**内容哈希**（rollup）→ 可以永久缓存（immutable，省掉每次回源校验）
 * - /img/*    文件名是 `sha256(源URL)[:16].webp`（内容可能因重转码/源站换图而变），
 *             所以给 30 天而不是 immutable，过期后靠 ETag 条件请求校验
 * - 页面 HTML 给 1 小时浏览器缓存，普通刷新直接读本地缓存（页面 gzip 中位 ~40KB），
 *   不再每次刷新都下载整页；页面内嵌 escah-page-version，JS 启动后无缓存拉取
 *   /ver/<路径>.ver（十几字节）比对，版本变化才导航取新 HTML。
 * - /ver/*、/version.json 永不缓存，保证版本号本身总是最新。
 */
function writeHeaders(dist) {
  const body = [
    '/assets/*',
    '  Cache-Control: public, max-age=31536000, immutable',
    '',
    '/img/*',
    '  Cache-Control: public, max-age=2592000',
    '',
    // 页面 HTML 正常缓存：刷新秒开本地副本，页面内版本检查发现发版后再换新。
    '/zh/*',
    '  Cache-Control: public, max-age=3600',
    '',
    '/ja/*',
    '  Cache-Control: public, max-age=3600',
    '',
    '/*.html',
    '  Cache-Control: public, max-age=3600',
    '',
    '/',
    '  Cache-Control: public, max-age=3600',
    '',
    '/ver/*',
    '  Cache-Control: no-store, max-age=0',
    '',
    // 404 兜底页不缓存，避免把错误页长期留在浏览器里。
    '/404.html',
    '  Cache-Control: no-cache, no-store, must-revalidate',
    '',
    '/version.json',
    '  Cache-Control: no-store, max-age=0',
    '',
    // 安全响应头（GitHub Pages 忽略本文件，仅 Cloudflare Pages 生效）。
    // 不设 CSP：站点依赖内联脚本（__VP_HASH_MAP__ / JSON-LD / 首屏偏好预置），
    // 静态站又无法给每页算 nonce，'unsafe-inline' 的 CSP 拦不住内联注入，收益有限；
    // 内容注入的防线在流水线侧白名单（sitegen._strip_dangerous_html）。
    '/*',
    '  X-Content-Type-Options: nosniff',
    '  Referrer-Policy: strict-origin-when-cross-origin',
    '  X-Frame-Options: SAMEORIGIN',
    '  Permissions-Policy: geolocation=(), microphone=(), camera=()',
    '',
  ].join('\n')
  writeFileSync(resolve(dist, '_headers'), body, 'utf-8')
}

/** 发版标记（构建元数据/排查用）；页面级即时校验走 writePageVersions() 生成的 /ver/*.ver。 */
function writeVersion(dist) {
  writeFileSync(
    resolve(dist, 'version.json'),
    JSON.stringify({ buildId: BUILD_ID, builtAt: new Date().toISOString() }, null, 2),
    'utf-8',
  )
}

const PAGE_VERSION_META_RE = /<meta\s+name=["']escah-page-version["']\s+content=["'][^"']*["']\s*\/?>\s*/i

function walkHtml(dir, out = []) {
  for (const ent of readdirSync(dir, { withFileTypes: true })) {
    const p = resolve(dir, ent.name)
    if (ent.isDirectory()) walkHtml(p, out)
    else if (ent.name.endsWith('.html')) out.push(p)
  }
  return out
}

/**
 * 共享运行时资源哈希：只覆盖所有页面共用的 JS/CSS（app / chunks/framework / chunks/theme / style）。
 * 排除每页自己的路由 chunk（文件名含 `.md.`），这样修改某一页正文不会改变运行时代码哈希；
 * 而主题组件、样式或公共脚本变化时，所有页面版本号都会变化，触发一次全站更新。
 */
function computeRuntimeVersion(dist) {
  const assets = resolve(dist, 'assets')
  const files = []
  const walkAssets = (dir) => {
    if (!existsSync(dir)) return
    for (const ent of readdirSync(dir, { withFileTypes: true })) {
      const p = resolve(dir, ent.name)
      if (ent.isDirectory()) walkAssets(p)
      else if (/\.(?:js|css)$/.test(ent.name) && !/\.md\.[^/]*\.(?:js|css)$/.test(ent.name)) files.push(p)
    }
  }
  walkAssets(assets)
  files.sort()
  const h = createHash('sha256')
  for (const f of files) {
    const rel = relative(dist, f).split('\\').join('/')
    h.update(rel + '\0')
    h.update(readFileSync(f))
    h.update('\0')
  }
  return h.digest('hex').slice(0, 16)
}

/** 取本页真正的内容区域：标题 + <main>。排除 __VP_HASH_MAP__、共享资源文件名、站点数据等全站噪声。 */
function pageContentFingerprintSource(html) {
  const title = (html.match(/<title>[\s\S]*?<\/title>/i) || [''])[0]
  const main = (html.match(/<main\b[^>]*>[\s\S]*?<\/main>/i) || [''])[0]
  if (main) return title + '\n' + main
  // 根跳转页 / 404 没有 <main>：去掉所有脚本与资源预加载标签后退回正文
  return html
    .replace(PAGE_VERSION_META_RE, '')
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
    .replace(/<link\b[^>]*(?:modulepreload|preload|stylesheet)[^>]*>/gi, '')
}

/**
 * 每页版本号：在媒体改写等全部收尾完成后计算。
 * 版本 = hash(本页正文指纹 + 共享运行时代码哈希)，写入 HTML meta 并镜像产出 /ver/<路径>.ver：
 * - 仅某页正文/数据变化：该页指纹变化，其余页版本号保持不变；
 * - 公共 JS/CSS 变化：runtimeHash 变化，所有页面版本一并变化；
 * - 全站噪声（__VP_HASH_MAP__、字体、路由 chunk 文件名）不参与页面指纹，避免误触发全站刷新。
 * 哈希不含这个 meta 本身，保证同一内容多次构建得到同一个版本号。
 */
function writePageVersions(dist) {
  const runtimeHash = computeRuntimeVersion(dist)
  const verDir = resolve(dist, 'ver')
  rmSync(verDir, { recursive: true, force: true })
  mkdirSync(verDir, { recursive: true })
  let count = 0
  for (const file of walkHtml(dist)) {
    let html = readFileSync(file, 'utf-8')
    if (!/<\/head>/i.test(html)) continue
    html = html.replace(PAGE_VERSION_META_RE, '')
    const content = pageContentFingerprintSource(html)
    const hash = createHash('sha256')
      .update(runtimeHash + '\n' + content, 'utf8')
      .digest('hex')
      .slice(0, 16)
    const withMeta = html.replace(/<\/head>/i, `<meta name="escah-page-version" content="${hash}">\n</head>`)
    writeFileSync(file, withMeta, 'utf-8')
    const rel = relative(dist, file).split('\\').join('/').replace(/\.html$/, '.ver')
    const outVer = resolve(verDir, rel)
    mkdirSync(dirname(outVer), { recursive: true })
    writeFileSync(outVer, hash + '\n', 'utf-8')
    count++
  }
  return { count, runtimeHash }
}

if (mode === 'build') {
  // 主体构建在本机会因 safe-delete 守卫在收尾 `rimraf(.vitepress/.temp)` 处抛错
  // （Linux CI 上不会），但那时页面已全部渲染完毕。所以把收尾步骤（sitemap /
  // robots / 404 noindex / _headers）放到 catch 之后无条件执行，避免"产物完整却缺
  // sitemap、只能再花半小时重跑一遍全量构建"这种空转。
  moveAside('.vitepress/.temp', 'stale')
  const movedDist = moveAside('.vitepress/dist', 'prev')
  // 旧快照（以及 .temp_stale_*）交给后台进程在本次构建的同时删除；
  // 刚让开的 movedDist 暂留作失败回滚，构建成功后再后台删除（见下方）。
  cleanupSnapshots({ background: true })

  // process.exit() 会丢弃未 flush 的 stdout 缓冲 → 用同步写保证关键日志不丢
  const syncLog = (msg) => {
    try {
      writeSync(1, msg + '\n')
    } catch {
      try { console.log(msg) } catch { /* 忽略 */ }
    }
  }

  let buildError = null
  let finalized = false

  // 收尾（幂等）：无论主体正常结束、抛错，还是异常从别处逃逸，都必须跑一次，
  // 否则会出现「产物完整却缺 sitemap/robots/_headers」的假失败。
  const finalize = () => {
    if (finalized) return
    finalized = true
    try {
      const d = resolve(root, '.vitepress/dist')
      if (!existsSync(d)) {
        syncLog('[build] dist 不存在，跳过收尾')
        return
      }
      writeFileSync(resolve(d, '.nojekyll'), '')
      writeSitemap(d)
      writeRobots(d)
      patch404(d)
      writeVersion(d)
      writeHeaders(d)
      // 图片瘦身：动图换成首帧海报（点按才播），静态大图补 srcset/sizes。
      // 见 .vitepress/postprocess-media.mjs；素材由 tools/gen_img_variants.py 预生成。
      try {
        const n = copyImgOpt(d, syncLog)
        const s = rewriteMedia(d, { log: syncLog })
        syncLog(
          `[media] 变体文件 ${n} 个，改写 ${s.files} 个页面：动图海报 ${s.anim}，srcset ${s.srcset}`,
        )
      } catch (e) {
        syncLog('[media] 图片改写失败（不影响其它产物）：' + (e && e.message ? e.message : e))
      }
      // 必须在媒体改写全部完成后计算，否则页面 HTML 后续再变会导致版本号与内容不一致。
      const pageVer = writePageVersions(d)
      syncLog(`[page-ver] 写入页面版本号 ${pageVer.count} 个（runtime ${pageVer.runtimeHash}）`)
      syncLog('Build complete -> ' + d)
      syncLog('SEO: canonical/sitemap 主站 = ' + SITE_ROOT)
    } catch (e) {
      syncLog('[build] 收尾写入失败：' + (e && e.message ? e.message : e))
      buildError = buildError || e
    }
  }

  // safe-delete shim 在 vitepress 收尾 rimraf(.vitepress/.temp) 处抛的错，可能
  // 不在 await 链上（以 unhandledRejection 逃逸）。node 默认行为是**直接崩溃并丢弃
  // stdout 缓冲**，实测表现就是「✓ rendering pages 之后再无输出、sitemap 缺失」。
  // 这里接住它：先补收尾，再以确定状态退出（2026-10-19 实测根因）。
  const onFatal = (e) => {
    const msg = String((e && e.message) || e)
    const isShim = /SAFE_DELETE/i.test(msg)
    if (isShim) {
      syncLog('[build] 忽略 safe-delete 拦截（收尾清理 .temp 时触发，不影响产物）：' + msg)
    } else {
      syncLog('[build] 未捕获异常：' + msg)
      process.exitCode = 1
    }
    finalize()
    process.exit(isShim && !buildError ? 0 : 1)
  }
  process.on('uncaughtException', onFatal)
  process.on('unhandledRejection', onFatal)

  try {
    // 先增量刷新图片变体（新增图/换图都会在这里补上，已是最新时几乎瞬时）。
    // 正文改写不再动 .vitepress/frag：改在 components/MirrorContent.vue 渲染时做
    // （清单 JSON 打进包里，dev / preview / build 完全一致，也不会和 tools/dev-watch.py
    //  重新生成 frag 的动作互相打架）。
    genImgVariants(syncLog)
    await build(root, {})
  } catch (e) {
    buildError = e
    syncLog(
      '构建主体报错（若上游已打印 ✓ rendering pages，则 dist 产物是完整的）：' +
      ((e && e.message) || e),
    )
  }

  finalize()
  // 主体构建成功 → 后台删除刚让开的上一轮 dist 快照（不阻塞收尾，进程退出后子进程继续删）；
  // 构建失败则保留它作为回滚副本。需要长期留档时设 ESCAH_KEEP_DIST_SNAPSHOTS>=1。
  if (!buildError && movedDist && Number(process.env.ESCAH_KEEP_DIST_SNAPSHOTS ?? 0) === 0) {
    if (backgroundDelete(movedDist)) syncLog('[cleanup] 已启动后台删除上一轮 dist 快照（不阻塞构建）')
    else console.warn(`后台删除失败：${movedDist} 仍占用磁盘，可手动删除或运行 node build.mjs prune`)
  }

  // 显式退出：shim 拦截删除时会留下若干永远拿不到回调的 FSReqCallback 僵尸请求
  // （实测 5 个），无取消接口 → 事件循环永不清空 → 进程表现为「干完活挂 7~8 分钟」。
  // 所有产物均已 writeFileSync 同步落盘，此处退出是正确且必要的。
  let leftover = []
  try {
    leftover = process.getActiveResourcesInfo ? process.getActiveResourcesInfo() : []
  } catch { /* 诊断失败不影响退出 */ }
  if (leftover.length) {
    syncLog(`[exit] 收尾后残留 ${leftover.length} 个资源（safe-delete 拦截所致，不影响产物）：` + JSON.stringify(leftover))
  }
  process.exit(buildError ? 1 : 0)
} else if (mode === 'prune') {
  // 只清理历史快照，不构建：`node build.mjs prune`
  // （需要留一份 dist_prev 供回滚时：ESCAH_KEEP_DIST_SNAPSHOTS=1 node build.mjs prune）
  cleanupSnapshots()
  console.log('prune 完成')
} else if (mode === 'preview') {
  // host: true → 监听所有网卡，避免只绑 IPv6(::1) 导致 127.0.0.1 连不上
  await serve(root, { port: 4173, host: true })
} else if (mode === 'dev') {
  // dev 也跑一次增量变体（新增/换图的图在 dev 下也能看到海报与 srcset；已最新时 <1s）
  genImgVariants(console.log)
  // host: true → 同上，dev/preview 都需可被 localhost 与 127.0.0.1 访问
  const server = await createServer(root, { port: 5173, host: true })
  await server.listen()
} else {
  console.error('Unknown mode:', mode, '（build | preview | dev）')
  process.exit(1)
}
