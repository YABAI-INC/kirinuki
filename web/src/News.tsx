/* Newer versions of Kirinuki, for whoever looks after this copy. */
import { useEffect, useState } from 'react'
import { ago, api, SOURCE } from './api'
import { attempt, Section, toast, Toggle } from './ui'

type News = { at?: number; version: string; daily: boolean; page: string; newer: { version: string; at: string; notes: string }[] }
export function NewsSection() {
  const [n, setN] = useState<News | null>(null), [busy, setBusy] = useState(false)
  useEffect(() => { attempt(async () => setN(await api<News>('GET', '/admin/news'))) }, [])
  if (!n) return null
  const look = async () => { setBusy(true); await attempt(async () => { const r = await api<News>('POST', '/admin/news'); setN(r); if (!r.newer.length) toast('This is the newest version') }); setBusy(false) }
  return <Section title="New versions" about="Asks GitHub, and sends nothing about you or your videos.">
    <p>{n.newer.length ? <b>Version {n.newer[0].version} is out. This is {n.version}.</b> : `This is version ${n.version}${n.at ? `, the newest one ${ago(n.at)}` : ''}.`}</p>
    <div className="tools"><button disabled={busy} onClick={look}>{busy ? 'Looking' : 'Look now'}</button>{n.newer.length > 0 && <a className="button primary" href={n.page} target="_blank" rel="noreferrer">Get it</a>}</div>
    <small>Kirinuki is free software under the AGPL. <a href={SOURCE} target="_blank" rel="noreferrer">Source code</a></small>
    <Toggle on={n.daily} set={updates => attempt(async () => { await api('POST', '/admin/settings', { values: { updates } }); setN({ ...n, daily: updates }) })}>Look once a day</Toggle>
    {n.newer.map((v, i) => <details key={v.version} open={!i}><summary>What is new in {v.version}, {v.at}</summary><pre className="log">{v.notes.trim() || 'No notes'}</pre></details>)}</Section>
}
