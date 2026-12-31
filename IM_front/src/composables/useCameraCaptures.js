import { reactive } from 'vue'
import { Modal, message } from 'ant-design-vue'
import { cameraErrorMessage, cameraFileUrl, captureCamera, downloadCameraFile } from '@/api/camera'
import { useCameraStore } from '@/stores/camera'
import { captureKindLabels, captureOptions, pointCloudPath } from '@/utils/camera'
import { saveBlob } from '@/utils/download'

function newLocalId() {
  return window.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/** 采集、预览和下载。采集记录只保存在当前浏览器。 */
export function useCameraCaptures(draft) {
  const store = useCameraStore()
  const captures = reactive({ busy: '', downloading: '', previewUrl: '', previewLabel: '' })

  function preview(capture) {
    const path = pointCloudPath(capture.files)
    if (!path) return
    try {
      captures.previewUrl = cameraFileUrl(capture.serviceBaseUrl, path)
      captures.previewLabel = path.split('/').pop() || '点云预览'
    } catch (reason) {
      message.error(reason?.message || '点云文件地址无效')
    }
  }
  function clearPreview() { Object.assign(captures, { previewUrl: '', previewLabel: '' }) }

  async function run(kind) {
    if (captures.busy) return
    captures.busy = kind
    const serviceBaseUrl = store.settings.serviceBaseUrl
    try {
      const result = await captureCamera(serviceBaseUrl, kind, ['point-cloud', 'all'].includes(kind) ? captureOptions(draft.value) : {})
      const capture = {
        localId: newLocalId(), kind, captureId: result.capture_id, capturedAt: result.captured_at,
        files: result.files || {}, serviceBaseUrl, pointCloud: result.point_cloud || null,
      }
      store.addCapture(capture)
      preview(capture)
      message.success(`${captureKindLabels[kind]}采集完成`)
    } catch (reason) {
      message.error(cameraErrorMessage(reason, `${captureKindLabels[kind]}采集失败`))
    } finally {
      captures.busy = ''
    }
  }

  async function download(capture, fileType, path) {
    if (captures.downloading) return
    captures.downloading = `${capture.localId}:${fileType}`
    try {
      const { blob, filename } = await downloadCameraFile(capture.serviceBaseUrl, path)
      saveBlob(blob, filename)
    } catch (reason) {
      message.error(cameraErrorMessage(reason, '文件下载失败，记录可能已经失效'))
    } finally {
      captures.downloading = ''
    }
  }

  function remove(capture) {
    try { store.removeCapture(capture) } catch (reason) { message.error(reason?.message || '删除本地记录失败') }
  }
  function confirmClear() {
    Modal.confirm({
      title: '清空最近采集记录？',
      content: '只会清除浏览器中的下载引用，不会删除微服务上的文件。',
      okText: '清空', okType: 'danger', cancelText: '取消', onOk: () => store.clearCaptureHistory(),
    })
  }
  return Object.assign(captures, { preview, clearPreview, run, download, remove, confirmClear })
}
