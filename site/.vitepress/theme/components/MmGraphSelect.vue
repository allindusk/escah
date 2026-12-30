<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref } from 'vue'

interface OptionItem {
  value: string
  label: string
  [key: string]: unknown
}

const props = defineProps<{
  label: string
  modelValue: string
  options: OptionItem[]
  title?: string
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: string): void }>()

const rootRef = ref<HTMLElement | null>(null)
const btnRef = ref<HTMLElement | null>(null)
const open = ref(false)
const popStyle = ref<Record<string, string>>({})

function placePop(): void {
  const btn = btnRef.value
  if (!btn) return
  const r = btn.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  const width = Math.min(292, vw - 24)
  let left = r.left
  if (left + width > vw - 12) left = Math.max(12, vw - width - 12)
  if (left < 12) left = 12
  let top = r.bottom + 6
  const estH = Math.min(340, vh * 0.55)
  if (top + estH > vh - 12 && r.top - estH - 6 > 12) top = Math.max(12, r.top - estH - 6)
  const cs = getComputedStyle(btn)
  const vars: Record<string, string> = {}
  for (const k of ['--mm-bg', '--mm-panel', '--mm-text', '--mm-muted', '--mm-border']) {
    const v = cs.getPropertyValue(k).trim()
    if (v) vars[k] = v
  }
  popStyle.value = {
    ...vars,
    position: 'fixed',
    left: `${Math.round(left)}px`,
    top: `${Math.round(top)}px`,
    width: `${Math.round(width)}px`,
    maxWidth: 'calc(100vw - 24px)',
  }
}

function toggle(): void {
  open.value = !open.value
  if (open.value) nextTick(placePop)
}

function choose(v: string): void {
  emit('update:modelValue', v)
  open.value = false
}

function onDocClick(e: MouseEvent | TouchEvent): void {
  const t = e.target as Node | null
  if (open.value && rootRef.value && t && !rootRef.value.contains(t)) {
    // 弹层挂在 body 下时也要放行弹层内部点击（这里弹层通过 Teleport 挂 body）
    const pop = document.getElementById(popId)
    if (pop && pop.contains(t)) return
    open.value = false
  }
}
function onDocKey(e: KeyboardEvent): void {
  if (e.key === 'Escape') open.value = false
}
function onWinResize(): void {
  if (open.value) placePop()
}

const popId = `mm-gselect-${Math.random().toString(36).slice(2, 9)}`

onMounted(() => {
  document.addEventListener('pointerdown', onDocClick, true)
  document.addEventListener('keydown', onDocKey)
  window.addEventListener('resize', onWinResize)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', onDocClick, true)
  document.removeEventListener('keydown', onDocKey)
  window.removeEventListener('resize', onWinResize)
})
void props
</script>

<template>
  <div ref="rootRef" class="mm-gsel">
    <button
      ref="btnRef"
      type="button"
      class="mm-gsel-trigger"
      :class="{ open }"
      :title="title || label"
      :aria-expanded="open"
      @click.stop="toggle"
    >
      <span class="mm-gsel-label">{{ label }}</span>
      <span class="mm-gsel-cur"><slot name="trigger" :value="modelValue" /></span>
      <span class="mm-gsel-caret" aria-hidden="true">▾</span>
    </button>
    <Teleport to="body">
      <div v-if="open" :id="popId" class="mm-gsel-pop" :style="popStyle" role="listbox">
        <div class="mm-gsel-pop-title">{{ label }}</div>
        <div class="mm-gsel-grid">
          <button
            v-for="o in options"
            :key="o.value"
            type="button"
            class="mm-gsel-opt"
            :class="{ active: o.value === modelValue }"
            role="option"
            :aria-selected="o.value === modelValue"
            @click.stop="choose(o.value)"
          >
            <slot name="option" :option="o" />
          </button>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style>
.mm-gsel {
  display: inline-flex;
  align-items: center;
}
.mm-gsel-trigger {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 34px;
  padding: 4px 10px;
  border: 1px solid var(--mm-border);
  border-radius: 8px;
  background: var(--mm-panel);
  color: var(--mm-text);
  font-size: 13px;
  cursor: pointer;
  touch-action: manipulation;
}
.mm-gsel-trigger:hover { border-color: #8b7ff0; }
.mm-gsel-trigger.open {
  border-color: #5a4bd6;
  box-shadow: 0 0 0 3px rgba(90, 75, 214, 0.14);
}
.mm-gsel-label { color: var(--mm-muted); font-size: 12px; }
.mm-gsel-cur { display: inline-flex; align-items: center; font-size: 13px; color: var(--mm-text); font-weight: 500; }
.mm-gsel-caret { font-size: 11px; color: var(--mm-muted); }

.mm-gsel-pop {
  z-index: 2000;
  background: var(--mm-panel, #fff);
  color: var(--mm-text, #1f2937);
  border: 1px solid var(--mm-border, #dbe2ec);
  border-radius: 12px;
  box-shadow: 0 12px 32px rgba(20, 25, 45, 0.22);
  padding: 10px;
  max-height: 55vh;
  overflow-y: auto;
  touch-action: auto;
}
.mm-gsel-pop-title {
  font-size: 12px;
  color: var(--mm-muted, #64748b);
  margin: 0 2px 8px;
}
.mm-gsel-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(78px, 1fr));
  gap: 8px;
}
.mm-gsel-opt {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 68px;
  padding: 8px 6px;
  border: 1.5px solid var(--mm-border, #dbe2ec);
  border-radius: 10px;
  background: var(--mm-panel, #fff);
  color: var(--mm-text, #1f2937);
  cursor: pointer;
  font-size: 12px;
  touch-action: manipulation;
}
.mm-gsel-opt:hover { border-color: #8b7ff0; background: rgba(90, 75, 214, 0.05); }
.mm-gsel-opt.active {
  border-color: #5a4bd6;
  background: rgba(90, 75, 214, 0.1);
  box-shadow: inset 0 0 0 1px #5a4bd6;
}
</style>
