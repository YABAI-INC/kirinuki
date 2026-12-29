import { useEffect, useRef, useState } from 'react'
import { api, clipUrl, clock, errorText, Export, EXPORT, exportUrl, Line, Pick, prepare, Editor, saveClip, thumb, tidy, Video } from './api'
import { ask } from './ask'
import { AddToBin, ExportOptions, SendButton } from './clips'
import { Modal, Range, Select, Toggle, useStored } from './ui'

export const mainAudio = (v?: Video) => v?.audio.find(t => t.default)?.index ?? 0
export type Shown = { video_id: number; name: string; start: number; end: number; time: number; duration: number }

/** `from` and `to` are the clip as chosen so far; h.start and h.end are the shot it came from. */
export function Player({ h, from, to, video, editor, close, prev, next, ahead, keep }: { h: Shown; from: number; to: number; video?: Video; editor: Editor | null; close: () => void
  prev?: () => void; next?: () => void; ahead?: () => void; keep?: (a: number, b: number) => Promise<unknown> }) {
  const lo = Math.max(0, Math.min(h.start, from) - 30), hi = Math.min(h.duration, Math.max(h.end, to) + 30)
  const [a, setA] = useState(from), [b, setB] = useState(to), [range, setRange] = useState([a, b])
  const [x, setX] = useStored<Export>('export', EXPORT), [loop, setLoop] = useStored('loop', true)
  const [audio, setAudio] = useState(mainAudio(video)), [lines, setLines] = useState<Line[]>([])
  const [state, setState] = useState<'wait' | 'ok' | 'bad'>('wait'), [saving, setSaving] = useState(''), [bin, setBin] = useState(false)
  const media = useRef<HTMLVideoElement>(null)
  useEffect(() => { const t = setTimeout(() => setRange([a, b]), 400); return () => clearTimeout(t) }, [a, b])
  useEffect(() => { setState('wait'); api<Line[]>('GET', `/videos/${h.video_id}/lines?start=${range[0]}&end=${range[1]}`).then(setLines, () => {}) }, [h.video_id, range, audio])
  const saveUrl = exportUrl(h.video_id, a, b, x, audio)
  useEffect(() => { if (state !== 'ok') return; const t = setTimeout(() => { prepare(saveUrl); ahead?.() }, 500); return () => clearTimeout(t) }, [state, saveUrl])
  const save = async (f: () => Promise<unknown>, done: string) => {
    setSaving('Processing')
    try { await f(); setSaving(done) } catch (e) { setSaving(errorText(e)) }
  }
  const setIn = (n: number) => setA(Math.max(lo, Math.min(n, b - 0.2))), setOut = (n: number) => setB(Math.min(hi, Math.max(n, a + 0.2)))
  const keys = (e: React.KeyboardEvent) => {
    if (bin || (e.target as HTMLElement).matches('input:not([type=range],[type=checkbox]), select, textarea') || e.ctrlKey || e.metaKey || e.altKey) return
    const v = media.current, now = () => range[0] + (v?.currentTime ?? 0)
    const act: Record<string, () => void> = { i: () => setIn(now()), o: () => setOut(now()), j: () => prev?.(), l: () => next?.(), k: () => { if (v) v.paused ? v.play() : v.pause() } }
    if (act[e.key.toLowerCase()]) { e.preventDefault(); act[e.key.toLowerCase()]() }
  }
  const pick: Pick = { video_id: h.video_id, start: a, end: b, time: h.time, label: tidy(h.name) }
  return <Modal wide title={tidy(h.name)} close={close}><div className="player" onKeyDown={keys}>
    <div className="stage">{state === 'wait' && <p>Preparing clip</p>}{state === 'bad' && <p className="error">This clip cannot be played.</p>}
      <video ref={media} src={clipUrl(h.video_id, range[0], range[1], { audio })} poster={thumb(h.video_id, h.time)} controls autoPlay loop={loop} onCanPlay={() => setState('ok')} onError={() => setState('bad')} /></div>
    <div className="trim">
      <Range label="In" value={a} set={setIn} min={lo} max={hi} step={0.1} show={n => clock(n, true)} /><Range label="Out" value={b} set={setOut} min={lo} max={hi} step={0.1} show={n => clock(n, true)} />
      <div className="row"><span>{(b - a).toFixed(1)} s selected</span><small className="keys"><kbd>I</kbd> set in point <kbd>O</kbd> set out point <kbd>K</kbd> play <kbd>J</kbd><kbd>L</kbd> previous, next</small><span><button onClick={prev} disabled={!prev}>Previous</button> <button onClick={next} disabled={!next}>Next</button></span></div></div>
    {lines.length > 0 && <ul className="lines">{lines.map((l, i) => <li key={i}><button className="link" onClick={() => { if (media.current) media.current.currentTime = Math.max(0, l.start - range[0]) }}>{clock(l.start)}</button>{l.text}</li>)}</ul>}
    <div className="export"><ExportOptions x={x} set={setX} mute={video && !video.audio.length} />
      {(video?.audio.length ?? 0) > 1 && <Select label="Audio" value={String(audio)} set={s => setAudio(+s)} options={video!.audio.map(t => [String(t.index), [t.title, t.lang].filter(Boolean).join(', ')])} />}
      <Toggle on={loop} set={setLoop}>Loop</Toggle></div>
    <div className="actions"><span role="status">{saving}</span>{keep ? <button onClick={() => save(() => keep(a, b), 'Trim saved')}>Save trim</button> : <button onClick={() => setBin(true)}>Add to bin</button>}
      <button title="Find shots visually similar to the current frame" onClick={() => { ask({ text: '', like: { video_id: h.video_id, name: h.name, time: range[0] + (media.current?.currentTime ?? 0) } }); close() }}>Similar to this frame</button>
      <SendButton picks={[pick]} editor={editor} /><button className="primary" onClick={() => save(() => saveClip(saveUrl), 'Saved to your downloads folder')} disabled={saving === 'Processing'}>Download</button></div>
    {bin && <AddToBin picks={[pick]} close={() => setBin(false)} />}
  </div></Modal>
}
