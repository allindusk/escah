<script setup lang="ts">
import { computed } from 'vue'
import { useData } from 'vitepress'

/**
 * 移动端的明暗切换按钮（2026-12-08）。
 *
 * VitePress 自带的明暗开关只在 ≥1280px 显示在顶栏，手机/平板都被收进
 * 汉堡菜单或「extra」下拉里，要多点两下。这里做一个同款开关直接放进
 * 标题栏（≤1279px 才显示，桌面继续用原生的那个，避免出现两个）。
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
    :title="label"
    :aria-label="label"
    :aria-pressed="isDark"
    @click="toggle"
  >
    <svg v-if="isDark" class="ico" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linejoin="round"
      />
    </svg>
    <svg v-else class="ico" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="1.8" />
      <path
        d="M12 2.5v2.2M12 19.3v2.2M4.4 4.4l1.6 1.6M18 18l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.4 19.6l1.6-1.6M18 6l1.6-1.6"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linecap="round"
      />
    </svg>
  </button>
</template>
