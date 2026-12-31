// 相机页用到的参数整理和坐标计算。
export const serviceStatus = {
  checking: { color: 'processing', text: '检测中' },
  online: { color: 'success', text: '服务在线' },
  offline: { color: 'error', text: '服务离线' },
}

export const captureKindLabels = {
  '2d': '2D 图像',
  depth: '深度图',
  'point-cloud': '点云',
  all: '全部数据',
}

export const fileLabels = {
  image_2d: '2D 图像',
  depth_map: '深度图',
  point_cloud: '无纹理点云',
  textured_point_cloud: '纹理点云',
  transformed_point_cloud: '转换后点云',
  transformed_textured_point_cloud: '转换后纹理点云',
}

const radians = (degrees) => Number(degrees || 0) * Math.PI / 180

/** 由平移和旋转得到 4×4 矩阵，旋转按 Rz · Ry · Rx 合成。 */
export function poseMatrix(draft) {
  const [rx, ry, rz] = [draft.rotationX, draft.rotationY, draft.rotationZ].map(radians)
  const sx = Math.sin(rx); const cx = Math.cos(rx)
  const sy = Math.sin(ry); const cy = Math.cos(ry)
  const sz = Math.sin(rz); const cz = Math.cos(rz)
  return [
    [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx, Number(draft.translationX || 0)],
    [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx, Number(draft.translationY || 0)],
    [-sy, cy * sx, cy * cx, Number(draft.translationZ || 0)],
    [0, 0, 0, 1],
  ]
}

export function transformationOf(draft) {
  return draft.coordinateTransformMode === 'matrix'
    ? draft.transformationMatrix.map((row) => row.map(Number))
    : poseMatrix(draft)
}

export function formatMatrixValue(value) {
  const number = Math.abs(value) < 1e-12 ? 0 : value
  return Number(number.toFixed(6))
}

export function pointCloudPath(files) {
  return files?.transformed_textured_point_cloud
    || files?.transformed_point_cloud
    || files?.textured_point_cloud
    || files?.point_cloud
    || ''
}

function depthRange(draft) {
  if (Number(draft.depthMinMm) >= Number(draft.depthMaxMm)) throw new Error('深度下限必须小于深度上限')
  return { min_mm: Number(draft.depthMinMm), max_mm: Number(draft.depthMaxMm) }
}

function region(draft) {
  if (Number(draft.roiWidth) <= 0 || Number(draft.roiHeight) <= 0) throw new Error('ROI 宽度和高度必须大于 0')
  return { x: Number(draft.roiX), y: Number(draft.roiY), width: Number(draft.roiWidth), height: Number(draft.roiHeight) }
}

function exposureSequence(draft) {
  const sequence = String(draft.exposureSequence).split(/[,，\s]+/).filter(Boolean).map(Number)
  if (!sequence.length || sequence.some((value) => !Number.isFinite(value) || value <= 0)) {
    throw new Error('曝光序列请输入以逗号分隔的正数（毫秒）')
  }
  return sequence
}

function captureParameters(draft) {
  const parameters = {}
  if (draft.depthRangeEnabled) parameters.depth_range = depthRange(draft)
  if (draft.roiEnabled) parameters.roi = region(draft)
  if (draft.exposureEnabled) parameters.exposure_sequence_ms = exposureSequence(draft)
  if (draft.surfaceSmoothing) parameters.surface_smoothing = draft.surfaceSmoothing
  if (draft.noiseRemoval) parameters.noise_removal = draft.noiseRemoval
  if (draft.outlierRemoval) parameters.outlier_removal = draft.outlierRemoval
  if (draft.edgePreservation) parameters.edge_preservation = draft.edgePreservation
  return parameters
}

function validTransformation(matrix) {
  return matrix.length === 4
    && matrix.every((row) => row.length === 4 && row.every((value) => Number.isFinite(value)))
    && matrix[3].every((value, index) => Math.abs(value - [0, 0, 0, 1][index]) <= 1e-9)
}

/** 把界面上的配置整理成采集请求的参数，填写有误时抛出原因。 */
export function captureOptions(draft) {
  const parameters = captureParameters(draft)
  const transformation = draft.coordinateTransformEnabled ? transformationOf(draft) : null
  if (transformation && !validTransformation(transformation)) {
    throw new Error('转换矩阵必须是有效的齐次 4×4 矩阵，末行为 0, 0, 0, 1')
  }
  return {
    textured: draft.textured, customReferenceFrame: draft.customReferenceFrame, maxPoints: draft.maxPoints,
    parameters, transformation,
  }
}

/** 每行一个 X, Y, Z 坐标。 */
export function parsePoints(text) {
  const rows = String(text).split(/\r?\n/).filter((line) => line.trim())
  if (!rows.length) throw new Error('请至少输入一个坐标点')
  return rows.map((line, index) => {
    const values = line.trim().split(/[,，\s]+/).map(Number)
    if (values.length !== 3 || values.some((value) => !Number.isFinite(value))) {
      throw new Error(`第 ${index + 1} 行不是有效的 X, Y, Z 坐标`)
    }
    return { x: values[0], y: values[1], z: values[2] }
  })
}
