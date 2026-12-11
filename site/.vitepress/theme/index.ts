import DefaultTheme from 'vitepress/theme'
import type { Theme } from 'vitepress'
import Layout from './Layout.vue'
import CharHoverModal from './components/CharHoverModal.vue'
import MetaBar from './components/MetaBar.vue'
import UpdatesLog from './components/UpdatesLog.vue'
import UpdateRecord from './components/UpdateRecord.vue'
import RecentUpdates from './components/RecentUpdates.vue'
import MirrorChangelog from './components/MirrorChangelog.vue'
import CategoryCards from './components/CategoryCards.vue'
import LatestSSR from './components/LatestSSR.vue'
import LatestEvents from './components/LatestEvents.vue'
import HomeLatest from './components/HomeLatest.vue'
import MirrorContent from './components/MirrorContent.vue'
import './custom.css'
import './mobile.css' // 移动端专项布局（≤959px，全部在媒体查询内，桌面零影响）
import { initSafeArea } from './safeArea' // 底部安全区统一量成 px，供左右两个悬浮按钮共用

export default {
  extends: DefaultTheme,
  Layout,
  enhanceApp({ app }) {
    initSafeArea()
    app.component('CharHoverModal', CharHoverModal)
    app.component('MetaBar', MetaBar)
    app.component('UpdatesLog', UpdatesLog)
    app.component('UpdateRecord', UpdateRecord)
    app.component('RecentUpdates', RecentUpdates)
    app.component('MirrorChangelog', MirrorChangelog)
    app.component('CategoryCards', CategoryCards)
    app.component('LatestSSR', LatestSSR)
    app.component('LatestEvents', LatestEvents)
    app.component('HomeLatest', HomeLatest)
    app.component('MirrorContent', MirrorContent)
  },
} satisfies Theme
