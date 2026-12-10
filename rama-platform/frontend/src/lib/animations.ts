/**
 * Animation utilities — parallax, cursor glow, haptics, and gesture helpers.
 * All respect prefers-reduced-motion and only activate on supported devices.
 */

const osReduced = () =>
  typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

const reduced = () =>
  osReduced() || (typeof document !== 'undefined' && document.documentElement.dataset.motion === 'reduced')

/**
 * Initialize ambient cursor glow — a soft radial gradient that follows the
 * mouse on desktop. Only on fine pointers (mouse/trackpad), not touch.
 */
export function initCursorGlow(ignoreAppPref = false): () => void {
  // `ignoreAppPref`: the caller (Environment) has already checked the in-app
  // switch — data-motion may be one render stale at that moment.
  if (typeof window === 'undefined' || osReduced() || (!ignoreAppPref && reduced())) return () => {}
  if (!window.matchMedia?.('(pointer: fine)').matches) return () => {}

  const el = document.createElement('div')
  el.className = 'cursor-glow'
  el.setAttribute('aria-hidden', 'true')
  document.body.appendChild(el)

  let raf = 0
  let x = -999, y = -999
  const onMove = (e: MouseEvent) => {
    x = e.clientX; y = e.clientY
    if (!raf) raf = requestAnimationFrame(() => {
      raf = 0
      el.style.transform = `translate(${x - 150}px, ${y - 150}px)`
      el.style.opacity = '1'
    })
  }
  const onLeave = () => { el.style.opacity = '0' }
  window.addEventListener('mousemove', onMove, { passive: true })
  document.documentElement.addEventListener('mouseleave', onLeave)

  return () => {
    window.removeEventListener('mousemove', onMove)
    document.documentElement.removeEventListener('mouseleave', onLeave)
    if (raf) cancelAnimationFrame(raf)
    el.remove()
  }
}

/**
 * Initialize subtle parallax on elements with [data-parallax].
 * Translates them slightly based on scroll position.
 */
export function initParallax(): () => void {
  if (typeof window === 'undefined' || reduced()) return () => {}
  const els = Array.from(document.querySelectorAll<HTMLElement>('[data-parallax]'))
  if (!els.length) return () => {}

  let raf = 0
  const onScroll = () => {
    if (raf) return
    raf = requestAnimationFrame(() => {
      raf = 0
      const y = window.scrollY
      els.forEach(el => {
        const speed = parseFloat(el.dataset.parallax || '0.1')
        el.style.transform = `translateY(${y * speed}px)`
      })
    })
  }
  window.addEventListener('scroll', onScroll, { passive: true })
  return () => { window.removeEventListener('scroll', onScroll); if (raf) cancelAnimationFrame(raf) }
}

/**
 * Trigger haptic feedback on supported devices.
 * Call on important actions: send, delete, save, etc.
 */
export function haptic(pattern: number | number[] = 10): void {
  if (reduced() || typeof navigator === 'undefined' || !('vibrate' in navigator)) return
  try { navigator.vibrate(pattern) } catch { /* not supported */ }
}

/**
 * Add swipe-to-dismiss gesture to an element.
 * Returns a cleanup function.
 */
export function initSwipeDismiss(
  el: HTMLElement,
  onDismiss: () => void,
  threshold = 80,
): () => void {
  if (typeof window === 'undefined' || reduced()) return () => {}
  let startX = 0, startY = 0, dx = 0, dy = 0, tracking = false

  const onStart = (e: TouchEvent) => {
    const t = e.touches[0]
    startX = t.clientX; startY = t.clientY; dx = 0; dy = 0; tracking = true
  }
  const onMove = (e: TouchEvent) => {
    if (!tracking) return
    const t = e.touches[0]
    dx = t.clientX - startX; dy = t.clientY - startY
    if (Math.abs(dx) > Math.abs(dy)) {
      e.preventDefault()
      el.style.transform = `translateX(${dx}px)`
      el.style.transition = 'none'
    }
  }
  const onEnd = () => {
    if (!tracking) return
    tracking = false
    el.style.transition = 'transform .2s var(--ease-out)'
    if (Math.abs(dx) > threshold) {
      el.style.transform = `translateX(${dx > 0 ? '100%' : '-100%'})`
      setTimeout(onDismiss, 200)
    } else {
      el.style.transform = ''
    }
    dx = 0; dy = 0
  }

  el.addEventListener('touchstart', onStart, { passive: true })
  el.addEventListener('touchmove', onMove, { passive: false })
  el.addEventListener('touchend', onEnd)
  return () => {
    el.removeEventListener('touchstart', onStart)
    el.removeEventListener('touchmove', onMove)
    el.removeEventListener('touchend', onEnd)
  }
}
