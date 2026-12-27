<script setup lang="ts">
// 递归渲染目录树：折叠块嵌套后层级可能超过 3 级（如 raid-recommended 旧版区块），
// 不能再用写死的三层模板。DocOutline / MobileToc 共用同一套 DOM 结构。
interface HNode {
  id: string
  text: string
  fullText: string
  level: number
  children: HNode[]
}

defineProps<{
  nodes: HNode[]
  activeId: string
}>()

const emit = defineEmits<{
  (e: 'pick', id: string): void
}>()
</script>

<template>
  <ul class="escah-outline-list">
    <li
      v-for="n in nodes"
      :key="n.id"
      class="escah-ol-item"
      :class="'escah-ol-l' + n.level"
    >
      <a
        :href="'#' + n.id"
        :class="{ active: activeId === n.id }"
        :title="n.fullText"
        @click.prevent="emit('pick', n.id)"
      >{{ n.text }}</a>
      <OutlineList
        v-if="n.children.length"
        :nodes="n.children"
        :active-id="activeId"
        @pick="emit('pick', $event)"
      />
    </li>
  </ul>
</template>
