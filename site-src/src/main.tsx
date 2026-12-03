import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import type { Theme } from '../kit/looks'
import { RedactHero } from './RedactHero'
import { MacStill, type MacStep } from './MacSteps'
import './look.css'

// Mounts the website's illustrations. Each mount point holds a static fallback
// (the poster image, or nothing for the small drawings) until this runs.

function useScheme(): Theme {
  const q = typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: dark)') : null
  const [dark, setDark] = useState(!!q?.matches)
  useEffect(() => {
    if (!q) return
    const on = () => setDark(q.matches)
    q.addEventListener('change', on)
    return () => q.removeEventListener('change', on)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return dark ? 'dark' : 'light'
}

function useReduced() {
  const q = window.matchMedia('(prefers-reduced-motion: reduce)')
  const [r, setR] = useState(q.matches)
  useEffect(() => {
    const on = () => setR(q.matches)
    q.addEventListener('change', on)
    return () => q.removeEventListener('change', on)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return r
}

/** The hero plus its Pause / Play button (WCAG 2.2.2: moving content can be paused). */
function Hero({ toggle }: { toggle: HTMLButtonElement | null }) {
  const theme = useScheme()
  const reduced = useReduced()
  const [playing, setPlaying] = useState(true)
  useEffect(() => {
    if (!toggle) return
    toggle.hidden = reduced
    const label = toggle.querySelector('span')
    if (label) label.textContent = playing ? 'Pause animation' : 'Play animation'
    const icon = toggle.querySelector('svg')
    if (icon)
      icon.innerHTML = playing
        ? '<rect x="3" y="2" width="3.5" height="12" rx="1"/><rect x="9.5" y="2" width="3.5" height="12" rx="1"/>'
        : '<path d="M4 2.5v11a1 1 0 0 0 1.5.86l9-5.5a1 1 0 0 0 0-1.72l-9-5.5A1 1 0 0 0 4 2.5z"/>'
    const click = () => setPlaying((p) => !p)
    toggle.addEventListener('click', click)
    return () => toggle.removeEventListener('click', click)
  }, [toggle, playing, reduced])
  return <RedactHero theme={theme} playing={playing} />
}

function Still({ step }: { step: MacStep }) {
  return <MacStill step={step} theme={useScheme()} />
}

const hero = document.getElementById('ryd-hero')
if (hero) {
  hero.classList.add('is-live')
  createRoot(hero).render(<Hero toggle={document.getElementById('demo-toggle') as HTMLButtonElement | null} />)
}
document.querySelectorAll<HTMLElement>('[data-mac-step]').forEach((el) => {
  el.classList.add('is-live')
  createRoot(el).render(<Still step={el.dataset.macStep as MacStep} />)
})
