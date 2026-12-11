<script setup lang="ts">
import { computed } from 'vue'
import { useData, withBase } from 'vitepress'
import eventsData from '../.gen-data/latest-events.json'

interface EventItem {
  name: string
  title?: string
  zhName?: string
  slug?: string
  icon?: string
  period?: string
  periodZh?: string
}

// 数据由 sync-site 生成（pipeline/escah_pipeline/sitegen.py::_latest_events_data），
// 只取 イベント一覧 的「開催中イベント」区块 —— 当期活动一换，首页自动跟随，
// 前端不写死名单，也不需要人工维护「哪期是当期」。
const { lang } = useData()
const isZh = computed(() => lang.value.startsWith('zh'))
const label = computed(() => (isZh.value ? '最新收录活动' : '開催中のイベント'))

const items = computed<EventItem[]>(() => {
  const raw = (eventsData as { items?: EventItem[] }).items || []
  return raw.filter((it) => it && (it.name || it.title))
})

// 中文站：主名用译名、副名用日文展示名；日文站只显示日文名。
function primaryName(it: EventItem): string {
  return isZh.value ? it.zhName || it.title || it.name : it.title || it.name
}

function secondaryName(it: EventItem): string {
  if (!isZh.value) return ''
  const ja = it.title || it.name
  return ja && ja !== primaryName(it) ? ja : ''
}

function periodText(it: EventItem): string {
  return isZh.value ? it.periodZh || it.period || '' : it.period || ''
}

function bannerSrc(it: EventItem): string {
  return it.icon ? withBase(`/${it.icon}`) : ''
}

function pageHref(it: EventItem): string {
  // 未登记的当期活动（例如 CI 还没抓到）不给链接，避免 404
  return it.slug ? withBase(`/${it.slug}.html`) : ''
}
</script>

<template>
  <nav v-if="items.length" class="latest-events" :aria-label="label">
    <a
      v-for="it in items"
      :key="it.name"
      class="latest-event-card"
      :href="pageHref(it) || undefined"
      :aria-disabled="pageHref(it) ? undefined : 'true'"
    >
      <span class="latest-event-banner">
        <img
          v-if="it.icon"
          :src="bannerSrc(it)"
          :alt="primaryName(it)"
          loading="lazy"
          decoding="async"
          width="264"
          height="148"
        />
        <span v-else class="latest-event-fallback">{{ primaryName(it).slice(0, 2) }}</span>
      </span>
      <span class="latest-event-meta">
        <span class="latest-event-name">{{ primaryName(it) }}</span>
        <span v-if="secondaryName(it)" class="latest-event-ja">{{ secondaryName(it) }}</span>
        <time v-if="periodText(it)" class="latest-event-period">{{ periodText(it) }}</time>
      </span>
    </a>
  </nav>
</template>
