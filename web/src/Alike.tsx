/* People who are probably one and the same, for the user to decide, and what was decided before. */
import { Fragment, useCallback, useEffect, useState } from 'react'
import { api, face, Person, plural, when } from './api'
import { attempt, Form, Modal, Range, Select, Thumb, useStored } from './ui'

type Candidate = Person & { samples: number[]; like: number | null }
type Group = { person: Candidate; maybe: Candidate[] }
/** What a merge returns: the number under which it can be undone. */
export type Joined = { log: number } | null

const Faces = ({ of }: { of: number[] }) => <span className="samples">{of.map(f => <Thumb key={f} src={face(f)} />)}</span>
const who = (p: { name: string }) => p.name || 'Unnamed'

/** `stamp` changes when people have changed elsewhere on the page. `done` reports what was decided, so that it can be undone. */
export function Alike({ stamp, done, changed, open: show, history }: { stamp: unknown; done: (undo: { ids?: number[]; batch?: string }, text: string) => void; changed: () => Promise<unknown>; open: (id: number) => void; history: () => void }) {
  const [open, setOpen] = useStored('people-alike', true), [found, setFound] = useState<{ groups: Group[]; all: number } | null>(null), [skipped, setSkipped] = useState<Set<number>>(new Set()), [on, setOn] = useState<Set<number>>(new Set()), [busy, setBusy] = useState(false)
  const [at, setAt] = useState(0), [all, setAll] = useState(false)
  const load = useCallback(() => api<{ groups: Group[]; all: number }>('GET', '/people/alike?most=50').then(setFound, () => {}), [])
  useEffect(() => { load() }, [load, stamp])
  if (!found?.all) return null
  const g = found.groups.find(g => g.person.id === at) ?? found.groups.find(g => !skipped.has(g.person.id)), yes = g?.maybe.filter(p => on.has(p.id)) ?? [], no = g?.maybe.filter(p => !on.has(p.id)) ?? []
  const decide = async (same: Candidate[], other: Candidate[]) => {
    setBusy(true)
    await attempt(async () => {
      const ids: number[] = [], add = (j: Joined) => { if (j) ids.push(j.log) }
      if (other.length) add(await api<Joined>('POST', '/people/apart', { id: g!.person.id, ids: other.map(p => p.id) }))
      if (same.length) add(await api<Joined>('POST', '/people/join', { into: g!.person.id, ids: same.map(p => p.id) }))
      setOn(new Set()); setAt(0); done({ ids }, same.length ? `Merged ${plural(same.length + 1, 'group')}` : 'Marked as different people'); await (same.length ? changed() : load())
    })
    setBusy(false)
  }
  const look = (p: Candidate) => { setAt(g!.person.id); show(p.id) }
  return <section className="alike" aria-label="Possible duplicates"><header><h2>Possible duplicates</h2><small>{plural(found.all, 'group')} to review</small><span className="tools"><button className="link" onClick={() => setAll(true)}>Merge all…</button><button className="link" onClick={history}>Merge history</button><button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'}</button></span></header>
    {open && (g ? <><div className="alike-body"><div className="one"><Faces of={g.person.samples} /><span className="row"><b>{who(g.person)}</b><small>{plural(g.person.faces, 'shot')}</small></span><button onClick={() => look(g.person)}>Open</button></div>
      <ul>{g.maybe.map(p => <li key={p.id} className={on.has(p.id) ? 'on' : ''}><label><Faces of={p.samples} /><span className="row"><span><input type="checkbox" checked={on.has(p.id)} onChange={e => setOn(s => { const n = new Set(s); e.target.checked ? n.add(p.id) : n.delete(p.id); return n })} /> {who(p)}</span><small>{plural(p.faces, 'shot')}</small></span></label>
        <span className="row"><small title="Similarity to the group on the left">{Math.round((p.like ?? 0) * 100)}% similar</small><button className="link" onClick={() => look(p)}>Open</button></span></li>)}</ul></div>
      <div className="tools"><button className="primary" disabled={busy || !yes.length} onClick={() => decide(yes, no)}>{yes.length ? `Merge ${yes.length} selected` : 'Merge selected'}</button><button disabled={busy} onClick={() => decide([], g.maybe)}>No match</button><button disabled={busy} onClick={() => { setOn(new Set()); setAt(0); setSkipped(new Set(skipped).add(g.person.id)) }}>Skip</button><button className="link" onClick={() => setOn(new Set(g.maybe.map(p => p.id)))}>Select all</button><small>Select every group that shows the person on the left. Groups left unselected are recorded as different people and are not suggested again. Decisions can be undone under Merge history.</small></div></>
      : <p>All remaining suggestions were skipped. <button className="link" onClick={() => setSkipped(new Set())}>Review skipped</button></p>)}
    {all && <MergeAll close={() => setAll(false)} done={async (batch, n) => { setAll(false); setOn(new Set()); setAt(0); done({ batch }, `Merged ${plural(n, 'group')}`); await changed() }} />}</section>
}

type Level = { least: number; groups: number; people: number }
function MergeAll({ close, done }: { close: () => void; done: (batch: string, n: number) => Promise<unknown> }) {
  const [levels, setLevels] = useState<Level[] | null>(null), [n, setN] = useState(2), v = levels?.[n]
  useEffect(() => { attempt(async () => setLevels(await api<Level[]>('GET', '/people/alike/levels'))) }, [])
  return <Modal title="Merge all duplicates" close={close}>{!v ? <p className="empty">Comparing groups</p> : <Form button={v.people ? `Merge ${plural(v.people, 'group')}` : 'Close'} send={async () => {
    if (!v.people) return close()
    const r = await api<{ joined: number; batch: string }>('POST', '/people/alike/merge', { least: v.least }); await done(r.batch, r.joined) }}>
    <p>Merges suggested groups without individual review. Groups with different names, groups that appear in the same frame and groups marked as different people are never merged.</p>
    <Range label="Minimum similarity" value={n} set={setN} min={0} max={levels.length - 1} step={1} show={i => ['All suggestions', 'Low', 'Medium', 'High', 'Very high'][i]} hint="Lower settings merge more groups, including more that show different people." />
    <p><b>{v.people ? `${plural(v.people, 'group')} will be merged into ${plural(v.groups, 'person', 'people')}.` : 'No suggestions reach this similarity.'}</b></p>
    <small>The entire operation or individual merges can be undone under Merge history. Remaining suggestions stay available for review.</small></Form>}</Modal>
}

type Side = { name: string; faces: number; samples: number[] }
type Decision = { id: number; at: number; kind: 'merge' | 'apart' | 'all' | 'auto'; batch: string | null; of: number; left: number; undone: number | null; person: Side & { id: number | null }; others: Side[]; more: number }
const WHAT = { merge: 'Merged', apart: 'Marked as different', all: 'Merge all', auto: 'Automatic regrouping' }
const PAGE = 30

/** Everything that was merged or told apart, to look at again and to undo. */
export function History({ stamp, close, open, changed }: { stamp: unknown; close: () => void; open: (id: number) => void; changed: () => Promise<unknown> }) {
  const [list, setList] = useState<Decision[] | null>(null), [kind, setKind] = useState(''), [end, setEnd] = useState(false), [busy, setBusy] = useState(false)
  const get = useCallback((before = 0, most = PAGE) => api<Decision[]>('GET', `/people/log?kind=${kind}&before=${before}&most=${most}`), [kind])
  useEffect(() => { let live = true; get().then(r => { if (live) { setList(r); setEnd(r.length < PAGE) } }, () => {}); return () => { live = false } }, [get, stamp])
  const undo = async (what: { id?: number; batch?: string }) => { setBusy(true); await attempt(async () => { await api('POST', '/people/log/undo', what); await changed() }, 'Undone'); setBusy(false) }
  return <Modal title="Merge history" close={close} wide><Select label="Show" value={kind} set={k => { setList(null); setKind(k) }} options={[['', 'All decisions'], ['merge', 'Merged individually'], ['all', 'Merge all'], ['auto', 'Automatic regrouping'], ['apart', 'Marked as different']]} />
    {!list ? <p className="empty">Loading</p> : !list.length ? <p className="empty">No decisions recorded yet.</p> : <ul className="table decisions">{list.map((d, i) => <Fragment key={d.id}>
      {d.batch && d.of > 1 && list[i - 1]?.batch !== d.batch && <li className="batch"><div><b>{WHAT[d.kind]}</b><small>{when(d.at)}, {plural(d.of, 'merge')}{d.left < d.of && `, ${d.of - d.left} undone`}</small></div>{d.left > 0 && <button disabled={busy} onClick={() => undo({ batch: d.batch! })}>Undo all {d.left}</button>}</li>}
      <li className={d.undone ? 'dim' : ''}><div className="sides"><figure><Faces of={d.person.samples} /><figcaption>{who(d.person)}<small>{plural(d.person.faces, 'shot')}</small></figcaption></figure><span className="sign">{d.kind === 'apart' ? 'different from' : 'merged with'}</span>
        {d.others.map((o, k) => <figure key={k}><Faces of={o.samples} /><figcaption>{who(o)}<small>{plural(o.faces, 'shot')}</small></figcaption></figure>)}{d.more > 0 && <span className="sign">and {d.more} more</span>}</div>
        <div className="end"><small>{WHAT[d.kind]}<br />{when(d.at)}</small><span className="tools">{d.person.id && <button onClick={() => open(d.person.id!)}>Open</button>}{d.undone ? <button disabled>Undone</button> : <button disabled={busy} onClick={() => undo({ id: d.id })}>Undo</button>}</span></div></li></Fragment>)}</ul>}
    {list && !end && <p className="empty"><button onClick={() => attempt(async () => { const r = await get(list.at(-1)!.id); setList([...list, ...r]); setEnd(r.length < PAGE) })}>Show more</button></p>}
    <small>Undoing a merge restores the previous groups, including their names. Groups separated this way are not merged automatically again. Faces that were moved or rescanned in the meantime are not affected.</small></Modal>
}
