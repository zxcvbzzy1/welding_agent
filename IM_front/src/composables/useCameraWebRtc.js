import { readonly, ref } from 'vue'
import {
  cameraRtcPeerUrl,
  closeRtcPeer,
  createRtcAnswer,
  getRtcConfiguration,
} from '@/api/camera'

function waitForIceGathering(connection, timeoutMs = 10000) {
  if (connection.iceGatheringState === 'complete') return Promise.resolve()
  return new Promise((resolve) => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      connection.removeEventListener('icegatheringstatechange', listener)
      resolve()
    }
    const listener = () => {
      if (connection.iceGatheringState === 'complete') finish()
    }
    const timer = window.setTimeout(finish, timeoutMs)
    connection.addEventListener('icegatheringstatechange', listener)
  })
}

function logSdpCandidates(label, sdp) {
  const candidates = String(sdp || '')
    .split(/\r?\n/)
    .filter((line) => line.startsWith('a=candidate:'))

  console.group(`[WebRTC] ${label} SDP candidates (${candidates.length})`)
  if (candidates.length) {
    candidates.forEach((candidate) => console.log(candidate))
  } else {
    console.warn(`完整 ${label} SDP 中没有 a=candidate 行`)
  }
  console.groupEnd()
}

function reasonText(reason, fallback) {
  return reason?.response?.data?.detail || reason?.message || fallback
}

/** 只接收 H.264 视频。浏览器不支持时返回 false。 */
function receiveH264(pc) {
  const transceiver = pc.addTransceiver('video', { direction: 'recvonly' })
  const codecs = RTCRtpReceiver.getCapabilities?.('video')?.codecs
    ?.filter((codec) => codec.mimeType.toLowerCase() === 'video/h264') || []
  if (!codecs.length) return false
  transceiver.setCodecPreferences(codecs)
  return true
}

function playTrack(video, { track, streams, receiver }) {
  if (!video) return
  if ('playoutDelayHint' in receiver) receiver.playoutDelayHint = 0
  if ('jitterBufferTarget' in receiver) receiver.jitterBufferTarget = 0
  video.srcObject = streams[0] || new MediaStream([track])
  video.play().catch(() => {})
}

function detachVideo(video) {
  if (!video) return
  const stream = video.srcObject
  if (stream instanceof MediaStream) {
    for (const track of stream.getTracks()) track.stop()
  }
  video.srcObject = null
}

/** 交换 SDP，返回服务端的连接编号。active 为 false 时表示这次连接已经被新的操作取代。 */
async function negotiate(pc, baseUrl, active, onPeer) {
  await pc.setLocalDescription(await pc.createOffer())
  await waitForIceGathering(pc)
  if (!active() || !pc.localDescription) return
  logSdpCandidates('OFFER', pc.localDescription.sdp)

  const answer = await createRtcAnswer(baseUrl, pc.localDescription)
  if (!active()) {
    if (answer.peer_id) closeRtcPeer(baseUrl, answer.peer_id).catch(() => {})
    return
  }
  onPeer(answer.peer_id)
  logSdpCandidates('ANSWER', answer.sdp)
  await pc.setRemoteDescription({ sdp: answer.sdp, type: answer.type })
}

const connectionStates = {
  connected: ['playing', ''],
  failed: ['error', 'WebRTC ICE 连接失败，请检查 STUN/TURN 配置及 UDP/防火墙策略'],
  disconnected: ['disconnected', '实时视频连接已断开'],
}

export function useCameraWebRtc(videoRef) {
  const state = ref('idle')
  const error = ref('')
  let connection = null
  let peerId = ''
  let connectedBaseUrl = ''
  let generation = 0

  function show(next, text = '') {
    state.value = next
    error.value = text
  }

  /** 关闭本地连接，返回需要通知服务端关闭的连接。 */
  function teardown() {
    generation += 1
    const previous = { id: peerId, baseUrl: connectedBaseUrl }
    connection?.close()
    connection = null
    peerId = ''
    connectedBaseUrl = ''
    detachVideo(videoRef.value)
    return previous.id && previous.baseUrl ? previous : null
  }

  async function stop() {
    const previous = teardown()
    show('idle')
    // 服务端也会清理断开的连接，通知失败不影响本地关闭。
    if (previous) await closeRtcPeer(previous.baseUrl, previous.id).catch(() => {})
  }

  function connect(baseUrl, configuration, active) {
    const pc = new RTCPeerConnection(configuration)
    if (!receiveH264(pc)) {
      pc.close()
      show('error', '当前浏览器不支持 WebRTC H.264')
      return null
    }
    connection = pc
    connectedBaseUrl = baseUrl
    pc.ontrack = (event) => { if (active()) playTrack(videoRef.value, event) }
    pc.onconnectionstatechange = () => {
      if (active() && connectionStates[pc.connectionState]) show(...connectionStates[pc.connectionState])
    }
    return pc
  }

  async function start(baseUrl) {
    await stop()
    const token = ++generation
    const active = () => token === generation
    show('negotiating')
    let fallback = '无法读取 WebRTC ICE 配置'
    try {
      const configuration = await getRtcConfiguration(baseUrl)
      if (!active()) return
      fallback = 'WebRTC 协商失败'
      const pc = connect(baseUrl, configuration, active)
      if (pc) await negotiate(pc, baseUrl, active, (id) => { peerId = id })
    } catch (reason) {
      if (!active()) return
      const previous = teardown()
      show('error', reasonText(reason, fallback))
      if (previous) closeRtcPeer(previous.baseUrl, previous.id).catch(() => {})
    }
  }

  function dispose() {
    const previous = teardown()
    if (previous) {
      fetch(cameraRtcPeerUrl(previous.baseUrl, previous.id), { method: 'DELETE', keepalive: true }).catch(() => {})
    }
  }

  return { state: readonly(state), error: readonly(error), start, stop, dispose }
}
