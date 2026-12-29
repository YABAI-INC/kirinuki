/* Newer versions of Kirinuki, and installing them, for whoever looks after this copy. */
import { useEffect, useState } from 'react'
import { ago, api, bytes, SOURCE } from './api'
import { attempt, Modal, Section, toast, Toggle } from './ui'

type Now = { step: '' | 'download' | 'unpack' | 'try' | 'restart'; done: number; total: number; version: string; error: string }
type News = { at?: number; version: string; daily: boolean; page: string; newer: { version: string; at: string; notes: string }[]; why_not: string; now: Now }
const STEPS = { download: 'Downloading', unpack: 'Unpacking', try: 'Testing the new version against a copy of the database', restart: 'Restarting' }

export function NewsSection() {
  const [n, setN] = useState<News | null>(null), [busy, setBusy] = useState(false), [gone, setGone] = useState(false)
  const load = async () => setN(await api<News>('GET', '/admin/news')), step = n?.now.step
  useEffect(() => { attempt(load) }, [])
  useEffect(() => {
    if (!step || gone) return
    const t = setInterval(() => api<Now>('GET', '/admin/news/install').then(now => { if (now.step === 'restart') setGone(true); setN(n => n && { ...n, now }) }, () => { if (step === 'try' || step === 'restart') setGone(true) }), 700)  // it can close between two looks
    return () => clearInterval(t)
  }, [step, gone])
  if (!n) return null
  const look = async () => { setBusy(true); await attempt(async () => { const r = await api<News>('POST', '/admin/news'); setN(r); if (!r.newer.length) toast('Kirinuki is up to date') }); setBusy(false) }
  const install = () => attempt(async () => { const now = await api<Now>('POST', '/admin/news/install', { version: n.newer[0].version }); setN({ ...n, now }) })
  const at = n.now
  return <Section title="Updates" about="Checks GitHub for new releases. No information about you or your library is transmitted.">
    <p>{n.newer.length ? <b>Version {n.newer[0].version} is available. Installed version: {n.version}.</b> : `Installed version: ${n.version}${n.at ? `. Up to date, last checked ${ago(n.at)}` : ''}.`}</p>
    {at.error && !step && <p className="error">{at.error}</p>}
    {step ? <div className="stack installing" role="status"><span>{STEPS[step]}{step === 'download' && at.total > 0 && `, ${bytes(at.done)} of ${bytes(at.total)}`}</span>
      <div className="meter"><i style={{ width: `${step === 'download' ? at.total ? 80 * at.done / at.total : 0 : step === 'unpack' ? 85 : step === 'try' ? 92 : 100}%` }} /></div>
      {step !== 'restart' && <div className="tools"><button onClick={() => attempt(() => api('DELETE', '/admin/news/install'))}>Cancel</button></div>}</div>
      : <div className="tools">{n.newer.length > 0 && !n.why_not && <button className="primary" onClick={install}>Update to {n.newer[0].version}</button>}<button disabled={busy} onClick={look}>{busy ? 'Checking for updates' : 'Check for updates'}</button>
        {n.newer.length > 0 && n.why_not && <a className="button primary" href={n.page} target="_blank" rel="noreferrer">Open download page</a>}</div>}
    {n.newer.length > 0 && <small>{n.why_not || 'Kirinuki creates a backup, installs the update and restarts automatically. Your library is preserved, and queued tasks resume after the restart.'}</small>}
    <small>Kirinuki is free software, licensed under AGPL-3.0. <a href={SOURCE} target="_blank" rel="noreferrer">Source code</a></small>
    <Toggle on={n.daily} set={updates => attempt(async () => { await api('POST', '/admin/settings', { values: { updates } }); setN({ ...n, daily: updates }) })}>Check for updates daily</Toggle>
    {n.newer.map((v, i) => <details key={v.version} open={!i}><summary>Release notes for {v.version}, {v.at}</summary><pre className="log">{v.notes.trim() || 'No release notes'}</pre></details>)}
    {gone && <Away was={n.version} to={at.version} back={() => { setGone(false); attempt(load) }} />}</Section>
}

/** While it closes and opens again. The page is loaded anew, because the new version brings its own. */
function Away({ was, to, back }: { was: string; to: string; back: () => void }) {
  const [late, setLate] = useState(false), [hidden, hide] = useState(false)
  useEffect(() => {
    let down = false; const t0 = Date.now()
    const t = setInterval(async () => {
      if (Date.now() - t0 > 180_000) setLate(true)
      try {
        const h = await api<{ version: string }>('GET', '/health')
        if (h.version !== was) location.reload()
        else if (down) back()  // the old one is back, and says why
      } catch { down = true }
    }, 1000)
    return () => clearInterval(t)
  }, [])
  return hidden ? null : <Modal title={`Installing version ${to}`} close={() => hide(true)}><p>Kirinuki is restarting. This page reloads automatically when it is available.</p><i className="spin" />{late && <p className="error">The restart is taking longer than expected. If this persists, start Kirinuki manually.</p>}</Modal>
}
