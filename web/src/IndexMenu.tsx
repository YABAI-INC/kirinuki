/* What has been indexed, and a menu to index more of it or do it again. */
import { useEffect, useRef, useState } from 'react'
import { api, Me, plural, Video } from './api'
import { Icon } from './icons'
import { attempt, Toggle, toast, useMenu, useStored } from './ui'
import { Reprocess } from './Videos'

export type Kind = 'visual' | 'subtitles' | 'speech' | 'people' | 'screen'
const KINDS: [Kind, string, string][] = [['visual', 'Visuals', 'Shots and visual content'], ['subtitles', 'Subtitles', 'Embedded subtitle tracks'], ['speech', 'Speech', 'Transcribed where no subtitles exist'],
  ['people', 'People', 'Face detection and grouping'], ['screen', 'On-screen text', 'Signs, titles and captions (OCR)']]
const TEXT = ['ass', 'ssa', 'subrip', 'srt', 'webvtt', 'mov_text', 'text']  // the same as TEXT_SUBS in media.py
const texts = (v: Video) => v.subs.some(s => TEXT.includes(s.codec))
// Writing speech down takes long, and says little new where there are subtitles. For those it has to be asked for under More options.
const can = (v: Video, k: Kind) => !v.missing && (k === 'subtitles' ? texts(v) : k === 'speech' ? v.audio.length > 0 && (!!v.speech || !texts(v)) : true)
const waits = (v: Video, k: Kind) => ['queued', 'running'].includes(v.jobs[k]?.status)

/** How far one kind of indexing is. `note` is for people, and empty when there is nothing to say. */
export function state(videos: Video[], k: Kind) {
  const able = videos.filter(v => can(v, k)), has = (v: Video) => !!v[k] || v.jobs[k]?.status === 'done'  // a finished job can have found nothing
  const missing = able.filter(v => !has(v) && !waits(v, k)), waiting = able.filter(v => waits(v, k)).length, done = able.filter(has).length
  const note = !able.length ? 'Not present in these files' : waiting ? `${done} of ${able.length} indexed, ${waiting} queued` : !missing.length ? '' : done ? `${done} of ${able.length} videos indexed` : 'Not indexed'
  return { able, missing, waiting, done, note }
}

/** `lacks`: sources being searched that are missing from some videos. */
export function IndexMenu({ videos, scope, me, reload, lacks }: { lacks: string[]; videos: Video[]; scope: number[]; me: Me; reload: () => Promise<void> }) {
  const [open, setOpen] = useState(false), [on, setOn] = useStored<Kind[]>('index-kinds', ['visual', 'subtitles', 'speech', 'people', 'screen']), [again, setAgain] = useState(false), [all, setAll] = useState(true)
  const [more, setMore] = useState(false), [busy, setBusy] = useState(false), [paused, setPaused] = useState(false), box = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (open) api<{ paused: boolean }>('GET', '/jobs').then(r => setPaused(r.paused), () => {})
  }, [open])
  useMenu(box, open, setOpen)
  const some = scope.length > 0 && scope.length < videos.length, ids = new Set(scope), these = some && !all ? videos.filter(v => ids.has(v.id)) : videos
  const rows = KINDS.map(([k, label, about]) => { const s = state(these, k); return { k, label, about, ...s, todo: again ? s.able.filter(v => !waits(v, k)) : s.missing } })
  const work = rows.filter(r => on.includes(r.k) && r.todo.length), count = new Set(work.flatMap(r => r.todo.map(v => v.id))).size
  const able = rows.filter(r => r.able.length).map(r => r.k), picked = able.filter(k => on.includes(k)).length
  const go = async () => {
    setBusy(true)
    await attempt(async () => {
      const opts = { ...me.defaults, people: ['real', 'drawn'].includes(me.defaults.people) ? me.defaults.people : 'auto' }
      for (const r of work) await api('POST', '/reindex', { videos: r.todo.map(v => v.id), kinds: [r.k], opts })
      setOpen(false); setAgain(false); toast(paused ? 'Added to the queue (currently paused)' : 'Added to the queue', false, ['Open queue', '#/queue']); await reload()
    })
    setBusy(false)
  }
  return <span className="menu-at" ref={box}><button type="button" className="quiet" title={lacks.length ? `Index incomplete: ${lacks.join(', ')}` : undefined} aria-expanded={open} aria-controls="index-menu" disabled={!videos.length} onClick={() => setOpen(!open)}><Icon name="refresh" />Index{lacks.length > 0 && <i className="mark" role="img" aria-label="Index incomplete" />}<Icon name="twist" className="down" /></button>
    {open && <div id="index-menu" className="dropdown" role="group" aria-label="Index videos">
      {some && <div className="either" role="radiogroup" aria-label="Scope"><label><input type="radio" name="index-scope" checked={all} onChange={() => setAll(true)} />All {plural(videos.length, 'video')}</label><label><input type="radio" name="index-scope" checked={!all} onChange={() => setAll(false)} />The {scope.length} selected in Files</label></div>}
      <label className="every"><input type="checkbox" checked={able.length > 0 && picked === able.length} disabled={!able.length} ref={b => { if (b) b.indeterminate = picked > 0 && picked < able.length }}
        onChange={e => setOn(e.target.checked ? [...new Set([...on, ...able])] : on.filter(k => !able.includes(k)))} />Select all</label>
      <ul>{rows.map(r => <li key={r.k}><label><input type="checkbox" checked={on.includes(r.k)} disabled={!r.able.length} onChange={e => setOn(e.target.checked ? [...on, r.k] : on.filter(x => x !== r.k))} /><span>{r.label}<small>{r.about}</small></span>
        <small className="far">{!r.able.length ? 'Not present in these files' : r.done === r.able.length ? 'Complete' : `${r.done} of ${r.able.length} indexed`}{r.waiting > 0 && <><br />{r.waiting} queued</>}</small></label>
        <span className="meter"><i style={{ width: `${r.able.length ? 100 * r.done / r.able.length : 0}%` }} /></span></li>)}</ul>
      <Toggle on={again} set={setAgain} hint={again ? 'Existing index data remains available until it is replaced.' : 'Includes videos that are already indexed.'}>Reindex existing videos</Toggle>
      {paused && <small>The queue is paused. Processing starts when it is resumed. <a href="#/queue">Open queue</a></small>}
      <div className="row"><button type="button" className="link" onClick={() => { setOpen(false); setMore(true) }}>Advanced options…</button><button type="button" className="primary" disabled={busy || !count} onClick={go}>{busy ? 'Adding' : !count ? picked ? 'Index is complete' : 'Select categories' : `${again ? 'Reindex' : 'Index'} ${plural(count, 'video')}`}</button></div></div>}
    {more && <Reprocess me={me} videos={these} close={() => setMore(false)} done={reload} />}</span>
}
