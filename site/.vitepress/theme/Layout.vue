<script setup lang="ts">
import DefaultTheme from 'vitepress/theme'
import { useData, useRoute } from 'vitepress'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import CharHoverModal from './components/CharHoverModal.vue'
import DocOutline from './components/DocOutline.vue'
import MetaBar from './components/MetaBar.vue'
import MobileToc from './components/MobileToc.vue'
import RouteLoading from './components/RouteLoading.vue'
import ScrollButtons from './components/ScrollButtons.vue'
import SiteAccessSwitch from './components/SiteAccessSwitch.vue'
import LangToggle from './components/LangToggle.vue'
import ThemeToggle from './components/ThemeToggle.vue'
// 搜索功能已禁用（性能开销）
// import SearchLoading from './components/SearchLoading.vue'
// import VPNavBarSearch from './components/VPNavBarSearch.vue'
import { useI18n } from './i18n'
import { uiPrefs, applyUiClasses } from './uiPrefs'
import { initMobileUX, refreshMobileUX } from './mobileUX'
import { initAnimMedia, refreshAnimMedia, playAnimImage } from './animMedia'
import { initImgNatural, refreshImgNatural } from './imgNatural'
import { initLangScroll, restoreLangScroll } from './langScroll'
import { initOverlayScrollbars, refreshOverlayScrollbars } from './overlayScrollbar'
import { isAvatarLazyPending } from './lazyAvatars'

const { Layout } = DefaultTheme
const { t } = useI18n()
const { lang, theme } = useData()
const route = useRoute()

// 图片灯箱（镜像内容图片点击放大）
const lbSrc = ref('')
// 防误选：快速连点图片时浏览器会进入原生选区（整张图被蓝底选中），
// 选中状态下再点图片会被当成拖拽图片，click 不触发，灯箱关不掉、选区也消不掉。
// 这里统一：图片/灯箱内不允许起选区和拖拽，双击图片阻止默认选词/选图，开关灯箱时清空选区。
function clearSelection() {
  const sel = window.getSelection?.()
  if (sel && sel.rangeCount) sel.removeAllRanges()
}
function isImagePreviewTarget(target: EventTarget | null) {
  const el = target as Element | null
  return !!el?.closest?.('.mirror-content img, .escah-tbl-fs img, .lightbox-mask')
}
function onDocSelectStart(e: Event) {
  if (isImagePreviewTarget(e.target)) e.preventDefault()
}
function onDocDragStart(e: Event) {
  if (isImagePreviewTarget(e.target)) e.preventDefault()
}
function onDocDblClick(e: MouseEvent) {
  if (isImagePreviewTarget(e.target)) {
    e.preventDefault()
    clearSelection()
  }
}
function onDocMouseDown(e: MouseEvent) {
  if (e.button !== 0) return
  const el = e.target as Element | null
  const img = el?.closest?.('.mirror-content img, .escah-tbl-fs img') as HTMLImageElement | null
  // 角色头像（data-char）由 CharHoverModal 接管，不拦；其余正文图片/灯箱按下时
  // 阻止浏览器起选区、拖拽图片的默认行为（click 事件照常触发）。
  if ((img && !img.closest('[data-char]')) || el?.closest?.('.lightbox-mask')) {
    e.preventDefault()
  }
}
function closeLightbox() {
  lbSrc.value = ''
  clearSelection()
}
function onDocClick(e: MouseEvent) {
  // 表格「全屏」是把表格克隆到 body 下的 .escah-tbl-fs 里，不在 .mirror-content 内，
  // 也要能点开动图/灯箱。
  const img = (e.target as HTMLElement).closest?.('.mirror-content img, .escah-tbl-fs img') as HTMLImageElement | null
  if (!img) return
  // 受控懒加载占位中的头像（尚未排队完成）：不打开 1×1 占位图灯箱
  if (isAvatarLazyPending(img)) return
  // 角色头像由 MirrorContent 的点击固定逻辑接管（pin 浮窗），不能也触发灯箱放大，
  // 否则会同时弹出浮窗 + 放大头像 + 玻璃遮罩。头像 img 自身通常不带 data-char，
  // 而是包在带 data-char 的 span/祖先元素内，故用 closest 向上查找。
  if (img.closest('[data-char]')) return
  // 指向角色页的图片（支援者/NPC 的头像自 2026-10-20 起不挂 data-char、不弹角色浮窗，
  // 点击是直接跳转角色页）：不能再叠一层灯箱放大，否则「跳页 + 图片遮罩」同时发生。
  // 只拦角色页链接，其它链接内的图片（如 raid/装备页横幅）维持原行为。
  if (img.closest('a[href*="characters/"]')) return
  // 动图默认只显示首帧海报（省流量，见 animMedia.ts）：触屏设备上第一下点按 = 播放动画，
  // 动图之后再点才进灯箱放大；鼠标设备进视口已自动播放，行为不变。
  if (img.dataset.animSrc && img.dataset.animPlaying !== '1' && !img.closest('a')) {
    if (playAnimImage(img)) return
  }
  // 灯箱放大用原图：动图取其原动图，srcset 图取 src（=原尺寸）
  clearSelection()
  lbSrc.value = img.dataset.animSrc || img.src
}

// Shift + 滚轮：在横向可滚动容器（表格/全屏）内横向滚动
function onShiftWheel(e: WheelEvent) {
  if (!e.shiftKey) return
  const target = e.target as HTMLElement
  const sc = target.closest('.table-scroll, .escah-tbl-fs-scroll') as HTMLElement | null
  if (!sc) return
  if (sc.scrollWidth <= sc.clientWidth + 1) return
  // 浏览器在 shift+滚轮时，不同设备把位移放进不同字段：
  // 多数鼠标滚轮 → deltaY；部分鼠标/触控板横向滚轮 → deltaX。
  // 只取绝对值较大的那个，避免「只读了 0 而提前 return」导致无法横滚。
  const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY
  if (d === 0) return
  e.preventDefault()
  sc.scrollLeft += d
}

onMounted(() => {
  document.addEventListener('click', onDocClick)
  document.addEventListener('click', onAppearanceClick)
  document.addEventListener('mousedown', onDocMouseDown)
  document.addEventListener('selectstart', onDocSelectStart)
  document.addEventListener('dragstart', onDocDragStart)
  document.addEventListener('dblclick', onDocDblClick)
  window.addEventListener('wheel', onShiftWheel, { passive: false })
  window.addEventListener('resize', stabilizeQQNav)
  window.addEventListener('resize', refreshOverlayScrollbars)
  window.addEventListener('orientationchange', stabilizeQQNav)
  applyUiClasses()
  stabilizeQQNav()
  // 移动端增强：表格横滑提示 + 页内目录折叠（≤767px 才生效）
  initMobileUX()
  // 动图海报优先：鼠标设备进视口自动播放，触屏点按才播
  initAnimMedia()
  // 正文图片不放大超过原图（避免 width 属性大于实际像素时被拉糊）
  initImgNatural()
  // 语言切换后回到「同一处内容」（中/日页结构同源，按标题序号对齐，见 langScroll.ts）
  initLangScroll()
  // 侧栏 / 目录的悬停淡入滚动条（原生滚动条无法做过渡，见 overlayScrollbar.ts）
  initOverlayScrollbars()
  // v-html 正文可能晚于 Layout 挂载落地，下一拍再扫一次
  nextTick(() => {
    refreshAnimMedia()
    refreshImgNatural()
    stabilizeQQNav()
    localizeThemeSwitch()
    pinTitleLang()
    // 版本更新触发整页刷新后，新文档首次挂载同样要还原阅读位置与折叠状态
    restoreLangScroll(route.path)
    // SPA 切页后 aside / 目录是新建的 DOM，需要重新挂滑块
    initOverlayScrollbars()
    syncSidebarRoute()
  })
  window.setTimeout(() => { localizeThemeSwitch(); pinTitleLang(); initOverlayScrollbars(); syncSidebarRoute() }, 300)
  // 主题切换后 VitePress 会重写 title；观察 html.dark 变化再改回中日文
  themeSwitchObserver = new MutationObserver(() => localizeThemeSwitch())
  themeSwitchObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
})
onUnmounted(() => {
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('click', onAppearanceClick)
  document.removeEventListener('mousedown', onDocMouseDown)
  document.removeEventListener('selectstart', onDocSelectStart)
  document.removeEventListener('dragstart', onDocDragStart)
  document.removeEventListener('dblclick', onDocDblClick)
  themeSwitchObserver?.disconnect()
  window.removeEventListener('wheel', onShiftWheel)
  window.removeEventListener('resize', stabilizeQQNav)
  window.removeEventListener('resize', refreshOverlayScrollbars)
  window.removeEventListener('orientationchange', stabilizeQQNav)
})

// 路由切换后重跑移动端增强（新页面的目录与表格需要重新判定）
watch(
  () => route.path,
  (path) =>
    nextTick(() => {
      refreshMobileUX()
      refreshAnimMedia()
      refreshImgNatural()
      stabilizeQQNav()
      // 语言切换（同 slug 换 /zh ↔ /ja）后恢复阅读位置；普通跳转不受影响
      restoreLangScroll(path)
      localizeThemeSwitch()
      pinTitleLang()
      syncSidebarRoute()
      window.setTimeout(syncSidebarRoute, 120)
    }),
)

const homeHref = () => {
  const base = (import.meta.env.BASE_URL || '/').replace(/\/+$/, '')
  return `${base}/${lang.value.startsWith('zh') ? 'zh' : 'ja'}/`
}

// 侧栏「SSR | SR | R」这种合并项（text 里是裸 <a>，没有 VitePress 的 link 字段）
// 不会被 VitePress 识别为当前页：直接打开 list-ssr/sr/r 时既没有选中样式，
// 父分组也不会自动展开（各顶层分组默认 collapsed:true）。
// 这里在路由变化后手动：
//   · 给侧栏内指向当前路径的裸链接加 .escah-sb-cur 高亮；
//   · 展开其所在的折叠分组；
//   · 角色详情页没有对应侧栏项，也展开「角色」分组便于定位。
const BASE_PREFIX = (import.meta.env.BASE_URL || '/').replace(/\/+$/, '')
function normSidePath(p: string): string {
  let s = p || ''
  try {
    s = decodeURIComponent(s)
  } catch {
    /* keep raw */
  }
  if (BASE_PREFIX && s.startsWith(BASE_PREFIX)) s = s.slice(BASE_PREFIX.length)
  return s.replace(/\/+$/, '')
}

function syncSidebarRoute() {
  const sb = document.querySelector<HTMLElement>('.VPSidebar')
  if (!sb) return
  const cur = normSidePath(location.pathname)
  sb.querySelectorAll<HTMLAnchorElement>('.VPSidebarItem .text a.escah-sb-cur').forEach((a) => {
    a.classList.remove('escah-sb-cur')
    a.removeAttribute('aria-current')
  })
  const nativeActive = sb.querySelector('.VPSidebarItem.is-active')
  let anchor: HTMLAnchorElement | null = null
  if (!nativeActive) {
    const anchors = Array.from(sb.querySelectorAll<HTMLAnchorElement>('.VPSidebarItem .text a[href]'))
    for (const a of anchors) {
      if (normSidePath(a.getAttribute('href') || '') === cur) {
        anchor = a
        break
      }
    }
  }
  if (anchor) {
    anchor.classList.add('escah-sb-cur')
    anchor.setAttribute('aria-current', 'page')
  }
  let targetItem = anchor ? (anchor.closest('.VPSidebarItem') as HTMLElement | null) : null
  if (!targetItem && /^\/(?:ja|zh)\/characters\/[^/]+$/.test(cur)) {
    const listLink = Array.from(
      sb.querySelectorAll<HTMLAnchorElement>('.VPSidebarItem a.link'),
    ).find((a) => /^\/(?:ja|zh)\/characters\.html$/.test(normSidePath(a.getAttribute('href') || '')))
    targetItem = (listLink?.closest('.VPSidebarItem') as HTMLElement | null) || null
  }
  if (targetItem) {
    let p = targetItem.parentElement?.closest(
      '.VPSidebarItem.collapsible.collapsed',
    ) as HTMLElement | null
    while (p) {
      const toggler = p.querySelector<HTMLElement>(':scope > .item')
      if (toggler) toggler.click()
      p = p.parentElement?.closest('.VPSidebarItem.collapsible.collapsed') as HTMLElement | null
    }
  }
}

// GitHub 仓库地址（取自 themeConfig.socialLinks，交给 SiteAccessSwitch
// 渲染在版本号左侧；原版顶栏的图标位置让给语言开关）
const ghLink = computed(
  () => theme.value.socialLinks?.find((l) => l.icon === 'github')?.link || '',
)

// VitePress 原生明暗开关的 title 默认是英文（Switch to light/dark theme）。
// config.ts 里已配中文/日文，但 dev 下改 config 不一定即时热更；这里在 DOM
// 层兜底，并在主题/语言切换后同步，保证鼠标悬停与无障碍名称都是当前语言。
function localizeThemeSwitch() {
  const btn = document.querySelector<HTMLElement>('.VPSwitchAppearance')
  if (!btn) return
  const zh = lang.value.startsWith('zh')
  const dark = document.documentElement.classList.contains('dark')
  const label = dark
    ? (zh ? '切换到浅色模式' : 'ライトモードに切り替え')
    : (zh ? '切换到深色模式' : 'ダークモードに切り替え')
  if (btn.title !== label) btn.title = label
  if (btn.getAttribute('aria-label') !== label) btn.setAttribute('aria-label', label)
}

function onAppearanceClick(e: MouseEvent) {
  const target = e.target as HTMLElement | null
  if (!target?.closest?.('.VPSwitchAppearance')) return
  window.setTimeout(localizeThemeSwitch, 0)
  window.setTimeout(localizeThemeSwitch, 150)
}

let themeSwitchObserver: MutationObserver | null = null

/* 站名按语言切换：中文页「超昂大战 Wiki」/ 日文页「超昂大戦 Wiki」
   （与首页 <h1> 一致，2026-12-12 用户要求）。
   同时给元素本身标 lang：Android Edge 在 ja 页会按文档 lang 把这段字换成日文字体，
   即使 CSS font-family 写了中文字体栈也可能落到系统日文字体，标对应语言才能真正锁住。 */
function pinTitleLang() {
  const zh = lang.value.startsWith('zh')
  const label = zh ? '超昂大战 Wiki' : '超昂大戦 Wiki'
  const tag = zh ? 'zh-CN' : 'ja-JP'
  document.querySelectorAll<HTMLElement>('.VPNavBarTitle .title').forEach((el) => {
    el.setAttribute('lang', tag)
    el.querySelectorAll('span').forEach((s) => s.setAttribute('lang', tag))
    const target = el.querySelector('span') ?? el
    if ((target.textContent || '').trim() !== label) target.textContent = label
  })
}

// 移动端左下角「全站页面」入口（2026-11-26）：
// 原来这条入口是 VPLocalNav 整行（「≡ 全站页面」+「返回顶部」），占 68px 高的文档流；
// 现已用 CSS 隐藏整条，把菜单按钮的能力挪到左下角悬浮按钮上 —— VPLocalNav 内部的
// button.menu 仍在 DOM 里（VitePress 用它 emit open-menu 打开侧栏抽屉），点一下即可。
const siteMenuLabel = computed(() => (lang.value.startsWith('zh') ? '全站页面' : 'ページ一覧'))
// 按钮文字（44×44 竖排：图标在上、文字在下，与右侧「目录」按钮同款）
const siteMenuShort = computed(() => (lang.value.startsWith('zh') ? '页面' : 'ページ'))
function openSiteMenu() {
  const btn = document.querySelector<HTMLButtonElement>('.VPLocalNav button.menu')
  if (btn) {
    btn.click()
    return
  }
  // 兜底：没有侧栏的页面（如 404）直接回首页
  window.location.href = homeHref()
}

// 手机 QQ 顶栏二次校正（2026-11-26）：
// 首屏 NAV_BOOT 已把顶栏变量写成纯 px，这里再给元素本身写一遍内联 px。
// 这样即使某些 X5 版本连 :root 上的自定义属性都解析不了，顶栏也不会被内容撑高、
// logo 也不会退回原图尺寸越界。只在 QQ UA 下运行，桌面/其他浏览器零影响。
function stabilizeQQNav() {
  if (!/(MQQBrowser|QQBrowser)/i.test(navigator.userAgent || '')) return
  const root = document.documentElement
  root.classList.add('escah-qq-nav')
  const vars = root.style
  vars.setProperty('--escah-safe-top', '0px')
  vars.setProperty('--escah-safe-bottom', '0px')
  vars.setProperty('--vp-nav-height', '56px')
  vars.setProperty('--vp-nav-logo-height', '32px')
  vars.setProperty('--escah-localnav-h', '0px')

  const nav = document.querySelector<HTMLElement>('.VPNavBar')
  if (nav) {
    nav.style.height = '56px'
    nav.style.minHeight = '56px'
    nav.style.paddingTop = '0px'
  }
  const container = document.querySelector<HTMLElement>('.VPNavBar .wrapper > .container')
  if (container) {
    container.style.height = '56px'
    container.style.minHeight = '56px'
  }
  document.querySelectorAll<HTMLElement>('.VPNavBar .title, .VPNavBar .content-body').forEach((el) => {
    el.style.height = '56px'
    el.style.minHeight = '56px'
  })
  document.querySelectorAll<HTMLImageElement>('.VPNavBarTitle .logo, .VPNavBar .logo').forEach((img) => {
    img.style.width = '32px'
    img.style.height = '32px'
    img.style.maxWidth = '32px'
    img.style.maxHeight = '32px'
  })
}
</script>

<template>
  <Layout>
    <template #nav-bar-content-before>
      <!-- 搜索功能已禁用 <VPNavBarSearch /> -->
    </template>
    <template #nav-bar-content-after>
      <!-- 仿 GF2 本地 Wiki 顶栏：只保留语言 / 明暗两个开关并右对齐；
           导航链接（首页/官方帮助中心/角色一览/原WiKi站点）由 config.ts 的 nav 渲染在左侧；
           「标准宽度」「收起侧栏」「收起目录」「切换站点/GitHub/版本号」已从顶栏移除，
           分别改为：固定正文宽度、点击左右栏标题收起/展开、切换站点/GitHub/版本号进页脚。 -->
      <!-- 两个开关包在一组里，组件之间用竖线分隔：|语言|明暗| -->
      <div class="escah-header-switches">
        <LangToggle />
        <span class="switch-sep" aria-hidden="true"></span>
        <ThemeToggle />
      </div>
    </template>
    <template #layout-bottom>
      <!-- 切换站点（GH/CF Pages）、GitHub 仓库图标、前端版本号统一放到页脚 -->
      <footer class="escah-site-footer">
        <SiteAccessSwitch :gh-link="ghLink" />
      </footer>
    </template>
    <template #doc-bottom>
      <MetaBar />
    </template>
    <template #sidebar-nav-before>
      <!-- 左侧悬浮卡标题栏：整条可点击收起/展开（GF2 目录卡样式） -->
      <div
        class="escah-panel-title"
        role="button"
        tabindex="0"
        :lang="lang.startsWith('zh') ? 'zh-CN' : 'ja'"
        :title="uiPrefs.navCollapsed ? '展开左侧导航栏' : '收起左侧导航栏'"
        @click="uiPrefs.navCollapsed = !uiPrefs.navCollapsed"
        @keydown.enter="uiPrefs.navCollapsed = !uiPrefs.navCollapsed"
        @keydown.space.prevent="uiPrefs.navCollapsed = !uiPrefs.navCollapsed"
      >
        <span class="escah-panel-title-text">{{ lang.startsWith('zh') ? '全站页面' : 'ページ一覧' }}</span>
        <span class="escah-panel-collapse-ico" :class="{ 'is-collapsed': uiPrefs.navCollapsed }" aria-hidden="true"></span>
      </div>
    </template>
    <template #aside-top>
      <DocOutline />
    </template>
    <template #not-found>
      <div class="escah-notfound">
        <h1>404</h1>
        <h2>{{ t('notFound.title') }}</h2>
        <p>{{ t('notFound.desc') }}</p>
        <a class="home-btn" :href="homeHref()">{{ t('notFound.home') }}</a>
      </div>
    </template>
  </Layout>
  <CharHoverModal />
  <!-- 站内跳转的加载反馈：换页超过 350ms 才出现（顶部进度条 + 「正在加载页面…」） -->
  <RouteLoading />
  <!-- 移动端左下角「全站页面」悬浮按钮：替代原来占一整行的 VPLocalNav 条（见 mobile.css） -->
  <button
    class="escah-sitemenu-btn"
    type="button"
    :title="siteMenuLabel"
    :aria-label="siteMenuLabel"
    @click="openSiteMenu"
  >
    <span class="escah-sitemenu-icon" aria-hidden="true">☰</span>
    <span class="escah-sitemenu-text">{{ siteMenuShort }}</span>
  </button>
  <!-- 右下角悬浮控件栈：桌面端 .escah-dock 为 display:contents（子元素各自 fixed 定位，
       外观与改造前完全一致）；移动端才收成一个纵向悬浮栈（见 mobile.css）。 -->
  <!-- 移动端悬浮栈自上而下：返回顶部 → 目录（2026-11-26 用户要求「返回顶部在目录上面」）。
       桌面端 .escah-dock 是 display:contents，子元素各自 fixed 定位，顺序不影响外观。 -->
  <div class="escah-dock">
    <ScrollButtons />
    <MobileToc />
  </div>
  <!-- 搜索功能已禁用 <SearchLoading /> -->
  <div
    v-if="lbSrc"
    class="lightbox-mask"
    @click="closeLightbox"
    @mousedown.prevent="clearSelection"
    @selectstart.prevent
    @dragstart.prevent
  >
    <img :src="lbSrc" alt="" draggable="false" />
  </div>
</template>

<style scoped>
.escah-notfound {
  min-height: 60vh;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 10px; text-align: center; padding: 40px 20px;
}
.escah-notfound h1 {
  font-size: 72px; font-weight: 800; margin: 0;
  background: var(--escah-grad);
  -webkit-background-clip: text; background-clip: text; color: transparent;
}
.escah-notfound h2 { font-size: 20px; margin: 0; border: none; }
.escah-notfound p { color: var(--vp-c-text-2); }
.home-btn {
  margin-top: 12px; padding: 10px 28px;
  color: #fff; background: var(--escah-grad);
  border-radius: 999px; font-weight: 600; text-decoration: none;
  transition: transform 0.15s, box-shadow 0.15s;
}
.home-btn:hover { transform: translateY(-2px); box-shadow: 0 8px 24px rgba(90, 75, 214, 0.35); }
/* 暗色：404 继续用渐变标题/按钮，只把光晕压暗 */
.dark .home-btn:hover {
  box-shadow: 0 8px 24px rgba(90, 75, 214, 0.45);
}

/* ===== 页脚：切换站点 / GitHub / 版本号（从顶栏移入） ===== */
.escah-site-footer {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 56px;
  margin-top: 8px;
  padding: 12px 24px;
  border-top: 1px solid var(--escah-border);
  background: var(--vp-c-bg-soft);
  color: var(--vp-c-text-2);
}
</style>
