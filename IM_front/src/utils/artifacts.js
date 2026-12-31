import { message } from 'ant-design-vue'
import http from '@/api/http'
import { artifactApi } from '@/api/im'
import { fetchPointCloud } from '@/api/pointCloud'
import { openLink, saveBlob } from './download.js'

const labels = { message: '消息', image: '图片', diff: 'Diff', document: '文档', web: '网页', deploy: '部署',
  point_cloud: '点云', robot_simulation: '机械臂仿真' }
const titles = { message: '消息', image: '图片', diff: '代码改动', document: '文档', web: '网页预览', deploy: '部署',
  point_cloud: '点云预览', robot_simulation: '机械臂轨迹仿真' }

export function artifactType(artifact) { return (artifact?.type || 'message').toLowerCase() }
export function artifactLabel(artifact) { return labels[artifactType(artifact)] || '产物' }
export function artifactTitle(artifact) { return artifact?.title || titles[artifactType(artifact)] || '产物' }
export function artifactPath(artifact) { return artifact?.file_path || artifact?.metadata?.file_path || '' }

/** 可以改完写回原文件的产物。写回时用 base_sha 检查文件是否已被改过。 */
export function editableFile(artifact, runId) {
  const type = artifactType(artifact)
  const filePath = artifactPath(artifact)
  if (!runId || !filePath || !['document', 'diff'].includes(type)) return null
  return { run_id: runId, file_path: filePath, base_sha: artifact.metadata?.base_sha || '',
    content: (type === 'diff' ? artifact.after : artifact.content) ?? '' }
}

function filename(artifact) {
  const type = artifactType(artifact)
  if (type === 'point_cloud') return artifact.source_label || 'point_cloud.ply'
  const base = String(artifact.title || artifactPath(artifact) || type).replace(/[\\/:*?"<>|]/g, '_').trim() || type
  const extension = { document: artifact.format || 'txt', message: 'txt', diff: 'diff', web: 'html', robot_simulation: 'json' }[type]
  return base.includes('.') || !extension ? base : `${base}.${extension}`
}

async function downloadPointCloud(artifact) {
  try {
    saveBlob(new Blob([await fetchPointCloud(artifact.url)], { type: 'application/octet-stream' }), filename(artifact))
  } catch (error) {
    message.error(error?.message || '点云下载失败')
  }
}

/** 下载一个产物。content 是界面上修改过的内容。 */
export async function downloadArtifact(artifact, content) {
  // 点云可能来自相机服务，不能用带登录令牌的请求。下载失败的原因需要自己提示。
  if (artifactType(artifact) === 'point_cloud' && artifact.url) return downloadPointCloud(artifact)
  if (artifactType(artifact) === 'robot_simulation' && artifact.url) {
    const { item } = await http.get(artifact.url)
    return saveBlob(new Blob([JSON.stringify(item)], { type: 'application/json' }), filename(artifact))
  }
  const text = content ?? artifact.after ?? artifact.html ?? artifact.content
  if (!text && artifact.url?.startsWith('/api/im/')) {
    return saveBlob(await http.get(artifact.url, { responseType: 'blob' }), filename(artifact))
  }
  if (!text && artifact.url) return openLink(artifact.url)
  return saveBlob(new Blob([text || ''], { type: artifact.mime_type || 'text/plain;charset=utf-8' }), filename(artifact))
}

export async function downloadArtifacts(artifacts) {
  if (artifacts.length === 1) return downloadArtifact(artifacts[0])
  return saveBlob(await artifactApi.bundle({ artifacts, filename: '消息产物.zip' }), '消息产物.zip')
}

/** 产物里的地址由模型给出，只允许打开网页地址。 */
export function webUrl(value) {
  if (!value) return ''
  try {
    const url = new URL(value, window.location.href)
    return ['http:', 'https:'].includes(url.protocol) ? url.href : ''
  } catch { return '' }
}

/** 与本站同源的页面不能获得同源权限，否则它可以读取登录信息。 */
export function frameSandbox(url) {
  const base = 'allow-scripts allow-popups allow-forms'
  return url && new URL(url).origin !== window.location.origin ? `${base} allow-same-origin` : base
}
