import { ArtifactHost } from '../../artifacts/host/ArtifactHost'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

/** Adapter: existing ```artifact fence → new artifacts platform host. */
export default function ArtifactFence({ code, complete }: { code: string; complete?: boolean; lang?: string }) {
  const app = useAppActions()
  return <ArtifactHost raw={code} closed={!!complete} onFix={p => void app.send(p)} />
}
