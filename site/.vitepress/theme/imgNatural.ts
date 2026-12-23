// 正文图片「不放大超过原图」：原站 HTML 写死的 width/height 来自原页面，
// 图片转存/缩放后实际像素可能更小（如角色立绘标签写 480×764，文件实际 406×647），
// 浏览器按属性拉宽到 480 就会发糊。
// 做法：图片加载完成后比对实际像素宽度与 width 属性，属性更大就把属性收到原图尺寸。
// 改 width/height 属性而不是加内联 max-width：移动端 CSS（如头像 max-width:56px）
// 仍能继续把图压小；height:auto 由现有 CSS 保持比例。

/** 原图像素宽：srcset 图取候选里最大的 Nw（=原图宽），否则取 naturalWidth */
function origWidth(img: HTMLImageElement): number {
  const ss = img.getAttribute('srcset')
  if (ss) {
    let max = 0
    for (const part of ss.split(',')) {
      const m = part.trim().match(/\s(\d+)w$/)
      if (m) max = Math.max(max, parseInt(m[1], 10))
    }
    if (max > 0) return max
  }
  return img.naturalWidth || 0
}

function capToNatural(img: HTMLImageElement) {
  if (!img.isConnected) return
  if (!img.closest('.mirror-content, .escah-tbl-fs')) return
  // 受控懒加载的占位图（1×1 透明 gif）不是真实图片尺寸，跳过，否则会把 width/height 缩成 1
  const lazyState = img.dataset.escahLazyState
  if (lazyState === 'wait' || lazyState === 'queued') return
  const nw = origWidth(img)
  const nh = img.naturalHeight || 0
  if (!nw || !nh) return
  const aw = parseFloat(img.getAttribute('width') || '0')
  const ah = parseFloat(img.getAttribute('height') || '0')
  if (aw > nw + 1) {
    img.setAttribute('width', String(nw))
    // 高度按原图纵横比重算（原 HTML 的宽高比可能与实际像素有细微出入）
    if (ah > 0) img.setAttribute('height', String(Math.round((nw * nh) / (img.naturalWidth || nw))))
  } else if (!aw && ah > 0) {
    const naturalH = Math.round((nh * nw) / (img.naturalWidth || nw))
    if (ah > naturalH + 1) img.setAttribute('height', String(naturalH))
  }
}

let inited = false

function onLoad(e: Event) {
  const t = e.target as HTMLElement | null
  if (t && t.tagName === 'IMG') capToNatural(t as HTMLImageElement)
}

/** 扫描当前页面里已经加载完成的图片（v-html 正文晚于 Layout 挂载、路由切换后都需要） */
export function refreshImgNatural() {
  document
    .querySelectorAll<HTMLImageElement>('.mirror-content img, .escah-tbl-fs img')
    .forEach((img) => {
      if (img.complete) capToNatural(img)
    })
}

export function initImgNatural() {
  if (inited || typeof window === 'undefined') return
  inited = true
  document.addEventListener('load', onLoad, true)
  refreshImgNatural()
  window.setTimeout(refreshImgNatural, 300)
  window.setTimeout(refreshImgNatural, 1200)
}
