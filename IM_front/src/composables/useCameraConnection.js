import { reactive } from 'vue'
import { Modal, message } from 'ant-design-vue'
import { cameraErrorMessage, connectCamera, disconnectCamera } from '@/api/camera'
import { useCameraStore } from '@/stores/camera'

/** 连接和断开相机。 */
export function useCameraConnection(service, stream) {
  const store = useCameraStore()
  const busy = reactive({ connecting: false, disconnecting: false })

  async function connect(serialNumber) {
    if (!serialNumber || busy.connecting) return
    busy.connecting = true
    try {
      const camera = await connectCamera(store.settings.serviceBaseUrl, serialNumber)
      service.setCamera(camera)
      if (service.health) Object.assign(service.health, { camera_connected: true, camera_serial_number: camera.serial_number })
      message.success(`已连接相机 ${camera.serial_number}`)
      await stream.start()
    } catch (reason) {
      message.error(cameraErrorMessage(reason, '连接相机失败'))
    } finally {
      busy.connecting = false
    }
  }

  async function disconnect() {
    busy.disconnecting = true
    try {
      await stream.stop()
      await disconnectCamera(store.settings.serviceBaseUrl)
      service.setCamera(null)
      if (service.health) Object.assign(service.health, { camera_connected: false, camera_serial_number: null, rtc_peer_count: 0 })
      message.success('相机已断开')
    } catch (reason) {
      message.error(cameraErrorMessage(reason, '断开相机失败'))
      throw reason
    } finally {
      busy.disconnecting = false
    }
  }

  function confirmDisconnect() {
    Modal.confirm({
      title: '断开当前相机？',
      content: '该操作会关闭微服务上的所有实时视频连接，可能影响其他客户端。',
      okText: '确认断开', okType: 'danger', cancelText: '取消', onOk: disconnect,
    })
  }
  return { busy, connect, confirmDisconnect }
}
