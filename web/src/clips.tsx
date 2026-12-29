/* What can be done with a clip wherever it is shown: keep it in a bin, or send it to an editing program. */
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, Bin, clock, Editor, Export, EXPORT, Nle, Pick, plural, save } from './api'
import { attempt, Form, Modal, Range, Select, Text, toast, Toggle, useStored } from './ui'

type Placing = { at: string; mode: string; handles: number; format: string }
export const PLACING: Placing = { at: 'playhead', mode: 'empty', handles: 1, format: 'h264' }
const SPARE: [string, string][] = [['0', 'None'], ['1', '1 second'], ['2', '2 seconds'], ['5', '5 seconds']]
export const SHORT: Record<Nle, string> = { premiere: 'Premiere', resolve: 'Resolve', finalcut: 'Final Cut', avid: 'Avid', other: 'another application' }
export const FORMATS: Record<string, string> = { h264: 'H.264 (small files)', prores: 'ProRes (for grading)', dnxhr: 'DNxHR (for grading)' }

export function PlacingOptions({ o, set, to }: { o: Placing; set: (o: Placing) => void; to: Nle }) {
  const only = to === 'resolve'
  return <div className="pair">
    <Select label="Position" value={o.at} set={at => set({ ...o, at })} options={[['playhead', 'At the playhead'], ['end', 'At the end of the timeline'], ['bin', 'Import to project only']]} />
    <Select label="Existing clips" value={only ? 'empty' : o.mode} disabled={only || o.at === 'bin'} hint={only ? 'Resolve only allows scripts to use empty tracks' : undefined} set={mode => set({ ...o, mode })} options={[['empty', 'Preserve (place on an empty track)'], ['insert', 'Insert (ripple)'], ['overwrite', 'Overwrite']]} />
    <Select label="Handles (each side)" value={String(o.handles)} set={h => set({ ...o, handles: +h })} options={SPARE} />
    <Select label="Format" value={o.format} set={format => set({ ...o, format })} options={Object.entries(FORMATS)} /></div>
}

let sending = false
/** Onto the timeline, with the options last chosen. */
export async function sendQuick(picks: Pick[], e: Editor) {
  if (sending) return toast('The previous transfer is still in progress', true)
  const o: Placing = { ...PLACING, ...JSON.parse(localStorage.getItem('placing') ?? '{}') }
  if (e.to === 'resolve') o.mode = 'empty'
  sending = true
  toast(`Sending ${plural(picks.length, 'clip')} to ${e.short}`)
  try {
    await attempt(async () => {
      for (let i = 0; i < picks.length; i += 40) {
        const r = await api<{ placed: unknown[]; track?: string }>('POST', '/premiere/place', { picks: picks.slice(i, i + 40), ...o, editor: e.to })
        toast(r.placed.length ? `Placed ${plural(r.placed.length, 'clip')} on ${r.track}` : 'Added to the Kirinuki bin in your project')
      }
    })
  } finally { sending = false }
}

type Filing = { handles: number; format: string; originals: boolean }
type Made = { files: string[]; folder: string; opened: string; how: string }
/** Export a timeline file with its clips: written on this computer when Kirinuki runs here, otherwise downloaded as one zip file. */
async function makeFile(picks: Pick[], e: Editor, name: string, { originals, ...o }: Filing): Promise<Made | null> {
  const body = { picks, to: e.to, name, ...o }
  if (e.beside) return api<Made>('POST', '/editors/here', { ...body, originals })
  await fetchZip('/editors/zip', body, name)
  return null
}
async function fetchZip(url: string, body: unknown, name: string) {
  const r = await fetch('/api' + url, { method: 'POST', headers: { 'x-kirinuki': '1', 'content-type': 'application/json' }, body: JSON.stringify(body) })
  if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => null))?.detail ?? `Request failed (${r.status})`)
  save(await r.blob(), `${name}.zip`)
}

// ---- saving clips as files
const KINDS: [string, [string, string][]][] = [['Video', [['mp4', 'MP4 (H.264, most compatible)'], ['hevc', 'MP4 (HEVC, smaller)'], ['av1', 'MP4 (AV1, smallest, slow to encode)'], ['vp9', 'WebM (for web)'], ['mkv', 'MKV (stream copy, original quality)']]],
  ['Editing codecs', [['prores', 'ProRes 422 HQ'], ['dnxhr', 'DNxHR HQ']]], ['Animated image', [['gif', 'GIF'], ['webp', 'Animated WebP (smaller than GIF)']]], ['Audio only', [['mp3', 'MP3'], ['wav', 'WAV']]], ['Still frame', [['jpg', 'JPEG'], ['png', 'PNG']]]]
const SIZES: [string, string][] = [['0', 'Original'], ['2160', '4K'], ['1440', '1440p'], ['1080', '1080p'], ['720', '720p'], ['480', '480p'], ['360', '360p']]
export function ExportOptions({ x, set, mute }: { x: Export; set: (x: Export) => void; mute?: boolean }) {
  const f = x.format, up = (y: Partial<Export>) => set({ ...x, ...y }), moving = f === 'gif' || f === 'webp', film = !moving && !['mkv', 'mp3', 'wav', 'jpg', 'png'].includes(f), heard = !mute && (film || f === 'mp3' || f === 'wav')
  return <><label className="field wide"><span>Format</span><select value={f} onChange={e => up({ format: e.target.value })}>{KINDS.map(([g, l]) => <optgroup key={g} label={g}>{l.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</optgroup>)}</select>{f === 'mkv' && <small>Copied without re-encoding. The clip starts at the preceding keyframe, which may be a few seconds early.</small>}</label>
    {(film || moving || f === 'jpg' || f === 'png') && <Select label="Resolution" value={String(x.height)} set={s => up({ height: +s })} options={moving ? SIZES.slice(3) : SIZES} />}
    {film && !['prores', 'dnxhr'].includes(f) && <Range label="Quality" value={45 - x.quality} set={n => up({ quality: 45 - n })} min={5} max={33} step={1} />}
    {(film || moving) && <Select label="Frame rate" value={String(x.fps)} set={s => up({ fps: +s })} options={[['0', moving ? '12' : 'Original'], ...(moving ? ['8', '15', '24', '30'] : ['23.976', '24', '25', '29.97', '30', '50', '60']).map((n): [string, string] => [n, n])]} />}
    {film && !mute && <Toggle on={!x.silent} set={b => up({ silent: !b })}>Include audio</Toggle>}
    {heard && !(film && x.silent) && <Toggle on={x.loud} set={loud => up({ loud })}>Normalize loudness</Toggle>}</>
}

const PATTERN = '{n} {name} {start}'
const WORDS: [string, string][] = [['{n}', 'Number'], ['{name}', 'Title'], ['{folder}', 'Folder'], ['{start}', 'Start'], ['{end}', 'End'], ['{seconds}', 'Start in seconds'], ['{length}', 'Duration'], ['{note}', 'Note'], ['{search}', 'Search query'], ['{date}', 'Today'], ['{size}', 'Resolution']]
export function ExportButton({ picks, editor, name = '', search = '' }: { picks: Pick[]; editor: Editor | null; name?: string; search?: string }) {
  const [open, setOpen] = useState(false)
  return <><button disabled={!picks.length} onClick={() => setOpen(true)}>Download</button>{open && <ExportDialog {...{ picks, editor, search }} name={name || search} close={() => setOpen(false)} />}</>
}
function ExportDialog({ picks, editor, name, search, close }: { picks: Pick[]; editor: Editor | null; name: string; search: string; close: () => void }) {
  const [x, setX] = useStored<Export>('export', EXPORT), [o, setO] = useStored('export-many', { pattern: PATTERN, pad: 0, here: false }), [title, setTitle] = useState(name), here = !!editor?.beside && o.here
  const box = useRef<HTMLInputElement>(null), add = (w: string) => { const i = box.current?.selectionStart ?? o.pattern.length; setO({ ...o, pattern: o.pattern.slice(0, i) + w + o.pattern.slice(i) }) }
  const long = picks.reduce((s, p) => s + p.end - p.start + 2 * o.pad, 0)
  return <Modal wide title={`Download ${plural(picks.length, 'clip')}`} close={close}><Form button={here ? 'Save to folder' : 'Download as ZIP'} send={async () => {
    const { silent, ...how } = x, called = title.trim() || 'Kirinuki clips', body = { picks, how: { ...how, audio: silent ? -1 : null, pad: o.pad }, pattern: o.pattern, search, name: title.trim() }
    if (here) { const r = await api<{ folder: string; files: string[] }>('POST', '/exports/here', body); toast(`Saved ${plural(r.files.length, 'clip')} in ${r.folder}`) } else await fetchZip('/exports/zip', { ...body, name: called }, called)
    close()
  }}>
    <div className="export"><ExportOptions x={x} set={setX} /><Range label="Handles (each side)" value={o.pad} set={pad => setO({ ...o, pad })} min={0} max={10} step={0.5} show={n => `${n} s`} /></div>
    <label className="field"><span>File name template</span><input ref={box} required maxLength={200} value={o.pattern} onChange={e => setO({ ...o, pattern: e.target.value })} /></label>
    <div className="words" role="group" aria-label="Insert variable">{WORDS.map(([w, t]) => <button key={w} type="button" title={w} onClick={() => add(w)}>{t}</button>)}<button type="button" className="link" onClick={() => setO({ ...o, pattern: PATTERN })}>Reset</button></div>
    <div className="pair"><Text label={here ? 'Folder name' : 'ZIP file name'} placeholder={here ? 'Today’s date' : 'Kirinuki clips'} maxLength={80} value={title} set={setTitle} />
      {editor?.beside && <Select label="Destination" value={o.here ? 'here' : 'zip'} set={v => setO({ ...o, here: v === 'here' })} options={[['zip', 'ZIP file in my downloads folder'], ['here', 'Kirinuki folder in Videos']]} />}</div>
    <small>{clock(long)} in total. Encoding may take some time. To export a timeline with the clips, use Send to instead.</small></Form></Modal>
}

export function SendButton({ picks, editor, className = '', name = '' }: { picks: Pick[]; editor: Editor | null; className?: string; name?: string }) {
  const [open, setOpen] = useState(false)
  return editor && <><button className={className} disabled={!picks.length} onClick={() => setOpen(true)}>Send to {editor.short}</button>{open && <Send {...{ picks, name }} e={editor} close={() => setOpen(false)} />}</>
}

function Send({ picks, e, name, close }: { picks: Pick[]; e: Editor; name: string; close: () => void }) {
  const [o, set] = useStored('placing', PLACING), [f, setF] = useStored<Filing>('filing', { handles: 1, format: '', originals: false }), [title, setTitle] = useState(name)
  const [way, setWay] = useState('panel'), [made, setMade] = useState<Made | null>(null), p = e.programs[e.to], live = e.connected && way === 'panel'
  if (made) return <Modal title={made.opened ? `Opened in ${made.opened}` : 'Timeline ready'} close={close}><div className="stack"><p>{made.opened ? 'The new project is in your library.' : made.how}</p><ul className="table">{made.files.map(x => <li key={x}><span className="path">{x}</span></li>)}</ul></div></Modal>
  return <Modal title={`Send ${plural(picks.length, 'clip')}`} close={close}>
    <Form key={e.to + live} button={live ? `Place in ${e.short}` : e.beside ? 'Create timeline' : 'Download timeline and clips'} send={async () => {
      if (live) { close(); sendQuick(picks, e); return }
      const r = await makeFile(picks, e, title.trim() || 'Kirinuki selects', f)
      if (r) setMade(r); else { toast('Saved to your downloads folder. Import instructions are included in the ZIP file.'); close() }
    }}>
      <div className="pair"><Select label="Editing application" value={e.to} set={v => e.choose(v as Nle)} options={(Object.keys(e.programs) as Nle[]).map(k => [k, k === 'other' ? 'Other application' : e.programs[k]!.name])} />
        {e.connected && <Select label="Method" value={way} set={setWay} options={[['panel', 'Place on the open timeline'], ['file', 'Export a timeline file']]} />}</div>
      {live ? <><PlacingOptions o={o} set={set} to={e.to} /><small>These settings also apply to the quick send button on each result. To revert, use Undo in {e.short}.</small></> : <>
        {e.panel && !e.connected && <small>{e.short} is not connected, so a timeline file is created for import. <a href="#/settings/editor" onClick={close}>{e.linked ? 'View connection instructions' : 'Set up the connection'}</a> to place clips directly on the timeline.</small>}
        <Text label="Timeline name" placeholder="Kirinuki selects" maxLength={80} value={title} set={setTitle} />
        {e.beside && <Toggle on={f.originals} set={originals => setF({ ...f, originals })} hint="No files are copied. Requires that your editing application supports the source formats.">Reference the source files instead of exporting clips</Toggle>}
        {!(e.beside && f.originals) && <div className="pair"><Select label="Handles (each side)" value={String(f.handles)} set={h => setF({ ...f, handles: +h })} options={SPARE} />
          <Select label="Clip format" value={f.format} set={format => setF({ ...f, format })} options={[['', `Recommended for ${e.short}: ${FORMATS[p?.format ?? 'h264'].split(',')[0]}`], ...Object.entries(FORMATS)]} /></div>}
        <small>{p?.how}</small></>}</Form></Modal>
}

export function AddToBin({ picks, close, done }: { picks: Pick[]; close: () => void; done?: () => void }) {
  const [bins, setBins] = useState<Bin[] | null>(null), [name, setName] = useState('')
  useEffect(() => { api<Bin[]>('GET', '/bins').then(setBins, () => setBins([])) }, [])
  const add = async (id: number, called: string) => {
    const r = await api<{ added: number }>('POST', `/bins/${id}/clips`, { clips: picks.map(({ video_id, start, end, time }) => ({ video_id, start, end, time })) })
    toast(r.added ? `Added ${plural(r.added, 'clip')} to ${called}` : `Already in ${called}`, false, ['Open bin', `#/bins/${id}`]); close(); done?.()
  }
  return <Modal title={`Add ${plural(picks.length, 'clip')} to a bin`} close={close}>
    {bins && bins.length > 0 && <ul className="table pick">{bins.map(b => <li key={b.id}><button className="quiet" onClick={() => attempt(() => add(b.id, b.name))}><span className="name">{b.name}</span><small>{plural(b.clips, 'clip')}</small></button></li>)}</ul>}
    {bins && <Form className="inline" button="Create bin and add" send={async () => { const b = await api<{ id: number }>('POST', '/bins', { name }); await add(b.id, name) }}><Text label="New bin" required autoFocus={!bins.length} maxLength={80} placeholder="Opening montage" value={name} set={setName} /></Form>}
  </Modal>
}
