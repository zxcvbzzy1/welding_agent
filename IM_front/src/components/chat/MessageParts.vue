<script setup>
import { computed } from 'vue'
import { BranchesOutlined, CopyOutlined, RightOutlined } from '@ant-design/icons-vue'
import ArtifactCard from '@/components/ArtifactCard.vue'
import AuthImage from '@/components/AuthImage.vue'
import ChatFileCard from '@/components/ChatFileCard.vue'
import MarkdownContent from '@/components/MarkdownContent.vue'
import { useChatItemState } from '@/composables/useChatPage'
import { useClipboard } from '@/composables/useClipboard'
import { artifactTitle } from '@/utils/artifacts'
import { artifactRunId, partArtifact, splitParts } from '@/utils/messages'

const props = defineProps({ message: { type: Object, required: true }, expandable: { type: Boolean, default: true } })
defineEmits(['selection-edit', 'expand', 'file-deleted'])
const { copy } = useClipboard()
const content = computed(() => splitParts(props.message))
// 智能体没有放进回答的产物，默认折叠。
const { state: others } = useChatItemState('other-artifacts', () => ({ open: false }))
const otherTitles = computed(() => content.value.others.map(({ part }) => artifactTitle(partArtifact(part))).join('、'))
</script>

<template>
  <div v-for="{ part, index } in content.parts" :key="`${message.message_id}-${index}`" class="part">
    <MarkdownContent v-if="part.type === 'text'" class="text-part" :text="part.text" />
    <pre v-else-if="part.type === 'code'" class="code-part"><code>{{ part.text }}</code></pre>
    <AuthImage v-else-if="part.type === 'image'" class="image-part" :src="part.url" :alt="part.name || '图片'" />
    <ChatFileCard v-else-if="part.type === 'file'" :part="part" @deleted="$emit('file-deleted', $event)" />
    <div v-else-if="part.type === 'diff'" class="diff-card">
      <div class="card-title">
        <BranchesOutlined /><span>{{ part.title || 'Diff' }}</span>
        <a-button size="small" type="text" aria-label="复制" @click="copy(part.diff)"><template #icon><CopyOutlined /></template></a-button>
      </div>
      <pre><code>{{ part.diff }}</code></pre>
    </div>
    <ArtifactCard v-else-if="part.type === 'artifact'" :artifact="partArtifact(part)" :run-id="artifactRunId(part, message)"
      :state-key="`part:${index}`" :expandable="expandable"
      @selection-edit="$emit('selection-edit', $event)" @expand="$emit('expand', $event)" />
    <a-tag v-else>{{ part.type }}</a-tag>
  </div>
  <div v-if="content.others.length" class="other-artifacts">
    <button type="button" :aria-expanded="others.open" :title="otherTitles" @click="others.open = !others.open">
      <RightOutlined :rotate="others.open ? 90 : 0" /><strong>其他产物 {{ content.others.length }} 个</strong><span>{{ otherTitles }}</span>
    </button>
    <template v-if="others.open">
      <ArtifactCard v-for="{ part, index } in content.others" :key="index" :artifact="partArtifact(part)" :run-id="artifactRunId(part, message)"
        :state-key="`part:${index}`" :expandable="expandable"
        @selection-edit="$emit('selection-edit', $event)" @expand="$emit('expand', $event)" />
    </template>
  </div>
</template>

<style scoped>
/* 正文渲染成块级结构，块之间的换行不应再显示成空行。 */
.text-part.md-body { white-space: normal; }
.other-artifacts { margin-top: 10px; }
.other-artifacts > button { display: flex; align-items: center; gap: 8px; max-width: 100%; padding: 4px 0; border: 0; background: transparent; color: var(--muted); font-size: 13px; cursor: pointer; }
.other-artifacts > button:hover { color: inherit; }
.other-artifacts > button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.other-artifacts strong { flex: none; font-weight: 500; }
.other-artifacts span:last-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
