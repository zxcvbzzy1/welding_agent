<script setup>
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { SwapOutlined } from '@ant-design/icons-vue'
import { cameraErrorMessage, transformCameraPoints } from '@/api/camera'
import { useCameraStore } from '@/stores/camera'
import { formatMatrixValue, parsePoints, transformationOf } from '@/utils/camera'

// 用当前的转换参数换算手工输入的坐标。
const props = defineProps({ draft: { type: Object, required: true } })
const cameraStore = useCameraStore()
const manualPointsText = ref('0, 0, 0')
const transformedPoints = ref([])
const transformBusy = ref(false)

async function runPointTransform() {
  if (transformBusy.value) return
  transformBusy.value = true
  try {
    const result = await transformCameraPoints(
      cameraStore.settings.serviceBaseUrl,
      parsePoints(manualPointsText.value),
      transformationOf(props.draft),
    )
    transformedPoints.value = result.points || []
    message.success(`已转换 ${transformedPoints.value.length} 个坐标点`)
  } catch (reason) {
    message.error(cameraErrorMessage(reason, reason?.message || '坐标转换失败'))
  } finally {
    transformBusy.value = false
  }
}
</script>

<template>
  <article class="transform-card">
    <header class="history-head">
      <div><SwapOutlined /><strong>手工坐标转换</strong><span>每行输入 X, Y, Z</span></div>
      <a-button type="primary" size="small" :loading="transformBusy" @click="runPointTransform">执行转换</a-button>
    </header>
    <div class="manual-transform-body">
      <div>
        <label class="field-label">源坐标（mm）</label>
        <a-textarea v-model:value="manualPointsText" :rows="5" placeholder="100, 200, 300&#10;120, 220, 320" />
      </div>
      <div>
        <label class="field-label">转换结果</label>
        <div class="transform-result">
          <a-empty v-if="transformedPoints.length === 0" description="尚未执行转换" :image-style="{ height: '32px' }" />
          <code v-for="(point, index) in transformedPoints" v-else :key="index">
            {{ index + 1 }}: {{ formatMatrixValue(point.x) }}, {{ formatMatrixValue(point.y) }}, {{ formatMatrixValue(point.z) }}
          </code>
        </div>
      </div>
    </div>
  </article>
</template>
