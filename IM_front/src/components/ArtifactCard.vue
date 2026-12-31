<script setup>
import { computed, defineAsyncComponent, ref, toRefs, watch } from 'vue'
import {
  AimOutlined, BranchesOutlined, CheckOutlined, CloudServerOutlined, CopyOutlined, DownloadOutlined, EditOutlined,
  ExpandAltOutlined, EyeOutlined, FileTextOutlined, GlobalOutlined, LinkOutlined, MessageOutlined,
  PictureOutlined, RobotOutlined, SaveOutlined,
} from '@ant-design/icons-vue'
import { useArtifactFile } from '@/composables/useArtifactFile'
import { useChatItemState, useTimelineActivity } from '@/composables/useChatPage'
import { useClipboard } from '@/composables/useClipboard'
import { useDeployment } from '@/composables/useDeployment'
import { artifactLabel, artifactTitle, artifactType, downloadArtifact, webUrl } from '@/utils/artifacts'
import { looksLikeMarkdownDoc } from '@/utils/markdownDocument'
import AuthImage from './AuthImage.vue'
import MarkdownContent from './MarkdownContent.vue'
import DiffBody from './artifact/DiffBody.vue'
import WebBody from './artifact/WebBody.vue'

// 三维预览的代码较大，用到时才加载。
const PointCloudViewer = defineAsyncComponent(() => import('./PointCloudViewer.vue'))
const RobotSimulator = defineAsyncComponent(() => import('./RobotSimulator.vue'))

const props = defineProps({
  artifact: { type: Object, required: true },
  runId: { type: String, default: '' },
  // 全屏预览里的卡片不再提供放大。
  expandable: { type: Boolean, default: true },
  stateKey: { type: String, default: 'artifact' },
})
const emit = defineEmits(['selection-edit', 'expand'])
const { state: ui } = useChatItemState(props.stateKey, () => ({
  applyState: 'idle', saving: false, baseSha: null,
  docMode: 'preview', docContent: '', sourceContent: null,
  webExpanded: true, expandedSegments: new Set(),
}))
const { applyState, saving, docMode, docContent, webExpanded } = toRefs(ui)
const type = computed(() => artifactType(props.artifact))
const file = useArtifactFile(props, ui)
const { copy } = useClipboard()
const deployment = type.value === 'deploy' ? useDeployment(props) : null

const icons = { message: MessageOutlined, image: PictureOutlined, diff: BranchesOutlined, document: FileTextOutlined,
  web: GlobalOutlined, deploy: CloudServerOutlined,
  point_cloud: AimOutlined, robot_simulation: RobotOutlined }
const editable = computed(() => type.value === 'document' && Boolean(props.artifact.editable))
const zoomable = computed(() => props.expandable && ['document', 'message', 'diff', 'point_cloud', 'robot_simulation'].includes(type.value))
const text = computed(() => ({ document: docContent.value, message: props.artifact.content, diff: props.artifact.after })[type.value])
const link = computed(() => webUrl(deployment ? deployment.state.status === 'running' && deployment.state.url
  : type.value === 'web' && props.artifact.url))
function download() { return deployment ? deployment.download() : downloadArtifact(props.artifact, type.value === 'document' ? docContent.value : undefined).catch(() => {}) }

// 重新进入屏幕时不覆盖还没有保存的修改。
watch(() => props.artifact.content || '', content => {
  if (ui.sourceContent === content) return
  if (docMode.value !== 'edit') {
    docContent.value = content
    docMode.value = 'preview'
  }
  ui.sourceContent = content
}, { immediate: true })

// 在正文里选中文字后，可以在聊天里描述怎样修改这一段。
const selection = ref('')
function captureSelection() {
  const value = String(window.getSelection() || '')
  selection.value = value.trim().length >= 2 ? value : ''
}
function editSelection() {
  emit('selection-edit', { file_path: file.path.value, title: artifactTitle(props.artifact), text: selection.value })
  selection.value = ''
  window.getSelection()?.removeAllRanges()
}

useTimelineActivity(() => docMode.value === 'edit' || saving.value || applyState.value === 'applying'
  || Boolean(selection.value) || (type.value === 'web' && webExpanded.value) || deployment?.state.status === 'running')
</script>

<template>
  <div class="artifact-card" :class="`artifact-${type}`" @mouseup="captureSelection">
    <div class="artifact-head">
      <component :is="icons[type] || FileTextOutlined" class="artifact-head-icon" />
      <span class="artifact-title" :title="artifactTitle(artifact)">{{ artifactTitle(artifact) }}</span>
      <a-tag class="artifact-type-tag">{{ artifactLabel(artifact) }}</a-tag>
      <a-tag v-if="type === 'diff' && artifact.file_path">{{ artifact.file_path }}</a-tag>
      <span class="artifact-head-spacer"></span>

      <a-button v-if="zoomable" type="text" size="small" title="放大查看" aria-label="放大查看" @click="$emit('expand', artifact)"><template #icon><ExpandAltOutlined /></template></a-button>
      <a-button v-if="editable" type="text" size="small" @click="docMode = docMode === 'edit' ? 'preview' : 'edit'">
        <template #icon><EyeOutlined v-if="docMode === 'edit'" /><EditOutlined v-else /></template>
        {{ docMode === 'edit' ? '预览' : '编辑' }}
      </a-button>
      <a-button v-if="editable && file.linked.value" type="primary" size="small" :loading="saving" @click="file.save"><template #icon><SaveOutlined /></template>保存到原文件</a-button>
      <template v-if="type === 'diff' && file.canApply.value">
        <a-tag v-if="applyState === 'applied'" color="success">已应用</a-tag>
        <a-button v-else type="primary" size="small" :loading="applyState === 'applying'" @click="file.apply"><template #icon><CheckOutlined /></template>应用</a-button>
      </template>
      <a-button v-if="type === 'web'" type="text" size="small" @click="webExpanded = !webExpanded"><template #icon><EyeOutlined /></template>{{ webExpanded ? '收起' : '展开' }}</a-button>
      <template v-if="deployment">
        <a-tag v-if="deployment.state.status === 'running'" color="success">运行中 :{{ deployment.state.port }}</a-tag>
        <a-tag v-else :color="deployment.state.status === 'failed' ? 'error' : 'default'">{{ deployment.state.status === 'failed' ? '失败' : '已关闭' }}</a-tag>
        <a-popconfirm v-if="deployment.state.status === 'running'" title="确认关闭该端口？关闭后服务将停止。" ok-text="关闭" cancel-text="取消" @confirm="deployment.stop">
          <a-button type="text" size="small" danger>关闭端口</a-button>
        </a-popconfirm>
        <a-button v-else type="primary" size="small" @click="deployment.restart">部署</a-button>
      </template>
      <a v-if="link" :href="link" target="_blank" rel="noopener" class="artifact-open-link"><LinkOutlined /> 打开</a>
      <a-button v-if="text != null" type="text" size="small" title="复制" aria-label="复制" @click="copy(text)"><template #icon><CopyOutlined /></template></a-button>
      <a-button type="text" size="small" title="下载" aria-label="下载" @click="download"><template #icon><DownloadOutlined /></template></a-button>
    </div>

    <DiffBody v-if="type === 'diff'" :artifact="artifact" :expanded="ui.expandedSegments" />
    <WebBody v-else-if="type === 'web'" :artifact="artifact" :expanded="webExpanded" />
    <WebBody v-else-if="deployment" :artifact="artifact" :deployment="deployment.state" expanded />
    <div v-else-if="type === 'image'" class="artifact-body artifact-image-body">
      <AuthImage v-if="artifact.url" :src="artifact.url" :alt="artifact.alt || artifactTitle(artifact)" class="artifact-image" />
      <a-empty v-else description="缺少图片地址" :image-style="{ height: '40px' }" />
      <small v-if="artifact.alt" class="artifact-caption">{{ artifact.alt }}</small>
    </div>
    <div v-else-if="type === 'point_cloud'" class="artifact-point-cloud-body">
      <PointCloudViewer v-if="artifact.url" :source-url="artifact.url" :source-label="artifact.source_label || artifactTitle(artifact)" />
      <a-empty v-else description="缺少点云文件地址" :image-style="{ height: '40px' }" />
    </div>
    <div v-else-if="type === 'robot_simulation'" class="artifact-body">
      <RobotSimulator v-if="artifact.url" :source-url="artifact.url" :compact="expandable" />
      <a-empty v-else description="缺少仿真数据地址" :image-style="{ height: '40px' }" />
    </div>
    <div v-else class="artifact-body" :class="`artifact-${type}-body`">
      <a-textarea v-if="docMode === 'edit'" v-model:value="docContent" :auto-size="{ minRows: 4, maxRows: 18 }" class="artifact-doc-editor" aria-label="编辑文档" />
      <a-empty v-else-if="!docContent" description="没有内容" :image-style="{ height: '40px' }" />
      <MarkdownContent v-else-if="type === 'message' || looksLikeMarkdownDoc(artifact)" class="artifact-doc-preview-md" :text="docContent" />
      <pre v-else class="artifact-doc-preview"><code>{{ docContent }}</code></pre>
    </div>

    <div v-if="selection" class="artifact-selection-bar">
      <span class="artifact-selection-hint">已选中 {{ selection.length }} 字符</span>
      <!-- 用 mousedown 处理，点击按钮前浏览器不会清空选区。 -->
      <a-button type="primary" size="small" @mousedown.prevent="editSelection"><template #icon><EditOutlined /></template>针对选区在聊天中修改</a-button>
    </div>
  </div>
</template>

<style scoped>
.artifact-card {
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
  background: var(--panel);
  margin-top: 8px;
}
.artifact-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--panel-soft);
  border-bottom: 1px solid var(--line);
  font-size: 13px;
}
.artifact-head-icon {
  color: var(--muted);
}
.artifact-title {
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 240px;
}
.artifact-type-tag {
  margin: 0;
}
.artifact-head-spacer {
  flex: 1;
}
.artifact-open-link,
.artifact-web-link {
  color: var(--accent);
  font-size: 12px;
  white-space: nowrap;
}
.artifact-body {
  padding: 12px;
}
.artifact-text {
  white-space: pre-wrap;
  word-break: break-word;
  margin: 0;
}
.artifact-image {
  max-width: 100%;
  border-radius: 8px;
  display: block;
}
.artifact-caption {
  display: block;
  margin-top: 6px;
  color: var(--muted);
}
.artifact-doc-editor :deep(textarea),
.artifact-doc-preview {
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 12.5px;
}
.artifact-doc-preview {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 420px;
  overflow: auto;
}
.artifact-doc-preview-md {
  max-height: 460px;
  overflow: auto;
}
.artifact-point-cloud-body {
  height: min(58vh, 560px);
  min-height: 360px;
}
.artifact-selection-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 8px 12px;
  border-top: 1px dashed var(--line);
  background: var(--hover);
}
.artifact-selection-hint {
  font-size: 12px;
  color: var(--muted);
}
</style>
