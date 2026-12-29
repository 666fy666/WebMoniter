import { onMounted, onUnmounted, ref } from 'vue'

/** No overlapping requests; hidden pages pause and failures back off. */
export function usePolling(load: (signal: AbortSignal) => Promise<void>, interval = 5000) {
  const error = ref('')
  const loading = ref(false)
  let timer: ReturnType<typeof setTimeout> | undefined
  let controller: AbortController | undefined
  let failures = 0
  let disposed = false
  async function run(replace: boolean) {
    if (disposed || document.hidden || (loading.value && !replace)) return
    clearTimeout(timer)
    if (replace) {
      controller?.abort()
      failures = 0
      error.value = ''
    }
    const request = new AbortController()
    controller = request
    loading.value = true
    try {
      await load(request.signal)
      if (!request.signal.aborted) {
        error.value = ''
        failures = 0
      }
    } catch (e) {
      if (!request.signal.aborted) {
        error.value = e instanceof Error ? e.message : '加载失败'
        failures++
      }
    } finally {
      if (controller === request) {
        controller = undefined
        loading.value = false
        if (!disposed && !document.hidden)
          timer = setTimeout(refresh, Math.min(interval * 2 ** failures, 60000))
      }
    }
  }
  const refresh = () => run(false)
  const replaceRequest = () => run(true)
  function visibility() {
    if (document.hidden) {
      clearTimeout(timer)
      controller?.abort()
    } else void replaceRequest()
  }
  onMounted(() => {
    void refresh()
    document.addEventListener('visibilitychange', visibility)
  })
  onUnmounted(() => {
    disposed = true
    clearTimeout(timer)
    controller?.abort()
    document.removeEventListener('visibilitychange', visibility)
  })
  return { error, loading, refresh, replaceRequest }
}
