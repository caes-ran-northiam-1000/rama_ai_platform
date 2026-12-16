import type {
  ActivityItem, Artifact, ChatMessage, ChatThread, MessageAttachment,
  Decision, Milestone, Project, Risk, Source, SourceAnnotation, Task, UsageStats
} from '../../types'
import { ramaApi, authApi, memoryApi } from './ramaAdapter'
import type { ChatRequestOptions, RamaSession, StreamHandlers } from './ramaAdapter'

export { isAbortError, requestJson } from './http'

// The V5 webapp talks to the live Rama backend (same origin, /api proxy).
// There is no mock adapter in the production path.

export type ChatStreamHandlers = StreamHandlers

export const api = {
  auth: {
    me: (): Promise<RamaSession> => authApi.me(),
    login: (username: string, password: string, remember?: boolean) =>
      authApi.login(username, password, remember),
    devLogin: () => authApi.devLogin(),
    register: (fields: {
      username: string; password: string; confirm_password: string
      email: string; first_name?: string; last_name?: string
    }) => authApi.register(fields),
    logout: () => authApi.logout()
  },
  memory: {
    list: () => memoryApi.list(),
    create: (content: string, kind: string) => memoryApi.create(content, kind),
    remove: (id: string) => memoryApi.remove(id)
  },
  chat: {
    listThreads: (): Promise<ChatThread[]> => ramaApi.listThreads(),
    createThread: (title: string): Promise<ChatThread> => ramaApi.createThread(title),
    deleteThread: (threadId: string): Promise<void> => ramaApi.deleteThread(threadId),
    restoreThread: (thread: ChatThread): Promise<void> => ramaApi.restoreThread(thread),
    getMessages: (threadId: string): Promise<ChatMessage[]> => ramaApi.getMessages(threadId),
    sendMessage: (threadId: string, content: string,
                  attachments?: MessageAttachment[]): Promise<ChatMessage> =>
      ramaApi.sendMessage(threadId, content, attachments),
    streamAnswer: (
      threadId: string,
      question: string,
      handlers: ChatStreamHandlers,
      options?: ChatRequestOptions
    ): Promise<() => void> => ramaApi.streamAnswer(threadId, question, handlers, options),
    regenerate: (
      threadId: string,
      question: string,
      handlers: ChatStreamHandlers,
      regenerateMessageId?: string
    ): Promise<() => void> => ramaApi.regenerate(threadId, question, handlers, regenerateMessageId),
    commitStoppedMessage: (threadId: string, content: string): Promise<ChatMessage> =>
      ramaApi.commitStoppedMessage(threadId, content),
    listTools: () => ramaApi.listChatTools(),
    callTool: (tool: string, args: Record<string, unknown> | null,
               conversationId?: string) =>
      ramaApi.callChatTool(tool, args, conversationId),
    decideTool: (pendingId: string, decision: 'approve' | 'deny') =>
      ramaApi.decideChatTool(pendingId, decision),
    mediaEngines: () => ramaApi.mediaEngines(),
    attachmentRoutePlan: (body: {
      filename: string
      media_type: string
      size_bytes: number
      model_profile_id?: string
    }) => ramaApi.attachmentRoutePlan(body),
    mediaVisionHealth: () => ramaApi.mediaVisionHealth(),
    mediaOcr: (file: File) => ramaApi.mediaOcr(file),
    mediaGenerateImage: (body: { prompt: string; profile_id: string;
      model?: string; size?: string; n?: number }) =>
      ramaApi.mediaGenerateImage(body),
    mediaEditImage: (file: File, body: { prompt: string; profile_id: string;
      model?: string; size?: string }) =>
      ramaApi.mediaEditImage(file, body),
    mediaDocumentText: (file: File) => ramaApi.mediaDocumentText(file),
    uploadAttachment: (file: File): Promise<MessageAttachment> =>
      ramaApi.uploadAttachment(file),
    listAttachments: (params?: { limit?: number; offset?: number }) =>
      ramaApi.listAttachments(params),
    getAttachment: (id: string): Promise<MessageAttachment> =>
      ramaApi.getAttachment(id),
    deleteAttachment: (id: string): Promise<void> =>
      ramaApi.deleteAttachment(id),
    attachmentContentUrl: (id: string): string =>
      ramaApi.attachmentContentUrl(id),
    extractAttachmentText: (id: string): Promise<Record<string, unknown>> =>
      ramaApi.extractAttachmentText(id),
    mediaTranscribe: (file: File | Blob, filename?: string) =>
      ramaApi.mediaTranscribe(file, filename),
    mediaVideoFrames: (file: File | Blob, filename?: string, frameCount?: number) =>
      ramaApi.mediaVideoFrames(file, filename, frameCount),
    share: (threadId: string): Promise<{ url: string }> => ramaApi.share(threadId),
    updateThread: (threadId: string, patch: Partial<ChatThread>): Promise<ChatThread> =>
      ramaApi.updateThread(threadId, patch),
    branchThread: (threadId: string, messageId: string): Promise<string> =>
      ramaApi.branchThread(threadId, messageId)
  },
  sources: {
    list: (threadId?: string): Promise<Source[]> => ramaApi.listSources(threadId),
    get: (id: string): Promise<Source> => ramaApi.getSource(id),
    ask: (sourceId: string, question: string): Promise<{ answer: string }> =>
      ramaApi.askSource(sourceId, question),
    annotate: (sourceId: string, annotation: Omit<SourceAnnotation, 'id' | 'createdAt'>):
      Promise<SourceAnnotation> => ramaApi.annotate(sourceId, annotation)
  },
  v5artifacts: {
    list: () => ramaApi.listV5Artifacts()
  },
  intake: {
    list: (q?: string, includeArchived?: boolean) =>
      ramaApi.listIntakeSources(q, includeArchived),
    archive: (id: string, archived: boolean) =>
      ramaApi.archiveIntakeSource(id, archived),
    register: (body: { kind: string; uri: string; name?: string;
        visibility?: string }) => ramaApi.registerIntakeSource(body),
    update: (id: string, body: { name: string }) =>
      ramaApi.updateIntakeSource(id, body),
    get: (id: string) => ramaApi.getIntakeSource(id),
    content: (id: string, opts?: { snapshot_id?: string; max_chars?: number }) =>
      ramaApi.intakeSourceContent(id, opts),
    snapshots: (id: string) => ramaApi.listIntakeSnapshots(id),
    remove: (id: string) => ramaApi.deleteIntakeSource(id),
    browse: (id: string) => ramaApi.browseIntakeSource(id),
    inspect: (id: string) => ramaApi.inspectIntakeSource(id),
    capture: (id: string) => ramaApi.captureIntakeSource(id),
    importSource: (id: string, collectionId: string) =>
      ramaApi.importIntakeSource(id, collectionId),
    index: (id: string) => ramaApi.indexIntakeSource(id),
    collections: () => ramaApi.listKnowledgeCollections(),
    activity: (params?: { limit?: number; source?: string }) =>
      ramaApi.v5Activity(params),
    cancelTask: (id: string) => ramaApi.cancelTask(id),
    retryTask: (id: string) => ramaApi.retryTask(id),
    upload: (file: File, opts?: { name?: string; visibility?: string }) =>
      ramaApi.uploadIntakeSource(file, opts)
  },
  library: {
    createCollection: (body: { name: string; description?: string;
        scope?: string }) => ramaApi.createCollection(body),
    deleteCollection: (collectionId: string) =>
      ramaApi.deleteCollection(collectionId),
    documents: (collectionId: string) =>
      ramaApi.listCollectionDocuments(collectionId),
    allDocuments: () => ramaApi.listKnowledgeDocuments(),
    getDocument: (documentId: string) =>
      ramaApi.getKnowledgeDocument(documentId),
    documentPreview: (documentId: string, maxChars?: number, offsetChars?: number) =>
      ramaApi.getDocumentPreview(documentId, maxChars, offsetChars),
    deleteDocument: (documentId: string) => ramaApi.deleteKnowledgeDocument(documentId),
    uploadDocument: (collectionId: string, file: File, opts?: { name?: string }) =>
      ramaApi.uploadKnowledgeDocument(collectionId, file, opts),
    formats: () => ramaApi.knowledgeFormats(),
    stats: () => ramaApi.knowledgeStats(),
    reindexEmbeddings: () => ramaApi.reindexEmbeddings(),
    search: (body: { query: string; collection_ids?: string[]; limit?: number }) =>
      ramaApi.knowledgeSearch(body),
  },
  research: {
    createMission: (body: { question: string; title?: string;
        scope?: Record<string, unknown>; evidence_requirements?: Record<string, unknown>;
        project_id?: string }) => ramaApi.createResearchMission(body),
    listMissions: (params?: { status?: string; limit?: number }) =>
      ramaApi.listResearchMissions(params),
    getMission: (id: string) => ramaApi.getResearchMission(id),
    jobLink: (id: string) => ramaApi.researchMissionJobLink(id),
    setProject: (id: string, projectId: string | null) =>
      ramaApi.setResearchMissionProject(id, projectId),
    run: (id: string) => ramaApi.runResearchMission(id),
    cancel: (id: string, note?: string) => ramaApi.cancelResearchMission(id, note),
    approvals: (id: string, status?: string) => ramaApi.listResearchApprovals(id, status),
    requestApproval: (id: string, body: {
      action: 'publish' | 'export'; purpose: string; consequence: string;
      approver_id?: string
    }) => ramaApi.requestResearchApproval(id, body),
    decideApproval: (id: string, decision: 'approve' | 'deny', note?: string) =>
      ramaApi.decideResearchApproval(id, decision, note)
  },
  sydney: {
    notifications: (params?: { unread_only?: boolean; limit?: number }) =>
      ramaApi.listNotifications(params),
    markRead: (id: string) => ramaApi.markNotificationRead(id),
    markAllRead: () => ramaApi.markAllNotificationsRead()
  },
  evidence: {
    listClaims: (params?: { research_artifact_id?: string;
        status?: string; limit?: number }) => ramaApi.listClaims(params),
    claimLineage: (claimId: string) => ramaApi.getClaimLineage(claimId)
  },
  missions: {
    list: (params?: { scope?: string; state?: string; project_id?: string;
        limit?: number; cursor?: string }) => ramaApi.listMissions(params),
    capabilities: () => ramaApi.missionCapabilities(),
    create: (body: Record<string, unknown>) => ramaApi.createMission(body),
    get: (id: string) => ramaApi.getMission(id),
    getTask: (id: string, taskId: string) => ramaApi.getMissionTask(id, taskId),
    advance: (id: string) => ramaApi.advanceMission(id),
    cancel: (id: string) => ramaApi.cancelMission(id),
    listHandoffs: (id: string) => ramaApi.listMissionHandoffs(id),
    reviewHandoff: (id: string, handoffId: string,
        decision: 'accept' | 'reject', reason?: string) =>
      ramaApi.reviewMissionHandoff(id, handoffId, decision, reason)
  },
  agents: {
    discovery: () => ramaApi.listAgentDiscovery()
  },
  documents: {
    list: (params?: { project_id?: string; limit?: number;
        offset?: number }) => ramaApi.listDocuments(params),
    create: (body: Record<string, unknown>) => ramaApi.createDocument(body),
    get: (id: string) => ramaApi.getDocument(id),
    save: (id: string, body: Record<string, unknown>) =>
      ramaApi.saveDocument(id, body),
    remove: (id: string) => ramaApi.deleteDocument(id),
    exportUrl: (id: string, format: string) =>
      ramaApi.documentExportUrl(id, format),
    revisions: (id: string) => ramaApi.listDocumentRevisions(id),
    getRevision: (id: string, revision: number) =>
      ramaApi.getDocumentRevision(id, revision),
    restore: (id: string, revision: number) =>
      ramaApi.restoreDocumentRevision(id, revision)
  },
  studio: {
    listResources: (params?: { type?: string; pinned?: boolean }) =>
      ramaApi.listStudioResources(params),
    createResource: (body: Record<string, unknown>) => ramaApi.createStudioResource(body),
    getResource: (id: string) => ramaApi.getStudioResource(id),
    updateResource: (id: string, body: Record<string, unknown>) =>
      ramaApi.updateStudioResource(id, body),
    deleteResource: (id: string) => ramaApi.deleteStudioResource(id),
    pinResource: (id: string) => ramaApi.pinStudioResource(id)
  },
  projects: {
    list: (): Promise<Project[]> => ramaApi.listProjects(),
    create: (name: string, description?: string): Promise<Project> => ramaApi.createProject(name, description),
    get: (id: string) => ramaApi.getProject(id),
    update: (id: string, patch: Partial<Project>): Promise<Project> => ramaApi.updateProject(id, patch)
  },
  tasks: {
    list: (projectId?: string): Promise<Task[]> => ramaApi.listTasks(projectId),
    create: (title: string, projectId?: string): Promise<Task> =>
      ramaApi.createTask(title, projectId),
    update: (id: string, patch: Partial<Task>, projectId?: string): Promise<Task> =>
      ramaApi.updateTask(id, patch, projectId)
  },
  decisions: {
    list: (projectId: string): Promise<Decision[]> => ramaApi.listDecisions(projectId),
    create: (projectId: string, title: string, rationale?: string): Promise<Decision> =>
      ramaApi.createDecision(projectId, title, rationale),
    update: (projectId: string, id: string, patch: Partial<Decision>): Promise<Decision> =>
      ramaApi.updateDecision(projectId, id, patch)
  },
  risks: {
    list: (projectId: string): Promise<Risk[]> => ramaApi.listRisks(projectId),
    create: (projectId: string, title: string, severity: Risk['severity'],
      likelihood: Risk['likelihood'], mitigation?: string): Promise<Risk> =>
      ramaApi.createRisk(projectId, title, severity, likelihood, mitigation),
    update: (projectId: string, id: string, patch: Partial<Risk>): Promise<Risk> =>
      ramaApi.updateRisk(projectId, id, patch)
  },
  milestones: {
    list: (projectId: string): Promise<Milestone[]> => ramaApi.listMilestones(projectId),
    create: (projectId: string, title: string, date?: string): Promise<Milestone> =>
      ramaApi.createMilestone(projectId, title, date),
    update: (projectId: string, id: string, patch: Partial<Milestone>): Promise<Milestone> =>
      ramaApi.updateMilestone(projectId, id, patch)
  },
  artifacts: {
    list: (params?: { appId?: string; limit?: number; offset?: number }): Promise<Artifact[]> =>
      ramaApi.listArtifacts(params),
    create: (title: string, kind: Artifact['kind'], content: string,
      spec?: Record<string, unknown>): Promise<Artifact> =>
      ramaApi.createArtifact(title, kind, content, spec),
    upsert: (artifact: Artifact): Promise<Artifact> => ramaApi.upsertArtifact(artifact),
    saveVersion: (artifactId: string, content: string, label?: string): Promise<Artifact> =>
      ramaApi.saveArtifactVersion(artifactId, content, label),
    remove: (artifactId: string): Promise<void> => ramaApi.deleteArtifact(artifactId),
    share: (artifactId: string, expiresAt?: string) => ramaApi.shareArtifact(artifactId, expiresAt),
    listShares: (artifactId: string) => ramaApi.listArtifactShares(artifactId),
    revokeShare: (artifactId: string, token: string) => ramaApi.revokeArtifactShare(artifactId, token),
    getShared: (token: string) => ramaApi.getSharedArtifact(token)
  },
  models: {
    capabilities: () => ramaApi.modelCapabilities(),
    status: () => ramaApi.modelStatus(),
    providerHealth: () => ramaApi.modelProviderHealth(),
    probeProvider: (providerId: string) => ramaApi.probeModelProvider(providerId),
    activate: (body: { backend: string; config: Record<string, unknown>;
        save_as?: string; make_default?: boolean }) => ramaApi.activateModel(body),
    activateDefault: () => ramaApi.activateDefaultModel(),
    test: () => ramaApi.testModel(),
    liveTest: (body: { backend: string; model: string; prompt: string;
        system_instructions?: string; base_url?: string; generation?: Record<string, unknown>; timeout_seconds?: number }) => ramaApi.liveTestModel(body),
    profiles: () => ramaApi.modelProfiles(),
    options: () => ramaApi.modelOptions(),
    providerCredentials: () => ramaApi.providerCredentials(),
    saveProviderCredential: (body: { provider: string; api_key: string; base_url: string }) => ramaApi.saveProviderCredential(body),
    removeProviderCredential: (provider: string) => ramaApi.removeProviderCredential(provider),
    discoverProviderModels: (body: { provider: string; base_url: string; api_key?: string }) => ramaApi.discoverProviderModels(body),
    activateProfile: (id: string) => ramaApi.activateProfile(id),
    deleteProfile: (id: string) => ramaApi.deleteProfile(id),
    setEmbedder: (body: { backend?: string; config?: Record<string, unknown> }) =>
      ramaApi.setEmbedder(body),
    daemonConnect: (socket?: string) => ramaApi.daemonConnect(socket),
    daemonDisconnect: () => ramaApi.daemonDisconnect(),
  },
  eval: {
    metrics: (days: number) => ramaApi.evalMetrics(days),
    runs: () => ramaApi.evalRuns(),
    run: (id: string) => ramaApi.evalRun(id),
    retrieval: (body: { name?: string; collection_ids: string[]; cases?: unknown[];
        auto_cases?: number; k?: number; mode?: string }) => ramaApi.runRetrievalEval(body),
    answers: (body: { name?: string; collection_ids: string[]; cases: unknown[];
        max_new_tokens?: number }) => ramaApi.runAnswerEval(body),
  },
  system: {
    activity: (): Promise<ActivityItem[]> => ramaApi.activity(),
    readiness: (): Promise<Record<string, unknown>> => ramaApi.readiness(),
    usage: (): Promise<UsageStats[]> => ramaApi.usage(),
    exportThread: (threadId: string, format: 'markdown' | 'pdf' | 'text'):
      Promise<{ url: string }> => ramaApi.exportThread(threadId, format)
  }
}

export { authApi }
