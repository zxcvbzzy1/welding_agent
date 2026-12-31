<script setup>
import { computed, ref } from 'vue'
import { message } from 'ant-design-vue'
import { CloudOutlined, SaveOutlined, VideoCameraOutlined } from '@ant-design/icons-vue'
import PointCloudViewer from '@/components/PointCloudViewer.vue'
import CameraCaptureHistory from '@/components/camera/CameraCaptureHistory.vue'
import CameraCapturePanel from '@/components/camera/CameraCapturePanel.vue'
import CameraConnectionPanel from '@/components/camera/CameraConnectionPanel.vue'
import CameraManualTransform from '@/components/camera/CameraManualTransform.vue'
import CameraServicePanel from '@/components/camera/CameraServicePanel.vue'
import CameraStreamCard from '@/components/camera/CameraStreamCard.vue'
import CameraTransformPanel from '@/components/camera/CameraTransformPanel.vue'
import { normalizeCameraBaseUrl } from '@/api/camera'
import { useCameraCaptures } from '@/composables/useCameraCaptures'
import { useCameraService } from '@/composables/useCameraService'
import { useCameraStream } from '@/composables/useCameraStream'
import { useCameraStore } from '@/stores/camera'
import { serviceStatus } from '@/utils/camera'
import '@/assets/camera.css'

const cameraStore = useCameraStore()
const savedSettings = () => JSON.parse(JSON.stringify(cameraStore.settings))
// 界面上的配置保存后才用于连接，采集参数和坐标转换立即生效。
const draft = ref(savedSettings())
const stream = useCameraStream()
const service = useCameraService(draft, stream)
const captures = useCameraCaptures(draft)
const isDirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(cameraStore.settings))
const mixedContentWarning = computed(() => (
  window.location.protocol === 'https:'
  && String(cameraStore.settings.serviceBaseUrl).startsWith('http:')
))

async function saveSettings() {
  try {
    const serviceBaseUrl = normalizeCameraBaseUrl(draft.value.serviceBaseUrl)
    const baseChanged = serviceBaseUrl !== cameraStore.settings.serviceBaseUrl
    cameraStore.saveSettings({ ...draft.value, serviceBaseUrl })
    draft.value = savedSettings()
    message.success('相机配置已保存到当前浏览器')
    if (!baseChanged) return
    stream.suppressed = false
    captures.clearPreview()
    await service.reset('checking')
    await service.probe({ includeDiscovery: true })
  } catch (reason) {
    message.error(reason?.message || '相机配置保存失败')
  }
}
</script>

<template>
  <main class="camera-page">
    <header class="camera-page-head">
      <div class="page-title">
        <div class="page-title-icon"><VideoCameraOutlined /></div>
        <div>
          <span class="page-kicker">CAMERA WORKBENCH</span>
          <h1>相机管理</h1>
          <p>管理 Mech-Eye 连接、实时画面、采集文件与点云预览</p>
        </div>
      </div>
      <div class="page-head-actions">
        <a-tag v-if="isDirty" color="orange">配置未保存</a-tag>
        <a-tag :color="serviceStatus[service.state].color">{{ serviceStatus[service.state].text }}</a-tag>
        <a-button type="primary" :disabled="!isDirty" @click="saveSettings">
          <template #icon><SaveOutlined /></template>
          保存配置
        </a-button>
      </div>
    </header>

    <a-alert
      v-if="mixedContentWarning"
      class="camera-warning"
      type="warning"
      show-icon
      message="当前页面使用 HTTPS，但相机服务使用 HTTP；浏览器可能拦截请求，请为服务配置 HTTPS 或通过同源代理访问。"
    />

    <div class="camera-workspace">
      <aside class="camera-controls">
        <CameraServicePanel v-model:draft="draft" :service="service" />
        <CameraConnectionPanel v-model:draft="draft" :service="service" :stream="stream" />
        <CameraCapturePanel v-model:draft="draft" :captures="captures" :connected="Boolean(service.camera)" />
        <CameraTransformPanel v-model:draft="draft" />
      </aside>

      <section class="camera-main">
        <div class="preview-grid">
          <CameraStreamCard :service="service" :stream="stream" />
          <article class="preview-card">
            <header class="preview-head">
              <div><CloudOutlined /><strong>点云预览</strong></div>
              <span class="preview-hint">拖拽旋转 · 滚轮缩放 · 右键平移</span>
            </header>
            <div class="cloud-stage">
              <PointCloudViewer :source-url="captures.previewUrl" :source-label="captures.previewLabel" />
            </div>
          </article>
        </div>
        <CameraManualTransform :draft="draft" />
        <CameraCaptureHistory :captures="captures" />
      </section>
    </div>
  </main>
</template>
