<script setup>
import { CloudOutlined, DeleteOutlined, DownloadOutlined, HistoryOutlined, PictureOutlined } from '@ant-design/icons-vue'
import { useCameraStore } from '@/stores/camera'
import { captureKindLabels, fileLabels, pointCloudPath } from '@/utils/camera'

// 当前浏览器里最近的采集记录。
defineProps({ captures: { type: Object, required: true } })
const cameraStore = useCameraStore()

function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}
</script>

<template>
  <article class="history-card">
    <header class="history-head">
      <div>
        <HistoryOutlined />
        <strong>最近采集</strong>
        <span>{{ cameraStore.captureHistory.length }} / 20</span>
      </div>
      <a-button v-if="cameraStore.captureHistory.length" type="text" danger size="small" @click="captures.confirmClear">
        <template #icon><DeleteOutlined /></template>
        清空记录
      </a-button>
    </header>

    <a-empty v-if="cameraStore.captureHistory.length === 0" description="暂无采集记录" :image-style="{ height: '48px' }" />
    <div v-else class="history-list">
      <div v-for="capture in cameraStore.captureHistory" :key="capture.localId || `${capture.serviceBaseUrl}:${capture.captureId}`" class="history-item">
        <div class="history-summary">
          <div class="history-icon"><CloudOutlined v-if="pointCloudPath(capture.files)" /><PictureOutlined v-else /></div>
          <div>
            <strong>{{ captureKindLabels[capture.kind] || capture.kind }}</strong>
            <span>{{ formatDate(capture.capturedAt) }} · {{ capture.captureId }}</span>
            <small v-if="capture.pointCloud">
              点数 {{ capture.pointCloud.saved_points.toLocaleString() }} / {{ capture.pointCloud.original_points.toLocaleString() }}
            </small>
            <small :title="capture.serviceBaseUrl">{{ capture.serviceBaseUrl }}</small>
          </div>
        </div>
        <div class="file-actions">
          <a-button v-if="pointCloudPath(capture.files)" size="small" @click="captures.preview(capture)">
            <template #icon><CloudOutlined /></template>
            预览
          </a-button>
          <a-button
            v-for="(path, fileType) in capture.files"
            :key="fileType"
            size="small"
            :loading="captures.downloading === `${capture.localId}:${fileType}`"
            :disabled="Boolean(captures.downloading)"
            @click="captures.download(capture, fileType, path)"
          >
            <template #icon><DownloadOutlined /></template>
            {{ fileLabels[fileType] || fileType }}
          </a-button>
          <a-button type="text" danger size="small" aria-label="删除记录" @click="captures.remove(capture)">
            <template #icon><DeleteOutlined /></template>
          </a-button>
        </div>
      </div>
    </div>
  </article>
</template>
