/**
 * 站内换页加载提示的共享状态。
 * RouteLoading.vue 负责渲染；普通站内路由跳转走 350ms 延迟（避免快跳闪一下），
 * 发版后的整页换新由 buildFreshness.ts 以 immediate + versionUpdate 模式立即提示版本变化。
 */
import { ref } from 'vue'

export const routeLoadingVisible = ref(false)
export const routeLoadingSlow = ref(false)
export const routeLoadingVersionUpdate = ref(false)

let showTimer: number | undefined
let slowTimer: number | undefined
let guardTimer: number | undefined

export function clearRouteLoadingTimers(): void {
  if (showTimer !== undefined) window.clearTimeout(showTimer)
  if (slowTimer !== undefined) window.clearTimeout(slowTimer)
  if (guardTimer !== undefined) window.clearTimeout(guardTimer)
  showTimer = slowTimer = guardTimer = undefined
}

export function stopRouteLoading(): void {
  clearRouteLoadingTimers()
  routeLoadingVisible.value = false
  routeLoadingSlow.value = false
  routeLoadingVersionUpdate.value = false
}

export function startRouteLoading(
  options: { immediate?: boolean; versionUpdate?: boolean } = {},
): void {
  clearRouteLoadingTimers()
  routeLoadingVisible.value = !!options.immediate
  routeLoadingSlow.value = false
  routeLoadingVersionUpdate.value = !!options.versionUpdate
  if (!options.immediate) {
    showTimer = window.setTimeout(() => {
      routeLoadingVisible.value = true
    }, 350)
  }
  slowTimer = window.setTimeout(() => {
    routeLoadingSlow.value = true
  }, 5000)
  guardTimer = window.setTimeout(stopRouteLoading, 15000)
}