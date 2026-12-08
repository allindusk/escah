<script setup lang="ts">
import { computed } from 'vue'
import { useData } from 'vitepress'

/**
 * 顶栏中/日语言开关（2026-12-08）。
 *
 * 本站只有两种语言，原版「地球图标 → 下拉列表 → 点目标语言」两步操作太绕，
 * 这里改成双段开关：当前语言一段亮、另一段暗，点暗的那段直接切换。
 *
 * 用 <a> 而不是 <button>：保留链接语义，ctrl / 中键可以新开标签页；
 * langScroll.ts 也只监听 <a> 上的换语言点击。
 */
const { lang, page } = useData()

const isZh = computed(() => lang.value.startsWith('zh'))

const BASE = (import.meta.env.BASE_URL || '/').replace(/\/+$/, '')

/**
 * 当前页在另一种语言下的地址。
 * 与 VitePress 自带语言下拉的算法保持一致（见 theme-default/composables/langs）：
 * 取 page.relativePath 去掉语言目录后补 .html —— 直接拿 route.path 会得到
 * `/zh/characters/` 这种目录形式，跳转时多一次重定向，langScroll 也会因为
 * 前后 rest 不一致（`/characters/` vs `/characters.html`）而不记录阅读位置。
 *
 * ⚠️ 刻意**不拼接当前 #hash**（VitePress 自带语言菜单会拼）：用户可能是在别的章节
 * 点过目录后才滚到当前位置的，带上旧 hash 会让新页先跳到那个旧章节（观感就是
 * 「切语言跳回页首」），还会盖掉 langScroll.ts 的块级位置恢复；且 reload 会回到旧章节。
 * 阅读位置由 langScroll 按段落恢复，URL 里不需要章节锚点。
 */
function hrefFor(target: 'ja' | 'zh'): string {
  const currentLink = isZh.value ? '/zh/' : '/ja/'
  let rest = page.value.relativePath.slice(currentLink.length - 1)
  if (!rest.startsWith('/')) rest = '/' + rest
  rest = rest
    .replace(/(^|\/)index\.md$/, '$1')
    .replace(/\.md$/, '.html')
  return `${BASE}/${target}${rest}`
}

const jaHref = computed(() => hrefFor('ja'))
const zhHref = computed(() => hrefFor('zh'))
const switchTitle = computed(() =>
  isZh.value ? '切换到日本語' : '切换到简体中文',
)
</script>

<template>
  <!-- 整个开关是一个链接：点任意一半（包括当前高亮的那半）都切到另一种语言，
       和明暗开关「点哪半都切换」的体验保持一致；href 始终是目标语言页 -->
  <a
    class="escah-lang-toggle"
    :class="{ 'is-ja': !isZh }"
    :href="isZh ? jaHref : zhHref"
    :title="switchTitle"
    :aria-label="switchTitle"
  >
    <span lang="zh-CN" class="seg seg-zh" :class="{ 'is-cur': isZh }" :aria-current="isZh ? 'true' : undefined">中</span>
    <span class="sep" aria-hidden="true"></span>
    <span lang="zh-CN" class="seg seg-ja" :class="{ 'is-cur': !isZh }" :aria-current="!isZh ? 'true' : undefined">日</span>
  </a>
</template>
