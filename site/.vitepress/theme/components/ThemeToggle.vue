<script setup lang="ts">
import { computed } from 'vue'
import { useData } from 'vitepress'

/**
 * 顶栏明暗切换按钮（2026-12-08）。
 *
 * 2026-12-08 定稿：与语言开关一样，做成 52×28 的左右对半分段按钮，
 * 当前模式那半区亮一档，不再用圆形滑块包住图标。全宽度使用，
 * VitePress 原生 VPSwitchAppearance 一律隐藏（其英文 title 也不再出现）。
 *
 * isDark 是 VitePress 的 useDark，赋值即同时写 html.dark 与
 * localStorage（vitepress-theme-appearance），偏好与原生开关共享。
 */
const { isDark, lang } = useData()
const isZh = computed(() => lang.value.startsWith('zh'))
const label = computed(() => {
  if (isDark.value) return isZh.value ? '切换到亮色模式' : 'ライトモードに切り替え'
  return isZh.value ? '切换到暗色模式' : 'ダークモードに切り替え'
})

function toggle() {
  isDark.value = !isDark.value
}
</script>

<template>
  <button
    type="button"
    class="escah-theme-toggle"
    :class="{ 'is-dark': isDark }"
    :title="label"
    :aria-label="label"
    :aria-pressed="isDark"
    @click="toggle"
  >
    <span class="half" :class="{ active: !isDark }" aria-hidden="true">
      <svg class="ico" viewBox="0 0 24 24">
        <circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="1.8" />
        <path
          d="M12 2.5v2.2M12 19.3v2.2M4.4 4.4l1.6 1.6M18 18l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.4 19.6l1.6-1.6M18 6l1.6-1.6"
          fill="none"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linecap="round"
        />
      </svg>
    </span>
    <span class="sep" aria-hidden="true"></span>
    <span class="half" :class="{ active: isDark }" aria-hidden="true">
      <svg class="ico" viewBox="0 0 24 24">
        <path
          d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"
          fill="none"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linejoin="round"
        />
      </svg>
    </span>
  </button>
</template>
