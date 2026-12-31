import { computed, nextTick, reactive, ref, shallowRef } from 'vue'
import { useCameraWebRtc } from '@/composables/useCameraWebRtc'
import { useCameraStore } from '@/stores/camera'

/** 实时视频。连接相机后自动播放，用户手动停止后不再自动播放。 */
export function useCameraStream() {
  const store = useCameraStore()
  const video = shallowRef(null)
  const rtc = useCameraWebRtc(video)
  const available = ref(false)
  const suppressed = ref(false)
  const startable = computed(() => available.value && !['negotiating', 'playing'].includes(rtc.state.value))

  async function start() {
    if (!startable.value) return
    suppressed.value = false
    await nextTick()
    await rtc.start(store.settings.serviceBaseUrl)
  }
  async function autoStart() { if (!suppressed.value) await start() }
  async function pause() {
    suppressed.value = true
    await rtc.stop()
  }
  async function stop() { if (rtc.state.value !== 'idle') await rtc.stop() }

  return reactive({
    state: rtc.state, error: rtc.error, startable, available, suppressed,
    attach(element) { video.value = element },
    start, autoStart, pause, stop, dispose: rtc.dispose,
  })
}
