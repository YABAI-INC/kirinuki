/* What can be done with videos in the file tree: adding them, seeing and changing their details, processing them again. */
import { ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { api, bytes, clock, errorText, IndexOpts, Me, plural, thumb, tidy, Track, Video, when } from './api'
import { Icon } from './icons'
import { IndexOptions, MODERN, packing } from './IndexOptions'
import { attempt, Form, Modal, Text, Thumb, toast, Toggle } from './ui'

const KIND: Record<string, string> = { visual: 'Visuals', subtitles: 'Subtitles', speech: 'Speech', people: 'People', screen: 'On-screen text', compress: 'Compression' }
export const PHOTO = /\.(jpe?g|png|webp|bmp|tiff?|avif|hei[cf])$/i
/** Everything that can be added */
export const VIDEO = new RegExp(String.raw`\.(mkv|mp4|m4v|mov|webm|avi|ts|m2ts|mts|wmv|flv|mpe?g|ogv|3gp|mxf)$|` + PHOTO.source, 'i')
/** A file to upload, and the folder it was in below the one that was chosen. */
export type Up = { file: File; dir: string }
type Stream = Track & { profile: string; forced: boolean; bitrate: number; width?: number; height?: number; pix_fmt?: string; fps?: number; hdr?: boolean; channels?: number; layout?: string; rate?: number; kind?: string }
export type Details = { id: number; title: string; file: string; size: number; modified: number; added: number; container: string; duration: number; bitrate: number; direct: boolean; shots: number
  video: Stream[]; audio: Stream[]; subs: Stream[]; chapters: { start: number; title: string }[]; photo?: { taken: string; camera: string; lens: string; exposure: string }; lines: { source: string; lang: string; lines: number }[] }

export const listed = (l: Iterable<File>): Up[] => [...l].map(file => ({ file, dir: file.webkitRelativePath.split('/').slice(0, -1).join('/') }))
/** Files and whole folders dropped from the desktop. */
export async function dropped(d: DataTransfer): Promise<Up[]> {
  const tops = [...d.items].map(i => i.webkitGetAsEntry?.()).filter((e): e is FileSystemEntry => !!e), files = [...d.files], out: Up[] = []  // both have to be read before waiting for anything
  if (!tops.length) return listed(files)
  const go = async (e: FileSystemEntry, dir: string): Promise<void> => {
    if (e.isFile) { if (VIDEO.test(e.name)) out.push({ dir, file: await new Promise<File>((ok, bad) => (e as FileSystemFileEntry).file(ok, bad)) }); return }
    const r = (e as FileSystemDirectoryEntry).createReader()
    for (;;) { const some = await new Promise<FileSystemEntry[]>((ok, bad) => r.readEntries(ok, bad)); if (!some.length) return; for (const x of some) await go(x, dir ? `${dir}/${e.name}` : e.name) }
  }
  for (const t of tops) await go(t, '')
  return out
}
const usual = (me: Me): IndexOpts => ({ ...me.defaults, compress: me.compress_uploads })
const mine = (me: Me) => ({ compress: me.may_compress, encode: me.may_encode })
/** What was chosen last time. Compression is remembered apart, and only counts for those who may choose it. */
export const uploadOptions = (me: Me): IndexOpts => { const read = (k: string) => JSON.parse(localStorage.getItem(k) ?? '{}'), o = { ...usual(me), ...read('upload-opts'), ...packing(usual(me)) }, c = read('upload-compress')
  if (me.may_compress) { o.compress = c.compress ?? o.compress; o.compress_modern = c.compress_modern ?? o.compress_modern }
  if (me.may_encode) { o.compress_quality = c.compress_quality ?? o.compress_quality; o.compress_speed = c.compress_speed ?? o.compress_speed }
  return o }

export const Altered = ({ modern }: { modern: boolean }) => <><p><b>Uploaded files are re-encoded to save space.</b> After indexing, each video is compressed (HEVC video, and Opus in place of lossless audio) if this saves at least 15%. The quality loss is minimal, but the result is not identical to the source, and <b>the original is not retained</b>.{!modern && ' Videos that are already HEVC or AV1 are not changed.'}</p>
  <p>Keep a separate copy of any file you need in its original form. To use files without modification, link their network folder instead of uploading them.</p></>
/** Shown once, before the first files that were dropped in without opening the upload window. */
export function AlteredDialog({ modern, close, go }: { modern: boolean; close: () => void; go: () => Promise<unknown> }) {
  return <Modal title="Before uploading" close={close}><Form button="Accept and upload" send={async () => { await api('POST', '/me/agree', { to: 'altered' }); close(); go() }}><Altered modern={modern} /></Form></Modal>
}

export function UploadDialog({ me, into, own, close, go }: { me: Me; into: string; own: boolean; close: () => void; go: (files: Up[], sub: string, o: IndexOpts) => void }) {
  const [o, setO] = useState<IndexOpts>(() => uploadOptions(me)), [files, setFiles] = useState<Up[]>([]), [sub, setSub] = useState(''), [over, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null), folder = useRef<HTMLInputElement>(null)
  const add = (l: Up[]) => { const good = l.filter(x => VIDEO.test(x.file.name)); if (!good.length) return toast('No supported video or photo files selected', true); setFiles(f => [...f, ...good.filter(x => !f.some(y => y.dir === x.dir && y.file.name === x.file.name && y.file.size === x.file.size))]) }
  const start = () => { localStorage.setItem('upload-opts', JSON.stringify(o)); if (own && (me.may_compress || me.may_encode)) localStorage.setItem('upload-compress', JSON.stringify(packing(o))); if (own && o.compress && !me.told) api('POST', '/me/agree', { to: 'altered' }).catch(() => {}); close(); go(files, sub, own ? o : { ...o, compress: false }) }
  return <Modal title={`Upload to ${into}`} close={close} wide>
    <div className={'drop' + (over ? ' over' : '')} onDragOver={e => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={e => { e.preventDefault(); setOver(false); dropped(e.dataTransfer).then(add, x => toast(errorText(x), true)) }}>
      <p>Drop videos, photos or folders here</p><span><button onClick={() => input.current!.click()}>Select files</button> <button onClick={() => folder.current!.click()}>Select folder</button></span>
      <input ref={input} hidden type="file" multiple accept="video/*,image/*,.mkv,.ts,.m2ts,.mts,.mxf,.heic,.heif" onChange={e => { add(listed(e.target.files ?? [])); e.target.value = '' }} />
      <input ref={r => { folder.current = r; r?.setAttribute('webkitdirectory', '') }} hidden type="file" multiple onChange={e => { add(listed(e.target.files ?? [])); e.target.value = '' }} /></div>
    {files.length > 0 && <><ul className="files">{files.map(f => <li key={f.dir + '/' + f.file.name + f.file.size}><span>{f.dir && `${f.dir}/`}{f.file.name}</span><small>{bytes(f.file.size)}</small><button className="link" onClick={() => setFiles(files.filter(x => x !== f))}>Remove</button></li>)}</ul></>}
    {own ? o.compress && <div className="notice"><Altered modern={o.compress_modern} /></div> : <p className="notice">Files are saved to the linked folder without modification.</p>}
    <Text label="Destination folder" value={sub} set={setSub} placeholder="Optional, for example a project or series name" maxLength={200} />
    <IndexOptions o={o} set={setO} compress={own && mine(me)} />
    <div className="actions"><span>{files.length > 0 && `${plural(files.length, 'file')}, ${bytes(files.reduce((s, f) => s + f.file.size, 0))}`}</span><button onClick={() => setO(usual(me))}>Reset to defaults</button><button className="primary" disabled={!files.length} onClick={start}>Upload</button></div></Modal>
}

/** The audio tracks that these videos have. With several videos, a track is named only where the name is the same in all that have it. */
function audioTracks(videos: Video[]): [string, string][] {
  const heard = videos.filter(v => v.audio.length), most = Math.max(0, ...heard.map(v => v.audio.length))
  if (!most) return [['', 'No audio']]
  const same = (l: string[]) => new Set(l).size === 1 ? l[0] : '', usual = same(heard.map(v => trackName(v.audio.find(t => t.default) ?? v.audio[0])))
  return [['', usual ? `Default track (${usual})` : 'Default track'], ...Array.from({ length: most }, (_, i): [string, string] => {
    const have = heard.filter(v => v.audio[i]), name = same(have.map(v => trackName(v.audio[i])))
    return [String(i), [name === `Track ${i + 1}` ? name : `${i + 1}: ${name || 'names differ'}`, have.length < heard.length && `not in all videos (${have.length} of ${heard.length})`].filter(Boolean).join(', ')]
  })]
}

export function Reprocess({ me, videos, close, done }: { me: Me; videos: Video[]; close: () => void; done: () => Promise<unknown> }) {
  const [o, setO] = useState<IndexOpts>({ ...me.defaults, speech: 'off', subtitles: false, people: 'off', screen: false, compress: false }), [sure, setSure] = useState(false), [err, setErr] = useState(''), may = me.admin || me.may_compress && videos.every(v => !v.folder_id), modern = videos.filter(v => MODERN.includes(v.codec)).length, tracks = useMemo(() => audioTracks(videos), [videos])
  const kinds = [o.visual && 'visual', o.subtitles && 'subtitles', o.speech !== 'off' && 'speech', o.people !== 'off' && 'people', o.screen && 'screen', o.compress && 'compress'].filter(Boolean) as string[]
  const go = async () => { try { await api('POST', '/reindex', { videos: videos.map(v => v.id), kinds, opts: o }); close(); toast('Added to the queue', false, ['Open queue', '#/queue']); await done() } catch (e) { setErr(errorText(e)) } }
  return <Modal title={`Reindex ${videos.length === 1 ? tidy(videos[0].name) : plural(videos.length, 'video')}`} close={close} wide><IndexOptions o={o} set={setO} compress={{ compress: may, encode: me.may_encode }} tracks={tracks} />
    {o.compress && !o.compress_modern && modern > 0 && <p className="notice">{modern === videos.length ? 'All selected videos are' : `${plural(modern, 'video')} of ${videos.length} are`} already HEVC or AV1 and will not be compressed. Turn on “Include HEVC and AV1 videos” to compress them anyway.</p>}
    {o.compress && <Toggle on={sure} set={setSure}>I understand that compressed files replace the originals</Toggle>}{err && <p className="error">{err}</p>}
    <div className="actions"><button onClick={close}>Cancel</button><button className="primary" disabled={!kinds.length || (o.compress && !sure)} onClick={go}>Add to queue</button></div></Modal>
}

/** Words of one's own on videos. With several videos, a tag that only some of them have can be given to the rest. */
export function Tags({ videos, done }: { videos: Video[]; done: () => Promise<unknown> }) {
  const [name, setName] = useState(''), count = new Map<string, number>()
  for (const v of videos) for (const t of v.tags) count.set(t, (count.get(t) ?? 0) + 1)
  const send = async (add: string[], remove: string[]) => { await api('POST', '/videos/tags', { videos: videos.map(v => v.id), add, remove }); await done() }
  return <div className="stack">{count.size > 0 && <ul className="chips">{[...count].map(([t, n]) => <li key={t}>{n < videos.length ? <button className="link" title="Apply to all selected videos" onClick={() => attempt(() => send([t], []))}>{t} ({n})</button> : <span>{t}</span>}<button className="quiet" aria-label={`Remove the tag ${t}`} title="Remove" onClick={() => attempt(() => send([], [t]))}><Icon name="close" /></button></li>)}</ul>}
    <Form className="inline level" button="Add tag" send={async () => { await send(name.split(','), []); setName('') }}><Text label="Tags" required maxLength={300} placeholder="interview, day 2" value={name} set={setName} hint="Separate multiple tags with commas. Tags can be used as a filter in the search options." /></Form></div>
}

export function Status({ v }: { v: Video }) {
  return <ul className="status">{Object.keys(KIND).map(k => {
    const j = v.jobs[k], have = k === 'visual' ? v.visual : k === 'subtitles' ? v.subtitles : k === 'speech' ? v.speech : k === 'people' ? v.people : k === 'screen' ? v.screen : 0
    const s = j && j.status !== 'done' ? j.status : have || k === 'compress' && j ? 'done' : ''
    return s ? <li key={k} className={s} title={j?.message}>{KIND[k]}{s === 'running' ? ` ${Math.round(j.progress * 100)}%` : s === 'queued' ? ' queued' : s === 'error' ? ' failed' : s === 'cancelled' ? ' cancelled' : ''}</li> : null
  })}</ul>
}

const names = (() => { try { return new Intl.DisplayNames(['en'], { type: 'language' }) } catch { return null } })()
const OLD: Record<string, string> = { ger: 'de', fre: 'fr', chi: 'zh', cze: 'cs', dut: 'nl', gre: 'el', per: 'fa', rum: 'ro', slo: 'sk' }  // older three-letter codes the browser does not know
export const language = (c: string) => { if (!c || c === 'und') return ''; try { return names?.of(OLD[c] ?? c) ?? c } catch { return c } }
export const trackName = (t: Pick<Stream, 'index' | 'lang' | 'title'>) => [language(t.lang), t.title].filter(Boolean).join(', ') || `Track ${t.index + 1}`
const rate = (n: number) => !n ? '' : n > 1e6 ? `${(n / 1e6).toFixed(1)} Mbit/s` : `${Math.round(n / 1e3)} kbit/s`
const facts = (t: Stream) => [t.codec.toUpperCase().replace(/_/g, ' '), t.width && `${t.width} × ${t.height}`, t.fps && `${t.fps} fps`, t.pix_fmt?.includes('10') && '10-bit', t.hdr && 'HDR', t.channels && (t.layout || `${t.channels} channels`), t.rate && `${t.rate / 1000} kHz`, rate(t.bitrate), t.forced && 'forced'].filter(Boolean).join(', ')

export function DetailsDialog({ v, where, close, done, watch, download, again }: { v: Video; where: string; close: () => void; done: () => Promise<unknown>; watch: () => void; download: () => void; again: () => void }) {
  const [d, setD] = useState<Details | null>(null), [err, setErr] = useState(''), [title, setTitle] = useState(v.name)
  useEffect(() => { api<Details>('GET', `/videos/${v.id}/details`).then(setD, e => setErr(errorText(e))) }, [v.id, v.size])
  const Row = ({ name, children }: { name: string; children: ReactNode }) => children ? <div><dt>{name}</dt><dd>{children}</dd></div> : null
  const group = (name: string, l: Stream[]) => l.length > 0 && <Row name={l.length === 1 ? name : `${name} (${l.length})`}>{l.map(t => <span className="stream" key={t.index}>{name !== 'Video' && trackName(t)}<small>{facts(t)}</small></span>)}</Row>
  return <Modal title={tidy(v.name)} close={close} wide><div className="about-video"><button className="shot" onClick={watch} aria-label="Watch"><Thumb src={thumb(v.id, v.duration * 0.3)} /></button>
    <div><Form className="inline level" button="Save title" send={async () => { await api('PATCH', `/videos/${v.id}`, { name: title, collection: null }); await done(); toast('Title saved') }}><Text label="Title" required maxLength={300} value={title} set={setTitle} hint="Displayed in search results. The file name is not changed." /></Form>
      <Status v={v} /><Tags videos={[v]} done={done} /></div></div>
    {!!v.missing && <p className="error">The file was not found at its last known location. Its index data is retained and becomes available again when the file reappears.</p>}{err && !v.missing && <p className="error">{err}</p>}
    <dl><Row name="File">{v.file}</Row><Row name="Folder">{where}</Row><Row name="Size">{bytes(v.size)}{d && d.bitrate > 0 && `, ${rate(d.bitrate)}`}</Row>{v.codec !== 'photo' && <Row name="Duration">{clock(v.duration)}</Row>}
      {d?.photo && <><Row name="Taken">{d.photo.taken}</Row><Row name="Camera">{[d.photo.camera, d.photo.lens].filter(Boolean).join(', ')}</Row><Row name="Exposure">{d.photo.exposure}</Row></>}{d && <><Row name={d.photo ? 'Format' : 'Container'}>{d.container}</Row>{group('Video', d.video)}{group('Audio', d.audio)}{group('Subtitles', d.subs)}
        <Row name="Chapters">{d.chapters.length > 0 && d.chapters.map(c => `${clock(c.start)} ${c.title}`).join(', ')}</Row>
        <Row name="Index data">{[d.shots > 0 && plural(d.shots, 'shot'), ...d.lines.map(l => `${l.lines.toLocaleString()} lines of ${{ speech: 'speech', screen: 'on-screen text' }[l.source] ?? 'subtitles'}${language(l.lang) && ` in ${language(l.lang)}`}`)].filter(Boolean).join(', ') || 'None yet'}</Row>
        <Row name="Added">{when(d.added)}</Row><Row name="File changed">{when(d.modified)}</Row></>}</dl>
    <div className="actions"><button onClick={again}>Reindex</button><button onClick={download}>Download</button><button className="primary" onClick={watch}>Watch</button></div></Modal>
}

/** One file as it is, several as a zip file that keeps their folders. The browser fetches it, so large files are no problem. */
export const download = (videos: Video[]) => attempt(async () => {
  const r = await api<{ id: string; videos: number; missing: number; bytes: number }>('POST', '/downloads', { videos: videos.map(v => v.id) })
  const a = document.createElement('a'); a.href = videos.length === 1 ? `/api/videos/${videos[0].id}/file?download=true` : `/api/downloads/${r.id}`; a.download = ''; a.click()
  toast(`Downloading ${plural(r.videos, 'video')}, ${bytes(r.bytes)}${r.missing ? `. ${r.missing} unavailable` : ''}`, r.missing > 0)
})
