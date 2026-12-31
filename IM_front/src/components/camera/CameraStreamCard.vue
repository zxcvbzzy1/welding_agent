<script setup>
import { computed } from 'vue'
import { PauseCircleOutlined, PlayCircleOutlined, VideoCameraOutlined } from '@ant-design/icons-vue'

// 实时视频。
const props = defineProps({ service: { type: Object, required: true }, stream: { type: Object, required: true } })
const streamStatus = computed(() => ({
  idle: { color: 'default', text: '未启动' },
  negotiating: { color: 'processing', text: '连接中' },
  playing: { color: 'success', text: '实时播放' },
  disconnected: { color: 'warning', text: '已断开' },
  error: { color: 'error', text: '连接失败' },
}[props.stream.state] || { color: 'default', text: props.stream.state }))
</script>

<template>
  <article class="preview-card">
    <header class="preview-head">
      <div><VideoCameraOutlined /><strong>实时视频</strong></div>
      <div class="preview-actions">
        <a-tag :color="streamStatus.color">{{ streamStatus.text }}</a-tag>
        <a-button size="small" :disabled="!stream.startable" @click="stream.start()">
          <template #icon><PlayCircleOutlined /></template>
          启动
        </a-button>
        <a-button size="small" :disabled="stream.state === 'idle'" @click="stream.pause()">
          <template #icon><PauseCircleOutlined /></template>
          停止
        </a-button>
      </div>
    </header>
    <div class="video-stage">
      <video :ref="stream.attach" autoplay muted playsinline :class="{ 'video-visible': stream.state === 'playing' }"></video>
      <div v-if="stream.state !== 'playing'" class="video-placeholder">
        <a-spin v-if="stream.state === 'negotiating'" size="large" />
        <VideoCameraOutlined v-else class="placeholder-icon" />
        <strong>{{ stream.state === 'negotiating' ? '正在协商实时视频' : '实时视频未播放' }}</strong>
        <span v-if="stream.error">{{ stream.error }}</span>
        <span v-else-if="!service.camera">请先从左侧连接相机</span>
        <span v-else>点击“启动”重新建立 WebRTC 连接</span>
      </div>
      <div v-if="service.health?.rtc_peer_count != null" class="peer-count">服务端 {{ service.health.rtc_peer_count }} 个连接</div>
    </div>
  </article>
</template>
