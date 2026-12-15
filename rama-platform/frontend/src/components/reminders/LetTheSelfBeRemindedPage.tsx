import { useMemo } from 'react'
import {
  appDataArtifact,
  listAppDataArtifacts,
  saveAppDataArtifact,
} from '../../lib/appDataArtifacts'
import { useAppState } from '../../lib/store/AppStore'
import './reminders-workspace.css'
import {
  createRamaSnapshotBackend,
  localOnlyBackend,
  readIntegrationConfig,
  REMINDER_APP_ID,
  type RamaArtifactClient,
  LetTheSelfBeReminded as RemindersApp,
} from '../../../packages/let-the-self-be-reminded/src/index'

import '../../../packages/let-the-self-be-reminded/src/styles/tokens.css'
import '../../../packages/let-the-self-be-reminded/src/styles/theme-dark.css'
import '../../../packages/let-the-self-be-reminded/src/styles/theme-light.css'
import '../../../packages/let-the-self-be-reminded/src/styles/global.css'

const ramaClient: RamaArtifactClient = {
  list: (appId) => listAppDataArtifacts(appId),
  async save(item) {
    const rawData = item.spec?.ramaAppData
    if (!rawData) throw new Error('Reminder artifact payload was missing.')
    const savedAt = Date.parse(item.updatedAt)
    const artifact = appDataArtifact({
      appId: REMINDER_APP_ID,
      itemId: String(item.spec?.ramaItemId ?? ''),
      title: item.title,
      preview: item.content,
      data: rawData,
      updatedAt: Number.isFinite(savedAt) ? savedAt : Date.now(),
    })
    await saveAppDataArtifact(artifact)
  },
}

export default function LetTheSelfBeRemindedPage() {
  const { userId, dark } = useAppState((state) => ({
    userId: state.user?.user_id == null ? null : String(state.user.user_id),
    dark: state.dark,
  }))
  const backend = useMemo(() => {
    if (readIntegrationConfig(import.meta.env.VITE_API_ADAPTER).mode !== 'rama' || !userId) return localOnlyBackend
    return createRamaSnapshotBackend(ramaClient, userId)
  }, [userId])

  return (
    <div className="rama-reminders-workspace">
      <div className="rama-reminders-workspace-inner">
        <RemindersApp
          key={userId ?? 'anonymous'}
          theme={dark ? 'dark' : 'light'}
          backend={backend}
          snapshotKey={`snapshot:user:${encodeURIComponent(userId ?? 'anonymous')}`}
        />
      </div>
    </div>
  )
}
