/* What can be done with videos in the file tree: adding them, seeing and changing their details, processing them again. */
import { ReactNode, useEffect, useRef, useState } from 'react'
import { api, bytes, clock, errorText, IndexOpts, Me, plural, thumb, tidy, Track, Video, when } from './api'
import { Icon } from './icons'
import { IndexOptions } from './IndexOptions'
import { attempt, Form, Modal, Text, Thumb, toast, Toggle } from './ui'

const KIND: Record<string, string> = { visual: 'Visuals', subtitles: 'Subtitles', speech: 'Speech', people: 'People', screen: 'Text on screen', compress: 'Compression' }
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
export const uploadOptions = (me: Me): IndexOpts => ({ ...me.defaults, ...JSON.parse(localStorage.getItem('upload-opts') ?? '{}') })

export const Altered = () => <><p><b>Your files will be altered to save space.</b> After it is indexed, each video is made smaller (HEVC picture, and Opus in place of lossless sound) if that saves at least 15%. It looks and sounds almost the same, but it is not identical, and <b>the original is not kept</b>.</p>
  <p>Keep your own copy of anything you need untouched. To leave files exactly as they are, link the network folder they are in instead: Kirinuki then works with them where they are.</p></>
/** Shown once, before the first files that were dropped in without opening the upload window. */
export function AlteredDialog({ close, go }: { close: () => void; go: () => Promise<unknown> }) {
  return <Modal title="Before you upload" close={close}><Form button="I understand, upload" send={async () => { await api('POST', '/me/agree', { to: 'altered' }); close(); go() }}><Altered /></Form></Modal>
}

export function UploadDialog({ me, into, own, close, go }: { me: Me; into: string; own: boolean; close: () => void; go: (files: Up[], sub: string, o: IndexOpts) => void }) {
  const [o, setO] = useState<IndexOpts>(() => uploadOptions(me)), [files, setFiles] = useState<Up[]>([]), [sub, setSub] = useState(''), [over, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null), folder = useRef<HTMLInputElement>(null)
  const add = (l: Up[]) => { const good = l.filter(x => VIDEO.test(x.file.name)); if (!good.length) return toast('None of those are videos or photos', true); setFiles(f => [...f, ...good.filter(x => !f.some(y => y.dir === x.dir && y.file.name === x.file.name && y.file.size === x.file.size))]) }
  const start = () => { localStorage.setItem('upload-opts', JSON.stringify(o)); if (own && me.compress_uploads && !me.told) api('POST', '/me/agree', { to: 'altered' }).catch(() => {}); close(); go(files, sub, o) }
  return <Modal title={`Upload to ${into}`} close={close} wide>
    <div className={'drop' + (over ? ' over' : '')} onDragOver={e => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={e => { e.preventDefault(); setOver(false); dropped(e.dataTransfer).then(add, x => toast(errorText(x), true)) }}>
      <p>Drop videos, photos or whole folders here</p><span><button onClick={() => input.current!.click()}>Choose files</button> <button onClick={() => folder.current!.click()}>Choose a folder</button></span>
      <input ref={input} hidden type="file" multiple accept="video/*,image/*,.mkv,.ts,.m2ts,.mts,.mxf,.heic,.heif" onChange={e => { add(listed(e.target.files ?? [])); e.target.value = '' }} />
      <input ref={r => { folder.current = r; r?.setAttribute('webkitdirectory', '') }} hidden type="file" multiple onChange={e => { add(listed(e.target.files ?? [])); e.target.value = '' }} /></div>
    {files.length > 0 && <><ul className="files">{files.map(f => <li key={f.dir + '/' + f.file.name + f.file.size}><span>{f.dir && `${f.dir}/`}{f.file.name}</span><small>{bytes(f.file.size)}</small><button className="link" onClick={() => setFiles(files.filter(x => x !== f))}>Remove</button></li>)}</ul></>}
    {own ? me.compress_uploads && <div className="notice"><Altered /></div> : <p className="notice">These go straight into the linked folder and stay exactly as they are.</p>}
    <Text label="New folder for them" value={sub} set={setSub} placeholder="Optional, such as a project or show name" maxLength={200} />
    <IndexOptions o={o} set={setO} />
    <div className="actions"><span>{files.length > 0 && `${plural(files.length, 'file')}, ${bytes(files.reduce((s, f) => s + f.file.size, 0))}`}</span><button onClick={() => setO(me.defaults)}>Reset options</button><button className="primary" disabled={!files.length} onClick={start}>Upload</button></div></Modal>
}

export function Reprocess({ me, videos, close, done }: { me: Me; videos: Video[]; close: () => void; done: () => Promise<unknown> }) {
  const [o, setO] = useState<IndexOpts>({ ...me.defaults, speech: 'off', subtitles: false, people: 'off', screen: false, compress: false }), [sure, setSure] = useState(false), [err, setErr] = useState(''), linked = me.admin && videos.every(v => v.folder_id)
  const kinds = [o.visual && 'visual', o.subtitles && 'subtitles', o.speech !== 'off' && 'speech', o.people !== 'off' && 'people', o.screen && 'screen', o.compress && 'compress'].filter(Boolean) as string[]
  const go = async () => { try { await api('POST', '/reindex', { videos: videos.map(v => v.id), kinds, opts: o }); close(); toast('Added to the queue', false, ['Open queue', '#/queue']); await done() } catch (e) { setErr(errorText(e)) } }
  return <Modal title={`Process ${videos.length === 1 ? tidy(videos[0].name) : plural(videos.length, 'video')} again`} close={close} wide><IndexOptions o={o} set={setO} compress={linked} />
    {o.compress && <Toggle on={sure} set={setSure}>I understand compressed files replace the originals</Toggle>}{err && <p className="error">{err}</p>}
    <div className="actions"><button onClick={close}>Cancel</button><button className="primary" disabled={!kinds.length || (o.compress && !sure)} onClick={go}>Add to queue</button></div></Modal>
}

/** Words of one's own on videos. With several videos, a tag that only some of them have can be given to the rest. */
export function Tags({ videos, done }: { videos: Video[]; done: () => Promise<unknown> }) {
  const [name, setName] = useState(''), count = new Map<string, number>()
  for (const v of videos) for (const t of v.tags) count.set(t, (count.get(t) ?? 0) + 1)
  const send = async (add: string[], remove: string[]) => { await api('POST', '/videos/tags', { videos: videos.map(v => v.id), add, remove }); await done() }
  return <div className="stack">{count.size > 0 && <ul className="chips">{[...count].map(([t, n]) => <li key={t}>{n < videos.length ? <button className="link" title="Give it to all of them" onClick={() => attempt(() => send([t], []))}>{t} ({n})</button> : <span>{t}</span>}<button className="quiet" aria-label={`Remove the tag ${t}`} title="Remove" onClick={() => attempt(() => send([], [t]))}><Icon name="close" /></button></li>)}</ul>}
    <Form className="inline" button="Add tag" send={async () => { await send(name.split(','), []); setName('') }}><Text label="Tags" required maxLength={300} placeholder="interview, day 2" value={name} set={setName} hint="Narrow a search to them under Options. Separate several with commas." /></Form></div>
}

export function Status({ v }: { v: Video }) {
  return <ul className="status">{Object.keys(KIND).map(k => {
    const j = v.jobs[k], have = k === 'visual' ? v.visual : k === 'subtitles' ? v.subtitles : k === 'speech' ? v.speech : k === 'people' ? v.people : k === 'screen' ? v.screen : 0
    const s = j && j.status !== 'done' ? j.status : have || k === 'compress' && j ? 'done' : ''
    return s ? <li key={k} className={s} title={j?.message}>{KIND[k]}{s === 'running' ? ` ${Math.round(j.progress * 100)}%` : s === 'queued' ? ' waiting' : s === 'error' ? ' failed' : s === 'cancelled' ? ' stopped' : ''}</li> : null
  })}</ul>
}

const names = (() => { try { return new Intl.DisplayNames(['en'], { type: 'language' }) } catch { return null } })()
const OLD: Record<string, string> = { ger: 'de', fre: 'fr', chi: 'zh', cze: 'cs', dut: 'nl', gre: 'el', per: 'fa', rum: 'ro', slo: 'sk' }  // older three-letter codes the browser does not know
export const language = (c: string) => { if (!c || c === 'und') return ''; try { return names?.of(OLD[c] ?? c) ?? c } catch { return c } }
export const trackName = (t: Stream) => [language(t.lang), t.title].filter(Boolean).join(', ') || `Track ${t.index + 1}`
const rate = (n: number) => !n ? '' : n > 1e6 ? `${(n / 1e6).toFixed(1)} Mbit/s` : `${Math.round(n / 1e3)} kbit/s`
const facts = (t: Stream) => [t.codec.toUpperCase().replace(/_/g, ' '), t.width && `${t.width} × ${t.height}`, t.fps && `${t.fps} fps`, t.pix_fmt?.includes('10') && '10-bit', t.hdr && 'HDR', t.channels && (t.layout || `${t.channels} channels`), t.rate && `${t.rate / 1000} kHz`, rate(t.bitrate), t.forced && 'forced'].filter(Boolean).join(', ')

export function DetailsDialog({ v, where, close, done, watch, download, again }: { v: Video; where: string; close: () => void; done: () => Promise<unknown>; watch: () => void; download: () => void; again: () => void }) {
  const [d, setD] = useState<Details | null>(null), [err, setErr] = useState(''), [title, setTitle] = useState(v.name)
  useEffect(() => { api<Details>('GET', `/videos/${v.id}/details`).then(setD, e => setErr(errorText(e))) }, [v.id, v.size])
  const Row = ({ name, children }: { name: string; children: ReactNode }) => children ? <div><dt>{name}</dt><dd>{children}</dd></div> : null
  const group = (name: string, l: Stream[]) => l.length > 0 && <Row name={l.length === 1 ? name : `${name} (${l.length})`}>{l.map(t => <span className="stream" key={t.index}>{name !== 'Picture' && trackName(t)}<small>{facts(t)}</small></span>)}</Row>
  return <Modal title={tidy(v.name)} close={close} wide><div className="about-video"><button className="shot" onClick={watch} aria-label="Watch"><Thumb src={thumb(v.id, v.duration * 0.3)} /></button>
    <div><Form className="inline" button="Save title" send={async () => { await api('PATCH', `/videos/${v.id}`, { name: title, collection: null }); await done(); toast('Title saved') }}><Text label="Title" required maxLength={300} value={title} set={setTitle} hint="Shown in search results. The file keeps its own name." /></Form>
      <Status v={v} /><Tags videos={[v]} done={done} /></div></div>
    {!!v.missing && <p className="error">The file is not where it was. Everything known about it is kept: it comes back when the file does.</p>}{err && !v.missing && <p className="error">{err}</p>}
    <dl><Row name="File">{v.file}</Row><Row name="Folder">{where}</Row><Row name="Size">{bytes(v.size)}{d && d.bitrate > 0 && `, ${rate(d.bitrate)}`}</Row>{v.codec !== 'photo' && <Row name="Length">{clock(v.duration)}</Row>}
      {d?.photo && <><Row name="Taken">{d.photo.taken}</Row><Row name="Camera">{[d.photo.camera, d.photo.lens].filter(Boolean).join(', ')}</Row><Row name="Exposure">{d.photo.exposure}</Row></>}{d && <><Row name={d.photo ? 'Format' : 'Container'}>{d.container}</Row>{group('Picture', d.video)}{group('Sound', d.audio)}{group('Subtitles', d.subs)}
        <Row name="Chapters">{d.chapters.length > 0 && d.chapters.map(c => `${clock(c.start)} ${c.title}`).join(', ')}</Row>
        <Row name="Search data">{[d.shots > 0 && plural(d.shots, 'shot'), ...d.lines.map(l => `${l.lines.toLocaleString()} lines of ${{ speech: 'speech', screen: 'text on screen' }[l.source] ?? 'subtitles'}${language(l.lang) && ` in ${language(l.lang)}`}`)].filter(Boolean).join(', ') || 'None yet'}</Row>
        <Row name="Added">{when(d.added)}</Row><Row name="File changed">{when(d.modified)}</Row></>}</dl>
    <div className="actions"><button onClick={again}>Process again</button><button onClick={download}>Download</button><button className="primary" onClick={watch}>Watch</button></div></Modal>
}

/** One file as it is, several as a zip file that keeps their folders. The browser fetches it, so large files are no problem. */
export const download = (videos: Video[]) => attempt(async () => {
  const r = await api<{ id: string; videos: number; missing: number; bytes: number }>('POST', '/downloads', { videos: videos.map(v => v.id) })
  const a = document.createElement('a'); a.href = videos.length === 1 ? `/api/videos/${videos[0].id}/file?download=true` : `/api/downloads/${r.id}`; a.download = ''; a.click()
  toast(`Downloading ${plural(r.videos, 'video')}, ${bytes(r.bytes)}${r.missing ? `. ${r.missing} could not be reached` : ''}`, r.missing > 0)
})
