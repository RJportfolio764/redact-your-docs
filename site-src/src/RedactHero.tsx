import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { Stage } from '../kit/stage'
import { Window, Bar } from '../kit/window'
import { States } from '../kit/motion/States'
import { Swap } from '../kit/motion/Swap'
import { Button } from '../kit/controls/Button'
import type { Act, Script } from '../kit/act'
import type { Layout, Theme } from '../kit/looks'
import type { Point } from '../kit/measure'
import './hero.css'

// Redact Your Docs, the hero. The app's page in the browser (127.0.0.1, "this
// computer"). A W-2 is dragged in from outside the frame, the personal
// details light up, "Redact everything found" turns them into [PERSON_1],
// [SSN_1]..., "Copy text for AI" copies it; then on Restore the AI's answer is
// pasted and the real name comes back. Clicking Redact starts a fresh page.
// Invented data only.

type Ghost = { on: boolean; dropped: boolean; off: Point; at: Point }
type View = 'drop' | 'file' | 'restore'
type S = {
  view: View
  ghost: Ghost
  found: boolean
  red: number
  verified: boolean
  copied: boolean
  focus: boolean
  pasted: boolean
  restored: boolean
}

const NO_GHOST: Ghost = { on: false, dropped: false, off: { x: 0, y: 0 }, at: { x: 0, y: 0 } }
const initial: S = { view: 'drop', ghost: NO_GHOST, found: false, red: 0, verified: false, copied: false, focus: false, pasted: false, restored: false }
// The still most people see: the W-2 after redaction, ready to copy for the AI
const POSTER: S = { ...initial, view: 'file', found: true, red: 4, verified: true }

const FILE = 'W-2 2025.pdf'
// `short` labels for the phone-width design, where the long ones would run into the values
const FIELDS: { label: string; short: string; value: string; token?: string }[] = [
  { label: "Employee's name", short: 'Name', value: 'John Q. Public', token: '[PERSON_1]' },
  { label: "Employee's SSN", short: 'SSN', value: '536-22-1234', token: '[SSN_1]' },
  { label: 'Employer', short: 'Employer', value: 'Acme Widgets Inc', token: '[ORG_1]' },
  { label: "Employee's address", short: 'Address', value: '123 Maple St', token: '[ADDRESS_1]' },
  { label: 'Box 1: Wages', short: 'Box 1: Wages', value: '$65,432.10' },
  { label: 'Box 2: Federal tax withheld', short: 'Box 2: Tax withheld', value: '$7,210.55' },
]

type Geo = { win: { x: number; y: number; w: number; h: number }; view: number; from: Point }
// Wide: a corner bleed, one gutter (32) above and left of the window, which runs
// off the right and the bottom; the page's content stays inside the crop.
// Compact: the same corner bleed, cut down to what the phone column needs. The file arrives from past
// the left edge, carried by the pointer.
const GEO: Record<Layout, Geo> = {
  wide: { win: { x: 32, y: 32, w: 620, h: 520 }, view: 568, from: { x: -40, y: 300 } },
  compact: { win: { x: 16, y: 16, w: 380, h: 420 }, view: 342, from: { x: -40, y: 200 } },
}

const ANSWER = (
  <>
    <span className="rh-ln">Here is a quick read of <Tok>[PERSON_1]</Tok>'s W-2 from <Tok>[ORG_1]</Tok>:</span>
    <span className="rh-ln">– Wages (box 1): $65,432.10</span>
    <span className="rh-ln">– Federal tax withheld (box 2): $7,210.55</span>
  </>
)
const RESTORED = (
  <>
    <span className="rh-ln">Here is a quick read of <b className="ryd-back">John Q. Public</b>'s W-2 from <b className="ryd-back">Acme Widgets Inc</b>:</span>
    <span className="rh-ln">– Wages (box 1): $65,432.10</span>
    <span className="rh-ln">– Federal tax withheld (box 2): $7,210.55</span>
  </>
)

const ANSWER_SHORT = (
  <>
    <span className="rh-ln">Here is a quick read of <Tok>[PERSON_1]</Tok>'s W-2 from <Tok>[ORG_1]</Tok>:</span>
    <span className="rh-ln">– Wages (box 1): $65,432.10</span>
  </>
)
const RESTORED_SHORT = (
  <>
    <span className="rh-ln">Here is a quick read of <b className="ryd-back">John Q. Public</b>'s W-2 from <b className="ryd-back">Acme Widgets Inc</b>:</span>
    <span className="rh-ln">– Wages (box 1): $65,432.10</span>
  </>
)

const script: Script<S> = async (a: Act<S>) => {
  // 1. The W-2 arrives from outside the frame, carried by the pointer, onto the drop zone
  a.mark('grab')
  const from = GEO[a.layout].from
  a.place(from)
  await a.wait(500)
  const off = { x: 52, y: 30 }
  const drop = a.rect('drop')
  // The browser shows the file under the pointer once it is over the page
  const inside = drop.x + off.x - 4
  await a.drag({ x: drop.x + drop.width * 0.5, y: drop.y + drop.height * 0.62 }, (at) => {
    a.put({ ghost: { on: at.x >= inside, dropped: false, off, at } })
  }, { duration: 1500, cursor: 'preserve' })

  // 2. Dropped: the file opens and what it found lights up
  a.mark('drop')
  await a.set((s) => ({ ghost: { ...s.ghost, dropped: true }, view: 'file' }))
  await a.wait(450)
  await a.set({ found: true })
  await a.wait(1100)

  // 3. Redact everything found: each detail becomes its placeholder
  a.mark('redact')
  await a.click({ at: 'redact', x: 0.82, y: 0.62 })
  for (let i = 1; i <= 4; i++) {
    await a.set({ red: i })
    await a.wait(110)
  }
  await a.wait(250)
  await a.set({ verified: true, ghost: NO_GHOST })
  await a.wait(1100)

  // 4. Copy text for AI
  a.mark('copy')
  await a.click({ at: 'copy', x: 0.84, y: 0.62 })
  await a.set({ copied: true })
  await a.wait(900)

  // 5. Restore: paste the AI's answer, get the real names back
  a.mark('restore')
  await a.click({ at: 'tab-restore', x: 0.7, y: 0.6 })
  await a.set({ view: 'restore' })
  await a.wait(500)
  await a.click({ at: 'answer', x: 0.86, y: 0.7 })
  await a.set({ focus: true })
  await a.wait(200)
  await a.key('cmd+v')
  await a.set({ pasted: true })
  await a.wait(900)
  await a.click({ at: 'restore', x: 0.8, y: 0.62 })
  await a.set({ focus: false, restored: true })
  a.mark('payoff')
  await a.move('rest')
  await a.wait(2200)

  // A fresh start: Redact opens an empty page; the finished work is cleared out of sight
  a.mark('reset')
  await a.click({ at: 'tab-redact', x: 0.7, y: 0.6 })
  await a.set({ view: 'drop' })
  await a.wait(500)
  await a.snap({ found: false, red: 0, verified: false, copied: false, pasted: false, restored: false })
  // ...and the pointer leaves to fetch the next document
  await a.move(GEO[a.layout].from)
  await a.wait(200)
}

export function RedactHero({ theme, playing }: { theme: Theme; playing: boolean }) {
  return (
    <Stage<S>
      width={600}
      height={470}
      compact={{ below: 560, width: 358, height: 352 }}
      initial={initial}
      poster={POSTER}
      script={playing ? script : undefined}
      theme={theme}
      fidelity="realistic"
      keys="bottom"
      cursor={{ at: { wide: GEO.wide.from, compact: GEO.compact.from } }}
      className="ryd-look ryd-hero"
    >
      {(s, _rect, layout) => {
        const g = GEO[layout]
        const compact = layout === 'compact'
        return (
          <>
            <Window
              className="rh-window"
              url={
                <span className="rh-url">
                  <span className="rh-url__addr">127.0.0.1:8731</span>
                  <span className="rh-url__tag">this computer</span>
                </span>
              }
              style={{ left: g.win.x, top: g.win.y, width: g.win.w, height: g.win.h }}
              body={{ className: 'rh-body', 'data-crop': true }}
            >
              <div className="rh-top">
                <span className="rh-brand">
                  <i className="rh-dot" />
                  {!compact && <span>Redact Your Docs</span>}
                </span>
                <span className="rh-tabs">
                  <span className="rh-tab" data-target="tab-redact" data-on={s.view !== 'restore' || undefined}>Redact</span>
                  <span className="rh-tab" data-target="tab-restore" data-on={s.view === 'restore' || undefined}>Restore</span>
                </span>
                <span className="rh-pill">
                  <i className="rh-dot" />
                  Running on this Mac
                </span>
              </div>

              <div className="rh-main" data-compact={compact || undefined} style={{ width: g.view }}>
                {/* Drop page */}
                <section className="rh-view" data-on={s.view === 'drop' || undefined}>
                  <div className="rh-h">Remove personal info</div>
                  <div className="rh-sub">{compact ? 'Everything stays on this Mac.' : 'Drop a document. Everything stays on this Mac.'}</div>
                  <div className="rh-dropzone" data-target="drop" data-drop>
                    <UploadGlyph />
                    <b>Drop files here, or click to choose</b>
                    <span>PDF, photos, Word, Excel, PowerPoint, text</span>
                  </div>
                  <div className="rh-options">
                    <span className="rh-options__label">
                      <ChevronGlyph />
                      Options
                    </span>
                    <span className="rh-options__value">Placeholders like <Tok>[PERSON_1]</Tok></span>
                  </div>
                  {!compact && <div className="rh-note">Files are kept in a private temp folder for 30 minutes, then deleted.</div>}
                </section>

                {/* Results for the file */}
                <section className="rh-view" data-on={s.view === 'file' || undefined}>
                  <div className="rh-card">
                    <div className="rh-card__head">
                      <b>
                        <States align="start" value={s.verified ? 'done' : 'todo'} states={{ todo: '4 items will be redacted', done: compact ? <><CheckGlyph /> 4 items were redacted, verified</> : '4 items were redacted' }} />
                      </b>
                      {!compact && (
                        <span className="rh-file">
                          <PdfIcon small />
                          {FILE}
                        </span>
                      )}
                    </div>
                    <div className="rh-form">
                      {(compact ? FIELDS.slice(0, 5) : FIELDS).map((f, i) => (
                        <div className="rh-field" key={f.label}>
                          <span className="rh-field__label">{compact ? f.short : f.label}</span>
                          {f.token ? (
                            <span className="rh-field__value" data-found={(s.found && s.red <= i) || undefined}>
                              <Swap id={s.red > i ? 'tok' : 'val'} duration={420}>
                                {s.red > i ? <Tok>{f.token}</Tok> : <span className="rh-val">{f.value}</span>}
                              </Swap>
                            </span>
                          ) : (
                            <span className="rh-field__value rh-money">{f.value}</span>
                          )}
                        </div>
                      ))}
                    </div>
                    <div className="rh-actions">
                      <States
                        align="start"
                        value={s.verified ? 'after' : 'before'}
                        states={{
                          before: (
                            <span className="rh-row rh-row--one">
                              <Button variant="primary" data-target="redact">Redact everything found</Button>
                              <Button>{compact ? "Review" : "Review 4 items"}</Button>
                            </span>
                          ),
                          after: compact ? (
                            <span className="rh-row">
                              <Button data-target="copy">{s.copied ? 'Copied ✓' : 'Copy text for AI'}</Button>
                            </span>
                          ) : (
                            <span className="rh-after">
                              <span className="rh-verified">
                                <CheckGlyph />
                                verified — none of the removed data remains
                              </span>
                              <span className="rh-row">
                                <Button data-target="copy">{s.copied ? 'Copied ✓' : 'Copy text for AI'}</Button>
                                <span className="rh-check">
                                  <span className="rh-check__box">
                                    <CheckGlyph />
                                  </span>
                                  Include instructions for the AI
                                </span>
                              </span>
                            </span>
                          ),
                        }}
                      />
                    </div>
                  </div>
                </section>

                {/* Restore page */}
                <section className="rh-view" data-on={s.view === 'restore' || undefined}>
                  {!compact && (
                    <>
                      <div className="rh-h">Put the real names back</div>
                      <div className="rh-label">Which document was this answer about?</div>
                      <div className="rh-select">
                        <span>{FILE} · 4 items</span>
                        <ChevronGlyph />
                      </div>
                    </>
                  )}
                  <div className="rh-label">The AI's answer</div>
                  <div className="rh-box" data-target="answer" data-cursor="ibeam" data-focus={s.focus || undefined} data-snap>
                    <span className="rh-box__text" data-on={s.pasted || undefined}>{compact ? ANSWER_SHORT : ANSWER}</span>
                  </div>
                  <span className="rh-row rh-row--gap">
                    <Button variant="primary" data-target="restore">Restore</Button>
                    <Button>Copy restored text</Button>
                  </span>
                  <div className="rh-box rh-box--out">
                    <span className="rh-box__text" data-on={s.restored || undefined}>{compact ? RESTORED_SHORT : RESTORED}</span>
                  </div>
                </section>
              </div>
            </Window>

            <DragImage ghost={s.ghost}>
              <PdfIcon />
              <span className="rh-drag__name">{FILE}</span>
            </DragImage>
            <span data-target="rest" className="rh-rest" style={compact ? { left: 300, top: 320 } : { left: 470, top: 420 }} />
          </>
        )
      }}
    </Stage>
  )
}

function Tok({ children }: { children: ReactNode }) {
  return <span className="ryd-tok">{children}</span>
}

function CheckGlyph() {
  return (
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="m3.5 8.5 3 3 6-7" />
    </svg>
  )
}

function ChevronGlyph() {
  return (
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="m4 6 4 4 4-4" />
    </svg>
  )
}

function UploadGlyph() {
  return (
    <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 15V4" />
      <path d="m7 9 5-5 5 5" />
      <path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
    </svg>
  )
}

/** A page with a folded corner and a red PDF band: the W-2 being dropped in. */
function PdfIcon({ small }: { small?: boolean }) {
  return (
    <span className="rh-pdf" data-small={small || undefined}>
      <span className="rh-pdf__band">{small ? null : 'PDF'}</span>
    </span>
  )
}

/** The drag image follows the cursor on the drag's own frame callback, and lights the drop zone under it. */
function DragImage({ ghost, children }: { ghost: Ghost; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const over = useRef<HTMLElement | null>(null)
  const following = ghost.on && !ghost.dropped
  const { x: ox, y: oy } = ghost.off
  const { x, y } = ghost.at
  useLayoutEffect(() => {
    const root = ref.current?.closest<HTMLElement>('.ss-stage')
    let next: HTMLElement | null = null
    if (following && root) {
      const box = root.getBoundingClientRect()
      const scale = box.width / root.offsetWidth || 1
      const hit = document.elementFromPoint(box.left + x * scale, box.top + y * scale)?.closest<HTMLElement>('[data-drop]') ?? null
      if (hit && root.contains(hit)) next = hit
    }
    if (next !== over.current) {
      over.current?.removeAttribute('data-over')
      next?.setAttribute('data-over', '')
      over.current = next
    }
  }, [following, x, y])
  useLayoutEffect(() => () => over.current?.removeAttribute('data-over'), [])
  return (
    <div ref={ref} className="rh-drag" data-show={following || undefined} data-dropped={ghost.dropped || undefined} style={{ transform: `translate(${x - ox}px, ${y - oy}px)` }} aria-hidden>
      <div className="rh-drag__inner" style={{ transformOrigin: `${ox}px ${oy}px` }}>
        {children}
      </div>
    </div>
  )
}
