// 底部安全区（iPhone Home 横条 / Android 手势条）统一来源。
//
// 2026-11-27 用户反馈：手机上看页面时，左下「页面」按钮和右下「目录」按钮不在一条水平线上。
// 实测原因：两侧用了**不同的**安全区来源 ——
//   · 左下 .escah-sitemenu-btn：bottom = 14px + var(--escah-safe-bottom)，而该变量除 QQ 外恒为 0；
//   · 右下 .escah-dock：bottom = 14px + env(safe-area-inset-bottom)，
//     在 Android 全面屏（edge-to-edge）实测 env() ≈ 18–19px，iOS Safari 是 34px。
// 于是右侧整栈被 env() 顶上去，左侧贴底 → 相差一整个安全区高度。
//
// 修法：只留一个数据源 —— 这里把 env() 量成**纯 px**写进 --escah-safe-bottom，
// 两侧都读这个变量。为什么不直接在 CSS 里写 var(--escah-safe-bottom: env(...))：
// 手机 QQ 的 X5 会在「计算值阶段」把带 env() 的 calc/var 链整条判非法（历史坑，
// 见 config.ts 的 NAV_BOOT 与 mobile.css 顶部注释）。X5 下本函数直接跳过，
// 由 NAV_BOOT/Layout 把变量写死 0px；浏览器不支持 env() 时探针高度为 0，等价旧行为。

const QQ_RE = /(MQQBrowser|QQBrowser)/i
let inited = false
let raf = 0

function measureSafeBottom(): number {
  try {
    const probe = document.createElement('div')
    probe.style.cssText =
      'position:fixed;left:0;bottom:0;width:0;height:0;padding-bottom:env(safe-area-inset-bottom,0px);' +
      'visibility:hidden;pointer-events:none;z-index:-1'
    const root = document.body || document.documentElement
    root.appendChild(probe)
    // env() 不被支持时 padding-bottom 声明非法 → 回落到 0px，parseFloat 得 0
    const v = parseFloat(getComputedStyle(probe).paddingBottom) || 0
    probe.remove()
    return v > 0 ? Math.round(v * 100) / 100 : 0
  } catch {
    return 0
  }
}

function apply(): void {
  document.documentElement.style.setProperty('--escah-safe-bottom', `${measureSafeBottom()}px`)
}

/** 在 enhanceApp 里调一次（body 已存在，早于组件挂载，避免首帧按钮位置跳一下）。 */
export function initSafeArea(): void {
  if (typeof window === 'undefined' || inited) return
  inited = true
  if (QQ_RE.test(navigator.userAgent || '')) return
  apply()
  // 横竖屏切换、iOS 工具栏收放都会改变安全区，重算一次（rAF 节流）
  window.addEventListener(
    'resize',
    () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(apply)
    },
    { passive: true },
  )
  window.addEventListener('orientationchange', () => {
    setTimeout(apply, 300)
  })
}
