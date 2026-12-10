const pending = new Map<string, Promise<unknown>>()

export function loadLocalRenderer<T>(src: string, globalName: string): Promise<T> {
  const loaded = (window as unknown as Record<string, unknown>)[globalName]
  if (loaded) return Promise.resolve(loaded as T)
  const existing = pending.get(src)
  if (existing) return existing as Promise<T>

  const request = new Promise<T>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = src
    script.async = true
    script.dataset.ramaRenderer = src
    script.onload = () => {
      const api = (window as unknown as Record<string, unknown>)[globalName]
      if (api) resolve(api as T)
      else reject(new Error(`The local ${globalName} renderer loaded without its API.`))
    }
    script.onerror = () => {
      script.remove()
      reject(new Error(`The local ${globalName} renderer could not load. Restart the Rama dev server or rebuild the frontend.`))
    }
    document.head.appendChild(script)
  }).catch(error => {
    pending.delete(src)
    throw error
  })
  pending.set(src, request)
  return request
}
