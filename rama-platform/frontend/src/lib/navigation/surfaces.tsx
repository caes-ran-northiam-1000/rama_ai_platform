// RG-I.0 — surface registry with render targets.
// routes.ts owns path/view metadata; this module binds the page
// component for each View so the shell renders from ONE registry.
import type { ComponentType, LazyExoticComponent } from 'react'
import type { View } from '../../types'
import { SURFACES } from './routes'
import { lazyWithRetry } from '../lazyRetry'
// Load each workspace only when the user opens it. This keeps the first
// screen small and avoids downloading charting, diagram, and editor bundles
// for users who only need chat or Home. lazyWithRetry absorbs transient
// chunk-load failures (e.g. a deploy mid-session); persistent failures
// surface through SurfaceErrorBoundary.
const HomePage = lazyWithRetry(() => import('../../components/home/HomePage'))
const ChatView = lazyWithRetry(() => import('../../components/chat/ChatView'))
const ProjectsPage = lazyWithRetry(() => import('../../components/projects/ProjectsPage'))
const ActivityPage = lazyWithRetry(() => import('../../components/activity/ActivityPage'))
const WorkflowsPage = lazyWithRetry(() => import('../../components/workflows/WorkflowsPage'))
const FilesPage = lazyWithRetry(() => import('../../components/files/FilesPage'))
const SourcesPage = lazyWithRetry(() => import('../../components/sources/SourcesPage'))
const ResearchPage = lazyWithRetry(() => import('../../components/research/ResearchPage'))
const MissionsPage = lazyWithRetry(() => import('../../components/missions/MissionsPage'))
const ShelfPage = lazyWithRetry(() => import('../../components/shelf/ShelfPage'))
const ArtifactStudio = lazyWithRetry(() => import('../../components/artifacts/ArtifactStudio'))
const ComputePage = lazyWithRetry(() => import('../../components/compute/ComputePage'))
const EngineeringPage = lazyWithRetry(() => import('../../components/engineering/EngineeringPage'))
const RepositoryHubPage = lazyWithRetry(() => import('../../components/repository/RepositoryHubPage'))
const SettingsPage = lazyWithRetry(() => import('../../components/settings/SettingsPage'))
const AccountAccessPage = lazyWithRetry(() => import('../../components/settings/SettingsPage').then(m => ({ default: m.AccountAccessPage })))
const StudioPage = lazyWithRetry(() => import('../../components/studio/StudioPage'))
const OpsPage = lazyWithRetry(() => import('../../components/ops/OpsPage'))
const AdminPage = lazyWithRetry(() => import('../../components/admin/AdminPage'))
const ModelsPage = lazyWithRetry(() => import('../../components/models/ModelsPage'))
const EvalPage = lazyWithRetry(() => import('../../components/eval/EvalPage'))
const PasteToMePage = lazyWithRetry(() => import('../../components/pastetome/PasteToMePage'))
const MyPresentationsPage = lazyWithRetry(() => import('../../components/presentations/MyPresentationsPage'))
const LetTheSelfBeRemindedPage = lazyWithRetry(() => import('../../components/reminders/LetTheSelfBeRemindedPage'))

type SurfaceComponent = LazyExoticComponent<ComponentType>

const COMPONENTS: Record<View, SurfaceComponent> = {
  home: HomePage,
  chat: ChatView,
  projects: ProjectsPage,
  activity: ActivityPage,
  workflows: WorkflowsPage,
  files: FilesPage,
  sources: SourcesPage,
  research: ResearchPage,
  missions: MissionsPage,
  shelf: ShelfPage,
  artifacts: ArtifactStudio,
  compute: ComputePage,
  engineering: EngineeringPage,
  'repository-hub': RepositoryHubPage,
  settings: SettingsPage,
  account: AccountAccessPage,
  studio: StudioPage,
  ops: OpsPage,
  admin: AdminPage,
  eval: EvalPage,
  models: ModelsPage,
  pastetome: PasteToMePage,
  presentations: MyPresentationsPage,
  'let-the-self-be-reminded': LetTheSelfBeRemindedPage,
}

export interface RegisteredSurface {
  view: View
  key: string
  title: string
  icon: string
  hint: string
  nav: boolean
  order: number
  aliases?: string[]
  component: SurfaceComponent
}

/** The single typed surface registry consumed by shell, sidebar,
 *  breadcrumbs and route matching. */
export const REGISTRY: RegisteredSurface[] = SURFACES.map(s => ({
  ...s, component: COMPONENTS[s.view],
}))

const BY_VIEW = new Map(REGISTRY.map(s => [s.view, s]))
export function surfaceComponent(view: View): RegisteredSurface {
  return BY_VIEW.get(view) ?? REGISTRY[0]
}
