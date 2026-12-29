/* What a search can start from besides words: a moment in a video, a picture, people, or the results of an earlier search. */
import { useEffect, useRef, useState } from 'react'
import { api, clock, errorText, face, Hit, Person, plural, Seen, thumb, tidy } from './api'
import { Icon } from './icons'
import { attempt, Modal, Range, Text, Thumb, useMenu } from './ui'

export type Face = { kind: string; box: [number, number, number, number] }
export type Picture = { url: string; wide: number; tall: number; faces: Face[] | null; face: number | null }
export type Moment = Pick<Hit, 'video_id' | 'time' | 'name'>
export type Within = { clips: [number, number, number][]; about: string }
export type Query = { text: string; like?: Moment; picture?: Picture; who: Seen[]; within?: Within }
export const NOTHING: Query = { text: '', who: [] }
export const empty = (q: Query) => !q.text && !q.like && !q.picture && !q.who.length

/** Starts a search from anywhere in the app. */
export const ask = (q: Partial<Query>) => { dispatchEvent(new CustomEvent('kirinuki-ask', { detail: q })); location.hash = '#/search' }

/** Made smaller here, so that a photo from a phone does not have to be sent whole. */
export async function readPicture(f: Blob): Promise<Picture> {
  let b: ImageBitmap
  try { b = await createImageBitmap(f) } catch { throw new Error('This image format is not supported by your browser') }
  const by = Math.min(1, 1280 / Math.max(b.width, b.height)), c = document.createElement('canvas')
  c.width = Math.max(1, Math.round(b.width * by)); c.height = Math.max(1, Math.round(b.height * by))
  const x = c.getContext('2d')!; x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.drawImage(b, 0, 0, c.width, c.height); b.close()
  return { url: c.toDataURL('image/jpeg', 0.92), wide: c.width, tall: c.height, faces: null, face: null }
}

const Off = ({ go, what }: { go: () => void; what: string }) => <button type="button" className="quiet" aria-label={what} title={what} onClick={go}><Icon name="close" /></button>

/** A face cut out of a picture that has not been sent anywhere, by moving the whole picture behind a small window. */
function Cut({ p, f }: { p: Picture; f: Face }) {
  const [x0, y0, x1, y1] = f.box, side = Math.max((x1 - x0) * p.wide, (y1 - y0) * p.tall) * 1.5, by = 44 / side
  return <span className="cut" style={{ backgroundImage: `url(${p.url})`, backgroundSize: `${p.wide * by}px ${p.tall * by}px`, backgroundPosition: `${22 - (x0 + x1) / 2 * p.wide * by}px ${22 - (y0 + y1) / 2 * p.tall * by}px` }} />
}

export function Given({ q, change, weight, setWeight, every, setEvery }: { q: Query; change: (x: Partial<Query>) => void; weight: number; setWeight: (n: number) => void; every: boolean; setEvery: (b: boolean) => void }) {
  const p = q.picture
  const faces = async () => { await attempt(async () => { const f = await api<Face[]>('POST', '/search/faces', { picture: p!.url }); change({ picture: { ...p!, faces: f, face: f.length === 1 ? 0 : null } }) }) }
  if (!q.like && !p && !q.who.length && !q.within) return null
  return <div className="given">
    {q.like && <div className="item"><img src={thumb(q.like.video_id, q.like.time, 160)} alt="" /><span>Similar to {tidy(q.like.name)}<small>at {clock(q.like.time)}</small></span><Off what="Remove this reference shot" go={() => change({ like: undefined })} /></div>}
    {p && <div className="item"><img src={p.url} alt="Reference image" /><span>{p.face !== null ? 'Contains this person' : 'Similar to your image'}
      {p.faces === null ? <button type="button" className="link" onClick={faces}>Search for a person in this image</button> : !p.faces.length ? <small>No face detected</small>
        : <span className="faces">{p.faces.map((f, i) => <button type="button" key={i} aria-pressed={p.face === i} aria-label={`Face ${i + 1}`} title="Search for this person" onClick={() => change({ picture: { ...p, face: p.face === i ? null : i } })}><Cut p={p} f={f} /></button>)}</span>}</span><Off what="Remove the image" go={() => change({ picture: undefined })} /></div>}
    {(q.like || p && p.face === null) && q.text && <Range label="Text and image weighting" value={weight} set={setWeight} min={0.05} max={0.95} step={0.05} show={n => `${Math.round((1 - n) * 100)}% text`} />}
    {q.who.map(w => <div className="item" key={w.id}><img src={face(w.face)} alt="" /><span>{w.name || 'Unnamed'}</span><Off what={`Remove ${w.name || 'this person'}`} go={() => change({ who: q.who.filter(x => x.id !== w.id) })} /></div>)}
    {q.who.length > 1 && <label className="field"><span>Must contain</span><select value={every ? 'all' : 'any'} onChange={e => setEvery(e.target.value === 'all')}><option value="all">all of these people</option><option value="any">any of these people</option></select></label>}
    {q.within && <div className="item"><span>Limited to {plural(q.within.clips.length, 'clip')}<small>{q.within.about}</small></span><Off what="Remove this limit" go={() => change({ within: undefined })} /></div>}
  </div>
}

export function ChoosePeople({ who, set, close }: { who: Seen[]; set: (w: Seen[]) => void; close: () => void }) {
  const [all, setAll] = useState<Person[] | null>(null), [name, setName] = useState(''), [err, setErr] = useState(''), on = new Set(who.map(w => w.id))
  useEffect(() => { api<{ people: Person[] }>('GET', '/people').then(r => setAll(r.people), e => setErr(errorText(e))) }, [])
  const shown = all?.filter(p => p.name.toLowerCase().includes(name.toLowerCase()))
  return <Modal title="Filter by people" close={close} wide>{err && <p className="error">{err}</p>}
    {all?.length === 0 ? <div className="empty"><p>No people have been detected yet. Start face detection on the People page.</p><a className="button" href="#/people" onClick={close}>Open People</a></div>
      : <><Text label="Name" type="search" autoFocus value={name} set={setName} /><ul className="heads">{shown?.map(p => <li key={p.id}><button aria-pressed={on.has(p.id)} onClick={() => set(on.has(p.id) ? who.filter(w => w.id !== p.id) : [...who, { id: p.id, name: p.name, face: p.face }])}><Thumb src={face(p.face)} /><span className="name">{p.name || 'Unnamed'}</span><small>{plural(p.faces, 'shot')}</small></button></li>)}</ul></>}
    <div className="actions"><span>{who.length > 0 && `${who.length} selected`}</span><a className="button" href="#/people" onClick={close}>Manage people</a><button className="primary" onClick={close}>Done</button></div></Modal>
}

/** Takes a picture that is dropped or pasted anywhere on the search page. */
export function usePicture(on: boolean, take: (p: Picture) => void) {
  const now = useRef(take); now.current = take
  const read = (l?: FileList | null) => { const f = [...l ?? []].find(x => x.type.startsWith('image/')); if (f) attempt(async () => now.current(await readPicture(f))); return !!f }
  useEffect(() => {
    if (!on) return
    const f = (e: ClipboardEvent) => { if (!document.querySelector('dialog[open]') && read(e.clipboardData?.files)) e.preventDefault() }
    addEventListener('paste', f); return () => removeEventListener('paste', f)
  }, [on])
  return read
}
/** What a search can have besides words. The file box stays outside the menu, which is gone by the time a file is chosen. */
export function AddMenu({ read, people }: { read: (l: FileList | null) => void; people: () => void }) {
  const [open, setOpen] = useState(false), box = useRef<HTMLSpanElement>(null), file = useRef<HTMLInputElement>(null)
  useMenu(box, open, setOpen)
  const pick = (f: () => void) => () => { setOpen(false); f() }
  return <span className="menu-at" ref={box}><button type="button" aria-label="Add search criteria" title="Add an image or people to the search" aria-expanded={open} aria-controls="add-menu" onClick={() => setOpen(!open)}><Icon name="add" /></button>
    {open && <div id="add-menu" className="dropdown adds"><button type="button" className="quiet" onClick={pick(() => file.current!.click())}><Icon name="picture" /><span>Search Image<small>Find shots visually similar to an image. Pasting and drag and drop are also supported.</small></span></button>
      <button type="button" className="quiet" onClick={pick(people)}><Icon name="people" /><span>People<small>Find shots that contain specific people</small></span></button></div>}
    <input ref={file} hidden type="file" accept="image/*" onChange={e => { read(e.target.files); e.target.value = '' }} /></span>
}
