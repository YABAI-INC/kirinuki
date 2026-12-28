import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { api, clipUrl, clock, errorText, Export, EXPORT, exportUrl, face, Hit, Me, Pick, plural, prepare, Editor, saveClip, Seen, thumb, tidy, Video } from './api'
import { ChoosePeople, empty, Given, NOTHING, PictureButton, Query, usePicture } from './ask'
import { AddToBin, ExportButton, SendButton, sendQuick } from './clips'
import { Files, useTree } from './Files'
import { mainAudio, Player } from './Player'
import { Icon } from './icons'
import { isOn, Ticked } from './tree'
import { attempt, Range, Select, Toggle, useStored, Thumb } from './ui'

const BASE = { visual: true, subtitles: false, speech: false, screen: false, w_visual: 1, w_dialogue: 1, limit: 24, min_len: 0, max_len: 600, per_video: 0, merge: 0, min_score: 0,
  mode: 'smart', sort: 'score', avoid: '', pad: 0.5, columns: 4, w_picture: 0.5, people_mode: 'all', kind: '', tags: [] as string[] }
type Opts = typeof BASE

export function Search({ videos, me, editor, active, reload, start }: { videos: Video[]; me: Me; editor: Editor | null; active: boolean; reload: () => Promise<void>; start: { connection: number } | null }) {
  const [o, set] = useStored<Opts>('search-options', BASE)
  const [text, setText] = useState('')
  const [q, setQ] = useState<Query>(NOTHING), [choosing, setChoosing] = useState(false), blank = empty(q)
  const [found, setFound] = useState<{ q: Query; hits: Hit[]; ms: number } | null>(null)
  const hits = found?.hits, shown = found?.q
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [panel, setPanel] = useStored('options-open', innerWidth > 1700), [files, setFiles] = useStored('files-open', innerWidth > 860), [width, setWidth] = useStored('files-width', 340)
  const [ticked, setTicked] = useStored<Ticked>('ticked', { all: true, except: [] }), [reveal, setReveal] = useState<{ id: number; n: number } | null>(null)
  const { tree, load } = useTree(active, useCallback(() => { reload() }, [reload]))
  const [open, setOpen] = useState<number | null>(null), [adding, setAdding] = useState(0)
  const [sel, setSel] = useState<Set<string>>(new Set()), [binning, setBinning] = useState<Pick[] | null>(null)
  const [recent, setRecent] = useStored<string[]>('recent', []), box = useRef<HTMLInputElement>(null)
  const up = (x: Partial<Opts>) => set({ ...o, ...x })
  const except = new Set(ticked.except), scope = videos.filter(v => isOn(ticked, except, v.id)).map(v => v.id)
  // Only settings that exist today: an older version stored places to look in here as well
  const { pad: _p, columns: _c, ...known } = Object.fromEntries(Object.keys(BASE).map(k => [k, o[k as keyof Opts]])) as Opts
  const server = { ...known, videos: scope.length === videos.length ? [] : scope }
  const key = JSON.stringify(server), nowhere = videos.length > 0 && !scope.length
  useEffect(() => {
    if (blank) return setFound(null)
    if (nowhere) return
    let live = true
    const t = setTimeout(async () => {
      setBusy(true); setErr('')
      const t0 = performance.now()
      try {
        const r = await api<Hit[]>('POST', '/search', { query: q.text, options: { ...server, people: q.who.map(w => w.id), within: q.within?.clips }, like: q.like && { video_id: q.like.video_id, time: q.like.time }, picture: q.picture?.url, face: q.picture?.face })
        if (live) { setOpen(null); setSel(new Set()); setFound({ q, hits: r, ms: performance.now() - t0 }) }
      } catch (e) { if (live) setErr(errorText(e)) } finally { if (live) setBusy(false) }
    }, 200)
    return () => { live = false; clearTimeout(t) }
  }, [q, key])
  const look = (t: string) => { setText(t); setQ(q => ({ ...q, text: t })); if (t) setRecent([t, ...recent.filter(r => r !== t)].slice(0, 12)) }
  const change = (x: Partial<Query>) => { if (x.text !== undefined) setText(x.text); setQ(q => ({ ...q, ...x })) }, took = (picture: Query['picture']) => { change({ picture, like: undefined }); scrollTo(0, 0) }, read = usePicture(active, took)
  useEffect(() => { const f = (e: Event) => { const x = (e as CustomEvent<Partial<Query>>).detail; setText(x.text ?? ''); setQ({ ...NOTHING, ...x }); scrollTo(0, 0) }; addEventListener('kirinuki-ask', f); return () => removeEventListener('kirinuki-ask', f) }, [])
  const go = (e: FormEvent) => { e.preventDefault(); look(text.trim()) }
  useEffect(() => {
    if (!active) return
    const f = (e: KeyboardEvent) => { if (e.key === '/' && !(e.target as HTMLElement).matches('input, select, textarea') && !document.querySelector('dialog')) { e.preventDefault(); box.current?.focus(); box.current?.select() } }
    addEventListener('keydown', f); return () => removeEventListener('keydown', f)
  }, [active])
  const ready = videos.filter(v => v.visual || v.subtitles || v.speech || v.screen).length
  const pick = (h: Hit): Pick => ({ video_id: h.video_id, start: span(h, o.pad)[0], end: span(h, o.pad)[1], time: h.time, label: tidy(h.name) }), id = (h: Hit) => `${h.video_id}-${h.start}`
  const chosen = (hits ?? []).filter(h => sel.has(id(h))).map(pick)
  const spoken = o.subtitles || o.speech || o.screen, none = !o.visual && !spoken, both = o.visual && spoken

  const drag = (e: React.PointerEvent) => {
    const x = e.clientX, w = width, t = e.currentTarget as HTMLElement; t.setPointerCapture(e.pointerId)
    const go = (m: PointerEvent) => setWidth(Math.round(Math.max(220, Math.min(innerWidth * 0.6, w + m.clientX - x)))), end = () => { t.removeEventListener('pointermove', go); t.removeEventListener('pointerup', end) }
    t.addEventListener('pointermove', go); t.addEventListener('pointerup', end)
  }

  const words = [...new Set(videos.flatMap(v => v.tags))].sort((a, b) => a.localeCompare(b))

  return <div onDragOver={e => { if ([...e.dataTransfer.items].some(i => i.type.startsWith('image/'))) e.preventDefault() }} onDrop={e => { if (read(e.dataTransfer.files)) e.preventDefault() }} className={'search' + (panel ? ' with-options' : '') + (files ? ' with-files' : '')} style={{ '--files': `${width}px` } as React.CSSProperties}>
    <form className="bar" onSubmit={go} role="search">
      <input ref={box} autoFocus type="search" list="recent" aria-label="Describe a scene or a line of dialogue" placeholder="Describe a scene, or type a line someone says" value={text} onChange={e => setText(e.target.value)} /><datalist id="recent">{recent.map(r => <option key={r} value={r} />)}</datalist>
      <button className="primary" disabled={!text.trim() && blank || none && !!text.trim() || nowhere}>Search</button>
      <button type="button" onClick={() => setFiles(!files)} aria-expanded={files}>{files ? 'Hide files' : 'Files'}</button>
      <button type="button" onClick={() => setPanel(!panel)} aria-expanded={panel}>{panel ? 'Hide options' : 'Options'}</button>
    </form>
    <div className="sources" role="group" aria-label="Search in">
      <Toggle on={o.visual} set={visual => up({ visual })}>Visuals</Toggle><Toggle on={o.subtitles} set={subtitles => up({ subtitles })}>Subtitles</Toggle><Toggle on={o.speech} set={speech => up({ speech })}>Speech</Toggle><Toggle on={o.screen} set={screen => up({ screen })}>Text on screen</Toggle>
      <span className="tools"><PictureButton read={read}>Picture</PictureButton><button type="button" onClick={() => setChoosing(true)}><Icon name="people" />People</button></span></div>
    <Given q={q} change={change} weight={o.w_picture} setWeight={w_picture => up({ w_picture })} every={o.people_mode !== 'any'} setEvery={b => up({ people_mode: b ? 'all' : 'any' })} />
    <div className="files-pane" hidden={!files}><Files {...{ videos, me, editor, tree, load, reload, ticked, setTicked, reveal, start, adding }} /><div className="grip" role="separator" aria-orientation="vertical" aria-label="Width of the file list" aria-valuenow={width} tabIndex={0} onPointerDown={drag} onDoubleClick={() => setWidth(340)} onKeyDown={e => { if (e.key === 'ArrowLeft') setWidth(Math.max(220, width - 20)); if (e.key === 'ArrowRight') setWidth(width + 20) }} /></div>
    {panel && <aside className="options" aria-label="Search options">
      <fieldset><legend>Balance</legend>
        {both ? <><Range label="Visuals count for" value={o.w_visual} set={w_visual => up({ w_visual })} min={0.05} max={1} step={0.05} show={n => `${Math.round(n * 100)}%`} />
          <Range label="Dialogue counts for" value={o.w_dialogue} set={w_dialogue => up({ w_dialogue })} min={0.05} max={1} step={0.05} show={n => `${Math.round(n * 100)}%`} /></>
          : <small>{none ? 'Nothing is turned on to search.' : o.visual ? 'Searching visuals only. Turn on another source to weigh them against each other.' : 'Searching dialogue only. Turn on Visuals to weigh them against each other.'}</small>}</fieldset>
      {spoken && <fieldset><legend>Dialogue</legend>
        <Select label="Dialogue matching" value={o.mode} set={mode => up({ mode })} options={[['smart', 'Most of the words'], ['all', 'All of the words'], ['phrase', 'Exact phrase']]} /></fieldset>}
      {o.visual && <fieldset><legend>Visuals</legend>
        <label className="field"><span>Leave out scenes like</span><input value={o.avoid} placeholder="text on screen" onChange={e => up({ avoid: e.target.value })} /></label>
        <Range label="Minimum visual match" value={o.min_score} set={min_score => up({ min_score })} min={0} max={0.95} step={0.05} show={n => n ? `${Math.round(n * 100)}%` : 'Any'} hint="Relative to the best match for this search." /></fieldset>}
      {words.length > 0 && <fieldset><legend>Tags</legend><div className="checks">{words.map(t => <label key={t}><input type="checkbox" checked={o.tags.includes(t)} onChange={e => up({ tags: e.target.checked ? [...o.tags, t] : o.tags.filter(x => x !== t) })} />{t}</label>)}</div></fieldset>}
      <fieldset><legend>Results</legend>
        {videos.some(v => v.codec === 'photo') && <Select label="Find" value={o.kind} set={kind => up({ kind })} options={[['', 'Videos and photos'], ['video', 'Videos only'], ['photo', 'Photos only']]} />}
        <Range label="Show" value={o.limit} set={limit => up({ limit })} min={4} max={200} step={4} />
        <Range label="Most per video" value={o.per_video} set={per_video => up({ per_video })} min={0} max={20} step={1} show={n => n ? String(n) : 'No limit'} />
        <Range label="Join clips closer than" value={o.merge} set={merge => up({ merge })} min={0} max={15} step={0.5} show={n => n ? `${n} s` : 'Off'} />
        <Select label="Order" value={o.sort} set={sort => up({ sort })} options={[['score', 'Best match first'], ['time', 'Story order']]} />
        <Range label="Columns" value={o.columns} set={columns => up({ columns })} min={1} max={8} step={1} />
      </fieldset>
      <fieldset><legend>Clip length</legend>
        <Range label="At least" value={o.min_len} set={min_len => up({ min_len })} min={0} max={15} step={0.5} show={n => `${n} s`} />
        <Range label="At most" value={o.max_len} set={max_len => up({ max_len })} min={1} max={600} step={1} show={n => n >= 600 ? 'Any' : `${n} s`} />
        <Range label="Extra time on each side" value={o.pad} set={pad => up({ pad })} min={0} max={10} step={0.5} show={n => `${n} s`} />
      </fieldset>
      <button type="button" onClick={() => set(BASE)}>Reset options</button>
    </aside>}
    <section className="results" aria-live="polite" aria-busy={busy}>
      {err && <p className="error">{err}</p>}
      {none && blank && <p className="empty">Turn on at least one of Visuals, Subtitles, Speech or Text on screen.</p>}
      {nowhere && !none && <p className="empty">Nothing is ticked, so there is nothing to search. Tick videos or folders{files ? '' : ' under Files'}, or <button className="link" onClick={() => setTicked({ all: true, except: [] })}>search everything</button>.</p>}
      {blank && !none && !nowhere && <Start {...{ videos, me, editor, ready, recent, look }} add={() => { setFiles(true); setAdding(Date.now()) }} />}
      {shown && hits && !nowhere && <p className="summary"><span>{plural(hits.length, 'clip')}{shown.text && <> for <b>{shown.text}</b></>}{hits.length > 1 && <button className="link" title="The next search only looks at these" onClick={() => { change({ within: { clips: hits.map(h => [h.video_id, h.start, h.end]), about: shown.text || 'from the last search' }, text: '', like: undefined, picture: undefined, who: [] }); setFound(null); box.current?.focus() }}>Search within these</button>}</span><span>{Math.round(found.ms)} ms</span></p>}
      {sel.size > 0 && !nowhere && <div className="selection stuck"><span>{sel.size} selected</span><button onClick={() => setSel(new Set())}>Clear</button><button onClick={() => setBinning(chosen)}>Add to bin</button><ExportButton picks={chosen} editor={editor} search={shown?.text} /><SendButton className="primary" picks={chosen} editor={editor} /></div>}
      {!blank && hits?.length === 0 && !busy && !nowhere && <p className="empty">Nothing matched{scope.length < videos.length && ` in the ${scope.length} ticked videos`}. Try fewer words{q.who.length > 0 || q.within ? ', take something off the bar above,' : ''} or widen the options.</p>}
      <ol hidden={nowhere} className={'grid' + (busy ? ' dim' : '')} style={{ '--cols': o.columns } as React.CSSProperties}>{hits?.map((h, i) => <Card key={id(h)} h={h} pad={o.pad} videos={videos} editor={editor} open={() => setOpen(i)} like={() => { change({ text: '', like: h, picture: undefined, who: [], within: undefined }); scrollTo(0, 0) }} who={w => { change({ who: q.who.some(x => x.id === w.id) ? q.who : [...q.who, w] }); scrollTo(0, 0) }} bin={() => setBinning([pick(h)])} send={() => sendQuick([pick(h)], editor!)} find={() => { setFiles(true); setReveal({ id: h.video_id, n: Date.now() }) }}
        on={sel.has(id(h))} set={on => setSel(s => { const n = new Set(s); on ? n.add(id(h)) : n.delete(id(h)); return n })} />)}</ol>
    </section>
    {open !== null && hits?.[open] && <Player key={`${hits[open].video_id}-${hits[open].start}`} h={hits[open]} from={span(hits[open], o.pad)[0]} to={span(hits[open], o.pad)[1]} editor={editor} video={videos.find(v => v.id === hits[open].video_id)} close={() => setOpen(null)}
      prev={open > 0 ? () => setOpen(open - 1) : undefined} next={open < hits.length - 1 ? () => setOpen(open + 1) : undefined} ahead={open < hits.length - 1 ? () => prepare(preview(hits[open + 1], o.pad, videos)) : undefined} />}
    {choosing && <ChoosePeople who={q.who} set={who => change({ who })} close={() => setChoosing(false)} />}
    {binning && <AddToBin picks={binning} close={() => setBinning(null)} done={() => setSel(new Set())} />}
  </div>
}

/** Before the first search: what is still to be set up, and recent searches. */
function Start({ videos, me, editor, ready, recent, look, add }: { add: () => void; videos: Video[]; me: Me; editor: Editor | null; ready: number; recent: string[]; look: (t: string) => void }) {
  const steps: [boolean, string, string, string][] = [
    [videos.length > 0, 'Add your videos', me.admin ? 'Upload files, or add a folder that is already on the server.' : 'Upload the footage you want to search.', ''],
    [ready > 0, 'Let them be indexed', ready ? `${ready} of ${videos.length} are ready to search.` : 'Each video is watched once. You can search the finished ones while the rest are being done.', '#/queue'],
    [!!editor?.linked || !!editor?.chosen, 'Choose your editing program', 'Optional. Premiere Pro, DaVinci Resolve, Final Cut Pro, Avid and others.', '#/settings/editor']]
  const todo = steps.some(s => !s[0])
  return <div className="start">
    {todo && <ol className="steps">{steps.map(([done, title, about, to], i) => <li key={title} className={done ? 'done' : ''}><b>{i + 1}</b><div>{to ? <a href={to}>{title}</a> : <button className="link" onClick={add}>{title}</button>}<small>{about}</small></div><span>{done ? 'Done' : ''}</span></li>)}</ol>}
    {!todo && <p className="empty">{ready} of {videos.length} videos are ready to search.</p>}
    {ready > 0 && recent.length > 0 && <div className="recent"><h2>Recent searches</h2>{recent.map(r => <button key={r} onClick={() => look(r)}>{r}</button>)}</div>}</div>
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
    await attempt(async () => { await saveClip(exportUrl(h.video_id, span(h, pad)[0], span(h, pad)[1], now, mainAudio(videos.find(v => v.id === h.video_id)))) }, 'Saved to your downloads'); setSaving(false)
  }
  return <li className={'card' + (on ? ' on' : '')}><input type="checkbox" className="tick" checked={on} aria-label={`Select ${tidy(h.name)} at ${clock(h.start)}`} onChange={e => set(e.target.checked)} /><button className="shot" onClick={open} onPointerEnter={soon} onPointerLeave={never} onFocus={soon} onBlur={never} aria-label={`Play ${tidy(h.name)} at ${clock(h.start)}`}><Thumb src={thumb(h.video_id, h.time)} /><span className="len">{h.photo ? 'Photo' : `${(h.end - h.start).toFixed(1)} s`}</span></button>
    {h.match !== null && <div className="meter" title={`Visual match ${Math.round(h.match * 100)}% of the best result`}><i style={{ width: `${h.match * 100}%` }} /></div>}
    <div className="meta"><button className="link name" title={`${h.name}\nShow it in the files`} onClick={find}>{tidy(h.name)}</button>{!h.photo && <span className="row"><time>{clock(h.start)}</time></span>}
      {h.lines.slice(0, 2).map((l, i) => <q key={i} className={l.source === 'screen' ? 'written' : undefined} title={l.source === 'screen' ? 'Written in the picture' : undefined}>{l.text}</q>)}
      {!!h.people?.length && <span className="faces">{h.people.map(w => <button key={w.id} title={w.name ? `Shots with ${w.name}` : 'Shots with this person'} aria-label={w.name ? `Shots with ${w.name}` : 'Shots with this person'} onClick={() => who(w)}><Thumb src={face(w.face)} />{w.name}</button>)}</span>}
      <span className="acts"><button onClick={bin}>Bin</button>{editor?.connected && <button onClick={send} title={`Uses the choices last made under Send to ${editor.short}`}>{editor.short}</button>}<button disabled={saving} onClick={save} title="Download with the settings last used in the player">{saving ? 'Saving' : 'Save'}</button><button onClick={like} title="Find shots that look like this one">Similar</button></span></div></li>
}
