<script setup lang="ts">
// 自定义右侧目录（树状），从 .mirror-content 的 h2/h3/h4 标题构建。
// 与 VitePress 默认 outline 相比：清理 anchor_super(†) 噪声、过滤异常长标题、
// 多级嵌套成树，并复用 MirrorContent 的平滑滚动逻辑。
import { ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRoute } from 'vitepress'
import { resolveAnchorEl, scrollToAnchor } from '../anchorNav'
import { uiPrefs } from '../uiPrefs'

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
let observer: IntersectionObserver | null = null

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
  if (observer) {
    observer.disconnect()
    observer = null
  }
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
      const id = href.slice(1)
      const txt = (a.textContent || '').trim()
      if (!id || !txt) continue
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
      if (items.length) {
        observer = new IntersectionObserver(
          (entries) => {
            const visible = entries
              .filter((e) => e.isIntersecting)
              .map((e) => e.target as HTMLElement)
              .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)
            if (visible.length) activeId.value = visible[0].id
          },
          { rootMargin: '0px 0px -70% 0px', threshold: 0 },
        )
        items.forEach((n) => {
          const el = resolveAnchorEl(n.id)
          if (el) observer!.observe(el)
        })
      }
      return
    }
  }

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
    // 截断前先存 fullText：目录里短显，鼠标悬停用浏览器原生 title 气泡展示完整标题
    .map((h) => ({
      ...h,
      fullText: h.text,
      text: h.text.length > 40 ? h.text.slice(0, 40) + '…' : h.text,
    }))

  // 按层级构建嵌套树
  let result: HNode[] = []
  const stack: HNode[] = []
  for (const h of heads) {
    const node: HNode = { id: h.id, text: h.text, fullText: h.fullText, level: h.level, children: [] }
    while (stack.length && stack[stack.length - 1].level >= h.level) stack.pop()
    if (stack.length === 0) result.push(node)
    else stack[stack.length - 1].children.push(node)
    stack.push(node)
  }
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
  if (heads.length) {
    observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .map((e) => e.target as HTMLElement)
          .sort(
            (a, b) =>
              a.getBoundingClientRect().top - b.getBoundingClientRect().top,
          )
        if (visible.length) activeId.value = visible[0].id
      },
      { rootMargin: '0px 0px -70% 0px', threshold: 0 },
    )
    heads.forEach((h) => observer!.observe(h.el))
  }
}

function onClick(e: MouseEvent) {
  const a = (e.target as HTMLElement).closest('a')
  if (!a) return
  const href = a.getAttribute('href') || ''
  if (!href.startsWith('#')) return
  e.preventDefault()
  const id = href.slice(1)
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
  if (observer) observer.disconnect()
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
    <ul class="escah-outline-list">
      <li
        v-for="n in tree"
        :key="n.id"
        class="escah-ol-item"
        :class="'escah-ol-l' + n.level"
      >
        <a :href="'#' + n.id" @click="onClick" :class="{ active: activeId === n.id }" :title="n.fullText">{{ n.text }}</a>
        <ul v-if="n.children.length" class="escah-outline-list">
          <li
            v-for="c in n.children"
            :key="c.id"
            class="escah-ol-item"
            :class="'escah-ol-l' + c.level"
          >
            <a :href="'#' + c.id" @click="onClick" :class="{ active: activeId === c.id }" :title="c.fullText">{{ c.text }}</a>
            <ul v-if="c.children.length" class="escah-outline-list">
              <li
                v-for="g in c.children"
                :key="g.id"
                class="escah-ol-item"
                :class="'escah-ol-l' + g.level"
              >
                <a :href="'#' + g.id" @click="onClick" :class="{ active: activeId === g.id }" :title="g.fullText">{{ g.text }}</a>
              </li>
            </ul>
          </li>
        </ul>
      </li>
    </ul>
  </nav>
</template>
