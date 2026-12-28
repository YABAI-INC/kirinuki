/* Everybody who was seen in the user's videos: names, corrections, and forgetting them again. */
import { useCallback, useEffect, useState } from 'react'
import { api, clock, errorText, face, Person, plural, Editor, tidy, Video } from './api'
import { ask } from './ask'
import { WHO } from './IndexOptions'
import { Player } from './Player'
import { attempt, Confirm, Form, Modal, Select, Text, Thumb, toast, Toggle, useStored } from './ui'

type All = { videos: number; looked: number; people: Person[] }
type One = Person & { seen: { id: number; video_id: number; time: number; name: string }[] }
const seen = (p: Person) => `${plural(p.faces, 'shot')} in ${plural(p.videos, 'video')}`

export function People({ id, videos, editor, reload }: { id: number | null; videos: Video[]; editor: Editor | null; reload: () => Promise<void> }) {
  return id ? <Someone key={id} id={id} videos={videos} editor={editor} /> : <Everyone videos={videos} reload={reload} />
}

function Everyone({ videos, reload }: { videos: Video[]; reload: () => Promise<void> }) {
  const [all, setAll] = useState<All | null>(null), [err, setErr] = useState(''), [every, setEvery] = useStored('people-every', false), [filter, setFilter] = useState('')
  const [sel, setSel] = useState<Set<number>>(new Set()), [modal, setModal] = useState<'' | 'find' | 'forget'>(''), [kind, setKind] = useStored('people-kind', 'auto'), [fresh, setFresh] = useState(true)
  const load = useCallback(() => api<All>('GET', `/people?all=${every}`).then(r => { setAll(r); setErr('') }, e => setErr(errorText(e))), [every])
  const busy = videos.filter(v => ['queued', 'running'].includes(v.jobs.people?.status)).length
  useEffect(() => { load() }, [load, busy])
  if (!all) return <p className="empty">{err || 'Loading'}</p>
  const people = all.people.filter(p => p.name.toLowerCase().includes(filter.toLowerCase())), chosen = all.people.filter(p => sel.has(p.id))
  const act = (f: () => Promise<unknown>) => attempt(async () => { await f(); setSel(new Set()); await load() })
  const rename = (p: Person, name: string) => { if (name.trim() !== p.name) act(async () => {
    const same = name.trim() && all.people.find(x => x.id !== p.id && x.kind === p.kind && x.name.toLowerCase() === name.trim().toLowerCase())
    await api('PATCH', `/people/${p.id}`, { name }); if (same) toast(`Joined with ${same.name}`) }) }
  const join = () => { const into = chosen.find(p => p.name) ?? chosen[0]; act(() => api('POST', '/people/join', { into: into.id, ids: chosen.filter(p => p !== into).map(p => p.id) })) }
  return <><header className="head"><h1>People</h1><span>{all.looked} of {plural(all.videos, 'video')} looked at{busy > 0 && `, ${busy} waiting`}</span>
    <div className="tools">{all.looked > 0 && <><button onClick={() => setModal('forget')}>Forget everyone</button><button title="Compares everybody with everybody and joins those who look the same" onClick={() => act(async () => { const r = await api<{ joined: number }>('POST', '/people/sort'); toast(r.joined ? `Joined ${plural(r.joined, 'person', 'people')} with somebody else` : 'Nobody else looks the same') })}>Sort again</button></>}<button className="primary" disabled={!all.videos} onClick={() => setModal('find')}>Find people</button></div></header>
    {err && <p className="error">{err}</p>}
    {all.people.length === 0 && !every ? <div className="empty"><p>{all.looked ? 'Nobody was seen more than twice.' : 'Kirinuki can look for faces in your videos and sort them into people, real or drawn. You can then search for shots with somebody, with or without words.'}</p><p>Faces are kept only here, and you can delete them all at any time.</p>{all.looked > 0 && <button onClick={() => setEvery(true)}>Show everyone</button>}</div> : <>
      <div className="selection stuck"><span><input type="search" aria-label="Find a name" placeholder="Find a name" value={filter} onChange={e => setFilter(e.target.value)} />{sel.size > 0 && `${sel.size} selected`}</span>
        {sel.size > 0 ? <><button onClick={() => ask({ text: '', who: chosen })}>Search for them</button><button disabled={sel.size < 2} title="They are the same person" onClick={join}>Join</button>
          <button onClick={() => act(() => Promise.all(chosen.map(p => api('PATCH', `/people/${p.id}`, { hidden: !p.hidden }))))}>{chosen.every(p => p.hidden) ? 'Show again' : 'Hide'}</button><button onClick={() => setSel(new Set())}>Clear</button></>
          : <Toggle on={every} set={setEvery}>Show everyone, also hidden and rarely seen</Toggle>}</div>
      <ul className="heads big">{people.map(p => <li key={p.id} className={(sel.has(p.id) ? 'on' : '') + (p.hidden ? ' dim' : '')}><input type="checkbox" className="tick" checked={sel.has(p.id)} aria-label={`Select ${p.name || 'this person'}`} onChange={e => setSel(s => { const n = new Set(s); e.target.checked ? n.add(p.id) : n.delete(p.id); return n })} />
        <a href={`#/people/${p.id}`} aria-label={`Open ${p.name || 'this person'}`}><Thumb src={face(p.face)} /></a>
        <input key={p.name} aria-label="Name" placeholder="Add a name" maxLength={80} defaultValue={p.name} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} onBlur={e => rename(p, e.target.value)} />
        <div className="row"><small>{seen(p)}</small><button className="link" onClick={() => ask({ text: '', who: [p] })}>Search</button></div></li>)}</ul></>}
    {modal === 'find' && <Modal title="Find people" close={() => setModal('')}><Form button="Add to queue" send={async () => { const r = await api<{ videos: number }>('POST', '/people/find', { kind, new: fresh }); setModal(''); toast(r.videos ? `${plural(r.videos, 'video')} added to the queue` : 'Every video has been looked at already'); await reload() }}>
      <Select label="Look for" value={kind} set={setKind} options={WHO.slice(1)} /><Toggle on={fresh} set={setFresh} hint="Turn off to look again everywhere, such as after changing what to look for">Only videos nobody has looked at yet</Toggle>
      <small>Works on videos whose visuals are indexed. To do this for every new video, choose it under People when you add videos.</small></Form></Modal>}
    {modal === 'forget' && <Confirm title="Forget everyone?" button="Delete all faces and names" close={() => setModal('')} go={async () => { await api('DELETE', '/people'); await load(); await reload() }}><p>All faces, people and names are deleted. Your videos and everything else stay.</p></Confirm>}</>
}

function Someone({ id, videos, editor }: { id: number; videos: Video[]; editor: Editor | null }) {
  const [p, setP] = useState<One | null>(null), [err, setErr] = useState(''), [sel, setSel] = useState<Set<number>>(new Set()), [open, setOpen] = useState<number | null>(null), [most, setMost] = useState(300)
  const [others, setOthers] = useState<Person[] | null>(null), [name, setName] = useState('')
  const load = useCallback(() => api<One>('GET', `/people/${id}`).then(r => { setP(r); setName(r.name) }, e => setErr(errorText(e))), [id])
  useEffect(() => { load() }, [load])
  if (!p) return <p className="empty">{err || 'Loading'}</p>
  const move = async (to: number | null) => { await attempt(async () => { await api('POST', '/people/faces', { ids: [...sel], to }); toast(`Moved ${plural(sel.size, 'face')}`)
    setOthers(null); if (sel.size === p.seen.length) location.hash = '#/people'; else { setSel(new Set()); await load() } }) }
  const f = open === null ? null : p.seen[open], v = f && videos.find(x => x.id === f.video_id), long = v?.duration ?? 0
  return <><header className="head"><a href="#/people">People</a><h1>{p.name || 'Unnamed'}</h1><span>{seen(p)}</span>
    <div className="tools"><button onClick={() => attempt(async () => { await api('PATCH', `/people/${id}`, { hidden: !p.hidden }); await load() })}>{p.hidden ? 'Show again' : 'Hide'}</button><button className="primary" onClick={() => ask({ text: '', who: [p] })}>Search for them</button></div></header>
    <Form className="inline narrow" button="Save" send={async () => { await api('PATCH', `/people/${id}`, { name }); await load(); toast('Saved') }}><Text label="Name" maxLength={80} value={name} set={setName} hint="The name of somebody else you have joins the two." /></Form>
    <div className="selection stuck"><span>{sel.size ? `${sel.size} selected` : 'Select faces that are somebody else'}</span>{sel.size > 0 && <><button onClick={() => move(null)}>Make a new person</button><button onClick={() => attempt(async () => setOthers((await api<All>('GET', '/people?all=true')).people.filter(x => x.id !== id && x.kind === p.kind)))}>Move to…</button><button onClick={() => setSel(new Set())}>Clear</button></>}</div>
    <ul className="heads">{p.seen.slice(0, most).map((x, i) => <li key={x.id} className={sel.has(x.id) ? 'on' : ''}><input type="checkbox" className="tick" checked={sel.has(x.id)} aria-label={`Select the face at ${clock(x.time)}`} onChange={e => setSel(s => { const n = new Set(s); e.target.checked ? n.add(x.id) : n.delete(x.id); return n })} />
      <button onClick={() => setOpen(i)} title={`${tidy(x.name)}\nPlay this moment`}><Thumb src={face(x.id)} /><span className="name">{tidy(x.name)}</span><small>{clock(x.time)}</small></button></li>)}</ul>
    {p.seen.length > most && <p className="empty"><button onClick={() => setMost(most + 300)}>Show more</button></p>}
    {others && <Modal title={`Move ${plural(sel.size, 'face')} to`} close={() => setOthers(null)} wide>{others.length ? <ul className="heads">{others.map(o => <li key={o.id}><button onClick={() => move(o.id)}><Thumb src={face(o.face)} /><span className="name">{o.name || 'Unnamed'}</span><small>{plural(o.faces, 'shot')}</small></button></li>)}</ul> : <p>There is nobody else yet.</p>}</Modal>}
    {f && v && <Player key={f.id} h={{ video_id: v.id, name: v.name, start: Math.max(0, f.time - 2), end: Math.min(long, f.time + 3), time: f.time, duration: long }} from={Math.max(0, f.time - 2)} to={Math.min(long, f.time + 3)} video={v} editor={editor} close={() => setOpen(null)}
      prev={open! > 0 ? () => setOpen(open! - 1) : undefined} next={open! < p.seen.length - 1 ? () => setOpen(open! + 1) : undefined} />}</>
}
