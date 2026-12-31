<script setup>
import { computed } from 'vue'
import { mergeToolGroupSelection } from '@/utils/toolSelection'

const props = defineProps({ tools: { type: Array, default: () => [] } })
const selected = defineModel('selected', { type: Array, default: () => [] })
const labels = { system: '系统工具', search: '搜索工具', memory: '记忆工具', human: '人机协作', robot: '机器人', camera: '相机', write_agent: '编写智能体', other: '其他' }

const groups = computed(() => Object.entries(labels)
  .map(([field, label]) => ({ field, label,
    tools: props.tools.filter(tool => (labels[tool.field] ? tool.field : 'other') === field) }))
  .filter(group => group.tools.length))
const names = group => group.tools.map(tool => tool.name)
function update(group, values) { selected.value = mergeToolGroupSelection(selected.value, names(group), values) }
function toggle(group) {
  update(group, names(group).every(name => selected.value.includes(name)) ? [] : names(group))
}
</script>

<template>
  <a-empty v-if="!groups.length" description="暂无可用工具" :image="false" />
  <a-collapse v-else class="tool-collapse" ghost>
    <a-collapse-panel v-for="group in groups" :key="group.field" :header="`${group.label} (${group.tools.length})`">
      <template #extra><a-button type="link" size="small" @click.stop="toggle(group)">全选/全不选</a-button></template>
      <a-checkbox-group :value="selected" class="tool-checkbox-group" @update:value="values => update(group, values)">
        <a-checkbox v-for="tool in group.tools" :key="tool.name" :value="tool.name">
          <span class="tool-name">{{ tool.name }}</span>
          <small v-if="tool.description" class="tool-desc" :title="tool.description">{{ tool.description }}</small>
        </a-checkbox>
      </a-checkbox-group>
    </a-collapse-panel>
  </a-collapse>
</template>
