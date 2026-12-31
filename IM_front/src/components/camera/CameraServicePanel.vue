<script setup>
import { ApiOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import { useCameraStore } from '@/stores/camera'
import { serviceStatus } from '@/utils/camera'

// 相机微服务的地址和状态。
const draft = defineModel('draft', { type: Object, required: true })
defineProps({ service: { type: Object, required: true } })
const cameraStore = useCameraStore()
</script>

<template>
  <section class="control-section">
    <div class="section-heading">
      <ApiOutlined />
      <strong>微服务</strong>
      <a-tag :color="serviceStatus[service.state].color" size="small">{{ serviceStatus[service.state].text }}</a-tag>
    </div>
    <label class="field-label" for="camera-service-url">服务地址</label>
    <a-input id="camera-service-url" v-model:value="draft.serviceBaseUrl" placeholder="http://10.42.0.1:7899" />
    <div class="field-meta">当前运行：{{ cameraStore.settings.serviceBaseUrl }}</div>
    <a-alert v-if="service.error" class="compact-alert" type="warning" :message="service.error" show-icon />
    <a-button block :loading="service.state === 'checking'" @click="service.probe({ includeDiscovery: true, notify: true })">
      <template #icon><ReloadOutlined /></template>
      重新检测
    </a-button>
  </section>
</template>
