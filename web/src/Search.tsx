import { FormEvent, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api, clipUrl, clock, errorText, Export, EXPORT, exportUrl, face, Hit, Me, Pick, plural, prepare, Editor, saveClip, Seen, thumb, tidy, Video } from './api'
import { ChoosePeople, empty, Given, NOTHING, AddMenu, Query, usePicture } from './ask'
import { AddToBin, ExportButton, SendButton, sendQuick } from './clips'
import { Files, useTree } from './Files'
import { Pane, sound, Spot, SPOTS } from './Pane'
import { mainAudio, Player } from './Player'
import { Icon } from './icons'
import { IndexMenu, state } from './IndexMenu'
import { isOn, Ticked } from './tree'
import { attempt, Range, Select, Toggle, useStored, Thumb, useMenu } from './ui'

const BASE = { visual: true, subtitles: false, speech: false, screen: false, w_visual: 1, w_dialogue: 1, limit: 24, min_len: 0, max_len: 600, per_video: 0, merge: 0, min_score: 0,
  mode: 'smart', sort: 'score', avoid: '', pad: 0.5, columns: 4, w_picture: 0.5, people_mode: 'all', kind: '', tags: [] as string[] }
type Opts = typeof BASE
const GAPS = [0, 0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600], length = (s: number) => s < 60 ? `${s} s` : s % 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s / 60} min`

export function Search({ videos, me, editor, active, reload, start }: { videos: Video[]; me: Me; editor: Editor | null; active: boolean; reload: () => Promise<void>; start: { connection: number } | null }) {
  const [o, set] = useStored<Opts>('search-options', BASE)
  const [text, setText] = useState('')
  const [q, setQ] = useState<Query>(NOTHING), [choosing, setChoosing] = useState(false), blank = empty(q)
  const [found, setFound] = useState<{ q: Query; hits: Hit[]; ms: number } | null>(null)
  const hits = found?.hits, shown = found?.q
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [panel, setPanel] = useStored('options-open', innerWidth > 1700), [files, setFiles] = useStored('files-open', innerWidth > 860), [width, setWidth] = useStored('files-width', 340), [wide, setWide] = useStored('options-width', 260), [kept, setOrder] = useStored<Spot[]>('panel-order', SPOTS), order = sound(kept)
  const [ticked, setTicked] = useStored<Ticked>('ticked', { all: true, except: [] }), [reveal, setReveal] = useState<{ id: number; n: number } | null>(null)
  const { tree, load } = useTree(active, useCallback(() => { reload() }, [reload]))
  const [open, setOpen] = useState<number | null>(null), [adding, setAdding] = useState(0)
  const [sel, setSel] = useState<Set<string>>(new Set()), [binning, setBinning] = useState<Pick[] | null>(null)
  const [recent, setRecent] = useStored<string[]>('recent', []), [far, setFar] = useState<Far | null>(null), box = useRef<HTMLInputElement>(null)
  const up = (x: Partial<Opts>) => set({ ...o, ...x })
  const except = new Set(ticked.except), scope = videos.filter(v => isOn(ticked, except, v.id)).map(v => v.id)
  // Only settings that exist today: an older version stored places to look in here as well
  const { pad: _p, columns: _c, ...known } = Object.fromEntries(Object.keys(BASE).map(k => [k, o[k as keyof Opts]])) as Opts
  const server = { ...known, videos: scope.length === videos.length ? [] : scope }
  const key = JSON.stringify(server), nowhere = videos.length > 0 && !scope.length
  useEffect(() => {
    if (blank) { setBusy(false); return setFound(null) }
    if (nowhere) return setBusy(false)
    let live = true
    setBusy(true); setFar(null)
    const t = setTimeout(async () => {
      setErr('')
      const t0 = performance.now(), look = setInterval(() => api<Far | null>('GET', '/search/progress').then(f => { if (live && f) setFar(f) }, () => {}), 120)
      try {
        const r = await api<Hit[]>('POST', '/search', { query: q.text, options: { ...server, people: q.who.map(w => w.id), within: q.within?.clips }, like: q.like && { video_id: q.like.video_id, time: q.like.time }, picture: q.picture?.url, face: q.picture?.face })
        if (live) { setOpen(null); setSel(new Set()); setFound({ q, hits: r, ms: performance.now() - t0 }) }
      } catch (e) { if (live) setErr(errorText(e)) } finally { clearInterval(look); if (live) setBusy(false) }
    }, 200)
    return () => { live = false; clearTimeout(t) }
  }, [q, key])
  const look = (t: string) => { setText(t); setQ(q => ({ ...q, text: t })); if (t) setRecent([t, ...recent.filter(r => r !== t)].slice(0, 30)) }
  const change = (x: Partial<Query>) => { if (x.text !== undefined) setText(x.text); setQ(q => ({ ...q, ...x })) }, took = (picture: Query['picture']) => { change({ picture, like: undefined }); scrollTo(0, 0) }, read = usePicture(active, took)
  useEffect(() => { const f = (e: Event) => { const x = (e as CustomEvent<Partial<Query>>).detail; setText(x.text ?? ''); setQ({ ...NOTHING, ...x }); scrollTo(0, 0) }; addEventListener('kirinuki-ask', f); return () => removeEventListener('kirinuki-ask', f) }, [])
  const go = (e: FormEvent) => { e.preventDefault(); look(text.trim()) }
  useEffect(() => {
    if (!active) return
    const f = (e: KeyboardEvent) => { if (e.key === '/' && !(e.target as HTMLElement).matches('input, select, textarea') && !document.querySelector('dialog')) { e.preventDefault(); box.current?.focus(); box.current?.select() } }
    addEventListener('keydown', f); return () => removeEventListener('keydown', f)
  }, [active])
  const ready = videos.filter(v => v.visual || v.subtitles || v.speech || v.screen).length
  const unread = state(videos, 'screen').missing
  const minutes = Math.max(1, Math.round(unread.reduce((n, v) => n + v.duration, 0) / 3600))  // about one for each hour of video
  const pick = (h: Hit): Pick => ({ video_id: h.video_id, start: span(h, o.pad)[0], end: span(h, o.pad)[1], time: h.time, label: tidy(h.name) }), id = (h: Hit) => `${h.video_id}-${h.start}`
  const chosen = (hits ?? []).filter(h => sel.has(id(h))).map(pick)
  const spoken = o.subtitles || o.speech || o.screen, none = !o.visual && !spoken, both = o.visual && spoken

  // Where there is no room for both panels, opening one closes the other
  const show = (k: Spot) => { const tight = innerWidth > 860 && innerWidth < 1200; if (k === 'files') { setFiles(true); if (tight) setPanel(false) } else { setPanel(true); if (tight) setFiles(false) } }
  const closed = ([['files', 'folder', 'Files', files], ['options', 'view', 'Options', panel]] as const).filter(x => !x[3])
  const openers = (right: boolean) => closed.filter(([k]) => order.indexOf(k) > order.indexOf('main') === right).sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0])).map(([k, icon, label]) => <button type="button" key={k} aria-expanded={false} onClick={() => show(k)}><Icon name={icon} />{label}</button>)
  const side = { order, setOrder }
  // The bar stands in the middle of the page and stays there for as long as there is room. An open panel that needs the space first
  // pushes it aside, by no more than it has to, and then makes it narrower. With hardly any space left the panels start below it.
  const page = useRef<HTMLDivElement>(null), [room, setRoom] = useState(0)
  useLayoutEffect(() => { const o = new ResizeObserver(([e]) => { if (e.contentRect.width) setRoom(e.contentRect.width) }); o.observe(page.current!); return () => o.disconnect() }, [])
  const at = (right: boolean) => ([['files', width, files], ['options', wide, panel]] as const).filter(([k]) => order.indexOf(k) > order.indexOf('main') === right)
  const taken = (right: boolean) => at(right).reduce((n, [, w, on]) => n + (on ? w + GAP : 0), 0), button = (right: boolean) => at(right).some(x => !x[2]) ? 115 : 0
  const under = room - taken(false) - taken(true) - button(false) - button(true) < 340, from = (right: boolean) => (under ? 0 : taken(right)) + button(right)
  const bar = Math.max(0, Math.min(900, room - from(false) - from(true))), left = Math.max(from(false), Math.min((room - bar) / 2, room - from(true) - bar))
  const edge = (right: boolean) => `${Math.max(0, (right ? room - left - bar : left) - (under ? 0 : taken(right)))}px`

  const words = [...new Set(videos.flatMap(v => v.tags))].sort((a, b) => a.localeCompare(b))

  return <div onDragOver={e => { if ([...e.dataTransfer.items].some(i => i.type.startsWith('image/'))) e.preventDefault() }} onDrop={e => { if (read(e.dataTransfer.files)) e.preventDefault() }} className={'search' + (under ? ' below' : '')} ref={page} style={{ '--top': `${edge(false)} minmax(0, 1fr) ${edge(true)}` } as React.CSSProperties}>
    <div className="middle" style={{ '--at': order.indexOf('main') } as React.CSSProperties}>
    <div className={'top' + (blank && !nowhere ? ' idle' : '')}>
      <div className="openers">{openers(false)}</div>
      <div className="mid">{recent.length > 0 && <Recent {...{ recent, look }} now={shown?.text} clear={() => setRecent([])} forget={r => setRecent(recent.filter(x => x !== r))} />}<form className="bar" onSubmit={go} role="search">
        <div className="ask"><input ref={box} autoFocus type="search" autoComplete="off" aria-label="Search by visual description or dialogue" placeholder="Search by visual description or dialogue" value={text} onChange={e => setText(e.target.value)} /></div>
        <AddMenu read={read} people={() => setChoosing(true)} />
        <button className="primary" aria-label="Search" title="Search" disabled={!text.trim() && blank || none && !!text.trim() || nowhere}><Icon name="search" /></button>
      </form>
        <div className="under"><SourceMenu {...{ videos, o, up }} /><IndexMenu {...{ videos, scope, me, reload }} lacks={SOURCES.filter(([k]) => o[k] && state(videos, k).missing.length).map(([, label]) => label)} /></div>
        {blank && !none && !nowhere && !todo(videos, editor, ready) && <p className="ready">{ready} of {videos.length} videos indexed and searchable.</p>}</div>
      <div className="openers">{openers(true)}</div></div>
    <Given q={q} change={change} weight={o.w_picture} setWeight={w_picture => up({ w_picture })} every={o.people_mode !== 'any'} setEvery={b => up({ people_mode: b ? 'all' : 'any' })} />
    <section className="results" data-spot="main" aria-live="polite" aria-busy={busy}>
      {err && <p className="error">{err}</p>}
      {o.screen && unread.length > 0 && <p className="notice">On-screen text has not been indexed for {unread.length === videos.length ? 'your videos' : `${unread.length} of your ${videos.length} videos`} and is excluded from results. Estimated processing time: {minutes < 90 ? plural(minutes, 'minute') : plural(Math.round(minutes / 60), 'hour')}. <button onClick={() => attempt(async () => { await api('POST', '/reindex', { videos: unread.map(v => v.id), kinds: ['screen'], opts: me.defaults }); await reload() }, 'Added to the queue')}>Index now</button></p>}
      {busy && <Working far={far} />}
      {none && blank && <p className="empty">Select at least one search source: Visuals, Subtitles, Speech or On-screen text.</p>}
      {nowhere && !none && <p className="empty">No files are selected for search. Select videos or folders{files ? '' : ' under Files'}, or <button className="link" onClick={() => setTicked({ all: true, except: [] })}>search all files</button>.</p>}
      {blank && !none && !nowhere && todo(videos, editor, ready) && <Start {...{ videos, me, editor, ready }} add={() => { show('files'); setAdding(Date.now()) }} />}
      {shown && hits && !nowhere && !busy && <p className="summary"><span>{plural(hits.length, 'clip')}{shown.text && <> for <b>{shown.text}</b></>}{hits.length > 1 && <button className="link" title="Limits the next search to these results" onClick={() => { change({ within: { clips: hits.map(h => [h.video_id, h.start, h.end]), about: shown.text || 'from the previous search' }, text: '', like: undefined, picture: undefined, who: [] }); setFound(null); box.current?.focus() }}>Search within results</button>}</span><span>{Math.round(found.ms)} ms</span></p>}
      {sel.size > 0 && !nowhere && <div className="selection stuck"><span>{sel.size} selected</span><button onClick={() => setSel(new Set())}>Clear</button><button onClick={() => setBinning(chosen)}>Add to bin</button><ExportButton picks={chosen} editor={editor} search={shown?.text} /><SendButton className="primary" picks={chosen} editor={editor} /></div>}
      {!blank && hits?.length === 0 && !busy && !nowhere && <p className="empty">No results{scope.length < videos.length && ` in the ${scope.length} selected videos`}. Use fewer search terms{q.who.length > 0 || q.within ? ', remove a filter above' : ''} or relax the search options.</p>}
      <ol hidden={nowhere} className={'grid' + (busy ? ' dim' : '')} style={{ '--cols': o.columns } as React.CSSProperties}>{hits?.map((h, i) => <Card key={id(h)} h={h} pad={o.pad} videos={videos} editor={editor} open={() => setOpen(i)} like={() => { change({ text: '', like: h, picture: undefined, who: [], within: undefined }); scrollTo(0, 0) }} who={w => { change({ who: q.who.some(x => x.id === w.id) ? q.who : [...q.who, w] }); scrollTo(0, 0) }} bin={() => setBinning([pick(h)])} send={() => sendQuick([pick(h)], editor!)} find={() => { show('files'); setReveal({ id: h.video_id, n: Date.now() }) }}
        on={sel.has(id(h))} set={on => setSel(s => { const n = new Set(s); on ? n.add(id(h)) : n.delete(id(h)); return n })} />)}</ol>
    </section></div>
    <Pane name="files" title="Files" icon="folder" open={files} close={() => setFiles(false)} width={width} setWidth={setWidth} usual={340} {...side}><Files {...{ videos, me, editor, tree, load, reload, ticked, setTicked, reveal, start, adding }} /></Pane>
    <Pane name="options" title="Options" icon="view" open={panel} close={() => setPanel(false)} width={wide} setWidth={setWide} usual={260} {...side}>
    <div className="options">
      <fieldset><legend>Source weighting</legend>
        {both ? <><Range label="Visual weight" value={o.w_visual} set={w_visual => up({ w_visual })} min={0.05} max={1} step={0.05} show={n => `${Math.round(n * 100)}%`} />
          <Range label="Dialogue weight" value={o.w_dialogue} set={w_dialogue => up({ w_dialogue })} min={0.05} max={1} step={0.05} show={n => `${Math.round(n * 100)}%`} /></>
          : <small>{none ? 'No search source is selected.' : o.visual ? 'Only Visuals is selected. Add a dialogue source to adjust the weighting.' : 'Only dialogue sources are selected. Add Visuals to adjust the weighting.'}</small>}</fieldset>
      {spoken && <fieldset><legend>Dialogue</legend>
        <Select label="Text matching" value={o.mode} set={mode => up({ mode })} options={[['smart', 'Most terms'], ['all', 'All terms'], ['phrase', 'Exact phrase']]} /></fieldset>}
      {o.visual && <fieldset><legend>Visuals</legend>
        <label className="field"><span>Exclude scenes matching</span><input value={o.avoid} placeholder="e.g. title cards" onChange={e => up({ avoid: e.target.value })} /></label>
        <Range label="Minimum visual similarity" value={o.min_score} set={min_score => up({ min_score })} min={0} max={0.95} step={0.05} show={n => n ? `${Math.round(n * 100)}%` : 'Any'} hint="Relative to the highest-scoring result." /></fieldset>}
      {words.length > 0 && <fieldset><legend>Tags</legend><div className="checks">{words.map(t => <label key={t}><input type="checkbox" checked={o.tags.includes(t)} onChange={e => up({ tags: e.target.checked ? [...o.tags, t] : o.tags.filter(x => x !== t) })} />{t}</label>)}</div></fieldset>}
      <fieldset><legend>Results</legend>
        {videos.some(v => v.codec === 'photo') && <Select label="Media type" value={o.kind} set={kind => up({ kind })} options={[['', 'Videos and photos'], ['video', 'Videos only'], ['photo', 'Photos only']]} />}
        <Range label="Maximum results" value={o.limit} set={limit => up({ limit })} min={4} max={200} step={4} />
        <Range label="Maximum per video" value={o.per_video} set={per_video => up({ per_video })} min={0} max={20} step={1} show={n => n ? String(n) : 'No limit'} />
        <Range label="Merge clips within" value={GAPS.filter(g => g <= o.merge).length - 1} set={n => up({ merge: GAPS[n] })} min={0} max={GAPS.length - 1} step={1} show={n => n > 0 ? length(GAPS[n]) : 'Off'} hint={o.merge ? `Results from the same video separated by less than this are merged into one clip, including the footage between them${o.max_len < 600 ? `, up to ${o.max_len} s in total` : ''}.` : undefined} />
        <Select label="Sort by" value={o.sort} set={sort => up({ sort })} options={[['score', 'Relevance'], ['time', 'Chronological']]} />
        <Range label="Columns" value={o.columns} set={columns => up({ columns })} min={1} max={8} step={1} />
      </fieldset>
      <fieldset><legend>Clip length</legend>
        <Range label="Minimum" value={o.min_len} set={min_len => up({ min_len })} min={0} max={15} step={0.5} show={n => `${n} s`} />
        <Range label="Maximum" value={o.max_len} set={max_len => up({ max_len })} min={1} max={600} step={1} show={n => n >= 600 ? 'Any' : `${n} s`} />
        <Range label="Handles (each side)" value={o.pad} set={pad => up({ pad })} min={0} max={10} step={0.5} show={n => `${n} s`} />
      </fieldset>
      <button type="button" onClick={() => set(BASE)}>Reset to defaults</button>
    </div></Pane>
    {open !== null && hits?.[open] && <Player key={`${hits[open].video_id}-${hits[open].start}`} h={hits[open]} from={span(hits[open], o.pad)[0]} to={span(hits[open], o.pad)[1]} editor={editor} video={videos.find(v => v.id === hits[open].video_id)} close={() => setOpen(null)}
      prev={open > 0 ? () => setOpen(open - 1) : undefined} next={open < hits.length - 1 ? () => setOpen(open + 1) : undefined} ahead={open < hits.length - 1 ? () => prepare(preview(hits[open + 1], o.pad, videos)) : undefined} />}
    {choosing && <ChoosePeople who={q.who} set={who => change({ who })} close={() => setChoosing(false)} />}
    {binning && <AddToBin picks={binning} close={() => setBinning(null)} done={() => setSel(new Set())} />}
  </div>
}

const GAP = 20  // between the panels, as in .search
const SOURCES = [['visual', 'Visuals'], ['subtitles', 'Subtitles'], ['speech', 'Speech'], ['screen', 'On-screen text']] as const
/** What a search looks through, folded into one line that says what is on. */
function SourceMenu({ videos, o, up }: { videos: Video[]; o: Opts; up: (x: Partial<Opts>) => void }) {
  const [open, setOpen] = useState(false), box = useRef<HTMLSpanElement>(null), on = SOURCES.filter(([k]) => o[k])
  useMenu(box, open, setOpen)
  return <span className="menu-at" ref={box}><button type="button" className="quiet" aria-expanded={open} aria-controls="source-menu" onClick={() => setOpen(!open)}><span>Searching: <b>{on.length === SOURCES.length ? 'All sources' : on.map(([, label]) => label).join(', ') || 'None'}</b></span><Icon name="twist" className="down" /></button>
    {open && <div id="source-menu" className="dropdown left" role="group" aria-label="Search in">{SOURCES.map(([k, label]) => <Toggle key={k} on={o[k]} set={b => up({ [k]: b })} hint={videos.length ? state(videos, k).note || 'Fully indexed' : undefined}>{label}</Toggle>)}</div>}</span>
}
type Far = { what: 'load' | 'search'; done: number; total: number }
/** What the server is doing while a search runs. */
function Working({ far }: { far: Far | null }) {
  const n = far && `${far.done.toLocaleString()} of ${plural(far.total, 'video')}`
  return <div className="working" aria-live="off"><i className="spin" /><span>{far?.what === 'search' ? `Searched ${n}` : far?.what === 'load' ? `Loading index, ${n}` : 'Searching'}</span>
    <span className="meter" role="progressbar" aria-label="Search" aria-valuenow={far?.done} aria-valuemax={far?.total}><i style={{ width: `${far?.total ? 100 * far.done / far.total : 0}%` }} /></span></div>
}

/** Earlier searches in one line, newest first. The wheel moves it sideways, as most mice only have one. */
function Recent({ recent, now, look, clear, forget }: { recent: string[]; now?: string; look: (t: string) => void; clear: () => void; forget: (r: string) => void }) {
  const list = useRef<HTMLUListElement>(null)
  useEffect(() => {
    const l = list.current!, turn = (e: WheelEvent) => { if (e.deltaX || e.shiftKey || l.scrollWidth <= l.clientWidth) return; e.preventDefault(); l.scrollLeft += e.deltaY }
    l.addEventListener('wheel', turn, { passive: false }); return () => l.removeEventListener('wheel', turn)
  }, [])
  useEffect(() => { list.current!.scrollLeft = 0 }, [recent[0]])
  return <div className="recent" role="group" aria-label="Recent searches"><small>Recent</small><ul ref={list}>{recent.map(r => <li key={r} className={r === now ? 'on' : ''}><button type="button" className="quiet" title={r} onClick={() => look(r)}>{r}</button><button type="button" className="quiet off" aria-label={`Remove ${r}`} title="Remove" onClick={() => forget(r)}><Icon name="close" /></button></li>)}</ul>
    <button type="button" className="link" onClick={clear}>Clear</button></div>
}

/** Before the first search: what is still to be set up. */
/** Whether a new user still has something to set up. */
const todo = (videos: Video[], editor: Editor | null, ready: number) => !videos.length || !ready || !(editor?.linked || editor?.chosen)
function Start({ videos, me, editor, ready, add }: { add: () => void; videos: Video[]; me: Me; editor: Editor | null; ready: number }) {
  const steps: [boolean, string, string, string][] = [
    [videos.length > 0, 'Add videos', me.admin ? 'Upload files or link an existing folder on the server.' : 'Upload the footage you want to search.', ''],
    [ready > 0, 'Index the footage', ready ? `${ready} of ${videos.length} indexed and searchable.` : 'Runs once per video. Indexed videos are searchable while the others are processed.', '#/queue'],
    [!!editor?.linked || !!editor?.chosen, 'Select an editing application', 'Optional. Supports Premiere Pro, DaVinci Resolve, Final Cut Pro, Avid and others.', '#/settings/editor']]
  return <div className="start">
    <ol className="steps">{steps.map(([done, title, about, to], i) => <li key={title} className={done ? 'done' : ''}><b>{i + 1}</b><div>{to ? <a href={to}>{title}</a> : <button className="link" onClick={add}>{title}</button>}<small>{about}</small></div><span>{done ? 'Done' : ''}</span></li>)}</ol></div>
}

const span = (h: Hit, pad: number) => [Math.max(0, h.start - pad), Math.min(h.duration, h.end + pad)]
const preview = (h: Hit, pad: number, videos: Video[]) => clipUrl(h.video_id, span(h, pad)[0], span(h, pad)[1], { audio: mainAudio(videos.find(v => v.id === h.video_id)) })

function Card({ h, pad, videos, editor, open, like, who, bin, send, find, on, set }: { find: () => void; h: Hit; pad: number; videos: Video[]; editor: Editor | null; open: () => void; like: () => void; who: (w: Seen) => void; bin: () => void; send: () => void; on: boolean; set: (b: boolean) => void }) {
  const [saving, setSaving] = useState(false), timer = useRef(0)
  const soon = () => { clearTimeout(timer.current); timer.current = window.setTimeout(() => prepare(preview(h, pad, videos)), 120) }, never = () => clearTimeout(timer.current)
  useEffect(() => never, [])
  const save = async () => {
    setSaving(true)
    const now: Export = { ...EXPORT, ...JSON.parse(localStorage.getItem('export') ?? '{}') }
    await attempt(async () => { await saveClip(exportUrl(h.video_id, span(h, pad)[0], span(h, pad)[1], now, mainAudio(videos.find(v => v.id === h.video_id)))) }, 'Saved to your downloads folder'); setSaving(false)
  }
  return <li className={'card' + (on ? ' on' : '')}><input type="checkbox" className="tick" checked={on} aria-label={`Select ${tidy(h.name)} at ${clock(h.start)}`} onChange={e => set(e.target.checked)} /><button className="shot" onClick={open} onPointerEnter={soon} onPointerLeave={never} onFocus={soon} onBlur={never} aria-label={`Play ${tidy(h.name)} at ${clock(h.start)}`}><Thumb src={thumb(h.video_id, h.time)} /><span className="len">{h.photo ? 'Photo' : `${(h.end - h.start).toFixed(1)} s`}</span></button>
    {h.match !== null && <div className="meter" title={`Visual similarity: ${Math.round(h.match * 100)}% of the top result`}><i style={{ width: `${h.match * 100}%` }} /></div>}
    <div className="meta"><button className="link name" title={`${h.name}\nReveal in Files`} onClick={find}>{tidy(h.name)}</button>{!h.photo && <span className="row"><time>{clock(h.start)}</time></span>}
      {h.lines.slice(0, 2).map((l, i) => <q key={i} className={l.source === 'screen' ? 'written' : undefined} title={l.source === 'screen' ? 'On-screen text' : undefined}>{l.text}</q>)}
      {!!h.people?.length && <span className="faces">{h.people.map(w => <button key={w.id} title={w.name ? `Find shots with ${w.name}` : 'Find shots with this person'} aria-label={w.name ? `Find shots with ${w.name}` : 'Find shots with this person'} onClick={() => who(w)}><Thumb src={face(w.face)} />{w.name}</button>)}</span>}
      <span className="acts"><button onClick={bin}>Bin</button>{editor?.connected && <button onClick={send} title={`Sends with the most recent ${editor.short} settings`}>{editor.short}</button>}<button disabled={saving} onClick={save} title="Download with the most recent export settings">{saving ? 'Saving' : 'Save'}</button><button onClick={like} title="Find visually similar shots">Similar</button></span></div></li>
}
