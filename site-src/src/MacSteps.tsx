import { Stage } from '../kit/stage'
import { Window, Bar } from '../kit/window'
import { Button } from '../kit/controls/Button'
import type { Theme } from '../kit/looks'
import './mac.css'

// Three still drawings of the one-time "Open Anyway" steps on a Mac. Simplified
// on purpose: no Apple logos, no screenshots, bars where the exact wording
// doesn't matter. The pointer rests on the one button to click.

export type MacStep = 'warning' | 'settings' | 'confirm'

const W = 400
const H = 270

export function MacStill({ step, theme }: { step: MacStep; theme: Theme }) {
  const target = step === 'warning' ? 'done' : step === 'settings' ? 'open' : 'open2'
  return (
    <Stage width={W} height={H} theme={theme} fidelity="standard" greys="cool" hover={[target]} cursor={{ at: { at: target, x: 0.78, y: 0.72 }, still: true }} className="ryd-mac">
      {() => (step === 'warning' ? <Warning /> : step === 'settings' ? <Settings /> : <Confirm />)}
    </Stage>
  )
}

function AppIcon() {
  // The app's own icon (the same drawing as the site's favicon)
  return (
    <svg className="mk-appicon" viewBox="0 0 64 64" aria-hidden>
      <rect x="2" y="2" width="60" height="60" rx="14" fill="#eef4f1" />
      <path d="M19 10h20l10 10v32a2 2 0 0 1-2 2H19a2 2 0 0 1-2-2V12a2 2 0 0 1 2-2z" fill="#fff" stroke="#16323a" strokeWidth="2.5" strokeLinejoin="round" />
      <path d="M39 10v8a2 2 0 0 0 2 2h8" fill="none" stroke="#16323a" strokeWidth="2.5" strokeLinejoin="round" />
      <rect x="23" y="27" width="20" height="5" rx="1.2" fill="#16323a" />
      <rect x="23" y="36" width="14" height="5" rx="1.2" fill="#0f7a68" />
      <rect x="23" y="45" width="18" height="5" rx="1.2" fill="#16323a" />
    </svg>
  )
}

/** Applications in Finder behind, the warning in front. */
function Warning() {
  return (
    <>
      <Window title="Applications" receded className="mk-finder" style={{ left: 150, top: 28, width: 300, height: 290 }} body={{ className: 'mk-finder__body', 'data-crop': true }}>
        <div className="mk-list">
          {[96, 120, 80].map((w, i) => (
            <div className="mk-li" key={i}>
              <span className="mk-li__icon" />
              <Bar w={w} h={7} tone={3} />
            </div>
          ))}
          <div className="mk-li" data-selected>
            <AppIcon />
            <span>Redact Your Docs</span>
          </div>
          {[110, 70].map((w, i) => (
            <div className="mk-li" key={i}>
              <span className="mk-li__icon" />
              <Bar w={w} h={7} tone={3} />
            </div>
          ))}
        </div>
      </Window>
      <div className="mk-alert" style={{ left: 28, top: 28, width: 244 }}>
        <AppIcon />
        <div className="mk-alert__text">Apple could not verify “Redact Your Docs” is free of malware…</div>
        <span className="mk-alert__btns">
          <Button className="mk-btn">Move to Trash</Button>
          <Button variant="primary" data-target="done" className="mk-btn">Done</Button>
        </span>
      </div>
    </>
  )
}

function SettingsWindow({ receded }: { receded?: boolean }) {
  // Behind the confirmation, the button it came from is a plain bar, so only one Open Anyway shows
  return (
    <Window
      className="mk-settings"
      receded={receded}
      sidebarWidth={150}
      sidebar={
        <div className="mk-side">
          {[58, 46, 64].map((w, i) => (
            <div className="mk-side__row" key={i}>
              <span className="mk-side__icon" />
              <Bar w={w} h={6} tone={3} />
            </div>
          ))}
          <div className="mk-side__row" data-selected>
            <span className="mk-side__icon" data-on />
            <span>Privacy &amp; Security</span>
          </div>
          {[52, 40, 60].map((w, i) => (
            <div className="mk-side__row" key={i}>
              <span className="mk-side__icon" />
              <Bar w={w} h={6} tone={3} />
            </div>
          ))}
        </div>
      }
      style={{ left: 28, top: 28, width: 440, height: 290 }}
      body={{ className: 'mk-settings__body', 'data-crop': true }}
    >
      <div className="mk-pane">
        <div className="mk-pane__title">Privacy &amp; Security</div>
        <div className="mk-group">
          <Bar w={150} h={6} tone={3} />
          <Bar w={110} h={6} tone={2} />
        </div>
        <div className="mk-pane__label">Security</div>
        <div className="mk-group mk-group--msg">
          <span className="mk-msg">“Redact Your Docs” was blocked…</span>
          {receded ? <Bar w={84} h={20} r={6} tone={3} /> : <Button size="small" data-target="open" className="mk-btn">Open Anyway</Button>}
        </div>
        <div className="mk-group">
          <Bar w={120} h={6} tone={2} />
        </div>
      </div>
    </Window>
  )
}

/** System Settings, scrolled down to Security. */
function Settings() {
  return <SettingsWindow />
}

/** The confirmation in front of Settings: Open Anyway again, then the password or Touch ID. */
function Confirm() {
  return (
    <>
      <SettingsWindow receded />
      <div className="mk-alert mk-alert--confirm" style={{ left: 148, top: 28, width: 224 }}>
        <AppIcon />
        <div className="mk-alert__bars">
          <Bar w={140} h={6} tone={4} />
          <Bar w={160} h={6} tone={3} />
          <Bar w={96} h={6} tone={3} />
        </div>
        <span className="mk-alert__btns">
          <Button className="mk-btn">
            <Bar w={70} h={6} tone={3} />
          </Button>
          <Button variant="primary" data-target="open2" className="mk-btn">Open Anyway</Button>
        </span>
      </div>
    </>
  )
}
