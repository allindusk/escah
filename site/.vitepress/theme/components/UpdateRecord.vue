<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useData } from 'vitepress'
import { enhanceTables } from '../tableEnhancer'
// 镜像站版本更新记录（由助手在每次升版本号时维护，见 theme/changelog.json）
import changelog from '../changelog.json'

interface PageTime {
  ja: string
  zh: string
  wiki: string
  mirror: string
}
interface VersionEntry {
  version: string
  date: string
  changes: string[]
}
const { page } = useData()
// 页面更新时间数据由 sitegen 在 sync-site 阶段生成，构建期注入本页 pageData，
// 不放进全站共用的 theme JS（否则任意一页更新时间变化都会改变全站 JS 哈希）。
const data = computed(() => {
  const raw = (page.value as any)?.escahData?.pageTimes
  return (raw && { guide: raw.guide || [], characters: raw.characters || [] }) as {
    guide: PageTime[]
    characters: PageTime[]
  }
})
const versions = (changelog as { versions: VersionEntry[] }).versions

const guideWrap = ref<HTMLElement | null>(null)
const charWrap = ref<HTMLElement | null>(null)

// 页面越来越长的根因是版本条目和大表格：默认只展开最新版，旧版本与两张表收起。
const latestVersion = versions[0]?.version
const openVersions = ref<Set<string>>(new Set(latestVersion ? [latestVersion] : []))
const guideOpen = ref(false)
const charOpen = ref(false)

const allOpen = computed(
  () => versions.length > 0 && versions.every((v) => openVersions.value.has(v.version)),
)

function isVersionOpen(version: string): boolean {
  return openVersions.value.has(version)
}

function toggleVersion(version: string): void {
  const next = new Set(openVersions.value)
  if (next.has(version)) next.delete(version)
  else next.add(version)
  openVersions.value = next
}

function toggleAllVersions(): void {
  openVersions.value = allOpen.value ? new Set() : new Set(versions.map((v) => v.version))
}

// 表格默认收起，展开后才做增强（排序/筛选/全屏要量真实宽度，display:none 下量不到）。
// enhanceTable 内部对已增强的表直接 return，重复展开不会重复加工具栏。
async function enhanceOnOpen(wrap: HTMLElement | null): Promise<void> {
  await nextTick()
  if (wrap) enhanceTables(wrap)
}

watch(guideOpen, (open) => {
  if (open) enhanceOnOpen(guideWrap.value)
})
watch(charOpen, (open) => {
  if (open) enhanceOnOpen(charWrap.value)
})

function goTo(id: 'mirror-changelog' | 'guide-updates' | 'character-updates'): void {
  if (id === 'guide-updates') guideOpen.value = true
  if (id === 'character-updates') charOpen.value = true
  nextTick(() => {
    document.getElementById(id)?.scrollIntoView({ block: 'start' })
    history.replaceState(null, '', `#${id}`)
  })
}

onMounted(() => {
  // 带锚点直接打开（外部分享/浏览器刷新）时，把对应折叠区先展开再定位。
  const hash = decodeURIComponent(location.hash.replace(/^#/, ''))
  if (hash === 'guide-updates') guideOpen.value = true
  else if (hash === 'character-updates') charOpen.value = true
  else return
  nextTick(() => document.getElementById(hash)?.scrollIntoView({ block: 'start' }))
})
</script>

<template>
  <div class="mirror-content update-record">
    <nav class="update-toc">
      <a href="#guide-updates" @click.prevent="goTo('guide-updates')">攻略页面更新记录</a>
      <a href="#character-updates" @click.prevent="goTo('character-updates')">角色页面更新记录</a>
      <a href="#mirror-changelog" @click.prevent="goTo('mirror-changelog')">镜像站更新记录</a>
    </nav>

    <section>
      <div class="upd-sec-head">
        <h2 id="guide-updates">攻略页面更新记录</h2>
        <span class="upd-count">{{ data.guide.length }} 页</span>
        <button
          type="button"
          class="upd-toggle"
          :aria-expanded="guideOpen"
          @click="guideOpen = !guideOpen"
        >
          {{ guideOpen ? '收起' : '展开' }}<span class="changelog-chev" :class="{ open: guideOpen }" aria-hidden="true"></span>
        </button>
      </div>
      <div ref="guideWrap" v-show="guideOpen">
        <table data-escah-enhance="1">
          <thead>
            <tr>
              <th>页面日文名</th>
              <th>页面中文名</th>
              <th>原WiKi站点最后编辑时间</th>
              <th>镜像站点更新时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in data.guide" :key="r.ja">
              <td>{{ r.ja }}</td>
              <td>{{ r.zh }}</td>
              <td>{{ r.wiki || '—' }}</td>
              <td>{{ r.mirror || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section>
      <div class="upd-sec-head">
        <h2 id="character-updates">角色页面更新记录</h2>
        <span class="upd-count">{{ data.characters.length }} 页</span>
        <button
          type="button"
          class="upd-toggle"
          :aria-expanded="charOpen"
          @click="charOpen = !charOpen"
        >
          {{ charOpen ? '收起' : '展开' }}<span class="changelog-chev" :class="{ open: charOpen }" aria-hidden="true"></span>
        </button>
      </div>
      <div ref="charWrap" v-show="charOpen">
        <table data-escah-enhance="1">
          <thead>
            <tr>
              <th>页面日文名</th>
              <th>页面中文名</th>
              <th>原WiKi站点最后编辑时间</th>
              <th>镜像站点更新时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in data.characters" :key="r.ja">
              <td>{{ r.ja }}</td>
              <td>{{ r.zh }}</td>
              <td>{{ r.wiki || '—' }}</td>
              <td>{{ r.mirror || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="mirror-changelog">
      <div class="upd-sec-head">
        <h2 id="mirror-changelog">镜像站更新记录</h2>
        <button type="button" class="upd-all" @click="toggleAllVersions">
          {{ allOpen ? '全部收起' : '全部展开' }}
        </button>
      </div>
      <div
        v-for="v in versions"
        :key="v.version"
        class="changelog-item"
        :class="{ open: isVersionOpen(v.version) }"
      >
        <button
          type="button"
          class="changelog-head"
          :aria-expanded="isVersionOpen(v.version)"
          @click="toggleVersion(v.version)"
        >
          <span class="changelog-ver">v{{ v.version }}</span>
          <span class="changelog-date">{{ v.date }}</span>
          <span class="changelog-count">{{ v.changes.length }} 条</span>
          <span class="changelog-chev" aria-hidden="true"></span>
        </button>
        <ul v-show="isVersionOpen(v.version)" class="changelog-list">
          <li v-for="(c, i) in v.changes" :key="i">{{ c }}</li>
        </ul>
      </div>
    </section>
  </div>
</template>

<style scoped>
.update-toc {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  margin-bottom: 1.4em;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background: var(--vp-c-bg-soft);
}
.update-toc a {
  font-weight: 600;
  color: var(--vp-c-brand-1);
  text-decoration: none;
}
.update-toc a:hover {
  text-decoration: underline;
}

/* 分区标题行：标题 + 计数/操作按钮同一行 */
.upd-sec-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin: 1.4em 0 0.8em;
}
.upd-sec-head h2 {
  margin: 0;
  scroll-margin-top: 80px;
}
.upd-count {
  font-size: 14px;
  color: var(--vp-c-text-2);
}
.upd-toggle,
.upd-all {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
  padding: 4px 12px;
  font-size: 14px;
  font-weight: 600;
  color: var(--vp-c-brand-1);
  background: var(--vp-c-bg-soft);
  border: 1px solid var(--vp-c-divider);
  border-radius: 999px;
  cursor: pointer;
  transition: border-color 0.18s, background 0.18s;
}
.upd-toggle:hover,
.upd-all:hover {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
}

.update-record table {
  margin: 0.6em 0 1.2em;
}
.changelog-item {
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  padding: 12px 16px;
  margin-bottom: 14px;
  background: var(--vp-c-bg-soft);
  transition: border-color 0.18s;
}
.changelog-item:hover {
  border-color: var(--vp-c-brand-2);
}
.changelog-head {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 0;
  font: inherit;
  text-align: left;
  color: inherit;
  background: none;
  border: 0;
  cursor: pointer;
}
.changelog-ver {
  font-size: 16px;
  font-weight: 700;
  color: var(--vp-c-brand-1);
}
.changelog-date {
  font-size: 14px;
  color: var(--vp-c-text-2);
}
.changelog-count {
  padding: 1px 8px;
  font-size: 14px;
  color: var(--vp-c-text-2);
  background: var(--vp-c-default-soft);
  border-radius: 999px;
}
.changelog-chev {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  margin-right: 2px;
  border-right: 2px solid var(--vp-c-text-2);
  border-bottom: 2px solid var(--vp-c-text-2);
  transform: rotate(-45deg);
  transition: transform 0.18s;
}
.changelog-head:hover .changelog-chev {
  border-color: var(--vp-c-brand-1);
}
.changelog-item.open .changelog-chev,
.changelog-chev.open {
  transform: rotate(45deg);
}
.changelog-head .changelog-chev {
  margin-left: auto;
}
.upd-toggle .changelog-chev {
  margin: 0;
}
.changelog-list {
  margin: 10px 0 0;
  padding-left: 1.2em;
}
.changelog-list li {
  margin: 2px 0;
  line-height: 1.6;
}

@media (max-width: 767px) {
  .upd-sec-head {
    gap: 6px 8px;
    margin-bottom: 0.6em;
  }
  .upd-toggle,
  .upd-all {
    padding: 3px 10px;
    font-size: 14px;
  }
  .changelog-item {
    padding: 10px 12px;
  }
  .changelog-head {
    flex-wrap: wrap;
    gap: 4px 8px;
  }
  .changelog-ver {
    font-size: 15px;
  }
}
</style>
