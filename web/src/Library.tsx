/* Looking after a library: what is in it, whether its files are still there, and taking the search data along. */
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, bytes, errorText, plural } from './api'
import { attempt, Confirm, Section, Select, toast, Toggle } from './ui'

type Group = { name: string; videos: number; seconds: number; bytes: number }
type Facts = { videos: number; seconds: number; bytes: number; missing: number; ready: number; looked: number; shots: number; pictures: number; index_bytes: number; faces: number; face_bytes: number; people: number
  lines: Record<string, { n: number; bytes: number }>; tags: { name: string; videos: number }[]; collections: Group[]; codecs: Group[]; sizes: Group[]; database_bytes?: number }
type Problem = { id: number; name: string; file: string; kind: 'missing' | 'folder' | 'changed' | 'damaged' | 'unread' }

const SAID: Record<string, string> = { subtitles: 'subtitles', speech: 'speech', screen: 'on-screen text' }
const CODEC: Record<string, string> = { h264: 'H.264', hevc: 'HEVC', av1: 'AV1', vp9: 'VP9', vp8: 'VP8', mpeg4: 'MPEG-4', mpeg2video: 'MPEG-2', prores: 'ProRes', dnxhd: 'DNxHR', photo: 'Photos' }
const hours = (s: number) => s < 60 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toLocaleString(undefined, { maximumFractionDigits: s < 36000 ? 1 : 0 })} h`
const WHAT: Record<Problem['kind'], [string, string]> = {
  missing: ['File not found', 'Index data is retained. Entries are restored automatically when the files reappear, even under a different path or name.'],
  folder: ['Folder unavailable', 'The drive or network folder that contains these files is not connected.'],
  changed: ['Modified since indexing', 'The files were edited or replaced, so their index data may be outdated.'],
  damaged: ['Unreadable', 'A test frame could not be decoded from these files.'], unread: ['Not indexed', 'These files are excluded from visual search.'] }

export function LibraryPage({ reload }: { reload: () => Promise<void> }) {
  const [s, setS] = useState<Facts | null>(null), [err, setErr] = useState('')
  const load = () => api<Facts>('GET', '/library/stats').then(setS, e => setErr(errorText(e)))
  useEffect(() => { load() }, [])
  if (!s) return <p className="empty">{err || 'Loading'}</p>
  return <><Contents s={s} /><Check done={async () => { await Promise.all([load(), reload()]) }} /><Archive videos={s.videos} done={async () => { await Promise.all([load(), reload()]) }} /></>
}

function Contents({ s }: { s: Facts }) {
  const [by, setBy] = useState<'collections' | 'codecs' | 'sizes'>('collections'), rows = s[by], most = Math.max(1, ...rows.map(r => r.seconds))
  const Row = ({ name, children }: { name: string; children: React.ReactNode }) => <div><dt>{name}</dt><dd>{children}</dd></div>
  return <Section title="Contents"><dl><Row name="Videos and photos">{s.videos.toLocaleString()}, {hours(s.seconds)}, {bytes(s.bytes)}{s.missing > 0 && `. ${plural(s.missing, 'file')} missing`}</Row>
    <Row name="Visually indexed">{s.ready.toLocaleString()} of {s.videos.toLocaleString()}, {plural(s.shots, 'shot')}, {plural(s.pictures, 'frame')} indexed</Row>
    <Row name="Dialogue and text">{Object.entries(s.lines).map(([k, l]) => `${l.n.toLocaleString()} lines of ${SAID[k] ?? k}`).join(', ') || 'None yet'}</Row>
    <Row name="People">{s.looked ? `${plural(s.people, 'person', 'people')}, ${plural(s.faces, 'face')} in ${plural(s.looked, 'video')}` : 'Not scanned'}</Row>
    {s.tags.length > 0 && <Row name="Tags">{s.tags.slice(0, 20).map(t => `${t.name} (${t.videos})`).join(', ')}</Row>}
    <Row name="Index data">{bytes(s.index_bytes + s.face_bytes)}{s.bytes > 0 && `, ${(100 * (s.index_bytes + s.face_bytes) / s.bytes).toLocaleString(undefined, { maximumFractionDigits: 2 })}% of total file size`}{s.database_bytes !== undefined && `. Total database size: ${bytes(s.database_bytes)}`}</Row></dl>
    {rows.length > 0 && <><Select label="Breakdown by" value={by} set={v => setBy(v as typeof by)} options={[['collections', 'Folder'], ['codecs', 'Format'], ['sizes', 'Resolution']]} />
      <table className="figures"><thead><tr><th scope="col">{by === 'collections' ? 'Folder' : by === 'codecs' ? 'Format' : 'Resolution'}</th><th scope="col">Files</th><th scope="col">Duration</th><th scope="col">Size</th><td /></tr></thead>
        <tbody>{rows.map(r => <tr key={r.name}><td>{by === 'codecs' ? CODEC[r.name] ?? r.name.toUpperCase() : r.name}</td><td>{r.videos.toLocaleString()}</td><td>{hours(r.seconds)}</td><td>{bytes(r.bytes)}</td><td><span className="meter"><i style={{ width: `${100 * r.seconds / most}%` }} /></span></td></tr>)}</tbody></table></>}</Section>
}

function Check({ done }: { done: () => Promise<void> }) {
  const [deep, setDeep] = useState(false), [busy, setBusy] = useState(false), [r, setR] = useState<{ checked: number; problems: Problem[] } | null>(null), [drop, setDrop] = useState<Problem[] | null>(null)
  const go = async () => { setBusy(true); await attempt(async () => { setR(await api('POST', '/library/verify', { deep })); await done() }); setBusy(false) }
  const again = (l: Problem[]) => attempt(async () => { const x = await api<{ queued: number }>('POST', '/library/repair', { ids: l.map(p => p.id) }); setR({ ...r!, problems: r!.problems.filter(p => !l.includes(p)) }); toast(`${plural(x.queued, 'file')} added to the queue`, false, ['Open queue', '#/queue']); await done() })
  return <Section title="File integrity" about="Verifies that all files are present and unmodified. No files are changed.">
    <Toggle on={deep} set={setDeep} hint="Slower: decodes a test frame from each file">Include decode test</Toggle>
    <button className="primary" disabled={busy} onClick={go}>{busy ? 'Verifying' : 'Verify files'}</button>
    {r && !r.problems.length && <p>All {plural(r.checked, 'file')} verified, no issues found.</p>}
    {r && (Object.keys(WHAT) as Problem['kind'][]).map(k => { const l = r.problems.filter(p => p.kind === k); return l.length > 0 && <div key={k} className="stack finding"><b>{WHAT[k][0]}: {l.length.toLocaleString()}</b><small>{WHAT[k][1]}</small>
      <ul className="files">{l.slice(0, 200).map(p => <li key={p.id}><span>{p.file}</span></li>)}{l.length > 200 && <li><span>and {(l.length - 200).toLocaleString()} more</span></li>}</ul>
      {k === 'missing' ? <button onClick={() => setDrop(l)}>Remove entries</button> : k === 'folder' ? <a href="#/settings/folders">Open folders</a> : k !== 'damaged' && <button onClick={() => again(l)}>Index {k === 'changed' ? 'again' : 'now'}</button>}</div> })}
    {drop && <Confirm title={`Remove ${plural(drop.length, 'missing file')} from the library?`} button="Remove" close={() => setDrop(null)} go={async () => { const x = await api<{ forgotten: number }>('POST', '/library/forget', { ids: drop.map(p => p.id) }); setR({ ...r!, problems: r!.problems.filter(p => !drop.includes(p)) }); toast(`Removed ${plural(x.forgotten, 'file')}`); await done() }}><p>Deletes their index data, tags and associated clips in your bins. A file that reappears later is treated as new.</p></Confirm>}</Section>
}

function Archive({ videos, done }: { videos: number; done: () => Promise<void> }) {
  const [pictures, setPictures] = useState(true), [part, setPart] = useState<number | null>(null), input = useRef<HTMLInputElement>(null)
  const make = () => attempt(async () => { const r = await api<{ id: string }>('POST', '/library/pack', { videos: [], pictures }); const a = document.createElement('a'); a.href = `/api/library/pack/${r.id}`; a.download = ''; a.click(); toast('Creating the archive. The download starts in your browser.') })
  const open = (f: File) => attempt(async () => {
    setPart(0)
    try {
      const r = await new Promise<{ videos: number; added: number; filled: number; unread: number; bins: number; failed: string[] }>((ok, bad) => {
        const x = new XMLHttpRequest(); x.open('POST', '/api/library/unpack'); x.setRequestHeader('x-kirinuki', '1'); x.upload.onprogress = e => setPart(e.loaded / e.total)
        x.onload = () => { let d: any = null; try { d = JSON.parse(x.responseText) } catch { /* keep */ } if (x.status < 300) ok(d); else bad(new ApiError(x.status, d?.detail ?? `Request failed (${x.status})`)) }
        x.onerror = () => bad(new Error('Cannot connect to the Kirinuki server')); x.send(f)
      })
      toast(`${plural(r.videos, 'file')} in the archive: ${r.added} new, ${r.filled} completed${r.bins ? `, ${plural(r.bins, 'bin')}` : ''}${r.unread ? `. ${r.unread} were indexed with a different search model and will be reindexed when their files are available` : ''}${r.failed.length ? `. ${r.failed.length} could not be read` : ''}`, r.failed.length > 0)
      await done()
    } finally { setPart(null) }
  })
  return <Section title="Export and import" about="An archive contains the search index, face data, tags and bins, but not the videos. Import it into another Kirinuki installation to search immediately. Files are matched automatically when you upload them or link their folder there.">
    <Toggle on={pictures} set={setPictures} hint="Allows results to be previewed before the files are available. Increases archive size.">Include shot thumbnails</Toggle>
    <div className="tools"><button className="primary" disabled={!videos} onClick={make}>Export archive</button><button disabled={part !== null} onClick={() => input.current!.click()}>{part === null ? 'Import archive' : part < 1 ? `Uploading, ${Math.round(part * 100)}%` : 'Importing'}</button></div>
    <input ref={input} hidden type="file" accept=".kirinuki" onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) open(f) }} /></Section>
}
