import { useEffect, useRef } from 'react'
import WaveSurfer from 'wavesurfer.js'

export default function AudioWave({ url }: { url: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const wsRef = useRef<WaveSurfer | null>(null)

  useEffect(() => {
    if (!ref.current) return
    const ws = WaveSurfer.create({ container: ref.current, waveColor: '#94a3b8', progressColor: '#6366f1', height: 80, url })
    wsRef.current = ws
    return () => { ws.destroy(); wsRef.current = null }
  }, [url])

  return (
    <div className="cv-audio">
      <div ref={ref} />
      <div className="cv-audio-controls">
        <button type="button" className="cv-secondary" onClick={() => wsRef.current?.playPause()}>
          Play / Pause
        </button>
      </div>
    </div>
  )
}
