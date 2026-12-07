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
  <div
    class="escah-lang-toggle"
    :class="{ 'is-ja': !isZh }"
    role="group"
    aria-label="语言切换"
    :title="switchTitle"
  >
    <!-- 顺序：左「中」右「日」（2026-12-08 用户要求）；当前语言一段亮、另一段暗 -->
    <span v-if="isZh" class="seg is-cur" title="当前语言：简体中文" aria-label="当前语言：简体中文" aria-current="true">中</span>
    <a v-else class="seg" :href="zhHref" title="切换到简体中文" aria-label="切换到简体中文">中</a>
    <span class="sep" aria-hidden="true"></span>
    <a v-if="isZh" class="seg" :href="jaHref" title="日本語に切り替え" aria-label="日本語に切り替え">日</a>
    <span v-else class="seg is-cur" title="現在の言語：日本語" aria-label="現在の言語：日本語" aria-current="true">日</span>
  </div>
</template>
