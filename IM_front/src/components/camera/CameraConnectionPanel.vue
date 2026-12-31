<script setup>
import { computed } from 'vue'
import { CameraOutlined, PoweroffOutlined } from '@ant-design/icons-vue'
import { useCameraConnection } from '@/composables/useCameraConnection'

// 选择、连接和断开相机。
const draft = defineModel('draft', { type: Object, required: true })
const props = defineProps({ service: { type: Object, required: true }, stream: { type: Object, required: true } })
const { busy, connect, confirmDisconnect } = useCameraConnection(props.service, props.stream)
const cameraOptions = computed(() => props.service.cameras.map((camera) => ({
  value: camera.serial_number,
  label: `${camera.device_name || camera.model || '相机'} · ${camera.serial_number}`,
})))
</script>

<template>
  <section class="control-section">
    <div class="section-heading">
      <CameraOutlined />
      <strong>相机连接</strong>
      <span class="section-spacer"></span>
      <a-button type="text" size="small" :loading="service.discovering" :disabled="service.state !== 'online'" @click="service.discover({ notify: true })">
        刷新
      </a-button>
    </div>
    <label class="field-label">首选相机</label>
    <a-select
      v-model:value="draft.preferredSerialNumber"
      class="camera-select"
      :options="cameraOptions"
      :loading="service.discovering"
      :disabled="service.state !== 'online' || Boolean(service.camera)"
      placeholder="请选择发现的相机"
    />
    <div v-if="service.camera" class="connected-camera">
      <div class="connected-camera-top">
        <span class="online-dot"></span>
        <strong>{{ service.camera.device_name || service.camera.model || '已连接相机' }}</strong>
      </div>
      <dl>
        <div><dt>序列号</dt><dd>{{ service.camera.serial_number }}</dd></div>
        <div><dt>地址</dt><dd>{{ service.camera.ip_address }}:{{ service.camera.port }}</dd></div>
        <div><dt>固件</dt><dd>{{ service.camera.firmware_version || '—' }}</dd></div>
      </dl>
    </div>
    <a-empty v-else-if="!service.discovering && service.state === 'online' && service.cameras.length === 0" description="未发现相机" :image-style="{ height: '36px' }" />
    <div class="connection-actions">
      <a-button
        v-if="!service.camera"
        type="primary"
        block
        :loading="busy.connecting"
        :disabled="service.state !== 'online' || !draft.preferredSerialNumber"
        @click="connect(draft.preferredSerialNumber)"
      >
        <template #icon><PoweroffOutlined /></template>
        连接相机
      </a-button>
      <a-button v-else danger block :loading="busy.disconnecting" @click="confirmDisconnect">
        <template #icon><PoweroffOutlined /></template>
        断开相机
      </a-button>
    </div>
  </section>
</template>
