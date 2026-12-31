import { onBeforeUnmount, onMounted, reactive } from 'vue'
import { message } from 'ant-design-vue'
import { cameraErrorMessage, discoverCameras, getCameraHealth, getCurrentCamera } from '@/api/camera'
import { useCameraStore } from '@/stores/camera'

const POLL_MS = 10000

/** 页面打开期间定时执行 check，离开时执行 leave。 */
function usePolling(check, leave) {
  let timer = 0
  let left = false
  onMounted(async () => {
    await check({ includeDiscovery: true })
    if (!left) timer = window.setInterval(() => check(), POLL_MS)
  })
  onBeforeUnmount(() => {
    left = true
    window.clearInterval(timer)
    leave()
  })
}

/** 相机微服务和当前相机的状态，每 10 秒检查一次。draft 是界面上还没有保存的配置。 */
export function useCameraService(draft, stream) {
  const store = useCameraStore()
  const service = reactive({ state: 'checking', error: '', health: null, cameras: [], camera: null, discovering: false })
  const baseUrl = () => store.settings.serviceBaseUrl
  let probing = false
  let disposed = false

  function setCamera(camera) {
    service.camera = camera
    stream.available = Boolean(camera) && service.state === 'online'
  }

  async function discover({ notify = false } = {}) {
    if (service.discovering || service.state !== 'online') return
    service.discovering = true
    try {
      service.cameras = await discoverCameras(baseUrl())
      if (!draft.value.preferredSerialNumber && service.cameras.length === 1) {
        draft.value.preferredSerialNumber = service.cameras[0].serial_number
      }
      if (notify) message.success(`发现 ${service.cameras.length} 台相机`)
    } catch (reason) {
      if (notify) message.error(cameraErrorMessage(reason, '相机发现失败'))
    } finally {
      service.discovering = false
    }
  }

  async function syncCamera({ camera_connected: connected, camera_serial_number: serial }) {
    if (!connected) {
      setCamera(null)
      return stream.stop()
    }
    try {
      setCamera(service.camera?.serial_number === serial ? service.camera : await getCurrentCamera(baseUrl()))
    } catch (reason) {
      setCamera(null)
      service.error = cameraErrorMessage(reason, '无法读取当前相机')
      return
    }
    await stream.autoStart()
  }

  async function reset(state, error = '') {
    Object.assign(service, { state, error, health: null, cameras: [] })
    setCamera(null)
    await stream.stop()
  }

  async function probe({ includeDiscovery = false, notify = false } = {}) {
    if (probing || disposed) return
    probing = true
    const wasOffline = service.state === 'offline'
    if (!service.health) service.state = 'checking'
    try {
      const health = await getCameraHealth(baseUrl())
      if (disposed) return
      Object.assign(service, { health, state: 'online', error: health.stream_last_error || '' })
      await syncCamera(health)
      if (includeDiscovery || wasOffline) await discover()
      if (notify) message.success('相机服务连接正常')
    } catch (reason) {
      if (disposed) return
      await reset('offline', cameraErrorMessage(reason, '无法连接相机服务'))
      if (notify) message.error(service.error)
    } finally {
      probing = false
    }
  }

  usePolling(probe, () => {
    disposed = true
    stream.dispose()
  })
  return Object.assign(service, { discover, probe, reset, setCamera })
}
