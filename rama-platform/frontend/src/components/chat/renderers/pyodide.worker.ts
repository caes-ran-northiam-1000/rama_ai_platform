/// <reference lib="webworker" />
// Runs Python off the main thread. A runaway loop is stopped by the host
// terminating this worker, which the main thread can do at any time.

// Keep this in step with the installed `pyodide` package version.
const PYODIDE_INDEX_URL = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/'

interface PyodideApi {
  runPythonAsync(code: string): Promise<unknown>
  setStdout(options: { batched: (text: string) => void }): void
  setStderr(options: { batched: (text: string) => void }): void
}

interface RunMessage { type: 'run'; id: number; code: string }

const scope = self as unknown as DedicatedWorkerGlobalScope
let pyodide: Promise<PyodideApi> | null = null

function getPyodide(): Promise<PyodideApi> {
  pyodide ??= import('pyodide').then(mod => {
    const { loadPyodide } = mod as unknown as { loadPyodide: (options: object) => Promise<PyodideApi> }
    return loadPyodide({ indexURL: PYODIDE_INDEX_URL })
  })
  return pyodide
}

scope.onmessage = async (event: MessageEvent<RunMessage>) => {
  const { id, code } = event.data
  try {
    const py = await getPyodide()
    py.setStdout({ batched: text => scope.postMessage({ type: 'out', id, text: `${text}\n` }) })
    py.setStderr({ batched: text => scope.postMessage({ type: 'err', id, text: `${text}\n` }) })
    await py.runPythonAsync(code)
    scope.postMessage({ type: 'done', id })
  } catch (error) {
    scope.postMessage({ type: 'error', id, message: error instanceof Error ? error.message : String(error) })
  }
}

export {}
