import type { FormEvent, ReactNode } from 'react'
import { useEffect, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'
import Icon from '../common/Icon'
import { MOD_KEY } from '../common/ShortcutsDialog'
import { accountApi, rama, ramaApi } from '../../lib/api/ramaAdapter'
import VectorStorePanel from './VectorStorePanel'
import GitHubIntegrationPanel from './GitHubIntegrationPanel'

// Defined at module level (it used to live inside SettingsPage, which made
// React treat it as a new component type on every render: the whole list
// remounted on each click and keyboard focus was lost).
function Row({ id, title, desc, children }: { id: string; title: string; desc?: string; children: ReactNode }) {
  return (
    <div className="settings-row">
      <div>
        <div className="row-title" id={`${id}-label`}>{title}</div>
        {desc && <div className="row-desc" id={`${id}-desc`}>{desc}</div>}
      </div>
      <div className="row-end">{children}</div>
    </div>
  )
}

function Switch({ id, checked, onChange, hasDesc = true }: { id: string; checked: boolean; onChange: (next: boolean) => void; hasDesc?: boolean }) {
  return (
    <button
      type="button"
      id={id}
      className={`switch ${checked ? 'checked' : ''}`}
      role="switch"
      aria-checked={checked}
      aria-labelledby={`${id}-label`}
      aria-describedby={hasDesc ? `${id}-desc` : undefined}
      onClick={() => onChange(!checked)}
    />
  )
}

function Section({ icon, title, blurb, children }: { icon: 'sun' | 'user' | 'settings' | 'keyboard' | 'speaker'; title: string; blurb: string; children: ReactNode }) {
  return (
    <section className="settings-group">
      <div className="settings-section-heading">
        <span className="settings-icon" aria-hidden><Icon name={icon} size={18} /></span>
        <div><h2>{title}</h2><p>{blurb}</p></div>
      </div>
      <div className="settings-list">{children}</div>
    </section>
  )
}

interface TtsVoice { id: string; label: string; lang?: string; installed?: boolean; downloadable?: boolean }

const TTS_ENGINES = [['kokoro', 'Kokoro'], ['piper', 'Piper'], ['macos', 'Native'], ['espeak', 'eSpeak']] as const
const TTS_FALLBACKS = [['none', 'None'], ...TTS_ENGINES] as const

// Account tools carried forward from the v4 settings page. These use the
// same account endpoints as the old UI and sit alongside, rather than replace,
// the v5 workspace appearance and accessibility controls.
type AccountUser = { username?: string; first_name?: string; last_name?: string; email?: string; phone?: string }
type ProfileResult = { user: AccountUser; profile?: { first_name?: string; last_name?: string } }
type AccountUsage = { tokens: { prompt: number; completion: number; total: number }; requests: { count: number; errors: number | null; avg_ms: number | null }; period_days: number }
type AccountSession = { session_id: string; created_at: number | string; current: boolean }
type AccountKey = { key_id: string; prefix: string; name: string; scopes: string[]; created_at: number; last_used_at: number | null; expires_at: number | null; revoked: boolean }
type AccountMemory = { memory_id: string; content: string; created_at: string }

const fmtNumber = (n: number) => n.toLocaleString()
const fmtAccountDate = (v: number | string) => {
  const d = typeof v === 'number' ? new Date(v * 1000) : new Date(v)
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString()
}

function AccountProfile() {
  const [form, setForm] = useState({ first_name: '', last_name: '', username: '', email: '', phone: '', current_password: '' })
  const [initial, setInitial] = useState({ email: '', phone: '' })
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  useEffect(() => {
    let alive = true
    rama<ProfileResult>('/api/account/profile').then(d => {
      if (!alive) return
      const email = d.user.email ?? ''; const phone = d.user.phone ?? ''
      setInitial({ email, phone })
      setForm(f => ({ ...f, first_name: d.profile?.first_name ?? d.user.first_name ?? '', last_name: d.profile?.last_name ?? d.user.last_name ?? '', username: d.user.username ?? '', email, phone }))
    }).catch(e => { if (alive) setError(e.message) })
    return () => { alive = false }
  }, [])
  const save = async (e: FormEvent) => {
    e.preventDefault(); setError(''); setNotice('')
    try {
      const body: Record<string, string> = { first_name: form.first_name, last_name: form.last_name, username: form.username }
      if (form.email !== initial.email || form.phone !== initial.phone) {
        body.email = form.email; body.phone = form.phone; body.current_password = form.current_password
      }
      await rama('/api/account/profile', { method: 'PATCH', body })
      setInitial({ email: form.email, phone: form.phone })
      setForm(f => ({ ...f, current_password: '' }))
      setNotice('Profile saved.')
    } catch (e) { setError((e as Error).message) }
  }
  return <form className="settings-account-form" onSubmit={save}>
    {error && <p className="settings-inline-error" role="alert">{error}</p>}{notice && <p className="settings-inline-notice" role="status">{notice}</p>}
    <div className="settings-account-grid">{([['first_name','First name'],['last_name','Last name'],['username','Username'],['email','Email'],['phone','Phone']] as const).map(([key,label]) => <label key={key}><span>{label}</span><input className="input" value={form[key]} type={key === 'email' ? 'email' : key === 'phone' ? 'tel' : 'text'} onChange={e => setForm(f => ({ ...f, [key]: e.target.value }))} /></label>)}</div>
    {(form.email !== initial.email || form.phone !== initial.phone) && <label className="settings-password-confirm"><span>Current password required to change email or phone</span><input className="input" type="password" autoComplete="current-password" value={form.current_password} onChange={e => setForm(f => ({ ...f, current_password: e.target.value }))} required /></label>}
    <button className="btn primary" type="submit">Save profile</button>
  </form>
}

function LegacyPreferences() {
  const [prefs, setPrefs] = useState<Record<string, unknown> | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { accountApi.getPreferences().then(setPrefs).catch(e => setError(e.message)) }, [])
  const update = async (values: Record<string, unknown>) => {
    setError('')
    try { const p = await accountApi.updatePreferences(values); setPrefs(p); window.dispatchEvent(new Event('rama:account-prefs')) } catch (e) { setError((e as Error).message) }
  }
  if (!prefs) return <div className="settings-account-stack">{error && <p className="settings-inline-error" role="alert">{error}</p>}<p className="row-desc">Loading account preferences…</p></div>
  const notifications = (prefs.notification_prefs ?? {}) as Record<string, boolean>
  return <div className="settings-account-stack">
    {error && <p className="settings-inline-error" role="alert">{error}</p>}
    <div className="settings-account-grid">
      <label><span>Language</span><select className="input" value={String(prefs.language ?? 'en')} onChange={e => void update({ language: e.target.value })}>{[['en','English'],['ne','नेपाली'],['hi','हिन्दी'],['es','Español'],['fr','Français'],['de','Deutsch'],['zh','中文'],['ar','العربية']].map(([v,l]) => <option key={v} value={v}>{l}</option>)}</select></label>
      <label><span>Time zone</span><select className="input" value={String(prefs.timezone ?? 'UTC')} onChange={e => void update({ timezone: e.target.value })}>{Array.from(new Set([String(prefs.timezone ?? 'UTC'), Intl.DateTimeFormat().resolvedOptions().timeZone, 'UTC', ...((Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.('timeZone') ?? [])])).map(z => <option key={z}>{z}</option>)}</select></label>
    </div>
    <label className="settings-check"><input type="checkbox" checked={prefs.streaming_enabled !== false} onChange={e => void update({ streaming_enabled: e.target.checked })} />Stream answers as they're written</label>
    <label className="settings-check"><input type="checkbox" checked={prefs.memory_enabled === true} onChange={e => void update({ memory_enabled: e.target.checked })} />Personal memory — let Rama remember facts you save below</label>
    <div className="settings-account-subhead">Notifications <span>Shown in the bell; everything is on unless you turn it off.</span></div>
    {([['job','Job updates','When a background job finishes or fails'],['canvas_comment','Canvas comments','When someone comments on your canvas'],['digest','Digests','Periodic summary emails and in-app digests']] as const).map(([key,label,hint]) => <label className="settings-check" title={hint} key={key}><input type="checkbox" checked={notifications[key] !== false} onChange={e => void update({ notification_prefs: { [key]: e.target.checked } })} /><span>{label} <small>{hint}</small></span></label>)}
  </div>
}

function AccountUsage() {
  const [data, setData] = useState<AccountUsage | null>(null); const [busy, setBusy] = useState(false); const [error, setError] = useState('')
  const load = () => { setBusy(true); setError(''); rama<AccountUsage>('/api/account/usage').then(setData).catch(e => setError(e.message)).finally(() => setBusy(false)) }
  useEffect(load, [])
  if (error) return <p className="settings-inline-error" role="alert">{error}</p>
  if (!data) return <p className="row-desc">Loading usage…</p>
  return <div className="settings-account-stack"><div className="settings-section-tools"><span>Rolling {data.period_days}-day window. Per-user request errors and latency aren't tracked.</span><button className="btn" onClick={load} disabled={busy}>{busy ? 'Refreshing…' : 'Refresh'}</button></div>{([['Prompt tokens',fmtNumber(data.tokens.prompt)],['Completion tokens',fmtNumber(data.tokens.completion)],['Total tokens',fmtNumber(data.tokens.total)],['Requests',fmtNumber(data.requests.count)]] as const).map(([l,v]) => <div className="settings-stat" key={l}><span>{l}</span><b>{v}</b></div>)}{data.requests.errors != null && <div className="settings-stat"><span>Request errors</span><b>{fmtNumber(data.requests.errors)}</b></div>}{data.requests.avg_ms != null && <div className="settings-stat"><span>Average latency</span><b>{Math.round(data.requests.avg_ms)} ms</b></div>}{data.tokens.total === 0 && data.requests.count === 0 && <p className="row-desc">No usage recorded yet in this period.</p>}</div>
}

function AccountMemory() {
  const [items, setItems] = useState<AccountMemory[]>([]); const [enabled, setEnabled] = useState(false); const [text, setText] = useState(''); const [error, setError] = useState('')
  const load = () => rama<{ enabled: boolean; entries: AccountMemory[] }>('/api/account/memory').then(d => { setEnabled(d.enabled); setItems(d.entries) }).catch(e => setError(e.message))
  useEffect(() => { void load(); const changed = () => { void load() }; window.addEventListener('rama:account-prefs', changed); return () => window.removeEventListener('rama:account-prefs', changed) }, [])
  const add = async (e: FormEvent) => { e.preventDefault(); if (!text.trim()) return; try { await rama('/api/account/memory', { body: { content: text.trim() } }); setText(''); await load() } catch (e) { setError((e as Error).message) } }
  const remove = async (id: string) => { try { await rama(`/api/account/memory/${id}`, { method: 'DELETE' }); await load() } catch (e) { setError((e as Error).message) } }
  return <div className="settings-account-stack">{error && <p className="settings-inline-error" role="alert">{error}</p>}{!enabled ? <p className="row-desc">Turn on personal memory in Preferences to save facts about yourself or your work.</p> : <><form className="settings-memory-form" onSubmit={add}><input className="input" aria-label="New memory" placeholder="e.g. I work on the Kathmandu water project" value={text} onChange={e => setText(e.target.value)} /><button className="btn" disabled={!text.trim()}>Add</button></form>{items.map(m => <div className="settings-memory-item" key={m.memory_id}><span>{m.content}</span><button className="btn" onClick={() => void remove(m.memory_id)} aria-label="Delete memory">Delete</button></div>)}</>}</div>
}

function AccountSessions() {
  const [items, setItems] = useState<AccountSession[]>([]); const [error, setError] = useState('')
  const load = () => rama<AccountSession[]>('/api/account/sessions').then(setItems).catch(e => setError(e.message))
  useEffect(() => { void load() }, [])
  const revokeOthers = async () => { try { await rama('/api/account/sessions/revoke-others', { method: 'POST', body: {} }); await load() } catch (e) { setError((e as Error).message) } }
  const revoke = async (id: string) => { try { await rama(`/api/account/sessions/${id}`, { method: 'DELETE' }); await load() } catch (e) { setError((e as Error).message) } }
  return <div className="settings-account-stack">{error && <p className="settings-inline-error" role="alert">{error}</p>}{!items.length ? <p className="row-desc">No active sessions.</p> : items.map(s => <div className="settings-memory-item" key={s.session_id}><span>Signed in {fmtAccountDate(s.created_at)} {s.current && <b className="tag">This device</b>}</span>{!s.current && <button className="btn" onClick={() => void revoke(s.session_id)}>Sign out</button>}</div>)}{items.filter(s => !s.current).length > 1 && <button className="btn" onClick={() => void revokeOthers()}>Sign out other devices</button>}</div>
}

function AccountKeys() {
  const st = useAppState(s => ({ user: s.user })); const [items, setItems] = useState<AccountKey[]>([]); const [error, setError] = useState(''); const [open, setOpen] = useState(false); const [name, setName] = useState(''); const [scopes, setScopes] = useState<string[]>(['chat']); const [days, setDays] = useState('90'); const [secret, setSecret] = useState('')
  const load = () => rama<AccountKey[]>('/api/account/api-keys').then(setItems).catch(e => setError(e.message))
  useEffect(() => { void load() }, [])
  const create = async (e: FormEvent) => { e.preventDefault(); setError(''); try { const r = await rama<{ key: string }>('/api/account/api-keys', { body: { name, scopes, expires_days: days ? Number(days) : null } }); setSecret(r.key); setOpen(false); setName(''); await load() } catch (e) { setError((e as Error).message) } }
  const revoke = async (id: string) => { if (!window.confirm('Revoke this API key? Applications using it will stop working.')) return; try { await rama(`/api/account/api-keys/${id}`, { method: 'DELETE' }); await load() } catch (e) { setError((e as Error).message) } }
  const available = ['chat','knowledge:read','knowledge:write', ...(st.user?.is_admin ? ['admin'] : [])]
  return <div className="settings-account-stack">{error && <p className="settings-inline-error" role="alert">{error}</p>}<p className="row-desc">Use keys with any OpenAI-compatible client: base URL <code>{location.origin}/v1</code>, model <code>rama</code>.</p>{items.filter(k => !k.revoked).map(k => <div className="settings-memory-item" key={k.key_id}><span><b>{k.name}</b> <code>{k.prefix}…</code><small>{k.scopes.join(', ')} · {k.last_used_at ? `used ${fmtAccountDate(k.last_used_at)}` : 'never used'}{k.expires_at ? ` · expires ${fmtAccountDate(k.expires_at)}` : ''}</small></span><button className="btn" onClick={() => void revoke(k.key_id)}>Revoke</button></div>)}<button className="btn" onClick={() => setOpen(true)}>New API key</button>{open && <div className="settings-dialog-backdrop" role="presentation"><form className="settings-dialog" onSubmit={create}><h3>New API key</h3><label><span>Name</span><input className="input" required value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Laptop script" /></label><fieldset><legend>Permissions</legend>{available.map(s => <label className="settings-check" key={s}><input type="checkbox" checked={scopes.includes(s)} onChange={e => setScopes(x => e.target.checked ? [...x,s] : x.filter(y => y !== s))} />{s}</label>)}</fieldset><label><span>Expires</span><select className="input" value={days} onChange={e => setDays(e.target.value)}><option value="30">30 days</option><option value="90">90 days</option><option value="365">1 year</option><option value="">Never</option></select></label><div className="settings-dialog-actions"><button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button><button className="btn primary" disabled={!name.trim() || !scopes.length}>Create key</button></div></form></div>}{secret && <div className="settings-dialog-backdrop"><div className="settings-dialog"><h3>Copy your API key</h3><p>This is the only time the key is shown. It is stored as a hash.</p><code className="settings-secret">{secret}</code><div className="settings-dialog-actions"><button className="btn primary" onClick={() => { void navigator.clipboard?.writeText(secret); setSecret('') }}>Copy key</button><button className="btn" onClick={() => setSecret('')}>Done</button></div></div></div>}</div>
}

function AccountPassword() {
  const a = useAppActions(); const [form, setForm] = useState({ current_password: '', password: '', confirm_password: '' }); const [error, setError] = useState(''); const [notice, setNotice] = useState('')
  const submit = async (e: FormEvent) => { e.preventDefault(); setError(''); setNotice(''); try { await rama('/api/account/password', { body: form }); setNotice('Password changed. Sign in again with your new password.'); setTimeout(() => void a.logout(), 1200) } catch (e) { setError((e as Error).message) } }
  return <form className="settings-account-stack" onSubmit={submit}>{error && <p className="settings-inline-error" role="alert">{error}</p>}{notice && <p className="settings-inline-notice" role="status">{notice}</p>}<div className="settings-account-grid"><label><span>Current password</span><input className="input" type="password" autoComplete="current-password" required value={form.current_password} onChange={e => setForm(f => ({ ...f, current_password: e.target.value }))} /></label><label><span>New password</span><input className="input" type="password" autoComplete="new-password" minLength={12} required value={form.password} onChange={e => setForm(f => ({ ...f, password: e.target.value }))} /></label><label><span>Confirm</span><input className="input" type="password" autoComplete="new-password" required value={form.confirm_password} onChange={e => setForm(f => ({ ...f, confirm_password: e.target.value }))} /></label></div><p className="row-desc">Changing your password signs you out everywhere and revokes your API keys.</p><button className="btn primary">Change password</button></form>
}

function AccountData() {
  const st = useAppState(s => ({ user: s.user })); const a = useAppActions(); const [error, setError] = useState('')
  const exportData = async () => { setError(''); try { const d = await rama('/api/account/export'); const url = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: 'application/json' })); const link = Object.assign(document.createElement('a'), { href: url, download: `rama-export-${st.user?.username ?? 'account'}.json` }); link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) } catch (e) { setError((e as Error).message) } }
  const deleteAccount = async () => { const username = st.user?.username ?? ''; if (!window.confirm(`Permanently delete your account and personal collections? This cannot be undone. You will need your password and username (${username}) to confirm.`)) return; const password = window.prompt('Enter your current password to confirm account deletion.'); if (password === null) return; const confirmation = window.prompt(`Type your username (${username}) to confirm.`); if (confirmation === null) return; try { await rama('/api/account/delete', { body: { password, confirmation } }); await a.logout() } catch (e) { setError((e as Error).message) } }
  return <div className="settings-account-stack">{error && <p className="settings-inline-error" role="alert">{error}</p>}<div className="settings-section-tools"><span>Download your profile, conversations, memory and key list as JSON.</span><button className="btn" onClick={() => void exportData()}>Export data</button></div><div className="settings-section-tools"><span>Permanently delete your account and personal collections.</span><button className="btn danger-outline" onClick={() => void deleteAccount()}>Delete account</button></div></div>
}

function DeveloperDisplay() {
  const [enabled, setEnabled] = useState(() => { try { return JSON.parse(localStorage.getItem('rama.devStats.v1') ?? 'false') === true } catch { return false } })
  return <label className="settings-check"><input type="checkbox" checked={enabled} onChange={e => { setEnabled(e.target.checked); try { localStorage.setItem('rama.devStats.v1', JSON.stringify(e.target.checked)) } catch { /* browser storage may be unavailable */ } }} />Show developer statistics under answers (tokens, timings, memory). This browser only.</label>
}

function TtsSettings() {
  const a = useAppActions()
  const st = useAppState(s => ({ prefs: s.prefs, user: s.user }))
  
  const p = st.prefs
  const [voices, setVoices] = useState<TtsVoice[]>([])
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let live = true
    ramaApi.ttsVoices(p.ttsEngine).then(r => { if (live) setVoices(r.voices ?? []) })
      .catch(() => { if (live) setVoices([]) })
    return () => { live = false }
  }, [p.ttsEngine])

  const engLabel = (e: string) => TTS_ENGINES.find(([k]) => k === e)?.[1] ?? e

  const test = async () => {
    setBusy('test'); setNotice('')
    try {
      const r = await ramaApi.tts('Hello! This is your Rama voice.',
        p.ttsVoice || undefined, undefined, p.ttsEngine,
        p.ttsFallback === 'none' ? undefined : p.ttsFallback)
      const audio = new Audio(r.url)
      audio.onended = () => setBusy('')
      void audio.play().catch(() => setBusy(''))
      setNotice(`Playing via ${r.engine ?? p.ttsEngine}`)
    } catch (e: any) {
      setNotice(`Test failed: ${e?.message ?? e}`)
    } finally { setBusy('') }
  }

  const download = async (voice: string) => {
    setBusy(voice); setNotice('')
    try {
      await ramaApi.ttsVoiceDownload(voice)
      setNotice(`${voice} downloaded.`)
      const r = await ramaApi.ttsVoices('piper')
      setVoices(r.voices ?? [])
      a.setPref('ttsVoice', voice)
    } catch (e: any) {
      setNotice(`Download failed: ${e?.message ?? e}`)
    } finally { setBusy('') }
  }

  const installed = voices.filter(v => v.installed !== false)
  const downloadable = voices.filter(v => v.downloadable && !v.installed)

  return <>
    <Row id="set-tts-eng" title="Voice engine" desc="Primary engine for read aloud and narrated answers.">
      <div className="segmented" role="group" aria-labelledby="set-tts-eng-label">
        {TTS_ENGINES.map(([eng, label]) => (
          <button key={eng} type="button" aria-pressed={p.ttsEngine === eng}
                  onClick={() => { a.setPref('ttsEngine', eng); a.setPref('ttsVoice', '') }}>{label}</button>
        ))}
      </div>
    </Row>
    <Row id="set-tts-fb" title="Fallback engine" desc="Used only if the primary engine fails — no automatic progression.">
      <div className="segmented" role="group" aria-labelledby="set-tts-fb-label">
        {TTS_FALLBACKS.map(([eng, label]) => (
          <button key={eng} type="button" aria-pressed={p.ttsFallback === eng}
                  disabled={eng !== 'none' && eng === p.ttsEngine}
                  onClick={() => a.setPref('ttsFallback', eng)}>{label}</button>
        ))}
      </div>
    </Row>
    <Row id="set-tts-voice" title="Voice" desc={p.ttsEngine === 'piper' ? 'Installed voices; download more below.' : 'Voice for the selected engine.'}>
      <select className="input" value={p.ttsVoice} aria-label="Voice"
              onChange={e => a.setPref('ttsVoice', e.target.value)}>
        <option value="">Default</option>
        {installed.map(v => <option key={v.id} value={v.id}>{v.label}{v.lang ? ` (${v.lang})` : ''}</option>)}
      </select>
    </Row>
    {p.ttsEngine === 'piper' && downloadable.length > 0 && (
      <Row id="set-tts-dl" title="Download voices" desc="Piper voice models (~60MB each) fetched from the official voice repository.">
        <select className="input" value="" aria-label="Download a voice"
                onChange={e => { if (e.target.value) void download(e.target.value) }}>
          <option value="">Choose a voice to download…</option>
          {downloadable.map(v => <option key={v.id} value={v.id}>{v.label}</option>)}
        </select>
      </Row>
    )}
    <Row id="set-tts-test" title="Test voice" desc="Synthesizes a short sample with your current engine, fallback and voice.">
      <button type="button" className="btn" onClick={() => void test()} disabled={!!busy}>
        <Icon name="speaker" size={15} /> {busy === 'test' ? 'Testing…' : 'Test'}
      </button>
    </Row>
    {notice && <div className="row-desc" style={{ padding: '0 14px 10px' }}>{notice}</div>}
  </>
}

export default function SettingsPage() {
  const a = useAppActions()
  const st = useAppState(s => ({ prefs: s.prefs }))
  
  const p = st.prefs

  return (
    <div className="page settings-page">
      <header className="page-header-row">
        <div>
          <span className="eyebrow">Make the workspace yours</span>
          <h1 className="page-title">Settings</h1>
          <p className="page-sub">Tune appearance, accessibility and workspace behavior. Preferences are saved on this device.</p>
        </div>
        <span className="settings-device-pill"><i /> Saved locally</span>
      </header>

      <Section icon="sun" title="Appearance" blurb="Set the visual tone and reading comfort.">
        <Row id="set-theme" title="Color theme" desc="Choose a palette. The theme also works in light and dark mode.">
          <div className="theme-options" role="group" aria-labelledby="set-theme-label">
            {(['paris', 'graphite', 'midnight', 'blue'] as const).map(theme => (
              <button
                key={theme}
                type="button"
                className={`theme-option ${p.theme === theme ? 'selected' : ''}`}
                aria-pressed={p.theme === theme}
                onClick={() => a.setTheme(theme)}
              >
                <span className={`theme-swatch ${theme}`} />
                <span>{theme[0].toUpperCase() + theme.slice(1)}</span>
                {p.theme === theme && <i aria-hidden>✓</i>}
              </button>
            ))}
          </div>
        </Row>
        <Row id="set-mode" title="Color mode" desc="Use a light or dark interface across the workspace.">
          <div className="segmented" role="group" aria-labelledby="set-mode-label">
            <button type="button" aria-pressed={!p.dark} onClick={() => a.setPref('dark', false)}>Light</button>
            <button type="button" aria-pressed={p.dark} onClick={() => a.setPref('dark', true)}>Dark</button>
          </div>
        </Row>
        <Row id="set-size" title="Text size" desc="Scales the whole interface, not just body text.">
          <div className="segmented" role="group" aria-labelledby="set-size-label">
            {([['s', 'Small'], ['m', 'Medium'], ['l', 'Large']] as const).map(([size, label]) => (
              <button key={size} type="button" aria-pressed={p.textSize === size} onClick={() => a.setPref('textSize', size)}>{label}</button>
            ))}
          </div>
        </Row>
        <Row id="set-face" title="Typeface" desc="Switch the interface font family across the workspace.">
          <div className="segmented" role="group" aria-labelledby="set-face-label">
            {([['sans', 'Sans'], ['serif', 'Serif'], ['system', 'System']] as const).map(([tf, label]) => (
              <button key={tf} type="button" aria-pressed={p.typeface === tf} onClick={() => a.setPref('typeface', tf)}>{label}</button>
            ))}
          </div>
        </Row>
      </Section>

      <Section icon="settings" title="Accessibility" blurb="Reduce visual friction and make the workspace easier to use.">
        <Row id="set-motion" title="Reduced motion" desc="Reduce animation and transition effects.">
          <Switch id="set-motion" checked={p.reducedMotion} onChange={v => a.setPref('reducedMotion', v)} />
        </Row>
        <Row id="set-contrast" title="High contrast" desc="Strengthen borders and text contrast throughout the interface.">
          <Switch id="set-contrast" checked={p.highContrast} onChange={v => a.setPref('highContrast', v)} />
        </Row>
        <Row id="set-dyslexia" title="Dyslexia-friendly font" desc="Use a more distinctive, spacious fallback font for reading.">
          <Switch id="set-dyslexia" checked={p.dyslexiaFont} onChange={v => a.setPref('dyslexiaFont', v)} />
        </Row>
      </Section>

      <Section icon="speaker" title="Choose your Read Aloud" blurb="Voice engine, fallback and voice for the speaker button and narrated answers.">
        <TtsSettings />
      </Section>

      <Section icon="settings" title="GitHub integration" blurb="Connect your GitHub account securely and let Rama work with repositories you are authorized to access.">
        <GitHubIntegrationPanel />
      </Section>

      <Section icon="settings" title="Knowledge vector store" blurb="Generate vectors only when you start a run, activate a complete model, and verify search against the active store.">
        <VectorStorePanel />
      </Section>

      <Section icon="keyboard" title="Workspace" blurb="Shortcuts, onboarding and where your data lives.">
        <Row id="set-keys" title="Keyboard shortcuts" desc={`Press ? anywhere, or ${MOD_KEY}+K to search and run commands.`}>
          <button type="button" className="btn" onClick={() => window.dispatchEvent(new CustomEvent('rama:show-shortcuts'))}>
            <Icon name="keyboard" size={15} /> View shortcuts
          </button>
        </Row>
        <Row id="set-tour" title="Product introduction" desc="Replay the quick tour of the main workspace features.">
          <button type="button" className="btn" onClick={a.replayOnboarding}>Replay tour</button>
        </Row>
        <Row id="set-storage" title="Data storage" desc="Conversations, sources and projects are stored on the Rama server. Tasks, highlights, insights, templates and drafts are stored in this browser.">
          <span className="tag">Rama server + local</span>
        </Row>
        <Row id="set-backend" title="Backend connection" desc="This app talks to the Rama server at /api (same origin). Sessions use cookies with CSRF protection.">
          <code className="inline-code">/api</code>
        </Row>
      </Section>

      <footer className="settings-footer"><span>Rama workspace preferences</span><span>Changes are applied immediately</span></footer>
    </div>
  )
}

export function AccountAccessPage() {
  const a = useAppActions()
  const user = useAppState(s => ({ user: s.user })).user
  const name = String(user?.first_name || user?.username || 'Signed in')
  const detail = String(user?.email || user?.username || '')

  return (
    <div className="page settings-page account-access-page">
      <header className="page-header-row">
        <div>
          <span className="eyebrow">Your account</span>
          <h1 className="page-title">Account and access</h1>
          <p className="page-sub">Manage your profile, preferences, devices, and access to Rama.</p>
        </div>
        <span className="settings-device-pill"><i /> Account</span>
      </header>

      <Section icon="user" title="Account" blurb="The account you're signed in with on this Rama server.">
        <div className="settings-row">
          <div className="account-card">
            <span className="account-avatar" aria-hidden>{(name[0] ?? '?').toUpperCase()}</span>
            <div><strong>{name}</strong><span>{detail}</span></div>
          </div>
          <div className="row-end"><button type="button" className="btn danger-outline" onClick={() => void a.logout()}><Icon name="logout" size={15} /> Sign out</button></div>
        </div>
      </Section>

      <div className="settings-v4-heading">
        <nav aria-label="Account and access sections" className="settings-v4-nav">
          {([['profile','Profile'],['preferences','Preferences'],['display','Display'],['personal-memory','Personal memory'],['usage','Usage'],['api-keys','API keys'],['devices','Devices'],['password','Password'],['data-and-deletion','Data and deletion']] as const).map(([id,label]) => <a key={id} href={`#account-${id}`}>{label}</a>)}
        </nav>
      </div>
      <div className="settings-v4-sections">
        <section className="settings-v4-section" id="account-profile"><h3>Profile</h3><p>Your name, username and contact details.</p><AccountProfile /></section>
        <section className="settings-v4-section" id="account-preferences"><h3>Preferences</h3><p>Account preferences and notifications.</p><LegacyPreferences /></section>
        <section className="settings-v4-section" id="account-display"><h3>Display</h3><p>Choices that only affect this browser.</p><DeveloperDisplay /></section>
        <section className="settings-v4-section" id="account-personal-memory"><h3>Personal memory</h3><p>Facts included as context in your own conversations.</p><AccountMemory /></section>
        <section className="settings-v4-section" id="account-usage"><h3>Usage &amp; activity</h3><p>Your token and request totals over a rolling window.</p><AccountUsage /></section>
        <section className="settings-v4-section" id="account-api-keys"><h3>API keys</h3><p>Scoped keys for scripts, apps and the OpenAI SDK.</p><AccountKeys /></section>
        <section className="settings-v4-section" id="account-devices"><h3>Devices</h3><p>Where you’re signed in.</p><AccountSessions /></section>
        <section className="settings-v4-section" id="account-password"><h3>Password</h3><p>Changing your password signs you out everywhere and revokes your API keys.</p><AccountPassword /></section>
        <section className="settings-v4-section" id="account-data-and-deletion"><h3>Data and deletion</h3><p>Export a copy of your account data or permanently delete your account and personal collections.</p><AccountData /></section>
      </div>
      <footer className="settings-footer"><span>Account and access</span><span>Preferences are saved to your Rama account</span></footer>
    </div>
  )
}
