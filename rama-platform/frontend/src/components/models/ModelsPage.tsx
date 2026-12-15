import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../../lib/api/client'
import { useAppActions } from '../../lib/store/AppStore'
import Icon from '../common/Icon'
import ResourceCapabilityOverview from './ResourceCapabilityOverview'

// Models admin page — /api/models/* (admin session). Backend tabs are
// driven by status.backend_types; daemon connect/disconnect included.

type Status = {
  backend?: string; model?: string; loaded?: boolean; readiness?: string; last_error?: string | null
  queue?: number | { active?: number; waiting?: number; concurrency?: number }
  profile?: { backend?: string; config?: Record<string, unknown> }
  embeddings?: unknown; embedding_backend?: string; embedding_model?: string
  backend_types?: string[]; allowed_hosts?: string[]
  embedder?: unknown; daemon?: unknown
}
type Profile = { profile_id: string; name: string; backend: string;
  config: Record<string, unknown>; loaded?: boolean; is_default?: boolean; created_at?: number; owner_id?: string | null }
type ProviderModel = { id: string; name?: string; owned_by?: string }
type ProviderHealth = {
  provider_id: string; backend: string; model?: string; capabilities?: string[]
  is_local?: boolean; context_window?: number; max_output_tokens?: number
  health?: Record<string, unknown>
}
type DiscoveryResult = { ok: boolean; message: string; count?: number }
type SavedCredential = { provider: string; base_url: string; key_hint?: string; saved?: boolean; updated_at?: number }
type ModelPreferences = { auto: boolean; temperature: number; maxTokens: number; timeout: number; maxSteps: number; editScope: string; insertPrompt: boolean; insertReply: boolean; insertAt: string; confirmPolicy: string; contextChars: number; style: string }
const DEFAULT_MODEL_PREFERENCES: ModelPreferences = { auto: false, temperature: 0.4, maxTokens: 4096, timeout: 120, maxSteps: 12, editScope: 'light', insertPrompt: true, insertReply: true, insertAt: 'end', confirmPolicy: 'destructive', contextChars: 120000, style: '' }

const LABELS: Record<string, string> = {
  ollama: 'Ollama', openai: 'OpenAI (GPT)', anthropic: 'Anthropic (Claude)', gemini: 'Google (Gemini)', llamacpp: 'llama.cpp (GGUF)',
  llamacpp_embedding: 'llama.cpp Embeddings (GGUF + GPU)',
  transformers: 'Transformers', rama: 'Rama SLM', daemon: 'Rama Daemon', echo: 'Echo (test)',
}
// config fields per backend: [key, label, placeholder, type?]
const ROUTING_FIELDS: [string, string, string, string?][] = [
  ['input_cost_per_1k', 'Input cost / 1K tokens (USD)', '', 'number'],
  ['output_cost_per_1k', 'Output cost / 1K tokens (USD)', '', 'number'],
  ['quality_score', 'Routing quality score (0–1)', '0.5', 'number'],
  ['expected_latency_ms', 'Expected latency (ms)', '1000', 'number'],
  ['context_window', 'Context window (tokens)', '8192', 'number'],
  ['max_output_tokens', 'Maximum output tokens', '4096', 'number'],
  ['priority', 'Routing priority (lower wins ties)', '100', 'number'],
  ['pricing_source', 'Pricing source URL / billing plan', ''],
  ['pricing_effective_date', 'Pricing effective date (YYYY-MM-DD)', ''],
]
const FIELDS: Record<string, [string, string, string, string?][]> = {
  ollama: [['base_url', 'Server URL', 'http://127.0.0.1:11434'], ['model', 'Model name', 'llama3.1:8b'], ['embedding_model', 'Embedding model', 'nomic-embed-text'], ['context_length', 'Context length', '', 'number'], ...ROUTING_FIELDS],
  openai: [['base_url', 'Server URL', 'https://api.openai.com/v1'], ['model', 'Model name', 'gpt-4o-mini'], ['api_key', 'API key', 'sk-…', 'password'], ['embedding_model', 'Embedding model', 'text-embedding-3-small'], ...ROUTING_FIELDS],
  anthropic: [['base_url', 'API base URL', 'https://api.anthropic.com'], ['model', 'Model name', 'Select a fetched model'], ['api_key', 'API key', '', 'password'], ...ROUTING_FIELDS],
  gemini: [['base_url', 'API base URL', 'https://generativelanguage.googleapis.com/v1beta'], ['model', 'Model name', 'Select a fetched model'], ['api_key', 'API key', '', 'password'], ...ROUTING_FIELDS],
  llamacpp: [['path', 'Model file path', '/path/to/model.gguf'], ['context_length', 'Context length', '8192', 'number'], ['n_gpu_layers', 'GPU layers (-1 = all)', '-1', 'number'], ['embedding_model', 'Embedding model', '', ]],
  llamacpp_embedding: [['model', 'GGUF embedding model', '/path/to/model.gguf'], ['n_gpu_layers', 'GPU layers (-1 = all)', '-1', 'number'], ['n_ctx', 'Context window', '2048', 'number']],
  transformers: [['path', 'Model name or path', 'Qwen/Qwen2.5-1.5B-Instruct'], ['device', 'Device', 'auto'], ['revision', 'Revision', ''], ['adapter_path', 'Adapter path (LoRA)', '']],
  rama: [['engine', 'Engine', 'llama_cpp'], ['path', 'Model path', ''], ['model', 'Model name', '']],
  daemon: [['socket', 'Daemon socket (optional)', '']],
  echo: [],
}
const str = (v: unknown) => (v == null ? '' : String(v))

const DEFAULT_CONFIG: Record<string, Record<string, string>> = {
  ollama: { base_url: 'http://127.0.0.1:11434', embedding_model: 'nomic-embed-text' },
  openai: { base_url: 'https://api.openai.com/v1', api_key: '' },
  anthropic: { base_url: 'https://api.anthropic.com', api_key: '' },
  gemini: { base_url: 'https://generativelanguage.googleapis.com/v1beta', api_key: '' },
  llamacpp: { path: '' },
  llamacpp_embedding: { model: '' },
  transformers: { path: 'Qwen/Qwen2.5-1.5B-Instruct', device: 'auto' },
  rama: { engine: 'llama_cpp', path: '' },
  daemon: { socket: '' },
  echo: {},
}
const DISCOVERY_DEFAULTS: Record<string, string> = { ollama: 'http://127.0.0.1:11434', openai: 'https://api.openai.com/v1', anthropic: 'https://api.anthropic.com', gemini: 'https://generativelanguage.googleapis.com/v1beta' }

function Field({ k: _k, label, ph, type, val, onCh }: { k: string; label: string; ph?: string; type?: string; val: string; onCh: (v: string) => void }) {
  return <label className="md-field"><span>{label}</span>
    <input className="md-in" type={type ?? 'text'} value={val} placeholder={ph}
      onChange={e => onCh(e.target.value)} autoComplete="off" /></label>
}

export default function ModelsPage() {
  const a = useAppActions()
  const [st, setSt] = useState<Status | null>(null)
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [providerHealth, setProviderHealth] = useState<ProviderHealth[]>([])
  const [capabilities, setCapabilities] = useState<Awaited<ReturnType<typeof api.models.capabilities>> | null>(null)
  const [capabilitiesLoading, setCapabilitiesLoading] = useState(false)
  const [healthCheckedAt, setHealthCheckedAt] = useState<Date | null>(null)
  const [savedCredentials, setSavedCredentials] = useState<SavedCredential[]>([])
  const [tab, setTab] = useState('ollama')
  const [cfg, setCfg] = useState<Record<string, string>>({ ...DEFAULT_CONFIG.ollama })
  const [discoveryUrl, setDiscoveryUrl] = useState(DISCOVERY_DEFAULTS.ollama)
  const [discoveryKey, setDiscoveryKey] = useState('')
  const [models, setModels] = useState<ProviderModel[]>([])
  const [providerModels, setProviderModels] = useState<Record<string, ProviderModel[]>>({})
  const [providerModelSelection, setProviderModelSelection] = useState<Record<string, string>>({})
  const [activityLog, setActivityLog] = useState<string[]>([])
  const [discoveryResult, setDiscoveryResult] = useState<DiscoveryResult | null>(null)
  const [selectedModel, setSelectedModel] = useState('')
  const [prompt, setPrompt] = useState('')
  const [flowTab, setFlowTab] = useState<'providers' | 'generation' | 'test'>('providers')
  const [testProvider, setTestProvider] = useState('gemini')
  const [testModel, setTestModel] = useState('')
  const [testResponse, setTestResponse] = useState('')
  const [modelPreferences, setModelPreferences] = useState<ModelPreferences>(() => {
    try {
      const stored = localStorage.getItem('ramaModelPreferences')
      return stored ? { ...DEFAULT_MODEL_PREFERENCES, ...JSON.parse(stored) } : DEFAULT_MODEL_PREFERENCES
    } catch { return DEFAULT_MODEL_PREFERENCES }
  })
  const [saveAs, setSaveAs] = useState('')
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')

  const load = useCallback(async () => {
    try {
      const [s, p, credentials, capabilitySnapshot, providerSnapshot] = await Promise.all([
        api.models.status(), api.models.profiles(), api.models.providerCredentials(),
        api.models.capabilities().catch(() => null),
        api.models.providerHealth().catch(() => ({ providers: [] })),
      ])
      setSt(s as Status); setProfiles(p as unknown as Profile[])
      setProviderHealth(providerSnapshot.providers as ProviderHealth[])
      setHealthCheckedAt(new Date())
      setSavedCredentials(credentials as SavedCredential[])
      setCapabilities(capabilitySnapshot)
      const status = s as Status
      const backend = status.backend ?? ''
      if (!['openai', 'anthropic', 'gemini', 'ollama'].includes(backend) && credentials.length) {
        setTestProvider(String((credentials[0] as SavedCredential).provider))
      }
      if (FIELDS[backend]) {
        const activeConfig = status.profile?.config ?? {}
        setTab(backend)
        setCfg(current => ({ ...current, ...Object.fromEntries(Object.entries(activeConfig).map(([k, v]) => [k, String(v ?? '')])) }))
        if (typeof status.model === 'string' && status.model) {
          setModels([{ id: status.model }]); setSelectedModel(status.model)
          if (['openai', 'anthropic', 'gemini', 'ollama'].includes(backend)) {
            setTestProvider(backend)
            setTestModel(status.model)
            setProviderModels(current => current[backend]?.length ? current : { ...current, [backend]: [{ id: status.model as string }] })
          }
        }
        if (typeof activeConfig.base_url === 'string' && activeConfig.base_url) setDiscoveryUrl(activeConfig.base_url)
      }
      setErr('')
    } catch (e) { setErr(e instanceof Error ? e.message : 'Failed to load model status.') }
  }, [])
  const refreshCapabilities = useCallback(async () => {
    setCapabilitiesLoading(true)
    try { setCapabilities(await api.models.capabilities()) }
    catch { setCapabilities(null) }
    finally { setCapabilitiesLoading(false) }
  }, [])
  // This effect starts a request; the async loader applies its result after the fetch resolves.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const timer = window.setInterval(() => {
      void Promise.all([api.models.status(), api.models.providerHealth()]).then(([status, snapshot]) => {
        setSt(status as Status)
        setProviderHealth(snapshot.providers as ProviderHealth[])
        setHealthCheckedAt(new Date())
      }).catch(() => { /* keep the last known health snapshot */ })
    }, 15_000)
    return () => window.clearInterval(timer)
  }, [])
  const types = [...new Set([...(st?.backend_types ?? []), ...Object.keys(FIELDS)])]
  const fields = FIELDS[tab] ?? []
  const discoverable = ['ollama', 'openai', 'anthropic', 'gemini'].includes(tab)
  const providerStatus = st?.loaded ? 'Rama default ready' : 'Rama default unavailable'
  const savedCredential = savedCredentials.find(c => c.provider === tab)
  const hasSavedCredential = Boolean(savedCredential?.saved)
  const keyRequired = tab === 'anthropic' || tab === 'gemini'
  const savedRemoteProvider = ['openai', 'anthropic', 'gemini'].includes(tab) && hasSavedCredential
  const inlineModelSetup = tab === 'ollama' || (tab === 'openai' && !hasSavedCredential)
  const modelChoices = useMemo(() => models.map(m => ({ id: m.id, label: m.id })), [models])
  const testModelChoices: ProviderModel[] = providerModels[testProvider]?.length
    ? providerModels[testProvider]
    : (() => {
        const profileModel = profiles.find(p => p.backend === testProvider)?.config.model
        const activeModel = st?.backend === testProvider ? st.model : undefined
        const model = str(activeModel || profileModel)
        return model ? [{ id: model }] : []
      })()
  const embeddingOnly = tab === 'llamacpp_embedding'
  const active = st?.backend === 'daemon' ? 'daemon' : (st?.backend ?? '')
  const queue = typeof st?.queue === 'object' && st.queue ? st.queue : {}
  const runtimeHealth = !st ? 'Checking' : st.last_error ? 'Degraded' : st.loaded ? 'Ready' : 'Unavailable'
  const runtimeHealthClass = runtimeHealth === 'Ready' ? 'ready' : runtimeHealth === 'Degraded' ? 'degraded' : ''

  const probeProvider = async (providerId: string) => {
    setBusy(`probe-${providerId}`); setErr('')
    try {
      const result = await api.models.probeProvider(providerId)
      await load()
      a.showToast(result.ok ? `Provider ${providerId} is healthy.` : `Provider ${providerId} probe reported an issue.`)
    } catch (e) {
      setErr(e instanceof Error ? e.message : `Provider ${providerId} health probe failed.`)
    } finally { setBusy('') }
  }

  const config = () => Object.fromEntries(Object.entries(cfg).filter(([, v]) => v !== ''))
  const logActivity = (message: string) => setActivityLog(current => [
    ...current.slice(-99), `[${new Date().toLocaleTimeString([], { hour12: false })}] ${message}`,
  ])
  const setProvider = (provider: string) => {
    setTab(provider); setCfg({ ...(DEFAULT_CONFIG[provider] ?? {}) }); setModels([]); setSelectedModel(''); setDiscoveryResult(null)
    setDiscoveryUrl(DISCOVERY_DEFAULTS[provider] ?? ''); setDiscoveryKey('')
  }
  const discover = async () => {
    setBusy('discover'); setErr(''); setModels([]); setSelectedModel(''); setDiscoveryResult(null)
    try {
      const base = discoveryUrl.trim().replace(/\/$/, '')
      if (!base) throw new Error('Enter the provider URL first.')
      if (tab === 'ollama') {
        const res = await fetch(`${base}/api/tags`);
        if (!res.ok) throw new Error(`Ollama returned HTTP ${res.status}.`)
        const data = await res.json() as { models?: { name?: string; model?: string; details?: { family?: string } }[] }
        const found = (data.models ?? []).map(m => ({ id: m.name ?? m.model ?? '', name: m.details?.family })).filter(m => m.id)
        setModels(found); if (found.length) { setSelectedModel(found[0].id); setCfg(c => ({ ...c, model: found[0].id, base_url: base })) }
        setProviderModels(current => ({ ...current, [tab]: found }))
        if (found.length) setProviderModelSelection(current => ({ ...current, [tab]: found[0].id }))
        if (tab === testProvider && found.length) setTestModel(found[0].id)
        setDiscoveryResult({ ok: found.length > 0, count: found.length, message: found.length ? `Found ${found.length} model${found.length === 1 ? '' : 's'}. Select one below.` : 'Connection succeeded, but no models were found.' })
        logActivity(`Fetched ${found.length} models from ${LABELS[tab] ?? tab}.`)
      } else {
        const key = discoveryKey.trim() || cfg.api_key?.trim() || ''
        const response = await api.models.discoverProviderModels({ provider: tab, base_url: base, ...(key ? { api_key: key } : {}) })
        const found: ProviderModel[] = response.map(m => ({ id: String(m.id ?? ''), name: String(m.name ?? '') })).filter(m => m.id)
        setModels(found); if (found.length) { setSelectedModel(found[0].id); setCfg(c => ({ ...c, model: found[0].id, base_url: base, ...(key ? { api_key: key } : {}) })) } else throw new Error('No models were returned by this endpoint.')
        setProviderModels(current => ({ ...current, [tab]: found }))
        if (found.length) setProviderModelSelection(current => ({ ...current, [tab]: found.some(m => m.id === st?.model) ? str(st?.model) : found[0].id }))
        if (tab === testProvider && found.length) setTestModel(found.some(m => m.id === st?.model) ? str(st?.model) : found[0].id)
        setDiscoveryResult({ ok: found.length > 0, count: found.length, message: found.length ? `Found ${found.length} model${found.length === 1 ? '' : 's'}. Select one below.` : 'Connection succeeded, but no models were found.' })
        logActivity(`Fetched ${found.length} models from ${LABELS[tab] ?? tab}.`)
      }
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Could not fetch models.'
      setErr(message); setDiscoveryResult({ ok: false, message })
      logActivity(`Model discovery failed for ${LABELS[tab] ?? tab}: ${message}`)
    }
    finally { setBusy('') }
  }
  const saveCredential = async () => {
    const key = discoveryKey.trim() || cfg.api_key?.trim() || ''
    if (!key) { setErr(`Enter your ${LABELS[tab] ?? tab} API key first.`); return }
    setBusy('save-credential'); setErr('')
    try {
      const saved = await api.models.saveProviderCredential({ provider: tab, api_key: key, base_url: discoveryUrl.trim() })
      setSavedCredentials(current => [...current.filter(c => c.provider !== tab), saved as SavedCredential])
      logActivity(`Saved encrypted ${LABELS[tab] ?? tab} credential on this Rama server.`)
      setDiscoveryKey(''); setCfg(current => ({ ...current, api_key: '' }))
      a.showToast(`${LABELS[tab] ?? tab} credential encrypted and saved on this Rama server.`)
    } catch (e) { setErr(e instanceof Error ? e.message : 'Could not save credential.') }
    finally { setBusy('') }
  }
  const removeCredential = async (provider: string) => {
    setBusy(`remove-credential-${provider}`); setErr('')
    try {
      await api.models.removeProviderCredential(provider)
      setSavedCredentials(current => current.filter(c => c.provider !== provider))
      logActivity(`Removed saved ${LABELS[provider] ?? provider} credential.`)
      a.showToast(`${LABELS[provider] ?? provider} saved credential removed.`)
    } catch (e) { setErr(e instanceof Error ? e.message : 'Could not remove saved credential.') }
    finally { setBusy('') }
  }
  const testSavedProvider = async (credential: SavedCredential) => {
    setBusy(`credential-test-${credential.provider}`); setErr('')
    try {
      const response = await api.models.discoverProviderModels({ provider: credential.provider,
        base_url: credential.base_url })
      const found: ProviderModel[] = response.map(model => ({ id: str(model.id), name: str(model.name) })).filter(model => model.id)
      setProviderModels(current => ({ ...current, [credential.provider]: found }))
      const currentModel = st?.backend === credential.provider ? str(st.model) : str(profiles.find(p => p.backend === credential.provider)?.config.model)
      const selected = found.some(m => m.id === currentModel) ? currentModel : (found[0]?.id ?? '')
      setProviderModelSelection(current => ({ ...current, [credential.provider]: selected }))
      if (credential.provider === testProvider) setTestModel(selected)
      logActivity(`Connection succeeded for ${LABELS[credential.provider] ?? credential.provider}; ${found.length} models found.`)
      a.showToast(`${LABELS[credential.provider] ?? credential.provider} connection works · ${found.length} models found.`)
    } catch (e) { const message = e instanceof Error ? e.message : 'Provider connection test failed.'; setErr(message); logActivity(`${LABELS[credential.provider] ?? credential.provider} connection failed: ${message}`) }
    finally { setBusy('') }
  }
  const activateSavedProvider = async (credential: SavedCredential) => {
    const model = providerModelSelection[credential.provider]
      || (st?.backend === credential.provider ? str(st.model) : str(profiles.find(p => p.backend === credential.provider)?.config.model))
    if (!model) { setErr('Fetch models for this provider and select a model first.'); return }
    setBusy(`activate-credential-${credential.provider}`); setErr('')
    try {
      await api.models.activate({ backend: credential.provider, config: { model, base_url: credential.base_url },
        ...(saveAs.trim() ? { save_as: saveAs.trim() } : {}) })
      logActivity(`Warmed ${LABELS[credential.provider] ?? credential.provider} · ${model}; available in the chat model picker.`)
      a.showToast(`${LABELS[credential.provider] ?? credential.provider} · ${model} is ready in chat.`)
      setSaveAs('')
      await load()
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Model activation failed.'
      setErr(message); logActivity(`Activation failed for ${LABELS[credential.provider] ?? credential.provider}: ${message}`)
    } finally { setBusy('') }
  }
  const testPrompt = async () => {
    const text = prompt.trim(); if (!text) return
    if (!testModel) { setErr('Choose a model before sending the test prompt.'); return }
    setBusy('live-test'); setErr(''); setTestResponse('')
    try {
      const result = await api.models.liveTest({ backend: testProvider, model: testModel, prompt: text,
        system_instructions: modelPreferences.style,
        base_url: savedCredentials.find(c => c.provider === testProvider)?.base_url || DISCOVERY_DEFAULTS[testProvider],
        generation: modelPreferences.auto ? {} : { temperature: modelPreferences.temperature, max_new_tokens: modelPreferences.maxTokens },
        timeout_seconds: modelPreferences.timeout,
      })
      setTestResponse(str(result.response) || '(The provider returned an empty response.)')
      logActivity(`Live test completed for ${LABELS[testProvider] ?? testProvider} · ${testModel}.`)
      setPrompt('')
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Live test failed.'
      setErr(message); setTestResponse(message); logActivity(`Live test failed for ${LABELS[testProvider] ?? testProvider} · ${testModel}: ${message}`)
    }
    finally { setBusy('') }
  }
  const saveModelPreferences = () => {
    try {
      localStorage.setItem('ramaModelPreferences', JSON.stringify(modelPreferences))
      logActivity('Generation and editor preferences saved in this browser.')
      a.showToast('Preferences saved.')
    } catch { setErr('Could not save preferences in this browser.') }
  }
  const activate = async () => {
    setBusy('act')
    try {
      const activationConfig = { ...config(), ...(discoverable && selectedModel ? { model: selectedModel } : {}), ...(discoverable && discoveryUrl.trim() ? { base_url: discoveryUrl.trim() } : {}), ...(discoveryKey.trim() ? { api_key: discoveryKey.trim() } : {}) }
      await api.models.activate({ backend: tab, config: activationConfig,
        ...(saveAs.trim() ? { save_as: saveAs.trim() } : {}) })
      a.showToast(`${LABELS[tab] ?? tab}${activationConfig.model ? ` · ${activationConfig.model}` : ''} is ready in the chat model picker.`); setSaveAs(''); await load()
    } catch (e) { a.showToast(e instanceof Error ? e.message : 'Activation failed.') }
    finally { setBusy('') }
  }
  const run = async (key: string, fn: () => Promise<unknown>, ok?: string) => {
    setBusy(key)
    try { await fn(); if (ok) a.showToast(ok); await load() }
    catch (e) { a.showToast(e instanceof Error ? e.message : 'Action failed.') }
    finally { setBusy('') }
  }

  return <div className="page md-page">
    <header className="md-hd"><div><h1 className="md-h1">AI Settings</h1>
      <p className="md-mu">Connect a provider, select a model, and configure how Rama uses it.</p></div>
      <div className={`md-connection ${st?.loaded ? 'is-on' : ''}`}><span className="md-connection-dot" />{providerStatus}</div></header>
    {err && <div className="notice error md-error" role="alert">{err}</div>}

    <section className="card md-runtime-health" aria-label="Runtime resource health">
      <div className="md-row between"><div><h2 className="card-title">Runtime health</h2>
        <p className="md-mu md-sm">Live generation, queue, and embedding status from this Rama server.</p></div>
        <div className="md-row"><span className={`md-live-badge ${runtimeHealthClass}`}>{runtimeHealth}</span>
          <button className="btn sm" type="button" onClick={() => void load()}>Refresh</button></div></div>
      <div className="md-runtime-grid">
        <div><span>Rama fallback</span><strong>{st?.backend ? `${LABELS[st.backend] ?? st.backend}${st.model ? ` · ${st.model}` : ''}` : 'Checking…'}</strong>
          <small>{runtimeHealth === 'Degraded' ? 'Last runtime error reported' : runtimeHealth === 'Ready' ? 'Available when selected models are unavailable' : 'Waiting for backend status'}</small></div>
        <div><span>Generation queue</span><strong>{Number(queue.active ?? 0)} active · {Number(queue.waiting ?? 0)} waiting</strong>
          <small>{queue.concurrency ? `${queue.concurrency} concurrent requests` : 'Queue capacity reported by server'}</small></div>
        <div><span>Embeddings</span><strong>{st?.embeddings ? `${str(st.embedding_backend) || 'Configured'}${st.embedding_model ? ` · ${st.embedding_model}` : ''}` : 'Not configured'}</strong>
          <small>Used for shared retrieval and source search</small></div>
      </div>
      {healthCheckedAt && <p className="md-xs md-mu md-health-time">Updated {healthCheckedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · refreshes every 15 seconds</p>}
    </section>

    <section className="card md-provider-health" aria-label="Provider routing health">
      <div className="md-row between"><div><h2 className="card-title">Provider routing health</h2>
        <p className="md-mu md-sm">Live routing eligibility, recent latency, token usage, and estimated spend. Probes run only when requested.</p></div>
        <span className="md-xs md-mu">{providerHealth.length} registered</span></div>
      {!providerHealth.length && <p className="md-mu md-sm">No provider profiles are currently registered with the router.</p>}
      {providerHealth.map(provider => {
        const health = provider.health ?? {}
        const state = str(health.state) || 'unknown'
        return <div key={provider.provider_id} className="md-rowline">
          <div className="md-trunc"><b className="md-sm">{provider.provider_id} · {LABELS[provider.backend] ?? provider.backend}</b>
            <div className="md-xs md-mu">{provider.model || 'Model not reported'} · {provider.is_local ? 'local' : 'remote'} · {(provider.capabilities ?? []).join(', ')}</div>
            <div className="md-xs md-mu">Health: {state} · p50 {str(health.latency_p50_ms) || '—'} ms · p95 {str(health.latency_p95_ms) || '—'} ms · {str(health.input_tokens) || '0'} in / {str(health.output_tokens) || '0'} out tokens · estimated cost {str(health.estimated_cost) || '0'}</div>
          </div>
          <button className="btn sm" type="button" disabled={busy === `probe-${provider.provider_id}`}
            onClick={() => void probeProvider(provider.provider_id)}>{busy === `probe-${provider.provider_id}` ? 'Probing…' : 'Probe'}</button>
        </div>
      })}
    </section>

    <nav className="md-flow-tabs md-settings-tabs" aria-label="AI settings sections"><button className={flowTab === 'providers' ? 'on' : ''} onClick={() => setFlowTab('providers')}>Providers</button><button className={flowTab === 'generation' ? 'on' : ''} onClick={() => setFlowTab('generation')}>Generation &amp; editor</button><button className={flowTab === 'test' ? 'on' : ''} onClick={() => setFlowTab('test')}>Test</button></nav>

    {active === 'daemon' && <div className="card md-rowline" style={{ marginBottom: 16 }}>
      <div><strong>Rama Daemon</strong><p className="md-mu md-sm" style={{ margin: 0 }}>Connected — generation runs on the shared runtime daemon.</p></div>
      <button className="btn ghost" disabled={busy === 'disc'} onClick={() => void run('disc', () => api.models.daemonDisconnect(), 'Disconnected from daemon.')}>Disconnect</button></div>}

    {flowTab === 'providers' && <div className="md-grid2 md-setup-grid" style={{ alignItems: 'start' }}>
      <div className="card md-stack md-setup-card">
        <h2 className="card-title"><Icon name="ops" size={16} /> Provider connection</h2>
        <label className="md-field"><span>Provider</span><select className="md-in" value={tab} onChange={e => setProvider(e.target.value)}>{types.map(t => <option key={t} value={t}>{LABELS[t] ?? t}</option>)}</select></label>
        <p className="md-provider-note">{tab === 'ollama' ? 'Connect to a local Ollama server and fetch its installed models.' : tab === 'anthropic' ? 'Fetch Anthropic models and connect through Rama’s native Messages API.' : tab === 'gemini' ? 'Fetch Gemini models and connect through Google’s native generateContent API.' : tab === 'openai' ? 'Configure an OpenAI compatible endpoint. The key is sent only to Rama when you connect.' : 'Configure this backend using Rama’s supported model interface.'}</p>
        <p className="md-mu md-sm" style={{ margin: 0 }}>{tab === 'daemon' ? 'Use the shared Rama runtime daemon — no config needed.' : 'Save and warm this model for immediate selection in chat.'}</p>
        {st?.allowed_hosts && <p className="md-xs md-mu">Allowed hosts: {st.allowed_hosts.join(', ')}</p>}
        {discoverable && <div className="md-discovery"><Field k="discovery-url" label="API base URL" ph={tab === 'ollama' ? 'http://127.0.0.1:11434' : tab === 'gemini' ? 'https://generativelanguage.googleapis.com/v1beta' : tab === 'anthropic' ? 'https://api.anthropic.com' : 'https://api.openai.com/v1'} val={discoveryUrl} onCh={setDiscoveryUrl} />{(tab === 'openai' || tab === 'anthropic' || tab === 'gemini') && <Field k="discovery-key" label="API key" type="password" ph={hasSavedCredential ? 'Saved key will be used when blank' : `Paste ${LABELS[tab]} API key`} val={discoveryKey || cfg.api_key || ''} onCh={v => { setDiscoveryKey(v); setCfg(c => ({ ...c, api_key: v })) }} />}{inlineModelSetup && <button className="btn" disabled={busy === 'discover'} onClick={() => void discover()}>{busy === 'discover' ? 'Fetching models…' : 'Fetch models'}</button>}{tab !== 'ollama' && <div className="md-credential-row"><div><span>Credential storage</span><strong>{hasSavedCredential ? `Encrypted on this Rama server · key ending ${savedCredential?.key_hint ?? '••••'}` : 'No credential saved'}</strong></div><div className="md-row">{(discoveryKey || cfg.api_key) && <button className="btn sm" disabled={busy === 'save-credential'} onClick={() => void saveCredential()}>{busy === 'save-credential' ? 'Saving…' : 'Save key'}</button>}{hasSavedCredential && <button className="btn sm danger" disabled={busy === `remove-credential-${tab}`} onClick={() => void removeCredential(tab)}>Remove saved key</button>}</div></div>}</div>}
        {discoverable && inlineModelSetup && (
          <label className="md-field">
            <span>Model name <small>{models.length ? `${models.length} fetched` : 'Fetch models to populate'}</small></span>
            <select className="md-in" value={selectedModel} disabled={!models.length}
              onChange={e => {
                setSelectedModel(e.target.value)
                setCfg(c => ({ ...c, model: e.target.value,
                  ...(tab === 'ollama' ? { base_url: discoveryUrl.trim().replace(/\/$/, '') } : {}) }))
              }}>
              <option value="">{models.length ? 'Select a model' : 'Fetch models first'}</option>
              {modelChoices.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
            </select>
            {discoveryResult && <span className={`md-discovery-result ${discoveryResult.ok ? 'ok' : 'failed'}`} role="status"><b>{discoveryResult.ok ? '✓' : '!'}</b>{discoveryResult.message}</span>}
          </label>
        )}
        {fields.filter(([k]) => (!discoverable && k !== 'model') || (discoverable && !['model', 'api_key', 'base_url'].includes(k))).map(([k, l, ph, ty]) => <Field key={k} k={k} label={l} ph={ph} type={ty} val={cfg[k] ?? ''} onCh={v => setCfg(c => ({ ...c, [k]: v }))} />)}
        {!embeddingOnly && tab !== 'daemon' && tab !== 'echo' && <details className="md-profile-options"><summary>Profile name (optional)</summary><Field k="save" label="Name in chat model picker" ph="e.g. Office Gemini" val={saveAs} onCh={setSaveAs} /></details>}
        <div className="md-row">
          {!embeddingOnly && !savedRemoteProvider && <button className="btn primary" disabled={busy === 'act' || (tab === 'daemon' ? false : !fields.length || fields.filter(([k]) => !['model', 'api_key', 'embedding_model'].includes(k)).some(([k]) => !cfg[k]) || (keyRequired && !cfg.api_key && !hasSavedCredential) || (discoverable && inlineModelSetup && !selectedModel))} onClick={() => void (tab === 'daemon' ? run('act', () => api.models.daemonConnect(), 'Daemon connected.') : activate())}>
            {busy === 'act' ? 'Loading model…' : 'Save & warm model'}</button>}
          {!savedRemoteProvider && tab !== 'daemon' && <button className="btn" onClick={() => void run('emb', () => api.models.setEmbedder({ backend: tab, config: config() }), 'Embedder set.')}>Use for embeddings</button>}
          {!savedRemoteProvider && <button className="btn ghost sm" onClick={() => void run('embx', () => api.models.setEmbedder({}), 'Embedder disabled.')}>Disable embeddings</button>}
        </div>
      </div>

      <div className="md-stack">
        <div className="card md-stack md-connected-providers">
          <div><h2 className="card-title"><Icon name="ops" size={16} /> Connected providers</h2><p className="md-mu md-sm">Test a saved connection, choose a fetched model, then warm it for chat. Rama remains the fallback.</p></div>
          <fieldset className="md-provider-card is-active">
            <legend>Rama default · active fallback</legend>
            <div className="md-provider-heading"><strong>Rama Default</strong><span className="md-live-badge ready">ACTIVE</span></div>
            <p>Fallback model: <b>{LABELS[st?.backend ?? ''] ?? st?.backend ?? 'Rama'}{st?.model ? ` · ${st.model}` : ''}</b></p>
            <p className="md-provider-meta">Uses Rama’s configured runtime. It remains available as the fallback while saved providers are selected per chat, with the same corpus, sources, retrieval, and research context.</p>
            <div className="md-row"><button className="btn sm" disabled={busy === 'restore-rama-default'} onClick={() => void run('restore-rama-default', () => api.models.activateDefault(), 'Rama default restored.')}>Restore Rama default</button></div>
          </fieldset>
          {!savedCredentials.length && <div className="md-provider-empty"><b>No saved providers yet</b><span>Save a provider credential above. It will appear here for model selection and activation.</span></div>}
          {savedCredentials.map(credential => {
            const activeProvider = profiles.some(p => p.backend === credential.provider && p.loaded)
            const profile = profiles.find(p => p.backend === credential.provider)
            const modelName = str(profile?.config.model)
            const providerModelList = providerModels[credential.provider] ?? []
            const selectedProviderModel = providerModelSelection[credential.provider] || modelName
            return <fieldset key={credential.provider} className={`md-provider-card ${activeProvider ? 'is-active' : ''}`}><legend>{LABELS[credential.provider] ?? credential.provider}{activeProvider ? ' — READY' : ''}</legend>
              <div className="md-provider-heading"><strong>{LABELS[credential.provider] ?? credential.provider}</strong>{activeProvider && <span className="md-live-badge ready">READY</span>}</div>
              <p>Saved model: <b>{modelName || 'Select and warm a model below'}</b></p>
              <p className="md-provider-meta">Credential encrypted on this Rama server{credential.key_hint ? ` · ending ${credential.key_hint}` : ''} · {credential.base_url}</p>
              <div className="md-provider-controls"><button className="btn sm" disabled={busy === `credential-test-${credential.provider}`} onClick={() => void testSavedProvider(credential)}>{busy === `credential-test-${credential.provider}` ? 'Testing…' : 'Test connection'}</button>
                <label className="md-provider-select"><span>Select model <small>{providerModelList.length ? `${providerModelList.length} fetched` : 'Test connection first'}</small></span><select className="md-in" value={selectedProviderModel} disabled={!providerModelList.length} onChange={e => setProviderModelSelection(current => ({ ...current, [credential.provider]: e.target.value }))}><option value="">{providerModelList.length ? 'Select a model…' : 'No models fetched'}</option>{providerModelList.map(model => <option key={model.id} value={model.id}>{model.name && model.name !== model.id ? `${model.name} · ${model.id}` : model.id}</option>)}</select></label>
                <button className="btn sm primary" disabled={!selectedProviderModel || busy === `activate-credential-${credential.provider}`} onClick={() => void activateSavedProvider(credential)}>{busy === `activate-credential-${credential.provider}` ? 'Loading…' : 'Warm for chat'}</button>
                <button className="btn sm danger" disabled={busy === `remove-credential-${credential.provider}`} onClick={() => void removeCredential(credential.provider)}>Remove saved key</button></div>
            </fieldset>
          })}
        </div>
        <div className="card md-stack md-activity-card"><div className="md-row between"><h2 className="card-title"><Icon name="activity" size={16} /> Activity log</h2><button className="btn sm" disabled={!activityLog.length} onClick={() => setActivityLog([])}>Clear</button></div><textarea className="md-activity-log" readOnly value={activityLog.join('\n')} placeholder="Connection tests, model discovery, activation, and credential changes appear here…" /></div>
        <ResourceCapabilityOverview snapshot={capabilities} loading={capabilitiesLoading} onRefresh={() => void refreshCapabilities()} />
        <details className="card md-profiles-disclosure"><summary>Saved profiles</summary><div className="md-stack">
          <p className="md-mu md-sm" style={{ margin: 0 }}>Saved model choices stay warm and handle generation when selected in chat. Rama keeps the shared retrieval and fallback.</p>
          {profiles.map(p => <div key={p.profile_id} className="md-rowline">
            <div className="md-trunc"><b className="md-sm">{p.name}</b>
              <div className="md-xs md-mu">{LABELS[p.backend] ?? p.backend}{p.config.model ? ` · ${String(p.config.model)}` : ''}{p.loaded ? ' · ready' : ' · not loaded'}</div></div>
            <div className="md-row">
              <button className="btn sm" disabled={busy === `p-${p.profile_id}`} onClick={() => void run(`p-${p.profile_id}`, () => api.models.activateProfile(p.profile_id), `${p.name} is ready in chat.`)}>Warm</button>
              <button className="btn sm danger" onClick={() => a.requestConfirm({ title: `Delete profile “${p.name}”?`, confirmLabel: 'Delete', destructive: true, run: async () => { await api.models.deleteProfile(p.profile_id); await load() } })}>Delete</button>
            </div></div>)}
          {!profiles.length && <p className="md-mu md-sm">No saved profiles yet.</p>}
        </div></details>
      </div>
    </div>}

    {flowTab === 'generation' && <div className="md-stack md-generation-page">
      <section className="card md-stack md-settings-section"><h2 className="md-section-heading">Generation</h2>
        <label className="md-check-row"><input type="checkbox" checked={modelPreferences.auto} onChange={e => setModelPreferences(current => ({ ...current, auto: e.target.checked }))} /><span>Auto — provider defaults, no output cap</span></label>
        <label className="md-setting-row"><span>Temperature</span><input className="md-in" type="number" min="0" max="2" step="0.1" value={modelPreferences.temperature} disabled={modelPreferences.auto} onChange={e => setModelPreferences(current => ({ ...current, temperature: Number(e.target.value) }))} /></label>
        <label className="md-setting-row"><span>Maximum output tokens</span><input className="md-in" type="number" min="64" max="32768" step="100" value={modelPreferences.maxTokens} disabled={modelPreferences.auto} onChange={e => setModelPreferences(current => ({ ...current, maxTokens: Number(e.target.value) }))} /></label>
        <label className="md-setting-row"><span>Request timeout</span><span className="md-setting-with-unit"><input className="md-in" type="number" min="5" max="3600" value={modelPreferences.timeout} onChange={e => setModelPreferences(current => ({ ...current, timeout: Number(e.target.value) }))} />seconds</span></label>
        <label className="md-setting-row"><span>Maximum tool steps</span><input className="md-in" type="number" min="1" max="40" value={modelPreferences.maxSteps} onChange={e => setModelPreferences(current => ({ ...current, maxSteps: Number(e.target.value) }))} /></label>
        <label className="md-setting-row"><span>Default Notes edit scope</span><select className="md-in" value={modelPreferences.editScope} onChange={e => setModelPreferences(current => ({ ...current, editScope: e.target.value }))}><option value="light">Light edits</option><option value="selection">Selected text</option><option value="document">Whole note</option></select></label>
      </section>
      <section className="card md-stack md-settings-section"><h2 className="md-section-heading">Notes editor integration</h2>
        <label className="md-check-row"><input type="checkbox" checked={modelPreferences.insertPrompt} onChange={e => setModelPreferences(current => ({ ...current, insertPrompt: e.target.checked }))} /><span>Insert composer prompts into the note</span></label>
        <label className="md-check-row"><input type="checkbox" checked={modelPreferences.insertReply} onChange={e => setModelPreferences(current => ({ ...current, insertReply: e.target.checked }))} /><span>Insert AI replies into the note</span></label>
        <label className="md-setting-row"><span>Prompt insertion position</span><select className="md-in" value={modelPreferences.insertAt} onChange={e => setModelPreferences(current => ({ ...current, insertAt: e.target.value }))}><option value="end">At the end of the note</option><option value="cursor">At the cursor</option><option value="start">At the start of the note</option></select></label>
        <label className="md-setting-row"><span>Edit confirmation</span><select className="md-in" value={modelPreferences.confirmPolicy} onChange={e => setModelPreferences(current => ({ ...current, confirmPolicy: e.target.value }))}><option value="destructive">Confirm destructive or large edits</option><option value="always">Confirm every edit</option><option value="never">Do not ask for confirmation</option></select></label>
        <label className="md-setting-row"><span>Inline context limit</span><span className="md-setting-with-unit"><input className="md-in" type="number" min="1000" max="1000000" step="1000" value={modelPreferences.contextChars} onChange={e => setModelPreferences(current => ({ ...current, contextChars: Number(e.target.value) }))} />characters</span></label>
      </section>
      <section className="card md-stack md-settings-section"><h2 className="md-section-heading">Assistant style instructions</h2><textarea className="md-style-textarea" value={modelPreferences.style} onChange={e => setModelPreferences(current => ({ ...current, style: e.target.value }))} placeholder="Leave blank to use Rama’s default assistant instructions." /></section>
      <div className="md-row md-save-prefs"><button className="btn primary" onClick={saveModelPreferences}>Save preferences</button></div>
    </div>}

    {flowTab === 'test' && <section className="card md-stack md-tfcc-test"><h2 className="md-section-heading">Test</h2>
      <div className="md-test-picker"><label className="md-test-inline"><span>Provider</span><select className="md-in" value={testProvider} onChange={e => { const provider = e.target.value; setTestProvider(provider); const options = providerModels[provider] ?? []; const current = st?.backend === provider ? str(st.model) : str(profiles.find(p => p.backend === provider)?.config.model); setTestModel(options.some(m => m.id === current) ? current : (options[0]?.id ?? current)); setTestResponse('') }}><option value="">Choose a provider…</option>{['openai', 'anthropic', 'gemini', 'ollama'].map(provider => <option key={provider} value={provider}>{LABELS[provider]}</option>)}</select></label>
        <label className="md-test-inline"><span>Model</span><select className="md-in" value={testModel} disabled={!testModelChoices.length} onChange={e => setTestModel(e.target.value)}><option value="">{testModelChoices.length ? 'Select a model…' : 'Fetch models first'}</option>{testModelChoices.map(model => <option key={model.id} value={model.id}>{model.name && model.name !== model.id ? `${model.name} · ${model.id}` : model.id}</option>)}</select></label>
        <button className="btn sm" disabled={!savedCredentials.some(c => c.provider === testProvider) || busy === `credential-test-${testProvider}`} onClick={() => { const credential = savedCredentials.find(c => c.provider === testProvider); if (credential) void testSavedProvider(credential) }}>{busy === `credential-test-${testProvider}` ? 'Fetching…' : 'Fetch models'}</button></div>
      <textarea className="md-prompt md-test-prompt" value={prompt} onChange={e => setPrompt(e.target.value)} placeholder="Type a prompt to test the model…" />
      <div className="md-row"><button className="btn primary" disabled={!testModel || !prompt.trim() || busy === 'live-test'} onClick={() => void testPrompt()}>{busy === 'live-test' ? 'Sending…' : 'Send'}</button><button className="btn" onClick={() => { setPrompt(''); setTestResponse(''); setErr('') }}>Clear</button>{busy === 'live-test' && <span className="md-mu md-sm">Waiting for provider response…</span>}</div>
      <textarea className="md-test-response" readOnly value={testResponse} placeholder="Model response appears here…" aria-label="Model response" />
    </section>}
  </div>
}
