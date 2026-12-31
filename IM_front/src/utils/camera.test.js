import test from 'node:test'
import assert from 'node:assert/strict'
import { captureOptions, parsePoints, pointCloudPath, poseMatrix, transformationOf } from './camera.js'

const base = { textured: true, customReferenceFrame: false, maxPoints: 0, coordinateTransformMode: 'pose',
  translationX: 1, translationY: 2, translationZ: 3, rotationX: 0, rotationY: 0, rotationZ: 90 }

test('位姿换算成矩阵', () => {
  const rounded = poseMatrix(base).map(row => row.map(value => Math.round(value * 1e6) / 1e6 + 0))
  assert.deepEqual(rounded, [[0, -1, 0, 1], [1, 0, 0, 2], [0, 0, 1, 3], [0, 0, 0, 1]])
})

test('只提交打开了的采集参数', () => {
  assert.deepEqual(captureOptions(base).parameters, {})
  assert.equal(captureOptions(base).transformation, null)
  const options = captureOptions({ ...base, depthRangeEnabled: true, depthMinMm: 100, depthMaxMm: 900,
    exposureEnabled: true, exposureSequence: '5，10', noiseRemoval: 'Weak' })
  assert.deepEqual(options.parameters, { depth_range: { min_mm: 100, max_mm: 900 }, exposure_sequence_ms: [5, 10], noise_removal: 'Weak' })
})

test('填写有误时说明原因', () => {
  assert.throws(() => captureOptions({ ...base, depthRangeEnabled: true, depthMinMm: 9, depthMaxMm: 9 }), /深度下限/)
  assert.throws(() => captureOptions({ ...base, roiEnabled: true, roiWidth: 0, roiHeight: 5 }), /ROI/)
  assert.throws(() => captureOptions({ ...base, exposureEnabled: true, exposureSequence: '5, a' }), /曝光/)
  const matrix = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 1, 1]]
  assert.throws(() => captureOptions({ ...base, coordinateTransformEnabled: true, coordinateTransformMode: 'matrix', transformationMatrix: matrix }), /末行/)
})

test('矩阵模式使用填写的矩阵', () => {
  const matrix = [['1', 0, 0, 5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
  assert.deepEqual(transformationOf({ coordinateTransformMode: 'matrix', transformationMatrix: matrix })[0], [1, 0, 0, 5])
})

test('逐行解析坐标，并指出有误的行', () => {
  assert.deepEqual(parsePoints('1, 2 3\n\n4，5，6'), [{ x: 1, y: 2, z: 3 }, { x: 4, y: 5, z: 6 }])
  assert.throws(() => parsePoints('1,2,3\n1,2'), /第 2 行/)
  assert.throws(() => parsePoints(' '), /至少/)
})

test('优先预览转换后的纹理点云', () => {
  assert.equal(pointCloudPath({ point_cloud: 'a', transformed_point_cloud: 'b' }), 'b')
  assert.equal(pointCloudPath({ image_2d: 'a' }), '')
})
