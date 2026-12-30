export type Track = { index: number; codec: string; lang: string; title: string; default: boolean }
export type Job = { id: number; video_id: number; kind: string; status: string; progress: number; message: string; seconds: number | null; name?: string; left?: number | null; ends?: number | null }
export type Video = { id: number; name: string; collection: string; duration: number; size: number; width: number; height: number; codec: string
  added: number; folder_id: number | null; file: string; missing: number; visual: number; subtitles: number; speech: number; screen: number; people: number; tags: string[]; jobs: Record<string, Job>; audio: Track[]; subs: Track[] }
export type Line = { text: string; source: string; start: number; lang: string; end?: number }
export type Hit = { video_id: number; name: string; collection: string; start: number; end: number; time: number; duration: number
  photo: boolean; match: number | null; visual: number | null; lines: Line[]; people?: Seen[] }
export type Seen = { id: number; name: string; face: number }
export type Person = Seen & { kind: 'real' | 'drawn'; hidden: number; faces: number; videos: number; folder: number | null; place: number | null }
export type IndexOpts = { visual: boolean; subtitles: boolean; speech: string; every: number; sensitivity: number; dedupe: boolean; sub_langs: string[]
  people: string; screen: boolean; speech_model: string; speech_task: string; speech_lang: string; audio_track: number | null; compress: boolean; compress_modern: boolean; compress_quality: number; compress_speed: string; photos: boolean }
export type Stats = { videos: number; seconds: number; bytes: number; indexed: number; index_bytes: number; shots: number; lines: number }
export type Me = { local: boolean; id: number; name: string; admin: boolean; email: string | null; email_ok: boolean; waiting: boolean; mail: boolean; created: number; used: number; quota: number | null
  defaults: IndexOpts; compress_uploads: boolean; may_compress: boolean; may_encode: boolean; told: boolean; agreed: boolean; stats: Stats }
export type Hello = { local: boolean; need_email: boolean; version: string; setup: boolean; signup: 'open' | 'invite' | 'off'; mail: boolean; quota_gb: number
  compress_uploads: boolean; user_compress: boolean; compress_modern: boolean; bucket: boolean; terms: string; operator: string; contact: string; country: string; keep_backups: number; backups: boolean }
export type Nle = 'premiere' | 'resolve' | 'finalcut' | 'avid' | 'other'
export type Link = { connected: boolean; linked: boolean; version: string | null }
export type Program = { name: string; files: string[]; format: string; how: string }
/** The editing program this browser sends clips to, and whether its panel can be reached now. */
export type Editor = Link & { to: Nle; chosen: boolean; name: string; short: string; panel: boolean; latest: string; beside: boolean; system: 'windows' | 'mac' | 'linux'
  programs: Partial<Record<Nle, Program>>; install: Nle[]; choose: (to: Nle) => void }
export type Pick = { video_id: number; start: number; end: number; label?: string; note?: string; time?: number }
export type Bin = { id: number; name: string; clips: number; seconds: number; created: number; cover: number | null; cover_at: number | null }
export type BinClip = { id: number; video_id: number; start: number; end: number; time: number; note: string; name: string; collection: string; duration: number }

export type Feedback = { id: number; clip_id: number; name: string; at: number | null; text: string; verdict: '' | 'yes' | 'no'; created: number }

/** Whoever changes Kirinuki and lets others use it has to point this at their own source: LICENSE, section 13. */
export const SOURCE = 'https://github.com/YABAI-INC/kirinuki'

export class ApiError extends Error { constructor(public status: number, m: string) { super(m) } }

export async function api<T = unknown>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch('/api' + url, { method, headers: { 'x-kirinuki': '1', ...(body !== undefined && { 'content-type': 'application/json' }) },
    body: body === undefined ? undefined : JSON.stringify(body) })
  const text = await r.text()
  let data: any = null
  try { data = text ? JSON.parse(text) : null } catch { /* plain-text error */ }
  if (!r.ok) throw new ApiError(r.status, typeof data?.detail === 'string' ? data.detail : `Request failed (${r.status})`)
  return data as T
}

// ---- uploads that carry on after a break
const MB = 1 << 20, PIECE = 16 * MB
const pause = (ms: number, stop: AbortSignal) => new Promise<void>((ok, bad) => {
  const end = () => { clearTimeout(t); removeEventListener('online', go); stop.removeEventListener('abort', no) }, go = () => { end(); ok() }, no = () => { end(); bad(stop.reason) }
  const t = setTimeout(go, ms); addEventListener('online', go); stop.addEventListener('abort', no); if (stop.aborted) no()
})
/** Worth trying again: the line dropped, or the server or its storage is away for the moment. */
const passing = (e: unknown) => e instanceof TypeError || e instanceof ApiError && [0, 408, 429, 502, 503, 504].includes(e.status)
/** The size, and one megabyte each from the start, middle and end. The server works out the same. */
async function fingerprint(f: File) {
  if (!crypto.subtle) return `n:${f.name}|${f.size}|${f.lastModified}`  // only offered on secure pages
  const mid = Math.floor(f.size / 2), bits = f.size > 3 * MB ? [f.slice(0, MB), f.slice(mid, mid + MB), f.slice(f.size - MB)] : [f]
  const sum = await crypto.subtle.digest('SHA-256', await new Blob([`${f.size}\n`, ...bits]).arrayBuffer())
  return 's:' + [...new Uint8Array(sum)].map(b => b.toString(16).padStart(2, '0')).join('')
}
const sendPiece = (id: string, at: number, data: Blob, on: (sent: number) => void, stop: AbortSignal) => new Promise<number>((ok, bad) => {
  const x = new XMLHttpRequest(), end = () => x.abort()
  x.open('PATCH', `/api/uploads/${id}?at=${at}`); x.setRequestHeader('x-kirinuki', '1'); x.timeout = 600_000
  x.upload.onprogress = e => on(e.loaded)
  x.onload = () => { let d: any = null; try { d = JSON.parse(x.responseText) } catch { /* an answer from something in between */ } if (x.status < 300 && d) ok(d.at); else bad(new ApiError(x.status, d?.detail ?? `Upload failed (${x.status})`)) }
  x.onerror = x.ontimeout = () => bad(new ApiError(0, 'Connection lost')); x.onabort = () => bad(stop.reason); x.onloadend = () => stop.removeEventListener('abort', end)
  stop.addEventListener('abort', end); x.send(data)
})
export type Sent = { id?: number; have?: { id: number; name: string; collection: string } }
/** Sends a file in pieces. When the connection drops it waits, asks how much arrived, and goes on from there. `have`: it was here already. */
export async function uploadFile(file: File, collection: string, opts: IndexOpts, on: (part: number, waiting: boolean) => void, folder: number, stop: AbortSignal): Promise<Sent> {
  let wait = 1000, at = 0
  const patiently = async <T,>(f: (again: boolean) => Promise<T>) => { for (let again = false; ; again = true) try { const r = await f(again); wait = 1000; return r } catch (e) { if (stop.aborted) throw stop.reason; if (!passing(e)) throw e; on(at / file.size, true); await pause(wait, stop); wait = Math.min(30_000, wait * 2) } }
  const mark = await fingerprint(file), r = await patiently(() => api<Sent & { id: string; at: number }>('POST', '/uploads', { name: file.name, size: file.size, collection, folder, opts, mark }))
  if (r.have) return { have: r.have }
  const id = r.id; at = r.at; on(at / file.size, false)
  while (at < file.size) {
    try { at = await sendPiece(id, at, file.slice(at, at + PIECE), n => on(Math.min(1, (at + n) / file.size), false), stop); wait = 1000 } catch (e) {
      if (stop.aborted) throw stop.reason
      if (!passing(e) && !(e instanceof ApiError && e.status === 409)) throw e
      await file.slice(at, at + 1).arrayBuffer().catch(() => { throw new Error('The local file can no longer be read') })
      on(at / file.size, true); await pause(wait, stop); wait = Math.min(30_000, wait * 2)
      at = (await patiently(() => api<{ at: number }>('GET', `/uploads/${id}`))).at
    }
  }
  return patiently(async again => { try { return await api<Sent>('POST', `/uploads/${id}/finish`) } catch (e) {
    if (again && e instanceof ApiError && e.status === 404) return {}  // the answer to the first try got lost
    if (again && e instanceof ApiError && e.status === 409 && /already/.test(e.message)) throw new ApiError(503, e.message)
    throw e } })
}

export const thumb = (v: number, t: number, w = 480) => `/api/videos/${v}/thumb?t=${t.toFixed(2)}&w=${w}`
// Asks the server to make a clip now, so that playing or saving it later is immediate.
export const prepare = (url: string) => { fetch(url + '&prepare=true').catch(() => {}) }
export type Export = { format: string; height: number; quality: number; fps: number; silent: boolean; loud: boolean }
export const EXPORT: Export = { format: 'mp4', height: 1080, quality: 21, fps: 0, silent: false, loud: false }
/** The address of a clip saved with these choices. `audio` is the track to take unless it should be silent. */
export const exportUrl = (v: number, start: number, end: number, { silent, ...x }: Export, audio: number, more: Record<string, string> = {}) => clipUrl(v, start, end, { ...x, audio: silent ? -1 : audio, ...more })
export const save = (b: Blob, name: string) => { const l = document.createElement('a'); l.href = URL.createObjectURL(b); l.download = name; l.click(); setTimeout(() => URL.revokeObjectURL(l.href), 6e4) }
export async function saveClip(url: string) {
  const r = await fetch(url + '&download=true')
  if (!r.ok) throw new Error((await r.json()).detail)
  save(await r.blob(), decodeURIComponent(r.headers.get('content-disposition')?.split("''")[1] ?? 'clip'))
}
export const clipUrl = (v: number, start: number, end: number, o: Record<string, string | number | boolean> = {}) =>
  `/api/videos/${v}/clip?` + new URLSearchParams({ start: start.toFixed(2), end: end.toFixed(2), ...Object.fromEntries(Object.entries(o).map(([k, x]) => [k, String(x)])) })
export const clock = (s: number, tenths = false) => {
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = tenths ? (s % 60).toFixed(1).padStart(4, '0') : String(Math.floor(s % 60)).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`
}
export const ago = (t: number | null) => {
  if (!t) return 'never'
  const s = Date.now() / 1000 - t
  return s < 90 ? 'just now' : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : new Date(t * 1000).toLocaleDateString()
}
/** A length of time that is only an estimate, so no finer than that */
export const roughly = (s: number) => {
  const m = Math.ceil(s / 60), h = Math.round(m / 60)
  return s < 60 ? 'less than 1 min' : m < 60 ? `about ${m} min` : m < 600 ? `about ${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}` : h < 48 ? `about ${h} h` : `about ${Math.round(h / 24)} days`
}
export const when = (t: number) => new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
export const face = (id: number) => `/api/faces/${id}`
export const plural = (n: number, one: string, many = one + 's') => `${n.toLocaleString()} ${n === 1 ? one : many}`
export const bytes = (b: number) => b > 1e9 ? `${(b / 1e9).toFixed(b > 1e11 ? 0 : 1)} GB` : b > 1e6 ? `${(b / 1e6).toFixed(0)} MB` : `${Math.round(b / 1e3)} KB`
export const errorText = (e: unknown) => e instanceof TypeError ? 'Cannot connect to the Kirinuki server' : e instanceof Error ? e.message : 'An unexpected error occurred'
/** Release names carry tags in brackets that bury the title. */
export const tidy = (s: string) => (/\s/.test(s) ? s : s.replace(/[._]/g, ' ').replace(/\s(1080p|720p|2160p|BDRip|WEB)\b.*$/i, '')).replace(/\[[^\]]*\]|\((?:BD|WEB|1080p|720p)[^)]*\)/gi, ' ').replace(/\s+/g, ' ').trim() || s
