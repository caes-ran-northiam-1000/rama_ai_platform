import CanvasPanel from './CanvasPanel'
import './workspace-continuity.css'

export default function ArtifactWorkspace({ onClose }: { onClose?: () => void }) {
  return (
    <div className="artifact-workspace">
      <CanvasPanel onClose={onClose} />
    </div>
  )
}
