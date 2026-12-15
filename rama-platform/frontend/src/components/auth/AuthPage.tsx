import { useRef, useState } from 'react'
import { useAppActions, useAppState } from '../../lib/store/AppStore'

function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: React.ReactNode }) {
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>{label}</label>
      {children}
      {error ? <span className="field-error" id={`${id}-error`}>{error}</span> : hint ? <span className="field-hint" id={`${id}-hint`}>{hint}</span> : null}
    </div>
  )
}

export default function AuthPage() {
  const a = useAppActions()
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [email, setEmail] = useState('')
  const [firstName, setFirstName] = useState('')
  const [lastName, setLastName] = useState('')
  const [showPw, setShowPw] = useState(false)
  const [capsLock, setCapsLock] = useState(false)
  const [confirmTouched, setConfirmTouched] = useState(false)
  const [busy, setBusy] = useState(false)
  const [playingIntro, setPlayingIntro] = useState(false)
  const [error, setError] = useState('')
  const confirmRef = useRef<HTMLInputElement>(null)
  const pendingAuth = useRef<(() => Promise<void>) | null>(null)
  const introTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const register = mode === 'register'
  const mismatch = register && confirmTouched && confirm.length > 0 && password !== confirm
  const canSubmit = !busy && !!username.trim() && !!password && (!register || (!!confirm && password === confirm))

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (busy) return
    setError('')
    if (register && password !== confirm) {
      setConfirmTouched(true)
      confirmRef.current?.focus()
      return
    }
    setBusy(true)
    pendingAuth.current = async () => {
      if (!register) await a.login(username.trim(), password)
      else await a.register({
        username: username.trim(), password, confirm_password: confirm,
        email: email.trim(), first_name: firstName.trim(), last_name: lastName.trim(),
      })
    }
    setPlayingIntro(true)
  }

  const startAuthAfterIntro = () => {
    if (introTimer.current) clearTimeout(introTimer.current)
    introTimer.current = setTimeout(() => {
      const authenticate = pendingAuth.current
      pendingAuth.current = null
      void authenticate?.().catch(err => {
      setError(err instanceof Error ? err.message : 'Authentication failed.')
      }).finally(() => { setBusy(false); setPlayingIntro(false) })
    }, 5700)
  }

  const beginDevLogin = () => {
    if (busy) return
    setBusy(true)
    setError('')
    pendingAuth.current = () => a.loginDev()
    setPlayingIntro(true)
  }

  const switchMode = () => {
    setMode(register ? 'login' : 'register')
    setError('')
    setConfirm('')
    setConfirmTouched(false)
    setShowPw(false)
  }

  const onPwKey = (event: React.KeyboardEvent) => setCapsLock(event.getModifierState?.('CapsLock') ?? false)
  const pwType = showPw ? 'text' : 'password'

  if (playingIntro) {
    return (
      <div className="auth-page auth-intro" role="status" aria-label="Playing Rama animation before sign in">
        <img className="auth-intro-mark" src="/rama_animation.svg" alt="Rama eye animation" onLoad={startAuthAfterIntro} />
      </div>
    )
  }

  return (
    <div className="auth-page">
      <form className="auth-card" onSubmit={submit} aria-labelledby="auth-title">
        <div className="auth-brand"><img className="brand-mark" src="/rama_logo.svg" alt="" /><span>Rama</span></div>
        <h1 id="auth-title">{register ? 'Create your Rama account' : 'Sign in to Rama'}</h1>
        <p className="auth-sub">
          {register
            ? 'Registration creates an account on this Rama server.'
            : 'Your conversations, knowledge and projects live on this Rama server.'}
        </p>

        {register && (
          <div className="auth-row">
            <Field id="auth-first" label="First name">
              <input id="auth-first" className="input" value={firstName} onChange={e => setFirstName(e.target.value)} placeholder="First name" autoComplete="given-name" />
            </Field>
            <Field id="auth-last" label="Last name">
              <input id="auth-last" className="input" value={lastName} onChange={e => setLastName(e.target.value)} placeholder="Last name" autoComplete="family-name" />
            </Field>
          </div>
        )}

        <Field id="auth-user" label={register ? 'Username' : 'Username or email'}>
          <input
            id="auth-user"
            className="input"
            value={username}
            onChange={e => setUsername(e.target.value)}
            placeholder={register ? 'Username' : 'Username or email'}
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            required
            autoFocus
          />
        </Field>

        {register && (
          <Field id="auth-email" label="Email">
            <input id="auth-email" className="input" type="email" value={email} onChange={e => setEmail(e.target.value)} placeholder="Email" autoComplete="email" required />
          </Field>
        )}

        <Field id="auth-pw" label="Password" hint={capsLock ? 'Caps Lock is on.' : undefined}>
          <div className="pw-wrap">
            <input
              id="auth-pw"
              className="input"
              type={pwType}
              value={password}
              onChange={e => setPassword(e.target.value)}
              onKeyUp={onPwKey}
              onKeyDown={onPwKey}
              placeholder="Password"
              autoComplete={register ? 'new-password' : 'current-password'}
              aria-describedby={capsLock ? 'auth-pw-hint' : undefined}
              required
            />
            <button
              type="button"
              className="pw-toggle"
              onClick={() => setShowPw(s => !s)}
              aria-pressed={showPw}
              aria-label={showPw ? 'Hide password' : 'Show password'}
            >
              {showPw ? 'Hide' : 'Show'}
            </button>
          </div>
        </Field>

        {register && (
          <Field id="auth-confirm" label="Confirm password" error={mismatch ? 'Passwords do not match.' : undefined}>
            <input
              id="auth-confirm"
              ref={confirmRef}
              className="input"
              type={pwType}
              value={confirm}
              onChange={e => setConfirm(e.target.value)}
              onBlur={() => setConfirmTouched(true)}
              placeholder="Confirm password"
              autoComplete="new-password"
              aria-invalid={mismatch || undefined}
              aria-describedby={mismatch ? 'auth-confirm-error' : undefined}
              required
            />
          </Field>
        )}

        {error && <div className="inline-error" role="alert">{error}</div>}

        <button className="btn primary auth-submit" type="submit" disabled={!canSubmit}>
          {busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}
        </button>
        {!register && (
          <button
            className="btn auth-dev"
            type="button"
            disabled={busy}
            onClick={beginDevLogin}
          >
            Dev
          </button>
        )}
        <button className="text-button auth-switch" type="button" onClick={switchMode}>
          {register ? 'Have an account? Sign in' : 'Need an account? Register'}
        </button>
      </form>
    </div>
  )
}
