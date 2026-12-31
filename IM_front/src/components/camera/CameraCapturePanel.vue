<script setup>
import { CloudDownloadOutlined, CloudOutlined, PictureOutlined, ScanOutlined } from '@ant-design/icons-vue'

// 采集参数和采集按钮。
const draft = defineModel('draft', { type: Object, required: true })
defineProps({ captures: { type: Object, required: true }, connected: Boolean })

const captureActions = [
  { kind: '2d', label: '采集 2D 图', icon: PictureOutlined },
  { kind: 'depth', label: '采集深度图', icon: ScanOutlined },
  { kind: 'point-cloud', label: '采集点云', icon: CloudOutlined },
  { kind: 'all', label: '采集全部', icon: CloudDownloadOutlined },
]

const processingOptions = [
  { value: '', label: '保持相机当前值' },
  { value: 'Off', label: '关闭' },
  { value: 'Weak', label: '弱' },
  { value: 'Normal', label: '标准' },
  { value: 'Strong', label: '强' },
]

const edgeOptions = [
  { value: '', label: '保持相机当前值' },
  { value: 'Sharp', label: '锐利' },
  { value: 'Normal', label: '标准' },
  { value: 'Smooth', label: '平滑' },
]
</script>

<template>
  <section class="control-section">
    <div class="section-heading">
      <ScanOutlined />
      <strong>采集配置</strong>
    </div>
    <div class="switch-row">
      <div><strong>纹理点云</strong><span>同时保存带颜色的 PLY</span></div>
      <a-switch v-model:checked="draft.textured" />
    </div>
    <div class="switch-row">
      <div><strong>自定义坐标系</strong><span>使用 Viewer 中配置的坐标系</span></div>
      <a-switch v-model:checked="draft.customReferenceFrame" />
    </div>
    <label class="field-label">最多保存点数</label>
    <a-input-number
      v-model:value="draft.maxPoints"
      class="full-number-input"
      :min="0"
      :step="50000"
      :precision="0"
      placeholder="0 表示全部点"
    />
    <div class="field-meta">0 表示全部；正整数表示均匀抽样后的最大点数</div>

    <details class="advanced-settings">
      <summary>单次采集参数</summary>
      <div class="switch-row compact-switch">
        <div><strong>深度范围</strong><span>仅保留指定距离（mm）</span></div>
        <a-switch v-model:checked="draft.depthRangeEnabled" size="small" />
      </div>
      <div v-if="draft.depthRangeEnabled" class="two-column-fields">
        <label><span>下限</span><a-input-number v-model:value="draft.depthMinMm" :min="0" :precision="0" /></label>
        <label><span>上限</span><a-input-number v-model:value="draft.depthMaxMm" :min="1" :precision="0" /></label>
      </div>

      <div class="switch-row compact-switch">
        <div><strong>3D ROI</strong><span>深度图与点云采集区域</span></div>
        <a-switch v-model:checked="draft.roiEnabled" size="small" />
      </div>
      <div v-if="draft.roiEnabled" class="two-column-fields">
        <label><span>X</span><a-input-number v-model:value="draft.roiX" :min="0" :precision="0" /></label>
        <label><span>Y</span><a-input-number v-model:value="draft.roiY" :min="0" :precision="0" /></label>
        <label><span>宽度</span><a-input-number v-model:value="draft.roiWidth" :min="1" :precision="0" /></label>
        <label><span>高度</span><a-input-number v-model:value="draft.roiHeight" :min="1" :precision="0" /></label>
      </div>

      <div class="switch-row compact-switch">
        <div><strong>3D 曝光序列</strong><span>HDR 可填写多个曝光时间</span></div>
        <a-switch v-model:checked="draft.exposureEnabled" size="small" />
      </div>
      <a-input
        v-if="draft.exposureEnabled"
        v-model:value="draft.exposureSequence"
        class="setting-control"
        placeholder="例如：5, 10"
        suffix="ms"
      />

      <label class="setting-select"><span>表面平滑</span><a-select v-model:value="draft.surfaceSmoothing" :options="processingOptions" /></label>
      <label class="setting-select"><span>噪声去除</span><a-select v-model:value="draft.noiseRemoval" :options="processingOptions" /></label>
      <label class="setting-select"><span>离群点去除</span><a-select v-model:value="draft.outlierRemoval" :options="processingOptions" /></label>
      <label class="setting-select"><span>边缘保留</span><a-select v-model:value="draft.edgePreservation" :options="edgeOptions" /></label>
      <p class="scope-note">以上参数只对本次采集生效，完成后恢复相机原值。</p>
    </details>
    <div class="capture-grid">
      <a-button
        v-for="action in captureActions"
        :key="action.kind"
        :loading="captures.busy === action.kind"
        :disabled="!connected || Boolean(captures.busy)"
        @click="captures.run(action.kind)"
      >
        <template #icon><component :is="action.icon" /></template>
        {{ action.label }}
      </a-button>
    </div>
  </section>
</template>
