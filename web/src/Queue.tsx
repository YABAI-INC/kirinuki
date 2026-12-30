import { useEffect, useRef, useState } from 'react'
import { api, errorText, Job, Me, plural, roughly, tidy, when } from './api'
import { attempt, toast } from './ui'

type Queue = { paused: boolean; pausable: boolean; counts: Record<string, number>; jobs: Job[]; left: number | null; known: 0 | 1 | 2 }
const DOING: Record<string, string> = { visual: 'Indexing visuals', subtitles: 'Importing subtitles', speech: 'Transcribing speech', compress: 'Compressing', people: 'Detecting faces', glance: 'Quick preview pass', screen: 'Recognizing on-screen text' }
const STATE: Record<string, string> = { queued: 'Queued', done: 'Completed', error: 'Failed', cancelled: 'Cancelled' }
/** What is known about the time a task takes: what is left of a running one, and for a queued one its length and when it will be finished */
const time = (j: Job, paused: boolean) => j.left == null ? live(j) ? ', no estimate yet' : '' : j.status === 'running' ? `, ${roughly(j.left)} left`
  : j.status !== 'queued' ? '' : (j.left ? `, takes ${roughly(j.left)}` : ', done together with the visuals') + (j.ends != null && !paused ? `, finishes in ${roughly(j.ends)}` : '')
const live = (j: Job) => ['queued', 'running'].includes(j.status), failed = (j: Job) => ['error', 'cancelled'].includes(j.status)

export function QueuePage({ me }: { me: Me }) {
  const [q, setQ] = useState<Queue | null>(null), [err, setErr] = useState('')
  const load = () => api<Queue>('GET', '/jobs').then(r => { setQ(r); setErr('') }, e => setErr(errorText(e)))
  useEffect(() => { load(); const t = setInterval(() => { if (!document.hidden) load() }, 1500); return () => clearInterval(t) }, [])
  const act = (a: string, ids: number[] = []) => attempt(async () => { await api('POST', `/jobs/${a}`, { ids }); await load() })
  const [drag, setDrag] = useState<number | null>(null), wait = q?.jobs.filter(j => j.status === 'queued').map(j => j.id) ?? []
  const put = (id: number, at: number) => { const l = wait.filter(x => x !== id); l.splice(at, 0, id); setQ({ ...q!, jobs: [...q!.jobs.filter(j => j.status === 'running'), ...l.map(i => q!.jobs.find(j => j.id === i)!), ...q!.jobs.filter(j => !['running', 'queued'].includes(j.status))] }); act('order', l) }
  const [sel, setSel] = useState<Set<number>>(new Set()), last = useRef<number | null>(null)
  if (!q) return <p className="empty">{err || 'Loading'}</p>
  const n = q.counts, total = Object.values(n).reduce((a, b) => a + b, 0), left = (n.queued ?? 0) + (n.running ?? 0)
  const stops = (j: Job) => live(j) && (me.may_compress || j.kind !== 'compress'), able = q.jobs.filter(j => stops(j) || failed(j))
  // Tasks finish while they are selected, so only what can still be acted on counts. An empty list would mean every task to the server.
  const on = able.filter(j => sel.has(j.id)), stop = on.filter(stops).map(j => j.id), again = on.filter(failed).map(j => j.id), first = on.filter(j => j.status === 'queued').map(j => j.id)
  const tick = (id: number, yes: boolean, range: boolean) => {
    const from = able.findIndex(j => j.id === last.current), to = able.findIndex(j => j.id === id)
    const ids = range && from >= 0 ? able.slice(Math.min(from, to), Math.max(from, to) + 1).map(j => j.id) : [id]
    last.current = id; setSel(s => { const n = new Set(s); ids.forEach(i => yes ? n.add(i) : n.delete(i)); return n }) }
  const many = async (a: string, ids: number[], text: string, undo = false) => { if (ids.length && await act(a, ids)) { setSel(new Set()); toast(text, false, undefined, undo ? ['Undo', () => act('retry', ids)] : undefined) } }
  const shown = q.jobs.length < total && `Showing the first ${q.jobs.length.toLocaleString()} of ${total.toLocaleString()} tasks.`
  return <><header className="head"><h1>Queue</h1><span>{left ? `${left} of ${total} tasks remaining` : 'All tasks completed'}{left > 0 && !!q.left && (q.known > 0 || q.left >= 60) && <span title={(q.paused ? '' : `Expected to finish ${q.known ? 'around' : 'after'} ${when(Date.now() / 1000 + q.left)}. `) + 'Estimated from the speed of earlier tasks on this server, including the tasks of other users ahead of yours.' + (q.known === 2 ? '' : q.known ? ' Some types of task have not been timed on this server yet, so their time is a rough estimate from the types that have.' : ' Some tasks cannot be estimated yet, because no task of that type has been timed or their folder is not connected.')}>, {q.known === 2 ? roughly(q.left) : roughly(q.left).replace('about', q.known ? 'roughly' : 'at least')}</span>}{q.paused && (left ? ', paused' : '. The queue is paused; new tasks will not start')}{n.error ? `, ${n.error} failed` : ''}</span>
    <div className="tools">{me.admin && (q.paused || q.pausable) && <button title={q.paused ? undefined : 'Pauses processing for all users after the current task'} onClick={() => act(q.paused ? 'resume' : 'pause')}>{q.paused ? 'Resume' : 'Pause'}</button>}{!!n.error && <button onClick={() => act('retry', q.jobs.filter(j => j.status === 'error').map(j => j.id))}>Retry failed</button>}{left > 0 && <button onClick={() => act('cancel')}>Cancel all</button>}</div></header>
    <p className="about">Background processing of your videos. Drag queued tasks to reorder them. Face detection, on-screen text recognition and compression always run after visual indexing. Faces and on-screen text of the same video are processed together. Completed tasks remain listed until they are run again.</p>
    {total > 0 && <div className="meter big"><i style={{ width: `${100 * (1 - left / total)}%` }} /></div>}{err && <p className="error">{err}</p>}
    {!q.jobs.length && <p className="empty">No tasks yet. Tasks appear here when you add videos.</p>}
    {able.length > 0 && <div className="selection stuck picks"><label><input type="checkbox" checked={on.length === able.length} ref={b => { if (b) b.indeterminate = on.length > 0 && on.length < able.length }} onChange={e => setSel(new Set(e.target.checked ? able.map(j => j.id) : []))} />{on.length ? `${on.length} selected` : 'Select all'}</label>
      {on.length > 0 && <>{first.length > 0 && wait.length > first.length && <button onClick={() => many('front', first, `${plural(first.length, 'task')} moved to the front of the queue`)}>Move to front</button>}{again.length > 0 && <button onClick={() => many('retry', again, `${plural(again.length, 'task')} returned to the queue`)}>Retry {again.length}</button>}
        {stop.length > 0 && <button className="primary" onClick={() => many('cancel', stop, `${plural(stop.length, 'task')} cancelled`, true)}>Cancel {plural(stop.length, 'task')}</button>}<button onClick={() => setSel(new Set())}>Clear</button></>}</div>}
    <ul className="table jobs">{q.jobs.map(j => <li key={j.id} className={j.status + (drag === j.id ? ' dragged' : '')} draggable={j.status === 'queued' && wait.length > 1} onDragStart={() => setDrag(j.id)} onDragEnd={() => setDrag(null)} onDragOver={e => { if (drag !== null && j.status === 'queued') e.preventDefault() }} onDrop={() => { if (drag !== null && drag !== j.id) put(drag, wait.indexOf(j.id)); setDrag(null) }}>{stops(j) || failed(j) ? <input type="checkbox" aria-label={`Select ${DOING[j.kind]}, ${tidy(j.name!)}`} title="Shift-click to select a range" checked={sel.has(j.id)} onChange={e => tick(j.id, e.target.checked, (e.nativeEvent as MouseEvent).shiftKey)} /> : <i className="untick" />}<div><span className="name">{tidy(j.name!)}</span><small>{DOING[j.kind]}{j.message && `: ${j.message}`}{j.status === 'done' && j.seconds !== null && `, ${j.seconds.toFixed(1)} s`}{time(j, q.paused)}</small>{j.status === 'running' && <div className="meter"><i style={{ width: `${j.progress * 100}%` }} /></div>}</div>
      <span className="state">{j.status === 'running' ? `${Math.round(j.progress * 100)}%` : STATE[j.status]}</span>
      {j.status === 'queued' && wait.length > 1 && <button className="link first" disabled={wait[0] === j.id} onClick={() => act('front', [j.id])}>Prioritize</button>}
      {stops(j) ? <button className="link" onClick={() => act('cancel', [j.id])}>Cancel</button> : failed(j) ? <button className="link" onClick={() => act('retry', [j.id])}>Retry</button> : <i />}</li>)}</ul>{shown && <p className="about">{shown}</p>}</>
}
