/* Everybody who was seen in the user's videos: names, corrections, and forgetting them again. */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Alike, History, Joined } from './Alike'
import { api, clock, errorText, face, Person, plural, Editor, tidy, Video } from './api'
import { ask } from './ask'
import { WHO } from './IndexOptions'
import { Player } from './Player'
import { attempt, Confirm, Form, Modal, Range, Select, Text, Thumb, toast, Toggle, useStored } from './ui'

type Folder = { id: number; name: string }
type All = { videos: number; looked: number; people: Person[]; folders: Folder[] }
type One = Person & { seen: { id: number; video_id: number; time: number; name: string }[] }
type Drop = { id: number; how: 'before' | 'join' | 'after' } | { folder: number | null } | null
const seen = (p: Person) => `${plural(p.faces, 'shot')} in ${plural(p.videos, 'video')}`
const SHOW: [string, string][] = [['25', '25 or more appearances'], ['10', '10 or more appearances'], ['5', '5 or more appearances'], ['3', '3 or more appearances'], ['1', 'All people'], ['all', 'All people, including hidden']]
const ORDER: Record<string, (a: Person, b: Person) => number> = {
  faces: (a, b) => b.faces - a.faces, videos: (a, b) => b.videos - a.videos || b.faces - a.faces, name: (a, b) => +!a.name - +!b.name || a.name.localeCompare(b.name) || b.faces - a.faces }
ORDER.mine = (a, b) => (a.place ?? 1e9) - (b.place ?? 1e9) || ORDER.name(a, b)

export function People({ id, videos, editor, reload }: { id: number | null; videos: Video[]; editor: Editor | null; reload: () => Promise<void> }) {
  return id ? <Someone key={id} id={id} videos={videos} editor={editor} /> : <Everyone videos={videos} editor={editor} reload={reload} />
}

function Everyone({ videos, editor, reload }: { videos: Video[]; editor: Editor | null; reload: () => Promise<void> }) {
  const [all, setAll] = useState<All | null>(null), [err, setErr] = useState(''), [show, setShow] = useStored('people-show', '3'), [order, setOrder] = useStored('people-order', 'mine'), [filter, setFilter] = useState(''), [most, setMost] = useState(200)
  const [folder, setFolder] = useStored<number | null>('people-folder', null), [sel, setSel] = useState<Set<number>>(new Set()), [modal, setModal] = useState<'' | 'find' | 'forget' | 'sort' | 'new' | 'rename'>('')
  const [kind, setKind] = useStored('people-kind2', 'auto'), [fresh, setFresh] = useState(true), [strict, setStrict] = useState(0), [title, setTitle] = useState('')
  const held = useRef<number[]>([]), [opened, setOpened] = useState(0), [past, setPast] = useState(false), [drop, setDrop] = useState<Drop>(null), [dragging, setDragging] = useState(false)
  const load = useCallback(() => api<All>('GET', show === 'all' ? '/people?all=true' : `/people?least=${show}`).then(r => { setAll(r); setErr('') }, e => setErr(errorText(e))), [show])
  const busy = videos.filter(v => ['queued', 'running'].includes(v.jobs.people?.status)).length
  useEffect(() => { load() }, [load, busy])
  if (!all) return <p className="empty">{err || 'Loading'}</p>
  const here = all.folders.find(f => f.id === folder), sorted = [...all.people].sort(ORDER[order] ?? ORDER.mine), word = filter.trim().toLowerCase()
  const people = sorted.filter(p => word ? p.name.toLowerCase().includes(word) : p.folder === (here?.id ?? null)), chosen = all.people.filter(p => sel.has(p.id)), by = new Map(all.people.map(p => [p.id, p]))
  const act = (f: () => Promise<unknown>) => attempt(async () => { await f(); setSel(new Set()); await load() })
  const decided = ({ ids = [], batch }: { ids?: number[]; batch?: string }, text: string) => { if (ids.length || batch) toast(text, false, undefined, ['Undo', () => act(async () => { if (batch) await api('POST', '/people/log/undo', { batch }); for (const id of ids) await api('POST', '/people/log/undo', { id }) })]) }
  const joined = (j: Joined, text: string) => { if (j) decided({ ids: [j.log] }, text) }
  const rename = (p: Person, name: string) => { if (name.trim() !== p.name) act(async () => joined(await api<Joined>('PATCH', `/people/${p.id}`, { name }), `Merged with existing person ${name.trim()}`)) }
  const join = (into: Person, ids: number[]) => act(async () => {
    const lost = ids.map(i => by.get(i)!.name).filter(n => n && into.name && n !== into.name)
    joined(await api<Joined>('POST', '/people/join', { into: into.id, ids }), `Merged into ${into.name || 'one person'}${lost.length ? `. Name discarded: ${lost.join(', ')}` : ''}`) })
  const put = (ids: number[], to: number | null) => { const back = ids.map(i => [i, by.get(i)?.folder ?? null] as const), name = all.folders.find(f => f.id === to)?.name
    act(async () => { await api('POST', '/people/put', { ids, folder: to }); toast(name ? `Moved to ${name}` : 'Removed from folder', false, undefined, ['Undo', () => act(() => Promise.all([...new Set(back.map(b => b[1]))].map(f => api('POST', '/people/put', { ids: back.filter(b => b[1] === f).map(b => b[0]), folder: f }))))]) }) }
  const place = (ids: number[], at: number, after: boolean) => { const rest = sorted.map(p => p.id).filter(i => !ids.includes(i)), n = rest.indexOf(at) + +after, next = [...rest.slice(0, n), ...ids, ...rest.slice(n)], where = new Map(next.map((i, k) => [i, k]))
    setAll({ ...all, people: all.people.map(p => ({ ...p, place: where.get(p.id)! })) }); if (order !== 'mine') { setOrder('mine'); toast('Switched to custom order') } act(() => api('POST', '/people/order', { ids: next })) }
  // Dragging: the middle of a tile joins, its edges put the dragged ones before or after it
  const grab = (e: React.DragEvent, p: Person) => { held.current = sel.has(p.id) ? sorted.filter(x => sel.has(x.id)).map(x => x.id) : [p.id]; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', p.name || 'Unnamed person'); setDragging(true) }
  const over = (e: React.DragEvent, p: Person) => {
    if (!held.current.length || held.current.includes(p.id)) return setDrop(null)
    e.preventDefault()
    const r = e.currentTarget.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, same = held.current.every(i => by.get(i)?.kind === p.kind), how = same && x > .22 && x < .78 ? 'join' : x < .5 ? 'before' : 'after'
    if (!drop || !('id' in drop) || drop.id !== p.id || drop.how !== how) setDrop({ id: p.id, how })
  }
  const end = () => { held.current = []; setDrop(null); setDragging(false) }
  const land = (e: React.DragEvent) => { e.preventDefault(); const ids = held.current, d = drop; end(); if (!d || !ids.length) return
    if ('folder' in d) put(ids, d.folder); else if (d.how === 'join') join(by.get(d.id)!, ids); else place(ids, d.id, d.how === 'after') }
  const onto = (f: number | null) => ({ onDragOver: (e: React.DragEvent) => { if (held.current.length) { e.preventDefault(); if (!drop || !('folder' in drop) || drop.folder !== f) setDrop({ folder: f }) } }, onDragLeave: () => setDrop(null), onDrop: land, className: drop && 'folder' in drop && drop.folder === f ? 'onto' : '' })
  const inside = (f: Folder) => sorted.filter(p => p.folder === f.id), enter = (f: number | null) => { setFolder(f); setFilter(''); setSel(new Set()); setMost(200) }
  return <><header className="head">{here ? <><button {...onto(null)} className={`link ${onto(null).className}`} onClick={() => enter(null)}>People</button><h1>{here.name}</h1><span>{plural(inside(here).length, 'person', 'people')}</span></> : <><h1>People</h1><span>{all.looked} of {plural(all.videos, 'video')} scanned{busy > 0 && `, ${busy} queued`}</span></>}
    <div className="tools">{here ? <><button onClick={() => { setTitle(here.name); setModal('rename') }}>Rename folder</button><button title="People in the folder are kept" onClick={() => act(async () => { await api('DELETE', `/people/folders/${here.id}`); enter(null) })}>Remove folder</button></>
      : <>{all.looked > 0 && <><button onClick={() => setModal('forget')}>Delete all face data</button><button onClick={() => setPast(true)}>Merge history</button><button onClick={() => setModal('sort')}>Regroup faces</button><button onClick={() => { setTitle(''); setModal('new') }}>New folder</button></>}<button className="primary" disabled={!all.videos} onClick={() => setModal('find')}>Detect faces</button></>}</div></header>
    {err && <p className="error">{err}</p>}
    {!here && !word && all.looked > 0 && <Alike stamp={all} done={decided} changed={load} open={setOpened} history={() => setPast(true)} />}
    {past && <History stamp={all} close={() => setPast(false)} open={setOpened} changed={load} />}
    {opened > 0 && <Modal title="Edit group" wide close={() => { setOpened(0); load() }}><Someone id={opened} videos={videos} editor={editor} leave={() => { setOpened(0); load() }} /></Modal>}
    {all.people.length === 0 && show === '3' ? <div className="empty"><p>{all.looked ? 'No person appears more than twice.' : 'Kirinuki detects faces in live action and animation and groups them by person. You can then search for shots of a specific person, optionally combined with a text query.'}</p><p>Face data is stored only on this server and can be deleted at any time.</p>{all.looked > 0 && <button onClick={() => setShow('1')}>Show all people</button>}</div> : <>
      <div className="selection stuck"><span><input type="search" aria-label="Filter by name" placeholder="Filter by name" value={filter} onChange={e => setFilter(e.target.value)} />{sel.size > 0 && `${sel.size} selected`}</span>
        {sel.size > 0 ? <><button onClick={() => ask({ text: '', who: chosen })}>Search for shots</button><button disabled={sel.size < 2} title="Combine the selected groups into one person" onClick={() => { const into = chosen.find(p => p.name) ?? chosen.reduce((a, b) => b.faces > a.faces ? b : a); join(into, chosen.filter(p => p !== into).map(p => p.id)) }}>Merge</button>
          <select aria-label="Move to a folder" value="" onChange={e => { if (e.target.value === 'new') { setTitle(''); setModal('new') } else put([...sel], +e.target.value || null) }}><option value="" disabled>Move to folder…</option>{all.folders.map(f => <option key={f.id} value={f.id}>{f.name}</option>)}{chosen.some(p => p.folder) && <option value="0">No folder</option>}<option value="new">New folder…</option></select>
          <button onClick={() => act(() => Promise.all(chosen.map(p => api('PATCH', `/people/${p.id}`, { hidden: !p.hidden }))))}>{chosen.every(p => p.hidden) ? 'Unhide' : 'Hide'}</button><button onClick={() => setSel(new Set())}>Clear</button></>
          : <><select aria-label="Minimum appearances" value={show} onChange={e => setShow(e.target.value)}>{SHOW.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select><select aria-label="Order" value={order} onChange={e => setOrder(e.target.value)}><option value="mine">My own order</option><option value="faces">Most shots first</option><option value="videos">Most videos first</option><option value="name">By name</option></select></>}</div>
      {!here && !word && all.folders.length > 0 && <ul className="casts">{all.folders.map(f => { const p = inside(f); return <li key={f.id} {...onto(f.id)}><button onClick={() => enter(f.id)}><span className="samples">{p.slice(0, 4).map(x => <Thumb key={x.id} src={face(x.face)} />)}</span><b>{f.name}</b><small>{plural(p.length, 'person', 'people')}</small></button></li> })}</ul>}
      {people.length > 0 && <p className="hint">Drag a person onto another to merge them, or between others to reorder{all.folders.length > 0 && ', or onto a folder'}.</p>}
      {here && !people.length && !word && <p className="empty">This folder contains no people{show === '1' || show === 'all' ? '' : ' with that many appearances'}. Drag people onto the folder, or select them and choose Move to folder.</p>}
      {word && !people.length && <p className="empty">No names match “{filter.trim()}”.</p>}
      <ul className={'heads big' + (dragging ? ' dragging' : '')} onDragEnd={end}>{people.slice(0, most).map(p => <li key={p.id} onDragOver={e => over(e, p)} onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrop(null) }} onDrop={land}
        className={[sel.has(p.id) && 'on', p.hidden && 'dim', dragging && held.current.includes(p.id) && 'held', drop && 'id' in drop && drop.id === p.id && `drop-${drop.how}`].filter(Boolean).join(' ')}><input type="checkbox" className="tick" checked={sel.has(p.id)} aria-label={`Select ${p.name || 'this person'}`} onChange={e => setSel(s => { const n = new Set(s); e.target.checked ? n.add(p.id) : n.delete(p.id); return n })} />
        <a href={`#/people/${p.id}`} draggable onDragStart={e => grab(e, p)} aria-label={`Open ${p.name || 'this person'}`}><Thumb src={face(p.face)} /></a>
        <input key={p.name} aria-label="Name" placeholder="Add a name" maxLength={80} defaultValue={p.name} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} onBlur={e => rename(p, e.target.value)} />
        <div className="row"><small>{seen(p)}</small><button className="link" onClick={() => ask({ text: '', who: [p] })}>Search</button></div></li>)}</ul>
      {people.length > most && <p className="empty"><button onClick={() => setMost(most + 400)}>Show more, {people.length - most} left</button></p>}</>}
    {(modal === 'new' || modal === 'rename') && <Modal title={modal === 'new' ? 'New folder' : 'Rename folder'} close={() => setModal('')}><Form button={modal === 'new' ? 'Create folder' : 'Rename'} send={async () => {
      if (modal === 'rename') await api('PATCH', `/people/folders/${here!.id}`, { name: title })
      else { const f = await api<{ id: number }>('POST', '/people/folders', { name: title }); if (sel.size) await api('POST', '/people/put', { ids: [...sel], folder: f.id }) }
      setModal(''); setSel(new Set()); await load() }}><Text label="Name" autoFocus required maxLength={80} value={title} set={setTitle} hint={modal === 'new' && sel.size ? `The ${sel.size} selected will be moved into it.` : 'For example main cast, crew or a film title'} /></Form></Modal>}
    {modal === 'sort' && <Modal title="Regroup faces" close={() => setModal('')}><Form button="Regroup" send={async () => { const r = await api<{ joined: number }>('POST', '/people/sort', { stricter: -strict }); setModal(''); await load(); toast(r.joined ? `Merged ${plural(r.joined, 'group')}` : 'No further matches found') }}>
      <p>Compares all groups and merges those that match. Groups are never merged if they have different names, appear together in the same frame or were marked as different people.</p>
      <Range label="Matching threshold" value={strict} set={setStrict} min={-.15} max={.15} step={.05} show={n => Math.abs(n) < .01 ? 'Default' : n < 0 ? n < -.12 ? 'Very strict' : 'Strict' : n > .12 ? 'Very lenient' : 'Lenient'} hint={strict > .01 ? 'May merge different people. Review the result under Merge history, where it can be undone.' : 'Regrouping also runs automatically after the last queued video has been scanned.'} /></Form></Modal>}
    {modal === 'find' && <Modal title="Detect faces" close={() => setModal('')}><Form button="Add to queue" send={async () => { const r = await api<{ videos: number }>('POST', '/people/find', { kind, new: fresh }); setModal(''); toast(r.videos ? `${plural(r.videos, 'video')} added to the queue` : 'All videos have already been scanned'); await reload() }}>
      <Select label="Detection mode" value={kind} set={setKind} options={WHO.slice(1)} /><Toggle on={fresh} set={setFresh} hint="Turn off to rescan all videos, for example after changing the detection mode">Only videos that have not been scanned</Toggle>
      <small>Requires indexed visuals. To scan new videos automatically, enable face detection in the indexing options when you add them.</small></Form></Modal>}
    {modal === 'forget' && <Confirm title="Delete all face data?" button="Delete face data" close={() => setModal('')} go={async () => { await api('DELETE', '/people'); await load(); await reload() }}><p>All faces, people, names and people folders are permanently deleted. Videos and other data are not affected.</p></Confirm>}</>
}

/** `leave`: shown in a window that this closes, instead of on a page of its own. */
function Someone({ id, videos, editor, leave }: { id: number; videos: Video[]; editor: Editor | null; leave?: () => void }) {
  const [p, setP] = useState<One | null>(null), [err, setErr] = useState(''), [sel, setSel] = useState<Set<number>>(new Set()), [open, setOpen] = useState<number | null>(null), [most, setMost] = useState(300)
  const [others, setOthers] = useState<Person[] | null>(null), [name, setName] = useState('')
  const load = useCallback(() => api<One>('GET', `/people/${id}`).then(r => { setP(r); setName(r.name) }, e => setErr(errorText(e))), [id])
  useEffect(() => { load() }, [load])
  if (!p) return <p className="empty">{err || 'Loading'}</p>
  const move = async (to: number | null) => { await attempt(async () => { await api('POST', '/people/faces', { ids: [...sel], to }); toast(`Moved ${plural(sel.size, 'face')}`)
    setOthers(null); if (sel.size === p.seen.length) leave ? leave() : location.hash = '#/people'; else { setSel(new Set()); await load() } }) }
  const f = open === null ? null : p.seen[open], v = f && videos.find(x => x.id === f.video_id), long = v?.duration ?? 0
  return <><header className="head">{!leave && <a href="#/people">People</a>}<h1>{p.name || 'Unnamed'}</h1><span>{seen(p)}</span>
    <div className="tools"><button onClick={() => attempt(async () => { await api('PATCH', `/people/${id}`, { hidden: !p.hidden }); await load() })}>{p.hidden ? 'Unhide' : 'Hide'}</button><button className="primary" onClick={() => ask({ text: '', who: [p] })}>Search for shots</button></div></header>
    <Form className="inline level narrow" button="Save" send={async () => { await api('PATCH', `/people/${id}`, { name }); await load(); toast('Saved') }}><Text label="Name" maxLength={80} value={name} set={setName} hint="Entering the name of an existing person merges the two." /></Form>
    <div className="selection stuck"><span>{sel.size ? `${sel.size} selected` : 'Select faces to reassign'}</span>{sel.size > 0 && <><button onClick={() => move(null)}>Create new person</button><button onClick={() => attempt(async () => setOthers((await api<All>('GET', '/people?all=true')).people.filter(x => x.id !== id && x.kind === p.kind)))}>Move to…</button><button onClick={() => setSel(new Set())}>Clear</button></>}</div>
    <ul className="heads">{p.seen.slice(0, most).map((x, i) => <li key={x.id} className={sel.has(x.id) ? 'on' : ''}><input type="checkbox" className="tick" checked={sel.has(x.id)} aria-label={`Select the face at ${clock(x.time)}`} onChange={e => setSel(s => { const n = new Set(s); e.target.checked ? n.add(x.id) : n.delete(x.id); return n })} />
      <button onClick={() => setOpen(i)} title={`${tidy(x.name)}\nPlay from this point`}><Thumb src={face(x.id)} /><span className="name">{tidy(x.name)}</span><small>{clock(x.time)}</small></button></li>)}</ul>
    {p.seen.length > most && <p className="empty"><button onClick={() => setMost(most + 300)}>Show more</button></p>}
    {others && <Modal title={`Move ${plural(sel.size, 'face')} to`} close={() => setOthers(null)} wide>{others.length ? <ul className="heads">{others.map(o => <li key={o.id}><button onClick={() => move(o.id)}><Thumb src={face(o.face)} /><span className="name">{o.name || 'Unnamed'}</span><small>{plural(o.faces, 'shot')}</small></button></li>)}</ul> : <p>There are no other people.</p>}</Modal>}
    {f && v && <Player key={f.id} h={{ video_id: v.id, name: v.name, start: Math.max(0, f.time - 2), end: Math.min(long, f.time + 3), time: f.time, duration: long }} from={Math.max(0, f.time - 2)} to={Math.min(long, f.time + 3)} video={v} editor={editor} close={() => setOpen(null)}
      prev={open! > 0 ? () => setOpen(open! - 1) : undefined} next={open! < p.seen.length - 1 ? () => setOpen(open! + 1) : undefined} />}</>
}
