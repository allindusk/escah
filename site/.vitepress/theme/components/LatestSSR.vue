<script setup lang="ts">
import { computed } from 'vue'
import { useData, withBase } from 'vitepress'

interface LatestItem {
  name: string
  zhName?: string
  icon?: string
  date?: string
}

// 数据由 sync-site 生成（pipeline/escah_pipeline/sitegen.py::_latest_ssr_data），
// 每次构建按实装日重算，新角色入库后首页自动跟随，前端不写死名单。
// 首页只展示最近 3 个（2026-12-12 用户要求：5 个摊在正文里每格太窄，名字会被劈成两三行）。
const { lang, page } = useData()
const isZh = computed(() => lang.value.startsWith('zh'))
const label = computed(() => (isZh.value ? '最新收录 SSR' : '新着SSR'))
const latestData = computed<{ items?: LatestItem[] }>(
  () => ((page.value as any)?.escahData?.latestSSR || {}) as { items?: LatestItem[] },
)
const items = computed<LatestItem[]>(() => {
  const raw = latestData.value.items || []
  return raw.filter((it) => it && it.name).slice(0, 3)
})

function avatarSrc(icon?: string): string {
  return icon ? withBase(`/${icon}`) : ''
}

// 中文站：主名用译名、副名用日文本名；日文站只显示日文名。
function primaryName(it: LatestItem): string {
  return isZh.value && it.zhName ? it.zhName : it.name
}

function secondaryName(it: LatestItem): string {
  if (!isZh.value || !it.zhName || it.zhName === it.name) return ''
  return it.name
}

// 卡片不再挂 href：VitePress 的路由拦截在 window 捕获阶段执行，会先于我们的
// click 委托跳转。与正文角色名一致，点击只负责打开固定浮窗（浮窗里有「完整页面」）。
// 键盘用户按 Enter / 空格时手动派发 click，复用同一套委托。
function activateCard(e: KeyboardEvent): void {
  if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return
  e.preventDefault()
  // 卡片本身不再挂 data-char（避免整张卡片都触发浮窗），键盘触发点到头像/名字上
  const trigger = (e.currentTarget as HTMLElement).querySelector<HTMLElement>('[data-char]')
  trigger?.click()
}
</script>

<template>
  <nav v-if="items.length" class="latest-ssr" :aria-label="label">
    <!-- 只有头像与名字挂 data-char（由全局委托负责悬停预览与点击固定浮窗），
         卡片空白/日期区域不再触发浮窗 -->
    <div
      v-for="it in items"
      :key="it.name"
      class="latest-ssr-card"
      role="button"
      tabindex="0"
      @keydown="activateCard"
    >
      <span class="latest-ssr-avatar" :data-char="it.name">
        <img
          v-if="it.icon"
          :src="avatarSrc(it.icon)"
          :alt="it.name"
          loading="lazy"
          decoding="async"
          width="100"
          height="100"
        />
        <span v-else class="latest-ssr-fallback">{{ it.name.slice(0, 1) }}</span>
      </span>
      <span class="latest-ssr-names">
        <span class="latest-ssr-name" :data-char="it.name">{{ primaryName(it) }}</span>
        <span v-if="secondaryName(it)" class="latest-ssr-ja" :data-char="it.name">{{ secondaryName(it) }}</span>
        <time v-if="it.date" class="latest-ssr-date" :datetime="it.date">{{ it.date }}</time>
      </span>
    </div>
  </nav>
</template>
