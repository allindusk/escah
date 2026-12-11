<script setup lang="ts">
import { computed } from 'vue'
import { useData } from 'vitepress'
import LatestSSR from './LatestSSR.vue'
import LatestEvents from './LatestEvents.vue'

// 首页首屏的「最新收录」双栏：左边新 SSR，右边当期活动 + 序列号情报。
// 两栏并排是为了让两块内容都落在第一屏（原来上下排列要滚一屏才看得到活动）。
const { lang } = useData()
const isZh = computed(() => lang.value.startsWith('zh'))
const ssrTitle = computed(() => (isZh.value ? '最新收录 SSR' : '新着SSR'))
const evTitle = computed(() => (isZh.value ? '最新收录活动' : '開催中のイベント'))
</script>

<template>
  <div class="home-latest">
    <section class="home-latest-col">
      <h2 class="home-latest-title">{{ ssrTitle }}</h2>
      <LatestSSR />
    </section>
    <section class="home-latest-col">
      <h2 class="home-latest-title">{{ evTitle }}</h2>
      <LatestEvents />
    </section>
  </div>
</template>
