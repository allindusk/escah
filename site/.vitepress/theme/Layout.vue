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
import { initLangScroll, restoreLangScroll } from './langScroll'

const { Layout } = DefaultTheme
const { t } = useI18n()
const { lang, theme } = useData()
const route = useRoute()

// 图片灯箱（镜像内容图片点击放大）
const lbSrc = ref('')
function onDocClick(e: MouseEvent) {
  // 表格「全屏」是把表格克隆到 body 下的 .escah-tbl-fs 里，不在 .mirror-content 内，
  // 也要能点开动图/灯箱。
  const img = (e.target as HTMLElement).closest?.('.mirror-content img, .escah-tbl-fs img') as HTMLImageElement | null
  if (!img) return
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
  window.addEventListener('wheel', onShiftWheel, { passive: false })
  window.addEventListener('resize', stabilizeQQNav)
  window.addEventListener('orientationchange', stabilizeQQNav)
  applyUiClasses()
  stabilizeQQNav()
  // 移动端增强：表格横滑提示 + 页内目录折叠（≤767px 才生效）
  initMobileUX()
  // 动图海报优先：鼠标设备进视口自动播放，触屏点按才播
  initAnimMedia()
  // 语言切换后回到「同一处内容」（中/日页结构同源，按标题序号对齐，见 langScroll.ts）
  initLangScroll()
  // v-html 正文可能晚于 Layout 挂载落地，下一拍再扫一次
  nextTick(() => {
    refreshAnimMedia()
    stabilizeQQNav()
    localizeThemeSwitch()
    pinTitleLang()
  })
  window.setTimeout(() => { localizeThemeSwitch(); pinTitleLang() }, 300)
  // 主题切换后 VitePress 会重写 title；观察 html.dark 变化再改回中日文
  themeSwitchObserver = new MutationObserver(() => localizeThemeSwitch())
  themeSwitchObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
})
onUnmounted(() => {
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('click', onAppearanceClick)
  themeSwitchObserver?.disconnect()
  window.removeEventListener('wheel', onShiftWheel)
  window.removeEventListener('resize', stabilizeQQNav)
  window.removeEventListener('orientationchange', stabilizeQQNav)
})

// 路由切换后重跑移动端增强（新页面的目录与表格需要重新判定）
watch(
  () => route.path,
  (path) =>
    nextTick(() => {
      refreshMobileUX()
      refreshAnimMedia()
      stabilizeQQNav()
      // 语言切换（同 slug 换 /zh ↔ /ja）后恢复阅读位置；普通跳转不受影响
      restoreLangScroll(path)
      localizeThemeSwitch()
      pinTitleLang()
    }),
)

const homeHref = () => {
  const base = (import.meta.env.BASE_URL || '/').replace(/\/+$/, '')
  return `${base}/${lang.value.startsWith('zh') ? 'zh' : 'ja'}/`
}

// GitHub 仓库地址（取自 themeConfig.socialLinks，搬到「版本号」这一组，
// 原版顶栏的图标位置让给语言开关）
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

/* 站名「超昂大戦 Wiki」固定按中文渲染：Android Edge 在 ja 页会按文档 lang
   把这段字换成日文字体，即使 CSS font-family 写了中文字体栈也可能落到
   sans-serif 的系统日文字体。给元素本身标 lang=zh-CN 才能真正锁住。 */
function pinTitleLang() {
  document.querySelectorAll<HTMLElement>('.VPNavBarTitle .title').forEach((el) => {
    el.setAttribute('lang', 'zh-CN')
    el.querySelectorAll('span').forEach((s) => s.setAttribute('lang', 'zh-CN'))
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
      <div class="escah-nav-controls">
        <button
          class="escah-ctrl-btn"
          :data-short="uiPrefs.ultraWide ? '超宽' : '标准'"
          :title="uiPrefs.ultraWide ? '切换为标准宽度' : '切换为超宽模式'"
          @click="uiPrefs.ultraWide = !uiPrefs.ultraWide"
        >
          {{ uiPrefs.ultraWide ? '超宽' : '标准' }}宽度
        </button>
        <button
          class="escah-ctrl-btn"
          data-short="侧栏"
          :title="uiPrefs.navCollapsed ? '展开左侧导航栏' : '收起左侧导航栏'"
          @click="uiPrefs.navCollapsed = !uiPrefs.navCollapsed"
        >
          {{ uiPrefs.navCollapsed ? '展开侧栏' : '收起侧栏' }}
        </button>
        <button
          class="escah-ctrl-btn"
          data-short="目录"
          :title="uiPrefs.tocCollapsed ? '展开右侧目录栏' : '收起右侧目录栏'"
          @click="uiPrefs.tocCollapsed = !uiPrefs.tocCollapsed"
        >
          {{ uiPrefs.tocCollapsed ? '展开目录' : '收起目录' }}
        </button>
        <SiteAccessSwitch />
        <!-- 原版 GitHub 图标在语言开关旁边，这里改挂到「版本号」这组末尾 -->
        <a
          v-if="ghLink"
          class="escah-ctrl-btn escah-gh-link"
          :href="ghLink"
          target="_blank"
          rel="noopener noreferrer"
          title="GitHub 仓库"
          aria-label="GitHub 仓库"
        >
          <svg class="escah-gh-icon" viewBox="0 0 24 24" aria-hidden="true">
            <path
              d="M12 .5C5.73.5.5 5.73.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.56 0-.28-.01-1.02-.02-2-3.2.7-3.88-1.54-3.88-1.54-.53-1.34-1.29-1.7-1.29-1.7-1.05-.72.08-.71.08-.71 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.7 1.26 3.36.96.1-.75.4-1.26.73-1.55-2.55-.29-5.23-1.28-5.23-5.7 0-1.26.45-2.29 1.19-3.1-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.18 1.18a11.1 11.1 0 0 1 5.8 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.59.23 2.76.11 3.05.74.81 1.19 1.84 1.19 3.1 0 4.43-2.69 5.41-5.25 5.69.41.35.78 1.05.78 2.12 0 1.53-.01 2.76-.01 3.14 0 .31.21.67.8.56A11.51 11.51 0 0 0 23.5 12C23.5 5.73 18.27.5 12 .5z"
              fill="currentColor"
            />
          </svg>
        </a>
      </div>
      <!-- 语言开关独立于 .escah-nav-controls：后者 ≤960px 会整组隐藏，
           但手机上也需要一键切换语言（原版语言入口在抽屉里，要点两下）。 -->
      <!-- 两个开关包在一组里，组件之间用竖线分隔：|菜单|语言|明暗| -->
      <div class="escah-header-switches">
        <LangToggle />
        <span class="switch-sep" aria-hidden="true"></span>
        <ThemeToggle />
      </div>
    </template>
    <template #doc-bottom>
      <MetaBar />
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
  <div v-if="lbSrc" class="lightbox-mask" @click="lbSrc = ''">
    <img :src="lbSrc" alt="" />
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
.home-btn:hover { transform: translateY(-2px); box-shadow: 0 8px 24px rgba(233, 30, 99, 0.35); }
/* 暗色：404 继续用渐变标题/按钮，只把光晕压暗 */
.dark .home-btn:hover {
  box-shadow: 0 8px 24px rgba(125, 36, 72, 0.45);
}
</style>
