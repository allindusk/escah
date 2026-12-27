<script setup lang="ts">
// 用 v-html 渲染 PukiWiki 原始 HTML 片段。
// 关键点：原始 HTML 不再作为 Vue 模板编译（其标签层级错乱/多行属性/自闭合写法
// 会让 Vue 严格解析器报 “Element is missing end tag”），而是在运行时由浏览器
// （宽松 HTML 解析）与 SSR 阶段由 v-html 注入。片段已在流水线侧经 _sanitize_html
// 处理（剔除 on* 事件处理器、平衡标签），因此 v-html 注入是安全的。
// 片段通过 JSON 导入（Vite 在 SSR 下可靠转换 JSON，而 ?raw 在 SSR 下返回空），
// 因此预渲染的静态 HTML 中即包含镜像正文，利于 SEO。
import { withBase, useData } from 'vitepress'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { rewriteHtml } from '../../media-rewrite.mjs'
import charRefs from '../charRefs.json'
import { destroyTables, enhanceTables, syncAllFullBtns } from '../tableEnhancer'
import { scrollToAnchor, scrollToCurrentHash, setCommentSectionOpen } from '../anchorNav'
import { setupLazyAvatars, destroyLazyAvatars } from '../lazyAvatars'
import { initTwitterEmbeds, hydrateTwitterEmbeds } from '../twitterEmbed'
import { initVideoEmbeds, hydrateVideoEmbeds } from '../videoEmbed'

const props = defineProps<{ html: string }>()
const { frontmatter } = useData()
const twSourceUrl = computed(() => ((frontmatter.value as any)?.meta?.sourceUrl as string) || undefined)

// 当前页面 slug（去掉语言前缀与扩展名），用于让表格增强按页面定制
// （如「角色一览」类页面启用「列宽按最长数据为准」）。
// 注意：useData().relativePath 在客户端 onMounted 时可能为 ''（VitePress hydration 时序），
// 导致此前 shrink 完全不触发。改用 location.pathname 解析（同步可靠），并回退 relativePath。
function deriveSlug(): string {
  const path = (typeof window !== 'undefined' && window.location?.pathname) || ''
  // 形如 /escah/zh/characters.html 或 /escah/ja/list-ssr.html → characters / list-ssr
  const m = path.match(/\/(ja|zh)\/([^/]+?)(?:\.html)?$/i)
  if (m) return decodeURIComponent(m[2])
  const rp = (useData().relativePath as string) || ''
  return rp.replace(/^(ja|zh)\//, '').replace(/\.md$/, '').replace(/\.html$/, '')
}
const pageSlug = computed(deriveSlug)

// ===== 角色详情页：页面内的图片不挂角色浮窗 =====
// characters/<角色名> 这页本身就是该角色的资料页，正文里的图（立绘 / 差分 / sd 图 / 图标）
// 唯一用途是点击放大看图。但头像识别有 alt 兜底（alt="角色名.png" → 认成该角色头像），
// 于是立绘被打上 data-char：悬停弹预览小窗挡住图、点击被全局委托（CharHoverModal）
// 的 pin 浮窗吞掉（那里 stopPropagation，Layout 的灯箱收不到），图片再也打不开。
// 故这类页面整页摘掉「图片」及其「纯图片容器」上的 data-char，让点击回到灯箱放大；
// 正文里的角色名文字标签（.char-ref）保持原样，浮窗仍可用于其它角色。
function isCharDetailPage(): boolean {
  const path = (typeof window !== 'undefined' && window.location?.pathname) || ''
  // 形如 /escah/zh/characters/エスカレイヤー.html（dev 下可是 .../characters/xxx/）
  if (path) return /\/(?:ja|zh)\/characters\/[^/]+(?:\/|\.html)?$/i.test(path)
  const rp = (useData().relativePath as string) || ''
  return /^(?:ja|zh)\/characters\/.+\.md$/i.test(rp)
}

function stripCharTagsOnImages(el: HTMLElement) {
  el.querySelectorAll('img').forEach((img) => {
    img.removeAttribute('data-char')
    img.removeAttribute('data-char-off')
    // 容器：只包着这张图、没有文字（典型是 tagCharLinks 降级过的 <a class="char-ref">）
    // → 一并摘掉浮窗标记与 char-ref 虚线样式，让点击落到图片本身（灯箱）。
    // 含角色名文本的 char-ref 标签不动。
    for (let p = img.parentElement; p && p !== el; p = p.parentElement) {
      if (p.hasAttribute('data-char') && !p.textContent?.trim()) {
        p.removeAttribute('data-char')
        p.removeAttribute('data-char-off')
        p.classList.remove('char-ref')
      }
    }
  })
}

// 当前语言（ja / zh）。日文站保留原位日文角色名，不执行「句末【】浮窗标签」方案
// （该方案仅中文镜像页使用；日文站把角色名当成中文显示、移到句末属于误用）。
function deriveLocale(): 'ja' | 'zh' {
  const path = (typeof window !== 'undefined' && window.location?.pathname) || ''
  const m = path.match(/\/(ja|zh)\//)
  if (m) return m[1] as 'ja' | 'zh'
  const rp = (useData().relativePath as string) || ''
  return rp.startsWith('ja/') ? 'ja' : 'zh'
}
const pageLocale = computed(deriveLocale)

// 片段内图片以 /img/<hash> 绝对路径写入，但站点 base 为 /escah/；
// v-html 注入的字符串 URL 不会被 Vite 自动加 base，需在此手动补全，
// 否则本地预览与线上均会 404。withBase 随 base 配置自动适应。
//
// 图片省流量改写也放在这里（而不是去改 .vitepress/frag 的 JSON）：
//   · 动图 → 首帧海报 + data-anim-src（点按/桌面视口内才加载原动图）；
//   · 静态大图 → srcset/sizes 多尺寸。
// 清单 img-variants.json 由 tools/gen_img_variants.py 生成、随包打进 SSR 与客户端，
// 因此「预渲染 HTML / hydration / dev / preview」四处结果一致；
// 文件不存在时 glob 返回空对象 → 自动退回原图（不会构建失败）。
// 改写函数见 ../media-rewrite.mjs（幂等：重复渲染不会叠加属性）。
const variantMap: Record<string, any> | undefined = Object.values(
  import.meta.glob('../../img-variants.json', { eager: true, import: 'default' }) as Record<string, any>,
)[0]

const resolved = computed(() => {
  let html = props.html || ''
  // 即便清单缺失也要跑一次：rewriteHtml 还负责给所有 <img> 补 loading="lazy"。
  // 先按原始 src 打标，再走媒体改写（动图会把 src 换成海报图，hash 就对不上了）
  if (html) html = markAvatarImages(html)
  if (html) html = rewriteHtml(html, variantMap as any) || html
  return html.replace(/\/img\//g, withBase('/img/'))
})

// ===== 全页面角色浮窗 =====
// charRefs 由 tools/gen_char_refs.py 生成：角色名(=日文 key) + 头像 hash→名 映射 + nameAliases(日文名/中文名→key)。
// 正文里无论「角色链接 / 独立头像 / 纯文本角色名」出现，都打 data-char 标记，
// 统一接入与「角色一览」一致的悬停展示 / 点击固定逻辑。
const nameSet = new Set<string>(charRefs.names)
const avatarMap: Record<string, string> = charRefs.avatarHashes

// ===== 全站头像尺寸适配：给正文里的角色头像打统一标记 =====
// 原站头像在 frag 里写死了 30/40/50/60/80/100px，此前只有 6 个角色列表页
// （.escah-tbl-shrink）把头像压到 56px，其余几百页在手机上仍按原尺寸显示。
// 以 avatarHashes（头像文件 hash→角色名，由 gen_char_refs.py 生成）为判据打标，
// 再用 alt 兜底 _icon*.png/jpg（以及角色列表里偶发的 100px _sd.png 代替头像）：
// 道具图标 / 大立绘 / 攻略截图不会被误伤。
// 在 resolved（SSR 与客户端共用）里打标，避免 SSR 首屏先大后小的跳动。
const avatarHashSet = new Set(Object.keys(avatarMap))
function markAvatarImages(html: string): string {
  return html.replace(/<img\b[^>]*>/g, (tag) => {
    if (/\sdata-avatar\b/.test(tag)) return tag
    const srcM = tag.match(/\ssrc="[^"]*\/img\/([^"?#]+)"/)
    const alt = (tag.match(/\s(?:alt|title)="([^"]*)"/) || [])[1] || ''
    const w = Number((tag.match(/\swidth="(\d+)"/) || [])[1] || 0)
    const isAvatar = (srcM && avatarHashSet.has(srcM[1]))
      || /_icon\d*\.(?:png|gif|jpe?g|webp)$/i.test(alt)
      || (w > 0 && w <= 120 && /_sd\.png$/i.test(alt))
    if (isAvatar) return tag.replace(/^<img/, '<img data-avatar')
    return tag
  })
}

// ===== 支援者 / NPC 不弹角色浮窗 =====
// 判据一（页面语境）：list-supporter / list-npc 整页都是支援者 / NPC，按用户要求
// 「这些单元格单独处理」——整页不挂任何角色浮窗，从根本上绕过「同名歧义」
// （例如支援者「阿兹艾尔」与 SSR「一の神鍵アズエル」同名，靠显示名→key 无法区分，
// 但整页都是支援者，直接整页禁掉最稳）。名字仍保留站内链接，可正常点进对应角色页。
//
// 判据二（稀有度名单）：其余页面（含混合页 characters.html）按 rarity 名单跳过
// サポーター / NPC 的 data-char 标记——它们技能面板没规律、不适合做浮窗；
// 但 SSR/SR/R 仍按原样弹浮窗。名单由 tools/gen_char_refs.py 从角色数据自动生成。
//
// 头像 / 文本名 / 预生成【】标签 四个打标入口都走 noPopup()。
const SITE_PURES = new Set(['list-supporter', 'list-npc'])
const NO_POPUP_KEYS = new Set<string>((charRefs as any).noPopup || [])
function noPopup(key: string): boolean {
  // 整页语境：该页是纯支援者/纯NPC列表 → 一律不弹
  if (SITE_PURES.has(pageSlug.value)) return true
  // 其余页面：仅跳过 サポーター / NPC 名单
  return NO_POPUP_KEYS.has(key)
}

const escapeRegExp = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
// 纯文本匹配覆盖「日文名 + 中文名(name_zh)」全部出现形式：中文页正文把角色名渲染成 name_zh，
// 必须映射回日文 key(=文件名) 才能正确加载浮窗数据（否则 404）。按长度降序使长名优先（不吃掉短名）。
const nameAliases: Record<string, string> = (charRefs as any).nameAliases || {}
const plainDisplays = Object.keys(nameAliases)
  .filter((n) => Array.from(n).length >= 3)
  .sort((a, b) => Array.from(b).length - Array.from(a).length)
const nameRegex = new RegExp(plainDisplays.map(escapeRegExp).join('|'), 'g')
// 供「是否包含角色名」的布尔判定使用（不带 g 标志）。
// ⚠️ 关键：带 g 的正则在被 test()/exec() 混用时 lastIndex 会残留，导致跨文本节点漏判，
// 表现为「部分角色名浮窗失效」。布尔判定必须用无 g 副本，避免共享 lastIndex。
const nameRegexTest = new RegExp(plainDisplays.map(escapeRegExp).join('|'))

const root = ref<HTMLElement | null>(null)

function charNameFromHref(href: string): string | null {
  if (!href) return null
  let path = href.split('#')[0].split('?')[0]
  if (/^https?:\/\//i.test(path)) {
    try {
      path = new URL(path).pathname
    } catch {
      return null
    }
  }
  try {
    path = decodeURIComponent(path)
  } catch {
    // 非法转义按原文继续匹配
  }
  let m = path.match(/(?:^|\/)characters\/(.+)\.html$/)
  // 角色详情页里的站内相对链接（如「閃忍ニャンコ.html」）相对于当前 /characters/ 目录。
  if (!m && !path.includes('/') && path.endsWith('.html') && pageSlug.value.startsWith('characters/')) {
    m = [path, path.slice(0, -5)] as unknown as RegExpMatchArray
  }
  if (!m) return null
  const name = m[1]
  return nameSet.has(name) ? name : null
}

function tagCharLinks(el: HTMLElement) {
  // 角色名是「单独处理逻辑」：原文本里指向角色详情页的 <a> 跳转链接降级为「不跳转」，
  // 去掉 href 仅保留原文显示，浮窗触发统一转移到块末的【角色名】标签（见 collectBlockCharTags）。
  //
  // 2026-12-20：只有原站 href 真的指向角色详情页才进入浮窗机制。
  // 若角色名被包在活动页 / 其他非角色链接里（如活动「怒之ヴィーカ・ガオンヌ！」），
  // 保留普通超链接、不注入 data-char、不触发浮窗；并把 data-char-off 打在 <a> 上，
  // 防止它恰好落在某个角色卡片容器里时继承外层浮窗。
  el.querySelectorAll('a').forEach((a) => {
    const href = a.getAttribute('href') || ''
    const name = charNameFromHref(href)
    if (!name) {
      if (href && nameRegexTest.test(a.textContent || '')) a.setAttribute('data-char-off', '')
      return
    }
    // 支援者/NPC：保留原跳转链接（点击进角色页），不降级为浮窗标签。
    // 再打 data-char-off 隔断：万一它被塞进某个抽卡角色的 [data-char] 容器里
    // （同名/名字互为前缀的漏网之鱼），也不能继承那张卡——悬停不弹、点击照常跳自己的页。
    if (noPopup(name)) {
      a.setAttribute('data-char-off', '')
      return
    }
    // 降级：去掉跳转能力（角色名浮窗不跳转，由 char-ref 接管悬停/点击固定）。
    a.removeAttribute('href')
    a.removeAttribute('target')
    a.removeAttribute('rel')
    // 该 <a> 自身即角色名容器：打 data-char（日文 key）并换成 char-ref 样式
    // （虚线下划线，与「角色一览」一致；去掉 escah-ilink 免得显示成紫色可跳转胶囊），
    // 使悬停预览 / 点击固定在整块 <a> 上都能命中（不再依赖内层文本节点被包裹）。
    a.setAttribute('data-char', name)
    a.classList.remove('escah-ilink')
    a.classList.add('char-ref')
  })
}

// 由头像图片解析其真实所属角色名（avatarMap 优先，alt/title 兜底）。
// wiki 头像 alt 形如 "花のチルカ_icon.png"，去掉 _icon 与扩展名即得角色名，
// 再经 nameAliases 回 key。命中返回角色日文 key，否则 null。
function resolveAvatarName(img: HTMLImageElement): string | null {
  const src = img.getAttribute('src') || ''
  const m = src.match(/\/img\/([^"?#]+)/)
  if (!m) return null
  let name = avatarMap[m[1]]
  if (!name) {
    const alt = (img.getAttribute('alt') || img.getAttribute('title') || '').trim()
    if (alt) {
      const nm = alt.replace(/\.(png|gif|jpe?g|webp|pngv2)$/i, '').replace(/_icon$/i, '').trim()
      const key = nameAliases[nm] || (nameSet.has(nm) ? nm : null)
      if (key) name = key
    }
  }
  return name || null
}

function tagAvatars(el: HTMLElement) {
  // 角色详情页：图片一律不挂角色浮窗（悬停/点击都会妨碍看图，见 isCharDetailPage 注释）。
  if (isCharDetailPage()) {
    stripCharTagsOnImages(el)
    return
  }
  el.querySelectorAll('img').forEach((img) => {
    const name = resolveAvatarName(img)
    // 支援者/NPC 头像：不打 data-char（点击进角色页，不弹角色浮窗）。
    // 注意必须在 img 祖先已有 [data-char] 的分支之前判断——否则上面因「名字相同」
    // 误打上的标签不会被去掉。
    // 同时打 data-char-off 隔断：即便它落在某个抽卡角色的 [data-char] 容器内，
    // 也不会继承那张卡（见 CharHoverModal 的 findChar）。
    if (name && noPopup(name)) {
      img.setAttribute('data-char-off', '')
      return
    }
    // 角色一览/列表中「图片列」的头像：图片列已有独立的角色名浮窗 span，
    // 头像本身不再打 data-char，避免重复浮窗。
    if (img.closest('.escah-img-col')) return
    // 已在角色容器内的头像：祖先 [data-char] 已覆盖。
    const ancestor = img.closest('[data-char]') as HTMLElement | null
    if (ancestor) {
      // 源站偶发数据错位：头像 img 被包在「角色名与图片不符」的 [data-char] 里
      // （如 img 是バレンタインマドカ 头像、外层却写 data-char="エスカアメイズ・ファンタスマ"）。
      // 当图片能解析出有效且不同的角色、且该祖先 span 仅含此 img（无角色名文本）时，
      // 以图片真实所属角色覆盖，确保浮窗指向正确角色。含文本名的真实角色名标签不动。
      if (name && ancestor.getAttribute('data-char') !== name && !ancestor.textContent?.trim()) {
        ancestor.setAttribute('data-char', name)
      }
      return
    }
    if (name) img.setAttribute('data-char', name)
  })
}

// 角色名统一处理逻辑（独立于正常跳转超链接 escah-ilink）：
// 全页面（含评论区 .pcomment）正文里出现的角色名，无论原文是 <a> 跳转链接、
// <span class="plugin-tooltip"> 蓝字气泡、还是裸 <span>/纯文本，
// 一律「原位包裹」为 <span class="char-ref" data-char="日文名">显示名</span> 浮窗标签
// （不跳转、悬停弹浮窗），**绝不移动到块末**。
//
// ⚠️ 为什么必须原位包裹、不能块末追加：
// 原站「角色名 + 说明列表」结构里，角色名永远在 <ul> 之前（作为该条目标题，
// 如 b-universe 的「登场角色」「时间停止」节：<li><角色名><ul>说明</ul></li>）。
// 旧方案的「块末追加」会把角色名丢到外层 <li> 末尾（= <ul> 之后），
// 既违背原排版、又破坏阅读顺序。原地包裹则角色名始终在原文出现处。
function collectBlockCharTags(el: HTMLElement) {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const p = node.parentElement
      if (!p) return NodeFilter.FILTER_REJECT
      // 已生成的 .char-ref 标签内部、脚本/样式内不再处理（避免二次包裹）。
      // 已原位升级为 char-ref 的原站 plugin-tooltip 也跳过（upgradeTooltipCharNames 已处理）。
      // 仍带 href 的普通超链接（活动页 / 站内页 / 外链等）里的角色名不包裹：
      // 只有指向角色详情页的链接才由 tagCharLinks 降级为 char-ref（其 href 已去掉）。
      if (p.closest('a[href]')) return NodeFilter.FILTER_REJECT
      if (p.closest('[data-char], .char-ref, script, style')) return NodeFilter.FILTER_REJECT
      if (p.closest('.plugin-tooltip[data-char-upgraded]')) return NodeFilter.FILTER_REJECT
      return NodeFilter.FILTER_ACCEPT
    },
  })
  const hits: Text[] = []
  let n: Node | null
  while ((n = walker.nextNode())) {
    const t = n as Text
    if (nameRegexTest.test(t.nodeValue || '')) hits.push(t)
  }
  // 原位包裹：遍历文本节点，把每个命中的角色名替换为 <span class="char-ref">，
  // 其余文字（如「5秒（覚醒7.5秒）」后缀）保留原位。从后往前切，避免节点位移影响。
  for (const t of hits) {
    const text = t.nodeValue || ''
    nameRegex.lastIndex = 0
    const parts: Array<{ txt: string; isName: boolean; key: string }> = []
    let last = 0
    let m: RegExpExecArray | null
    while ((m = nameRegex.exec(text)) !== null) {
      if (m.index > last) parts.push({ txt: text.slice(last, m.index), isName: false, key: '' })
      const key = nameAliases[m[0]] || m[0]
      // 支援者/NPC：原文保留，不包成浮窗标签（isName=false → 直接按文本输出）
      parts.push({ txt: m[0], isName: !noPopup(key), key })
      last = m.index + m[0].length
      if (m.index === nameRegex.lastIndex) nameRegex.lastIndex++
    }
    if (last < text.length) parts.push({ txt: text.slice(last), isName: false, key: '' })
    // ⚠️ 仅当整段文本完全不含角色名时才跳过（此前误用 parts.length<=1，
    // 会把「纯角色名、无前后缀」的文本节点（如「节拍婚礼·千麻」「神骑伊芙」）
    // 误判为无角色名而漏包，导致浮窗失效）。
    if (!parts.some((p) => p.isName)) continue
    const parent = t.parentElement!
    const frag = document.createDocumentFragment()
    for (const part of parts) {
      if (!part.isName) {
        frag.appendChild(document.createTextNode(part.txt))
      } else {
        const tag = document.createElement('span')
        tag.className = 'char-ref'
        tag.setAttribute('data-char', part.key)
        tag.textContent = nameAliasesInv(part.key)
        frag.appendChild(tag)
      }
    }
    parent.replaceChild(frag, t)
  }
}

// 原站角色 tooltip（class=plugin-tooltip，内蓝色字为角色名）是死壳（原站 JS 未迁移）。
// ⚠️ 修复（2026-08-13）：旧方案把整个 plugin-tooltip 隐藏、交给 collectBlockCharTags
// 在块末追加【角色名】，但原站 tooltip 蓝字位于 <ul> 之前（是 <li> 的标题/点评者），
// 块末追加会把角色名丢到 <ul> 之后，违背「角色名原位保留、不移到句末」铁律。
// 新方案：把 plugin-tooltip 原位升级为 char-ref 浮窗（保留在原 <ul> 前的位置，
// 显示中文名、不跳转、悬停弹浮窗），并打 data-char-upgraded 标记让 walker 跳过，
// 既保留原位、又避免「原位 + 句末」双重显示。
function upgradeTooltipCharNames(el: HTMLElement) {
  el.querySelectorAll('.plugin-tooltip').forEach((tip) => {
    const txt = tip.textContent || ''
    if (!nameRegexTest.test(txt)) return
    nameRegex.lastIndex = 0
    const m = nameRegex.exec(txt)
    if (!m) return
    const key = nameAliases[m[0]] || m[0]
    // 支援者/NPC：保留原站 tooltip 原文（蓝字），不升级为浮窗标签
    if (noPopup(key)) return
    const disp = nameAliasesInv(key)
    const tag = document.createElement('span')
    tag.className = 'char-ref'
    tag.setAttribute('data-char', key)
    tag.textContent = disp
    tip.replaceWith(tag)
    tag.setAttribute('data-char-upgraded', '')
  })
}

// 角色名(key=日文名) → 显示名（优先中文名，否则日文名）。nameAliases 是 显示名→key，
// 这里反向查一次构建 key→显示名。
// ⚠️ 反向映射必须「优先中文显示名、跳过日文自映射」：nameAliases 里常含
// `日文原名 → 日文原名` 这样的自映射（gen_char_refs 把原名也加入显示名列表），
// 若直接「取最短」会被日文原名截胡，导致前端 char-ref 浮窗显示日文而非中文译名。
// 因此：跳过 disp===key 的自映射；多个候选时优先含 CJK（中文）且最短者。
const _hasCJK = (s: string) => /[㐀-鿿]/.test(s)
const _nameAliasesInvMap: Record<string, string> = (() => {
  const inv: Record<string, string> = {}
  for (const [disp, key] of Object.entries(nameAliases)) {
    if (disp === key) continue // 跳过日文原名自映射，避免污染显示名
    const cur = inv[key]
    if (!cur) { inv[key] = disp; continue }
    // 已存在候选：优先中文；同为中文/同为日文时取较短者
    const curCJK = _hasCJK(cur)
    const dispCJK = _hasCJK(disp)
    if (dispCJK && !curCJK) { inv[key] = disp }
    else if (dispCJK === curCJK && Array.from(disp).length < Array.from(cur).length) { inv[key] = disp }
  }
  return inv
})()
function nameAliasesInv(key: string): string {
  return _nameAliasesInvMap[key] || key
}

// 角色浮窗的悬停/点击委托已上移到 CharHoverModal（全站统一），这里只负责正文的
// data-char 标记与处理，不再单独注册事件，避免同一事件触发两次。

// PukiWiki region 折叠块：默认折叠（rgn-content 内联 display:none），
// 点击左侧 rgn-button 在展开/折叠间切换，并切换 plus/minus 图标显隐。
// 原站靠 tglRgn(this) 内联脚本，但流水线 _sanitize_html 已剔除 on* 属性，
// 故改用事件委托在客户端复刻该交互。全站页面（含未来新增）统一生效。
//
// PukiWiki region 折叠块：点击左侧 rgn-button 在展开/折叠间切换，并切换
// plus/minus 图标。原站靠 tglRgn(this) 内联脚本，流水线 _sanitize_html 已剔除
// on* 属性，故用事件委托在客户端复刻。
// 原站 region 分「默认折叠」与「默认展开」两种，初始 inline 可能写反：
//   展开态：content=block、desc=none；折叠态：content=none、desc=block。
// 旧逻辑只切 content、从不恢复 desc，导致初始展开块点击后 desc 永久不显示、
// 内容收起后整块空白（"整块不见了"）。
// 修复要点：① toggle 同时切换 desc 显隐；② 渲染时把「初始是否展开」直接同步成
// expanded 类的初始值（默认展开块渲染即带 expanded 类，默认折叠块不带）。这样
// **唯一真值就是 expanded 类**——用户首次点击即可在展开/折叠间切换，默认展开块
// （如 raid-005 第5期）既保持初始展开、又拥有完整折叠权；默认折叠块亦可正常双向
// toggle，且不再「整块消失」。
function _syncRgn(container: HTMLElement) {
  const expanded = container.classList.contains('expanded')
  const desc = container.querySelector('.rgn-description') as HTMLElement | null
  const content = container.querySelector('.rgn-content') as HTMLElement | null
  const plus = container.querySelector('.plus-icon') as HTMLElement | null
  const minus = container.querySelector('.minus-icon') as HTMLElement | null
  if (desc) desc.style.display = expanded ? 'none' : 'block'
  if (content) content.style.display = expanded ? 'block' : 'none'
  if (plus) plus.style.display = expanded ? 'none' : 'block'
  if (minus) minus.style.display = expanded ? 'block' : 'none'
}

// 渲染时把初始展开态（content 是否可见）同步成 expanded 类：展开则加类、折叠则
// 不加。之后显示完全由 expanded 类单一控制，用户首次点击即生效。
function _initRgnBase(container: HTMLElement) {
  if (container.dataset.rgnInit === '1') return
  container.dataset.rgnInit = '1'
  const content = container.querySelector('.rgn-content') as HTMLElement | null
  const visible = content
    ? (content.style.display || getComputedStyle(content).display) !== 'none'
    : false
  if (visible) container.classList.add('expanded')
}

function toggleRgn(btn: HTMLElement) {
  const container = btn.closest('.rgn-container') as HTMLElement | null
  if (!container) return
  const expanded = container.classList.toggle('expanded')
  _syncRgn(container)
  // 折叠内容里含表格/推文嵌入时：展开后要补做增强（表格重算全屏按钮、推文按需加载）。
  if (expanded) {
    hydrateTwitterEmbeds(container)
    hydrateVideoEmbeds(container)
    requestAnimationFrame(() => syncAllFullBtns())
  }
}

function onRgnClick(e: MouseEvent) {
  const btn = (e.target as HTMLElement).closest('.rgn-button') as HTMLElement | null
  if (!btn) return
  e.preventDefault()
  e.stopPropagation()
  toggleRgn(btn)
}

// 页内锚点跳转（wiki .contents 目录 / 正文内 #xxx 链接）：
// 平滑滚动到目标标题，并避让固定导航栏高度。
// 2026-11-25：目标可能在折叠 region（.rgn-content display:none）内，高度为 0，
// 直接滚动等于没有反应 —— 统一交给 anchorNav：先展开折叠祖先再滚动。
function onAnchorClick(e: MouseEvent) {
  const a = (e.target as HTMLElement).closest('a[href^="#"]') as HTMLAnchorElement | null
  if (!a) return
  const href = a.getAttribute('href') || ''
  if (!href.startsWith('#')) return
  const id = decodeURIComponent(href.slice(1))
  if (!id) return
  if (!document.getElementById(id)) return
  e.preventDefault()
  scrollToAnchor(id)
}

// 同一页面内 URL hash 变化（外部跳转、浏览器前进后退）：等同于「带 hash 打开」，补一次定位
function onHashChange() {
  scrollToCurrentHash()
}

/* ------------------------------------------------------------------------
 * 站内绝对链接的 base 归一化（2026-10-18）
 * ------------------------------------------------------------------------
 * frag 是 pipeline 在生成阶段就拼好的 HTML，里面的站内链接写死了 SITE_BASE
 * （默认 /escah/）。但同一个 dist 结构被部署到两个不同 base 上：
 *   GitHub Pages  https://<user>.github.io/escah/   → base = /escah/
 *   Cloudflare    https://escah.pages.dev/          → base = /
 * base=/ 那份的 SSR 产物仍然带着 /escah/ 前缀 → 点「每日任务」等站内链接全 404
 * （用户实测 https://escah.pages.dev/zh/getting-started.html）。
 *
 * 这里在客户端把 href 里的「部署前缀」剥掉、换成当前构建的 BASE_URL：
 *   /escah/zh/missions.html  →  /zh/missions.html   （CF）
 *   /zh/missions.html        →  /escah/zh/missions.html（GH Pages）
 * 规则只匹配「(任意前缀/)ja|zh/...」，图片等其它绝对路径不受影响；幂等。
 */
const DEPLOY_BASE = (import.meta.env.BASE_URL || '/').replace(/\/+$/, '') // '' 或 '/escah'

function fixInternalLinks(el: HTMLElement): void {
  el.querySelectorAll<HTMLAnchorElement>('a[href^="/"]').forEach((a) => {
    const raw = a.getAttribute('href') || ''
    if (!raw.startsWith('/') || raw.startsWith('//')) return
    // 站内页面路径一定以 /ja/ 或 /zh/ 开头；前面挂的前缀是某个部署 base
    const m = raw.match(/^\/(?:[^/]+\/)?((?:ja|zh)\/.*)$/)
    if (!m) return
    const next = DEPLOY_BASE + '/' + m[1]
    if (next !== raw) a.setAttribute('href', next)
  })
}

// i18n 流水线会把「句末【角色名】浮窗标签」直接写进译文 HTML：
//   <span class="char-ref" data-char="日文名">【中文名】</span>
// 这是生成期产物，前端拦不住它生成，只能在渲染后摘除。
// 摘除分两种：
//   · 【中文名】 形式 = 句末**追加**的重复标签（单元格里名字已存在）→ 整条删掉；
//   · 该 span 本身就是名字本体（无括号）→ 保留文字，仅摘掉 data-char 与 char-ref 样式。
function stripPresetCharTags(el: HTMLElement) {
  el.querySelectorAll('span.char-ref[data-char]').forEach((sp) => {
    const key = sp.getAttribute('data-char') || ''
    // 两种情况要摘：① 支援者/NPC（noPopup）；② key 根本不是角色卡（生成期把 NPC 别名
    // 或整句文本（如「正体は…」）写成了 data-char）。②类没有角色 JSON，浮窗加载必 404。
    if (!noPopup(key) && nameSet.has(key)) return
    const txt = (sp.textContent || '').trim()
    if (/^【[\s\S]*】$/.test(txt)) {
      sp.remove()
      return
    }
    // 整页禁浮窗的名单页（list-supporter/list-npc）：正式角色卡仍应保留可跳转链接，
    // 把生成期的 char-ref span 升级为普通站内链接，而不是剥成纯文本。
    if (SITE_PURES.has(pageSlug.value) && nameSet.has(key)) {
      const a = document.createElement('a')
      a.className = 'escah-ilink'
      a.setAttribute('href', `${DEPLOY_BASE}/${pageLocale.value}/characters/${encodeURIComponent(key)}.html`)
      a.textContent = sp.textContent || ''
      sp.replaceWith(a)
      return
    }
    sp.removeAttribute('data-char')
    sp.classList.remove('char-ref')
  })
}

/** 仿 GF2 的 .panel：把扁平的 PukiWiki 正文按 h2 分节，每节包成一张白卡。
 *  · 只包顶层 h2 与其后续兄弟节点，直到下一个 h2；
 *  · h2 之前的前导节点（Index / .contents 目录 / hr）包成一张 head 卡；
 *  · 幂等：已包过则跳过（props.html 变化时 v-html 换成新 DOM，标记自然消失）；
 *  · 在 enhanceTables 之前调用（移动到读几何之前，避免整页样式在测量后再被弄脏）；
 *    表格随后仍在对应 section 内被增强，全屏保存的 parent 仍是这里的 section，
 *    关闭时插回同一 parent，行为不变。 */
function wrapIntoPanels(el: HTMLElement) {
  if (el.dataset.panelized === '1') return
  const nodes = Array.from(el.childNodes)
  const firstH2 = nodes.findIndex((n) => n.nodeType === 1 && (n as HTMLElement).tagName === 'H2')
  if (firstH2 < 0) return

  const sections: HTMLElement[] = []
  const head = document.createElement('section')
  head.className = 'escah-panel escah-panel-head'
  for (let i = 0; i < firstH2; i++) head.appendChild(nodes[i])
  if (head.childNodes.length) sections.push(head)

  let cur: HTMLElement | null = null
  const h2Nodes = nodes.filter(
    (n) => n.nodeType === 1 && (n as HTMLElement).tagName === 'H2',
  ) as HTMLElement[]
  // 只有「分类 h2 + h2.help-entry 子条目」结构的页面（official-help）才分组折叠；
  // 像 tips 这种只有一个 h2.help-entry 的普通页面保持平铺展开。
  const isHelpPage =
    h2Nodes.some((h) => h.classList.contains('help-entry')) &&
    h2Nodes.some((h) => !h.classList.contains('help-entry'))
  for (let i = firstH2; i < nodes.length; i++) {
    const n = nodes[i]
    if (n.nodeType === 1 && (n as HTMLElement).tagName === 'H2') {
      const h = n as HTMLElement
      // official-help 类页面：分类 h2 后跟着多条 h2.help-entry 子条目。
      // 子条目不另起卡片，归入当前分类卡片；分类卡片默认折叠，避免整页过长。
      const isSubEntry = h.classList.contains('help-entry') && cur !== null
      if (!isSubEntry) {
        cur = document.createElement('section')
        cur.className = isHelpPage
          ? 'escah-panel escah-panel-help is-collapsed'
          : 'escah-panel'
        sections.push(cur)
      }
    }
    if (cur) cur.appendChild(n)
  }
  sections.forEach((s) => el.appendChild(s))
  if (isHelpPage) {
    sections.forEach((sec) => {
      if (!sec.classList.contains('escah-panel-help')) return
      // 折叠隐藏规则只作用于元素节点，正文里夹在标题间的裸文本节点（如直接跟在
      // h4 后面的说明文字）不受 display:none 影响；统一包成 span 后才能随卡片折叠。
      for (const n of Array.from(sec.childNodes)) {
        if (n.nodeType === Node.TEXT_NODE && (n.nodeValue || '').trim()) {
          const sp = document.createElement('span')
          sec.insertBefore(sp, n)
          sp.appendChild(n)
        }
      }
      const h = sec.querySelector(':scope > h2:not(.help-entry)') as HTMLElement | null
      if (!h) return
      h.classList.add('escah-panel-toggle')
      h.setAttribute('role', 'button')
      h.setAttribute('tabindex', '0')
      h.setAttribute('aria-expanded', 'false')
      const toggle = () => {
        const collapsed = sec.classList.toggle('is-collapsed')
        h.setAttribute('aria-expanded', String(!collapsed))
      }
      h.addEventListener('click', toggle)
      h.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          toggle()
        }
      })
    })
  }
  el.dataset.panelized = '1'
}

/* ===== 评论区默认折叠 =====
   原站 pcomment 评论列表直接铺在页底（动辄几十上百条），把正文页拉得很长。
   全站统一：默认隐藏 .pcomment，直接让所属评论区标题（「评论表单」/「评论」等）
   变成可点击的折叠开关（右侧箭头指示状态），点击展开/收起，不再在正文里额外插按钮。
   同时兜底几种上游/解析造成的错位形态：
     · 原标题是 h3（如 voice-actors 的评论表单写在 H2「英数」下）→ 提升为 h2 并独立成卡片；
     · 解析时丢失评论表单标题（pcomment 被救出 #body 而标题留在外面）→ 补一个标题；
     · 评论块被嵌套在列表/其他章节卡片里 → 连同标题整体抽成独立评论卡片。
   显隐由 CSS `.mirror-content .pcomment:not(.escah-cmt-open){display:none}` 控制，
   SSR 阶段即隐藏，避免首屏先铺开再收起造成跳动。 */
function isCommentHeadingText(h: HTMLElement): boolean {
  const t = (h.textContent || '').replace(/\s+/g, '')
  return /^(评论表单|评论|コメントフォーム|コメント)$/.test(t)
}

function initCommentSections(el: HTMLElement) {
  const ja = pageLocale.value === 'ja'
  const byHeading = new Map<HTMLElement, HTMLElement[]>()
  const blocks = Array.from(el.querySelectorAll<HTMLElement>('.pcomment'))
  blocks.forEach((pc, idx) => {
    if (pc.dataset.escahCmtInit === '1') return
    pc.dataset.escahCmtInit = '1'
    pc.classList.remove('escah-cmt-open')
    if (!pc.id) pc.id = `escah-cmt-list-${idx}`
    // 所属标题：按文档顺序取该评论区之前最近的一个标题
    let heading: HTMLElement | null = null
    const heads = Array.from(el.querySelectorAll<HTMLElement>('h1,h2,h3,h4,h5,h6'))
    for (const h of heads) {
      if (h.compareDocumentPosition(pc) & Node.DOCUMENT_POSITION_FOLLOWING) heading = h
      else break
    }
    if (!heading || !isCommentHeadingText(heading)) {
      // 评论表单标题缺失（如被原站/解析推到 #body 外丢掉）：补一个标准标题
      const gen = document.createElement('h2')
      gen.id = `escah-cmt-heading-${idx}`
      gen.textContent = ja ? 'コメントフォーム' : '评论表单'
      pc.parentNode?.insertBefore(gen, pc)
      heading = gen
    } else if (heading.tagName !== 'H2') {
      // 评论标题误写成 h3/h4（如 voice-actors 的「评论表单」写在 H2「英数」下面）：
      // 提升为 h2，内容与 id/锚点原样保留，右侧大纲也回到顶层。
      const h2 = document.createElement('h2')
      for (const a of Array.from(heading.attributes)) h2.setAttribute(a.name, a.value)
      h2.innerHTML = heading.innerHTML
      heading.replaceWith(h2)
      heading = h2
    }
    // 让评论区脱离它被错收进去的普通章节卡片（如「英数」「杂谈」「攻略信息」），
    // 单独包成一张评论卡片，放在原卡片之后。rgn-content 里的（如 map-list 被包含的
    // 子页面评论区）保留在所属折叠块内，不抽出来破坏折叠结构。
    if (!pc.closest('.rgn-content')) {
      const panel = pc.closest('.escah-panel') as HTMLElement | null
      const firstHead = panel?.querySelector<HTMLElement>(
        ':scope > h1,:scope > h2,:scope > h3,:scope > h4,:scope > h5,:scope > h6',
      ) || null
      if (!panel || firstHead !== heading) {
        const sec = document.createElement('section')
        sec.className = 'escah-panel escah-panel-comment'
        const toMove: HTMLElement[] = [heading]
        // 标题与评论区同父时，把中间夹着的广告位/换行一并带走，保持原顺序
        if (heading.parentElement === pc.parentElement) {
          let n = heading.nextElementSibling
          while (n && n !== pc) {
            toMove.push(n as HTMLElement)
            n = n.nextElementSibling
          }
        }
        toMove.push(pc)
        toMove.forEach((node) => sec.appendChild(node))
        if (panel && panel.parentElement) {
          panel.parentElement.insertBefore(sec, panel.nextSibling)
        } else {
          let top: HTMLElement = pc
          while (top.parentElement && top.parentElement !== el) top = top.parentElement
          if (top.parentElement === el) el.insertBefore(sec, top.nextSibling)
          else el.appendChild(sec)
        }
      }
    }
    const list = byHeading.get(heading) || []
    list.push(pc)
    byHeading.set(heading, list)
  })
  byHeading.forEach((pcs, heading) => {
    if (heading.dataset.escahCmtInit === '1') return
    heading.dataset.escahCmtInit = '1'
    heading.classList.add('escah-cmt-heading')
    heading.setAttribute('role', 'button')
    heading.setAttribute('tabindex', '0')
    heading.setAttribute('aria-expanded', 'false')
    heading.setAttribute('aria-controls', pcs.map((p) => p.id).join(' '))
    const count = pcs.reduce((n, p) => n + p.querySelectorAll('.pcmt').length, 0)
    heading.dataset.cmtCountLabel = ja
      ? count ? `（${count} 件のコメント）` : '（コメントなし）'
      : count ? `（${count} 条评论）` : '（暂无评论）'
    const labelOf = (open: boolean) =>
      ja
        ? open ? 'クリックでコメントを閉じる' : 'クリックでコメントを表示'
        : open ? '点击收起评论' : '点击展开评论'
    heading.dataset.cmtLabelOpen = labelOf(true)
    heading.dataset.cmtLabelClose = labelOf(false)
    heading.title = labelOf(false)
    const toggle = () => {
      const open = !pcs.some((p) => p.classList.contains('escah-cmt-open'))
      setCommentSectionOpen(heading, open)
      if (!open) heading.scrollIntoView({ block: 'nearest' })
    }
    heading.addEventListener('click', (e) => {
      if ((e.target as HTMLElement).closest?.('a')) return
      toggle()
    })
    heading.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return
      e.preventDefault()
      toggle()
    })
  })
}

/** 原站部分 h4 标题文本自带「・/·」项目符号，与 CSS h4::before 的 ◆ 叠加会
 *  显示成两个点；去掉文本开头的自带符号，统一由 CSS 绘制单一 ◆ 前缀。 */
function stripHeadingBullets(el: HTMLElement) {
  el.querySelectorAll<HTMLElement>('h1,h2,h3,h4,h5,h6').forEach((h) => {
    const walker = document.createTreeWalker(h, NodeFilter.SHOW_TEXT)
    let node = walker.nextNode() as Text | null
    while (node && !(node.nodeValue || '').trim()) node = walker.nextNode() as Text | null
    if (!node || !node.nodeValue) return
    const cleaned = node.nodeValue.replace(/^[\s\u3000]*[・･·•]\s*/, '')
    if (cleaned !== node.nodeValue) node.nodeValue = cleaned
  })
}

function processEl(el: HTMLElement) {
  fixInternalLinks(el)
  stripHeadingBullets(el)
  stripPresetCharTags(el)
  tagCharLinks(el)
  tagAvatars(el)
  // 仅中文镜像页执行「句末【】浮窗标签」方案（collectBlockCharTags）与把原站
  // tooltip 蓝色气泡原位升级为 char-ref 浮窗（upgradeTooltipCharNames）。
  // 日文站保留原位日文角色名，不升级、不追加中文句末标签（避免把日文名误显示成中文并移动位置）。
  if (pageLocale.value === 'zh') {
    upgradeTooltipCharNames(el)
    collectBlockCharTags(el)
  }
  // 先按 h2 分节包成 GF2 风格白卡（.panel），再做表格增强（表格测量/冻结列会读几何，
  // 把分卡这种「移动整页节点」的 DOM 变更放到读几何之前，避免同一帧里反复弄脏整页样式）
  wrapIntoPanels(el)
  // region 折叠块：先记初始展开基准（避免脏 inline 态导致无法重新折叠），
  // 再按基准+expanded 类规整 desc/content/图标。默认展开块保持展开，
  // 默认折叠块可正常双向 toggle（展开后能重新折叠），且不再「整块消失」。
  el.querySelectorAll('.rgn-container').forEach((c) => {
    const cc = c as HTMLElement
    _initRgnBase(cc)
    _syncRgn(cc)
  })
  // 推文嵌入（blockquote.twitter-tweet）改由站内按需渲染：默认折叠块展开时才请求，
  // 失败/链接缺失也给出「前往原站点查看」的提示，不再留下空块。
  initTwitterEmbeds(el, { locale: pageLocale.value, sourceUrl: twSourceUrl.value })
  // 外链视频（原 netvideo 插件，如 YouTube）：按需渲染缩略图 + 点击播放，
  // 缩略图加载失败/超时也会显示原因与跳转链接。
  initVideoEmbeds(el, { locale: pageLocale.value, sourceUrl: twSourceUrl.value })
  // 评论区默认折叠（点击按钮展开），放在分卡之后，按钮与评论区落在同一张卡里。
  // 必须在 enhanceTables 之前：它会新建/移动评论卡片 DOM，放在测量之后会再次弄脏整页样式，
  // 让第三方 onMounted 的几何读取被迫重算一遍。
  initCommentSections(el)
  enhanceTables(el, pageSlug.value)
  // 列表头像受控懒加载：放在增强/布局读取之后（此时布局是干净的，扫描 450 张图的位置不触发重排）
  setupLazyAvatars(el)
  // 标记当前正文已处理完成（含评论区初始化），供语言切换恢复阅读位置/折叠状态时等待
  el.dataset.escahReadyPath = window.location.pathname
}

onMounted(() => {
  const el = root.value
  if (!el) return
  processEl(el)
  // 角色浮窗的悬停/点击委托由 CharHoverModal 全局注册（全站统一），此处只挂
  // 本页需要的 region 折叠与页内锚点。两者同样挂 document：表格「页面内全屏」
  // 会把表格移出 root，挂 root 会漏掉全屏表格里的交互。
  document.addEventListener('click', onRgnClick)
  document.addEventListener('click', onAnchorClick)
  // 带 #hash 直接打开 / 刷新：目标若在折叠块内，VitePress 自带的滚动也会失效，
  // 这里补一次「先展开再定位」（对已展开的块是空操作，不会破坏默认行为）。
  setTimeout(scrollToCurrentHash, 0)
  // 同一页面内的 hash 跳变（外部链接、浏览器前进后退）不会重新挂载，也要补一次定位
  window.addEventListener('hashchange', onHashChange)
})
onUnmounted(() => {
  // 全屏遮罩 / 筛选下拉是 fixed 定位且被搬到 body 下，切页不清理会盖在新页面上
  // （destroyTables 早就导出，但一直没人调用）。
  const host = root.value
  if (host) destroyTables(host)
  destroyLazyAvatars()
  document.removeEventListener('click', onRgnClick)
  document.removeEventListener('click', onAnchorClick)
  window.removeEventListener('hashchange', onHashChange)
})

// 片段内容随路由/语言切换变化时，重新处理（角色标记 + 表格增强）
watch(
  () => props.html,
  () => {
    nextTick(() => {
      const el = root.value
      if (!el) return
      // v-html 只替换子节点，不会清掉根元素上的 data-panelized；新 DOM 需要重新包卡片
      delete el.dataset.panelized
      processEl(el)
    })
  },
)
</script>

<template>
  <div ref="root" class="mirror-content" v-html="resolved" />
</template>
