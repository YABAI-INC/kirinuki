import { useCallback, useEffect, useState } from 'react'
import { api, ago, Bin, BinClip, clock, errorText, Feedback, plural, Editor, thumb, tidy } from './api'
import { ExportButton, SendButton } from './clips'
import { Player } from './Player'
import { Said, ShareBin } from './Review'
import { attempt, Confirm, Form, Modal, Text, Thumb } from './ui'

export function Bins({ id, editor }: { id: number | null; editor: Editor | null }) {
  return id ? <Open key={id} id={id} editor={editor} /> : <All />
}

function All() {
  const [bins, setBins] = useState<Bin[] | null>(null), [err, setErr] = useState(''), [making, setMaking] = useState(false), [name, setName] = useState('')
  useEffect(() => { api<Bin[]>('GET', '/bins').then(setBins, e => setErr(errorText(e))) }, [])
  return <><header className="head"><h1>Bins</h1><span>{bins && plural(bins.length, 'bin')}</span><div className="tools"><button className="primary" onClick={() => setMaking(true)}>New bin</button></div></header>
    {err && <p className="error">{err}</p>}
    {bins?.length === 0 && <div className="empty"><p>Bins hold the clips you want to keep. Select results on the Search page and choose Add to bin. Then trim them, download them together or send them all to your editing program.</p></div>}
    <ul className="grid" style={{ '--cols': 4 } as React.CSSProperties}>{bins?.map(b => <li key={b.id} className="card"><a className="shot" href={`#/bins/${b.id}`} aria-label={`Open ${b.name}`}>{b.cover !== null && <Thumb src={thumb(b.cover, b.cover_at!)} />}<span className="len">{clock(b.seconds)}</span></a>
      <div className="meta"><a className="name" href={`#/bins/${b.id}`}>{b.name}</a><small>{plural(b.clips, 'clip')}, made {ago(b.created)}</small></div></li>)}</ul>
    {making && <Modal title="New bin" close={() => setMaking(false)}><Form button="Create" send={async () => { const b = await api<{ id: number }>('POST', '/bins', { name }); location.hash = `#/bins/${b.id}` }}><Text label="Name" required autoFocus maxLength={80} value={name} set={setName} /></Form></Modal>}</>
}

function Open({ id, editor }: { id: number; editor: Editor | null }) {
  const [bin, setBin] = useState<{ name: string; clips: BinClip[]; feedback: Feedback[] } | null>(null), [err, setErr] = useState(''), [sel, setSel] = useState<Set<number>>(new Set())
  const [open, setOpen] = useState<number | null>(null), [modal, setModal] = useState<'' | 'name' | 'delete' | 'share'>(''), [name, setName] = useState(''), [drag, setDrag] = useState<number | null>(null)
  const load = useCallback(() => api<{ name: string; clips: BinClip[]; feedback: Feedback[] }>('GET', `/bins/${id}`).then(b => { setBin(b); setName(b.name) }, e => setErr(errorText(e))), [id])
  useEffect(() => { load() }, [load])
  if (!bin) return <p className="empty">{err || 'Loading'}</p>
  const clips = bin.clips, chosen = sel.size ? clips.filter(c => sel.has(c.id)) : clips
  const picks = chosen.map(k => ({ video_id: k.video_id, start: k.start, end: k.end, label: tidy(k.name), note: k.note }))
  const move = (from: number, to: number) => {
    if (to < 0 || to >= clips.length || from === to) return
    const next = [...clips]; next.splice(to, 0, ...next.splice(from, 1)); setBin({ ...bin, clips: next })
    attempt(() => api('PUT', `/bins/${id}/order`, { ids: next.map(c => c.id) })).then(ok => { if (!ok) load() })
  }
  const c = open === null ? null : clips[open]
  return <><header className="head"><a href="#/bins">Bins</a><h1>{bin.name}</h1><span>{plural(clips.length, 'clip')}, {clock(clips.reduce((s, x) => s + x.end - x.start, 0))}</span>
    <div className="tools"><button onClick={() => setModal('name')}>Rename</button><button onClick={() => setModal('delete')}>Delete bin</button><button disabled={!clips.length} onClick={() => setModal('share')}>Review link</button><ExportButton editor={editor} name={bin.name} picks={picks} />
      <SendButton className="primary" editor={editor} name={bin.name} picks={picks} /></div></header>
    {!clips.length && <p className="empty">This bin is empty. Add clips from the <a href="#/search">Search</a> page.</p>}
    {clips.length > 0 && <div className="selection"><label><input type="checkbox" checked={sel.size === clips.length} onChange={e => setSel(new Set(e.target.checked ? clips.map(k => k.id) : []))} />{sel.size ? `${sel.size} selected` : 'Select all'}</label>
      <button disabled={!sel.size} onClick={() => attempt(async () => { await Promise.all([...sel].map(k => api('DELETE', `/bins/${id}/clips/${k}`))); setSel(new Set()); await load() })}>Take out</button></div>}
    <ol className="table order">{clips.map((k, i) => <li key={k.id} draggable onDragStart={() => setDrag(i)} onDragOver={e => e.preventDefault()} onDrop={() => { if (drag !== null) move(drag, i); setDrag(null) }} className={drag === i ? 'dragged' : ''}>
      <input type="checkbox" aria-label={`Select clip ${i + 1}`} checked={sel.has(k.id)} onChange={e => setSel(s => { const n = new Set(s); e.target.checked ? n.add(k.id) : n.delete(k.id); return n })} />
      <output>{i + 1}</output><button className="shot" onClick={() => setOpen(i)} aria-label={`Play clip ${i + 1}`}><Thumb src={thumb(k.video_id, k.time, 240)} /></button>
      <div><span className="name" title={k.name}>{tidy(k.name)}</span><small><time>{clock(k.start, true)} to {clock(k.end, true)}</time>, {(k.end - k.start).toFixed(1)} s</small></div>
      <input className="note" aria-label={`Note for clip ${i + 1}`} placeholder="Note" maxLength={500} defaultValue={k.note} onBlur={e => { const note = e.target.value; if (note !== k.note) attempt(async () => { await api('PATCH', `/bins/${id}/clips/${k.id}`, { note }); await load() }) }} />
      <span className="moves"><button className="quiet" disabled={!i} aria-label={`Move clip ${i + 1} up`} onClick={() => move(i, i - 1)}>Up</button><button className="quiet" disabled={i === clips.length - 1} aria-label={`Move clip ${i + 1} down`} onClick={() => move(i, i + 1)}>Down</button></span>
      <Said all={bin.feedback.filter(n => n.clip_id === k.id)} forget={n => attempt(async () => { await api('DELETE', `/bins/${id}/feedback/${n}`); await load() })} /></li>)}</ol>
    {c && <Player key={c.id} h={c} from={c.start} to={c.end} editor={editor} close={() => setOpen(null)} prev={open! > 0 ? () => setOpen(open! - 1) : undefined} next={open! < clips.length - 1 ? () => setOpen(open! + 1) : undefined}
      keep={async (start, end) => { await api('PATCH', `/bins/${id}/clips/${c.id}`, { start, end }); await load() }} />}
    {modal === 'share' && <ShareBin id={id} close={() => { setModal(''); load() }} />}
    {modal === 'name' && <Modal title="Rename bin" close={() => setModal('')}><Form button="Save" send={async () => { await api('PATCH', `/bins/${id}`, { name }); await load(); setModal('') }}><Text label="Name" required autoFocus maxLength={80} value={name} set={setName} /></Form></Modal>}
    {modal === 'delete' && <Confirm title={`Delete ${bin.name}?`} button="Delete bin" close={() => setModal('')} go={async () => { await api('DELETE', `/bins/${id}`); location.hash = '#/bins' }}><p>The videos stay in your library.</p></Confirm>}</>
}
