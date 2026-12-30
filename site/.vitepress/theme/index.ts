import DefaultTheme from 'vitepress/theme'
import type { Theme } from 'vitepress'
import Layout from './Layout.vue'
import CharHoverModal from './components/CharHoverModal.vue'
import MetaBar from './components/MetaBar.vue'
import UpdateRecord from './components/UpdateRecord.vue'
import CharHonTable from './components/CharHonTable.vue'
import CharHonMindmap from './components/CharHonMindmap.vue'
import MirrorChangelog from './components/MirrorChangelog.vue'
import CategoryCards from './components/CategoryCards.vue'
import LatestSSR from './components/LatestSSR.vue'
import LatestEvents from './components/LatestEvents.vue'
import HomeLatest from './components/HomeLatest.vue'
import MirrorContent from './components/MirrorContent.vue'
import './custom.css'
import './mobile.css' // 移动端专项布局（≤959px，全部在媒体查询内，桌面零影响）
import { initSafeArea } from './safeArea' // 底部安全区统一量成 px，供左右两个悬浮按钮共用
import { initBuildFreshness } from './buildFreshness' // 发版后普通刷新/回到旧标签页自动换新

// iOS / iPadOS 判定：iOS 上所有浏览器（Safari/Chrome/Firefox/Edge）都是 WebKit，
// 聚焦小于 16px 的输入框会触发整页自动放大。给 <html> 打标，供 mobile.css 仅对 iOS
// 抬高表单字号；其他浏览器（含窄窗口下的桌面端）保持与表格一致的 14px。
function isIOS(): boolean {
  if (typeof navigator === 'undefined') return false
  const ua = navigator.userAgent || ''
  if (/iP(?:hone|ad|od)/.test(ua)) return true
  // iPadOS 13+ 默认请求桌面 UA（Macintosh + 触屏）
  return /Macintosh/.test(ua) && (navigator.maxTouchPoints || 0) > 1
}

function markIOSClass(): void {
  if (typeof document === 'undefined') return
  document.documentElement.classList.toggle('escah-ios', isIOS())
}

export default {
  extends: DefaultTheme,
  Layout,
  enhanceApp({ app }) {
    markIOSClass()
    initSafeArea()
    if (typeof window !== 'undefined') initBuildFreshness()
    app.component('CharHoverModal', CharHoverModal)
    app.component('MetaBar', MetaBar)
    app.component('UpdateRecord', UpdateRecord)
    app.component('CharHonTable', CharHonTable)
    app.component('CharHonMindmap', CharHonMindmap)
    app.component('MirrorChangelog', MirrorChangelog)
    app.component('CategoryCards', CategoryCards)
    app.component('LatestSSR', LatestSSR)
    app.component('LatestEvents', LatestEvents)
    app.component('HomeLatest', HomeLatest)
    app.component('MirrorContent', MirrorContent)
  },
} satisfies Theme
