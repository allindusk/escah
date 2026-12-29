<script setup lang="ts">
import { computed } from 'vue'
import { useData, withBase } from 'vitepress'

interface EventItem {
  kind?: string
  name: string
  title?: string
  zhName?: string
  jaName?: string
  zhNote?: string
  jaNote?: string
  zhNote2?: string
  jaNote2?: string
  zhCta?: string
  jaCta?: string
  href?: string
  slug?: string
  icon?: string
  period?: string
  periodZh?: string
}

// 数据由 sync-site 生成（pipeline/escah_pipeline/sitegen.py::_latest_events_data）：
// - 当期活动只取 イベント一覧 的「開催中イベント」区块 —— 活动一换，首页自动跟随；
// - kind=external 的是固定的「序列号＆外部活动」卡片：不是本站镜像页，新窗口打开。
const { lang, page } = useData()
const isZh = computed(() => lang.value.startsWith('zh'))
const label = computed(() => (isZh.value ? '最新收录活动' : '開催中のイベント'))

const eventsData = computed<{ items?: EventItem[] }>(
  () => ((page.value as any)?.escahData?.latestEvents || {}) as { items?: EventItem[] },
)
const items = computed<EventItem[]>(() => {
  const raw = eventsData.value.items || []
  return raw.filter((it) => it && (it.name || it.title))
})

function isExternal(it: EventItem): boolean {
  return it.kind === 'external'
}

// 中文站：主名用译名、副名用日文展示名；日文站只显示日文名。
function primaryName(it: EventItem): string {
  if (isExternal(it)) return isZh.value ? it.zhName || it.name : it.jaName || it.title || it.name
  return isZh.value ? it.zhName || it.title || it.name : it.title || it.name
}

function secondaryName(it: EventItem): string {
  if (!isZh.value || isExternal(it)) return ''
  const ja = it.title || it.name
  return ja && ja !== primaryName(it) ? ja : ''
}

// 活动卡第三行是举办期间；外部卡单独排（说明 + 前往频道）。
function periodText(it: EventItem): string {
  if (isExternal(it)) return ''
  return isZh.value ? it.periodZh || it.period || '' : it.period || ''
}

function noteText(it: EventItem): string {
  return isZh.value ? it.zhNote || '' : it.jaNote || ''
}

function note2Text(it: EventItem): string {
  return isZh.value ? it.zhNote2 || '' : it.jaNote2 || ''
}

// 外部情报卡的说明合成一行：维护方式 + 收录范围，避免在小卡里堆成四段
function descText(it: EventItem): string {
  return [noteText(it), note2Text(it)].filter(Boolean).join(' · ')
}

function ctaText(it: EventItem): string {
  return isZh.value ? it.zhCta || '' : it.jaCta || ''
}

function bannerSrc(it: EventItem): string {
  return it.icon ? withBase(`/${it.icon}`) : ''
}

function pageHref(it: EventItem): string {
  // 未登记的当期活动（例如 CI 还没抓到）不给链接，避免 404
  // 站点是 /ja/ 与 /zh/ 双语言子树，链接必须带上当前语言前缀
  if (isExternal(it)) return it.href || ''
  if (!it.slug) return ''
  const prefix = isZh.value ? '/zh/' : '/ja/'
  return withBase(`${prefix}${it.slug}.html`)
}
</script>

<template>
  <nav v-if="items.length" class="latest-events" :aria-label="label">
    <a
      v-for="it in items"
      :key="it.name"
      class="latest-event-card"
      :class="{ 'latest-event-card--external': isExternal(it) }"
      :href="pageHref(it) || undefined"
      :target="isExternal(it) && pageHref(it) ? '_blank' : undefined"
      :rel="isExternal(it) && pageHref(it) ? 'noopener noreferrer' : undefined"
      :aria-disabled="pageHref(it) ? undefined : 'true'"
    >
      <!-- 活动卡：banner + 名称 + 日文名 + 期间 -->
      <template v-if="!isExternal(it)">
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
        <span class="latest-event-go" aria-hidden="true">›</span>
      </template>

      <!-- 外部卡：同一条横向卡但没有 banner，内部排「胶囊 + 名称 / 一行说明」，
           右端换成外链 CTA（不是本站页面，所以不用箭头） -->
      <template v-else>
        <span class="latest-event-meta latest-event-meta--external">
          <span class="latest-event-head">
            <span class="latest-event-kicker">{{ isZh ? '自维护情报' : '自主更新' }}</span>
            <span class="latest-event-name">{{ primaryName(it) }}</span>
          </span>
          <span v-if="descText(it)" class="latest-event-desc">{{ descText(it) }}</span>
        </span>
        <span class="latest-event-go latest-event-go--external">{{ ctaText(it) }}</span>
      </template>
    </a>
  </nav>
</template>
