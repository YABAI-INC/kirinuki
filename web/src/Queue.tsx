import { useEffect, useState } from 'react'
import { api, errorText, Job, Me, tidy } from './api'
import { attempt } from './ui'

type Queue = { paused: boolean; pausable: boolean; counts: Record<string, number>; jobs: Job[] }
const DOING: Record<string, string> = { visual: 'Indexing visuals', subtitles: 'Reading subtitles', speech: 'Writing down speech', compress: 'Compressing', people: 'Finding people', glance: 'First look', screen: 'Reading text on screen' }
const STATE: Record<string, string> = { queued: 'Waiting', done: 'Done', error: 'Failed', cancelled: 'Stopped' }

export function QueuePage({ me }: { me: Me }) {
  const [q, setQ] = useState<Queue | null>(null), [err, setErr] = useState('')
  const load = () => api<Queue>('GET', '/jobs').then(r => { setQ(r); setErr('') }, e => setErr(errorText(e)))
  useEffect(() => { load(); const t = setInterval(() => { if (!document.hidden) load() }, 1500); return () => clearInterval(t) }, [])
  const act = (a: string, ids: number[] = []) => attempt(async () => { await api('POST', `/jobs/${a}`, { ids }); await load() })
  const [drag, setDrag] = useState<number | null>(null), wait = q?.jobs.filter(j => j.status === 'queued').map(j => j.id) ?? []
  const put = (id: number, at: number) => { const l = wait.filter(x => x !== id); l.splice(at, 0, id); setQ({ ...q!, jobs: [...q!.jobs.filter(j => j.status === 'running'), ...l.map(i => q!.jobs.find(j => j.id === i)!), ...q!.jobs.filter(j => !['running', 'queued'].includes(j.status))] }); act('order', l) }
  if (!q) return <p className="empty">{err || 'Loading'}</p>
  const n = q.counts, total = Object.values(n).reduce((a, b) => a + b, 0), left = (n.queued ?? 0) + (n.running ?? 0)
  return <><header className="head"><h1>Queue</h1><span>{left ? `${left} of ${total} tasks left` : 'Everything is done'}{q.paused && (left ? ', paused' : '. The queue is paused, so new work will wait')}{n.error ? `, ${n.error} failed` : ''}</span>
    <div className="tools">{me.admin && (q.paused || q.pausable) && <button title={q.paused ? undefined : 'Stops everybody’s work after the current task'} onClick={() => act(q.paused ? 'resume' : 'pause')}>{q.paused ? 'Resume' : 'Pause'}</button>}{!!n.error && <button onClick={() => act('retry', q.jobs.filter(j => j.status === 'error').map(j => j.id))}>Retry failed</button>}{left > 0 && <button onClick={() => act('cancel')}>Cancel all</button>}</div></header>
    <p className="about">What Kirinuki is doing with your videos: indexing pictures, reading subtitles, writing down speech and compressing. Drag waiting tasks to change their order. Finding people, reading text and compressing always come after indexing. Finished tasks stay listed until the same work is done again.</p>
    {total > 0 && <div className="meter big"><i style={{ width: `${100 * (1 - left / total)}%` }} /></div>}{err && <p className="error">{err}</p>}
    {!q.jobs.length && <p className="empty">Nothing has been processed yet. Work appears here when you add videos.</p>}
    <ul className="table jobs">{q.jobs.map(j => <li key={j.id} className={j.status + (drag === j.id ? ' dragged' : '')} draggable={j.status === 'queued' && wait.length > 1} onDragStart={() => setDrag(j.id)} onDragEnd={() => setDrag(null)} onDragOver={e => { if (drag !== null && j.status === 'queued') e.preventDefault() }} onDrop={() => { if (drag !== null && drag !== j.id) put(drag, wait.indexOf(j.id)); setDrag(null) }}><div><span className="name">{tidy(j.name!)}</span><small>{DOING[j.kind]}{j.message && `: ${j.message}`}{j.status === 'done' && j.seconds !== null && `, ${j.seconds.toFixed(1)} s`}</small>{j.status === 'running' && <div className="meter"><i style={{ width: `${j.progress * 100}%` }} /></div>}</div>
      <span className="state">{j.status === 'running' ? `${Math.round(j.progress * 100)}%` : STATE[j.status]}</span>
      {j.status === 'queued' && wait.length > 1 && <button className="link first" disabled={wait[0] === j.id} onClick={() => act('front', [j.id])}>First</button>}
      {j.kind === 'compress' && !me.admin && ['queued', 'running'].includes(j.status) ? <i /> : ['queued', 'running'].includes(j.status) ? <button className="link" onClick={() => act('cancel', [j.id])}>Cancel</button> : ['error', 'cancelled'].includes(j.status) ? <button className="link" onClick={() => act('retry', [j.id])}>Retry</button> : <i />}</li>)}</ul></>
}
