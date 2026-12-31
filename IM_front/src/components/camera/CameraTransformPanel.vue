<script setup>
import { computed } from 'vue'
import { SwapOutlined } from '@ant-design/icons-vue'
import { formatMatrixValue, poseMatrix } from '@/utils/camera'

// 点云坐标转换的参数。
const draft = defineModel('draft', { type: Object, required: true })
const matrix = computed(() => poseMatrix(draft.value))
</script>

<template>
  <section class="control-section">
    <div class="section-heading">
      <SwapOutlined />
      <strong>坐标转换</strong>
    </div>
    <div class="switch-row">
      <div><strong>生成转换后 PLY</strong><span>原始 PLY 仍会保留</span></div>
      <a-switch v-model:checked="draft.coordinateTransformEnabled" />
    </div>
    <a-radio-group v-model:value="draft.coordinateTransformMode" class="transform-mode" button-style="solid" size="small">
      <a-radio-button value="pose">位姿</a-radio-button>
      <a-radio-button value="matrix">4×4 矩阵</a-radio-button>
    </a-radio-group>

    <template v-if="draft.coordinateTransformMode === 'pose'">
      <div class="coordinate-caption">平移 XYZ（mm）</div>
      <div class="three-column-fields">
        <a-input-number v-model:value="draft.translationX" placeholder="X" />
        <a-input-number v-model:value="draft.translationY" placeholder="Y" />
        <a-input-number v-model:value="draft.translationZ" placeholder="Z" />
      </div>
      <div class="coordinate-caption">旋转 XYZ（°），按 Rz · Ry · Rx 合成</div>
      <div class="three-column-fields">
        <a-input-number v-model:value="draft.rotationX" placeholder="Rx" />
        <a-input-number v-model:value="draft.rotationY" placeholder="Ry" />
        <a-input-number v-model:value="draft.rotationZ" placeholder="Rz" />
      </div>
      <div class="matrix-preview">
        <span v-for="(value, index) in matrix.flat()" :key="index">{{ formatMatrixValue(value) }}</span>
      </div>
    </template>
    <div v-else class="matrix-editor">
      <a-input-number
        v-for="cell in 16"
        :key="cell"
        v-model:value="draft.transformationMatrix[Math.floor((cell - 1) / 4)][(cell - 1) % 4]"
        :controls="false"
      />
    </div>
    <p class="scope-note">矩阵语义：目标坐标 = 矩阵 × 当前点云坐标。</p>
  </section>
</template>
