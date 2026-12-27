<script setup lang="ts">
// 自定义右侧目录（树状），从 .mirror-content 的 h2/h3/h4 标题构建。
// 与 VitePress 默认 outline 相比：清理 anchor_super(†) 噪声、过滤异常长标题、
// 多级嵌套成树，并复用 MirrorContent 的平滑滚动逻辑。
import { ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRoute } from 'vitepress'
import { resolveAnchorEl, scrollToAnchor } from '../anchorNav'
import { uiPrefs } from '../uiPrefs'
import OutlineList from './OutlineList.vue'

interface HNode {
  id: string
  text: string       // 目录里显示的文字（长标题会截断）
  fullText: string   // 完整标题，鼠标悬停时气泡展示
  level: number
  children: HNode[]
  _el?: HTMLElement // 内部用：DOM 锚点元素，用于按正文位置排序
}

const route = useRoute()
const tree = ref<HNode[]>([])
const activeId = ref('')
const navEl = ref<HTMLElement | null>(null)

// 滚动聚焦：记录目录项对应的 DOM 元素（按文档顺序），滚动时取“已滚过导航栏下方
// 基准线”的最后一个可见标题作为当前项。隐藏（折叠块内 display:none）的标题跳过。
let spyEls: HTMLElement[] = []
let spyRaf = 0
let spyOnScroll: (() => void) | null = null

function clearSpy() {
  if (spyRaf) {
    cancelAnimationFrame(spyRaf)
    spyRaf = 0
  }
  if (spyOnScroll) {
    window.removeEventListener('scroll', spyOnScroll)
    window.removeEventListener('resize', spyOnScroll)
    spyOnScroll = null
  }
  spyEls = []
}

function startSpy(els: HTMLElement[]) {
  clearSpy()
  spyEls = els
  const update = () => {
    if (!spyEls.length) return
    const nav = document.querySelector('.VPNav') as HTMLElement | null
    const line = (nav ? nav.getBoundingClientRect().height : 0) + 24
    let current = ''
    for (const el of spyEls) {
      if (!el.isConnected) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 && r.height === 0) continue
      if (r.top <= line) current = el.id
    }
    if (current && activeId.value !== current) activeId.value = current
  }
  spyOnScroll = () => {
    if (spyRaf) return
    spyRaf = requestAnimationFrame(() => {
      spyRaf = 0
      update()
    })
  }
  window.addEventListener('scroll', spyOnScroll, { passive: true })
  window.addEventListener('resize', spyOnScroll)
  update()
}

function collectTreeEls(nodes: HNode[], out: HTMLElement[]) {
  for (const n of nodes) {
    const el = resolveAnchorEl(n.id)
    if (el) out.push(el)
    if (n.children.length) collectTreeEls(n.children, out)
  }
}

// 当前阅读项变化时，让右侧目录（自身 overflow 滚动）跟随滚动，
// 使高亮项保持在目录可视区内（只滚目录栏，不影响页面主体）。
function ensureActiveVisible() {
  const nav = navEl.value
  if (!nav || !activeId.value) return
  let target: HTMLAnchorElement | null = null
  nav.querySelectorAll('a').forEach((a) => {
    if (!target && a.getAttribute('href') === '#' + activeId.value) target = a as HTMLAnchorElement
  })
  if (!target) return
  const navRect = nav.getBoundingClientRect()
  const aRect = target.getBoundingClientRect()
  if (aRect.top < navRect.top + 8 || aRect.bottom > navRect.bottom - 8) {
    nav.scrollTop += aRect.top - navRect.top - nav.clientHeight / 2 + target.offsetHeight / 2
  }
}

function cleanText(el: HTMLElement): string {
  const c = el.cloneNode(true) as HTMLElement
  c.querySelectorAll('.anchor_super').forEach((n) => n.remove())
  // 只删无实际文字的锚点噪声（†/↑/空 anchor），保留角色名等内容链接的文字
  c.querySelectorAll('a').forEach((n) => {
    const t = (n.textContent || '').trim()
    if (!t || /^[†↑#※・]+$/.test(t)) n.remove()
  })
  return (c.textContent || '')
    .replace(/†/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

function build() {
  const root = document.querySelector('.mirror-content') as HTMLElement | null
  tree.value = []
  activeId.value = ''
  clearSpy()
  if (!root) return

  // official-help 等页面在正文内注入了专属 .oh-toc 节点目录（两级：toc-l1 / toc-l2）。
  // 优先复用该目录数据（与页内目录完全一致，避免右侧大纲与页内目录结构/文案脱节）。
  const ohToc = root.querySelector('.oh-toc')
  if (ohToc) {
    const items: HNode[] = []
    const lis = Array.from(ohToc.querySelectorAll('li')) as HTMLElement[]
    for (const li of lis) {
      const a = li.querySelector('a')
      if (!a) continue
      const href = a.getAttribute('href') || ''
      if (!href.startsWith('#')) continue
      const rawId = href.slice(1)
      const txt = (a.textContent || '').trim()
      if (!rawId || !txt) continue
      // 页内目录的 href 可能是百分号编码（中文锚点），统一解析成真实元素 id，
      // 否则高亮 activeId 与目录项 id 对不上，滚动时右侧不会跟随聚焦。
      const el = resolveAnchorEl(rawId)
      const id = el?.id || rawId
      const isL2 = li.classList.contains('toc-l2')
      const node: HNode = { id, text: txt, fullText: txt, level: isL2 ? 2 : 1, children: [] }
      if (isL2 && items.length) {
        // 挂到最近的 L1 下
        for (let i = items.length - 1; i >= 0; i--) {
          if (items[i].level === 1) {
            items[i].children.push(node)
            break
          }
        }
      } else {
        items.push(node)
      }
    }
    if (items.length) {
      tree.value = items
      const targets: HTMLElement[] = []
      collectTreeEls(items, targets)
      startSpy(targets)
      return
    }
  }

  // 原站 wiki 自带的页内目录 .contents（PukiWiki #contents）：其 ul/li 嵌套就是
  // 页面展示的权威层级。优先复用，保证右侧目录与页内目录完全一致（如 raid-buff-debuff）。
  const wikiToc = root.querySelector('.contents')
  if (wikiToc) {
    const parseList = (ul: Element): HNode[] => {
      const list: HNode[] = []
      for (const li of Array.from(ul.children)) {
        if (li.tagName !== 'LI') continue
        let a: HTMLAnchorElement | null = null
        let sub: Element | null = null
        for (const ch of Array.from(li.children)) {
          if (ch.tagName === 'A' && !a) a = ch as HTMLAnchorElement
          else if (ch.tagName === 'UL' && !sub) sub = ch
        }
        if (!a) {
          if (sub) list.push(...parseList(sub))
          continue
        }
        const href = a.getAttribute('href') || ''
        if (!href.startsWith('#')) continue
        const rawId = href.slice(1)
        const fullText = cleanText(a)
        if (!rawId || !fullText) continue
        // 页内目录可能指向标题内的 span 锚点，挂到标题本身便于高亮定位
        const rawEl = resolveAnchorEl(rawId)
        const headEl = rawEl
          ? (rawEl.closest('h2[id], h3[id], h4[id]') as HTMLElement | null)
          : null
        const target = headEl || rawEl
        const id = target?.id || rawId
        const level = target && /^H[234]$/.test(target.tagName)
          ? parseInt(target.tagName.substring(1), 10)
          : 2
        list.push({
          id,
          text: fullText.length > 40 ? fullText.slice(0, 40) + '…' : fullText,
          fullText,
          level,
          children: sub ? parseList(sub) : [],
        })
      }
      return list
    }
    const items: HNode[] = []
    for (const ch of Array.from(wikiToc.children)) {
      if (ch.tagName === 'UL') items.push(...parseList(ch))
    }
    if (items.length) {
      tree.value = items
      const targets: HTMLElement[] = []
      collectTreeEls(items, targets)
      startSpy(targets)
      return
    }
  }

  // 截断前先存 fullText：目录里短显，鼠标悬停用浏览器原生 title 气泡展示完整标题
  const heads = Array.from(
    root.querySelectorAll('h2[id], h3[id], h4[id]'),
  )
    .map((h) => {
      const el = h as HTMLElement
      return {
        el,
        level: parseInt(el.tagName.substring(1), 10),
        id: el.id,
        text: cleanText(el),
      }
    })
    .filter((h) => h.text)
    .map((h) => ({
      ...h,
      fullText: h.text,
      text: h.text.length > 40 ? h.text.slice(0, 40) + '…' : h.text,
    }))

  // 多级折叠块（PukiWiki region）：标题层级以 DOM 折叠嵌套为准补充修正。
  // 页面上有些区块的标题在 wiki 里全写成同一级 h2（如 raid-recommended 的
  // 「旧版Raid推荐角色」内部），但实际靠一层层 .rgn-container 表达从属关系。
  // 规则：折叠说明文字与其内容区内某个标题文字一致时，把该标题视为此折叠块的
  // 代表节点；落在同一折叠内容里的其它标题，父级取最近一层折叠块的代表标题。
  const normKey = (s: string) => s.replace(/[\s†↑#※・]+/g, '')
  const indexByEl = new Map<HTMLElement, number>()
  heads.forEach((h, i) => indexByEl.set(h.el, i))
  const foldRep = new Map<Element, HTMLElement>()
  root.querySelectorAll('.rgn-container').forEach((container) => {
    let content: HTMLElement | null = null
    let desc: HTMLElement | null = null
    for (const ch of Array.from(container.children)) {
      if (ch.classList.contains('rgn-content')) content = ch as HTMLElement
      else if (ch.classList.contains('rgn-description')) desc = ch as HTMLElement
    }
    if (!content || !desc) return
    const descKey = normKey(cleanText(desc))
    if (!descKey) return
    const inner = content.querySelectorAll<HTMLElement>('h2[id], h3[id], h4[id]')
    for (const h of Array.from(inner)) {
      if (!indexByEl.has(h)) continue
      if (normKey(cleanText(h)) === descKey) {
        foldRep.set(content, h)
        break
      }
    }
  })
  // 从标题向上找最近一层已识别折叠块的代表标题（跳过无代表标题的普通折叠）
  const foldParentFor = (el: HTMLElement): HTMLElement | null => {
    const selfIdx = indexByEl.get(el) ?? -1
    let cur: HTMLElement | null = el.parentElement
    while (cur && cur !== root) {
      if (cur.classList.contains('rgn-content')) {
        const rep = foldRep.get(cur)
        if (rep && rep !== el && (indexByEl.get(rep) ?? Infinity) < selfIdx) return rep
      }
      cur = cur.parentElement
    }
    return null
  }

  // 按层级构建嵌套树：标题级别 + 折叠块嵌套两条依据取更贴近当前项的父级
  const result: HNode[] = []
  const nodeByEl = new Map<HTMLElement, HNode>()
  const order = new Map<HNode, number>()
  const stack: { level: number; node: HNode }[] = []
  heads.forEach((h, i) => {
    const node: HNode = { id: h.id, text: h.text, fullText: h.fullText, level: h.level, children: [] }
    nodeByEl.set(h.el, node)
    order.set(node, i)
    while (stack.length && stack[stack.length - 1].level >= h.level) stack.pop()
    let parent: HNode | null = stack.length ? stack[stack.length - 1].node : null
    const fpEl = foldParentFor(h.el)
    const foldNode = fpEl ? nodeByEl.get(fpEl) || null : null
    if (foldNode && (!parent || (order.get(foldNode) ?? -1) > (order.get(parent) ?? -1))) {
      parent = foldNode
    }
    if (parent) parent.children.push(node)
    else result.push(node)
    stack.push({ level: h.level, node })
  })
  tree.value = result

  // 额外注册「页内表格目录」的锚点项（bedroom-scenes 等：表格前的 strong 标题，
  // 不是 h2/h3/h4，故默认大纲扫不到）。这些项作为**上一个 level-2 标题的子节点**挂入，
  // 形成「寝室列表 ▸ 各表格」的嵌套；而后续的「评论表格」等 h2 仍保持顶级、与之同级。
  const toc = root.querySelector('.escah-table-toc')
  if (toc) {
    const links = Array.from(toc.querySelectorAll('a')) as HTMLAnchorElement[]
    const existing = new Set(result.map((n) => n.text))
    // 父级固定为「第一个 level-2 标题」（bedroom-scenes 中即「寝室列表」），
    // 把表格锚点项挂到其下；后续的「评论表格」等 level-2 保持顶级、与之同级。
    const parent = result.find((n) => n.level === 2) || null
    for (const a of links) {
      const href = a.getAttribute('href') || ''
      if (!href.startsWith('#')) continue
      const id = href.slice(1)
      const text = (a.textContent || '').trim()
      if (!id || !text) continue
      // 若该项标题已在 h2/h3 大纲中（如「寝室列表」既是 h2 也是 toc 首项），则跳过避免重复
      if (existing.has(text)) continue
      const target = document.getElementById(id)
      const node: HNode = { id, text, fullText: text, level: 3, children: [], _el: target || undefined }
      if (parent) parent.children.push(node)
      else result.push(node)
    }
    tree.value = result
  }

  // 当前阅读位置高亮
  if (heads.length) startSpy(heads.map((h) => h.el))
}

function onPick(id: string) {
  if (!id) return
  // 2026-11-25：目录项可能指向折叠 region 内的标题（目标高度为 0），
  // 交给 anchorNav 先展开折叠块再滚动，否则点了看起来没反应。
  // 2026-12-02：wiki 的 .oh-toc 链接是百分号编码的，activeId 必须写**解码后的真实 id**，
  // 否则右侧高亮与 IntersectionObserver 永远对不上（前者用编码串、后者用元素 id）。
  const el = resolveAnchorEl(id)
  if (scrollToAnchor(id) && el) activeId.value = el.id
}

onMounted(() => {
  nextTick(build)
  // 表格目录（escah-table-toc）由 tableEnhancer 在 enhanceTables 时注入，可能晚于
  // 本组件首次 build，故监听其完成事件再重建一次，确保右侧目录也包含表格标题项。
  document.addEventListener('escah:table-toc-built', onTocBuilt)
})
function onTocBuilt() {
  nextTick(build)
}
watch(
  () => route.path,
  () => nextTick(build),
)
watch(activeId, () => nextTick(ensureActiveVisible))
onBeforeUnmount(() => {
  document.removeEventListener('escah:table-toc-built', onTocBuilt)
  clearSpy()
})
</script>

<template>
  <nav class="escah-doc-outline" ref="navEl" v-if="tree.length">
    <div
      class="escah-doc-outline-title"
      role="button"
      tabindex="0"
      :title="uiPrefs.tocCollapsed ? '展开右侧目录栏' : '收起右侧目录栏'"
      @click="uiPrefs.tocCollapsed = !uiPrefs.tocCollapsed"
      @keydown.enter="uiPrefs.tocCollapsed = !uiPrefs.tocCollapsed"
      @keydown.space.prevent="uiPrefs.tocCollapsed = !uiPrefs.tocCollapsed"
    >
      <span class="escah-panel-title-text">目录</span>
      <span class="escah-panel-collapse-ico is-left" :class="{ 'is-collapsed': uiPrefs.tocCollapsed }" aria-hidden="true"></span>
    </div>
    <OutlineList :nodes="tree" :active-id="activeId" @pick="onPick" />
  </nav>
</template>
