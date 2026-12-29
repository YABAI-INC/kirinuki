import type Hls from 'hls.js'
import { useEffect, useRef, useState } from 'react'
import { api, clock, errorText, Editor, thumb, tidy, Video } from './api'
import { ask } from './ask'
import { Player } from './Player'
import { Modal, Select, useStored } from './ui'
import { Details, download, language, trackName } from './Videos'

const PREFS = { height: '1080', speed: '1', audio: '', subs: '' }  // audio and subs are languages, so the choice carries over to the next video

type Shown = { v: Video; editor: Editor | null; close: () => void; prev?: () => void; next?: () => void }
export const Watch = (p: Shown) => p.v.codec === 'photo' ? <Photo {...p} /> : <Film {...p} />

function Photo({ v, editor, close, prev, next }: Shown) {
  const [cut, setCut] = useState(false), [bad, setBad] = useState(false)
  const keys = (e: React.KeyboardEvent) => { const go = { ArrowLeft: prev, ArrowRight: next }[e.key]; if (go && !cut) { e.preventDefault(); go() } }
  return <Modal wide title={tidy(v.name)} close={close}><div className="player watch" onKeyDown={keys}>
    <div className="stage">{bad ? <p className="error" role="alert">This photo cannot be displayed. The file may be missing or damaged.</p> : <img src={`/api/videos/${v.id}/picture`} alt={v.name} onError={() => setBad(true)} />}</div>
    <div className="actions"><span><button onClick={prev} disabled={!prev}>Previous</button> <button onClick={next} disabled={!next}>Next</button></span><button onClick={() => download([v])}>Download</button><button onClick={() => { ask({ text: '', like: { video_id: v.id, name: v.name, time: v.duration / 2 } }); close() }}>Find similar</button>
      <button className="primary" onClick={() => setCut(true)}>Use as a clip</button></div>
    {cut && <Player h={{ video_id: v.id, name: v.name, start: 0, end: v.duration, time: v.duration / 2, duration: v.duration }} from={0} to={v.duration} video={v} editor={editor} close={() => setCut(false)} />}
  </div></Modal>
}

/** A whole video, with a choice of tracks. Formats the browser cannot open are converted by the server while they play. */
function Film({ v, editor, close, prev, next }: Shown) {
  const [d, setD] = useState<Details | null>(null), [err, setErr] = useState(''), [wait, setWait] = useState(true), [p, setP] = useStored('watch', PREFS)
  const [track, setTrack] = useState(0), [audio, setAudio] = useState(0), [subs, setSubs] = useState('off'), [cut, setCut] = useState<number | null>(null), [again, setAgain] = useState(0)
  const media = useRef<HTMLVideoElement>(null), at = useRef(0), play = useRef(true), tab = useRef(Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2))
  useEffect(() => {
    let live = true
    api<Details>('GET', `/videos/${v.id}/details`).then(x => {
      if (!live) return
      const first = x.audio.find(t => p.audio && t.lang === p.audio) ?? x.audio.find(t => t.default) ?? x.audio[0], text = p.subs && x.subs.find(t => t.kind === 'text' && t.lang === p.subs && !t.forced)
      setAudio(first?.index ?? 0); setSubs(text ? `t${text.index}` : 'off'); setD(x)
    }, e => { if (live) { setErr(errorText(e)); setWait(false) } })
    return () => { live = false; api('DELETE', `/players/${tab.current}`).catch(() => {}) }
  }, [v.id])

  const burn = subs[0] === 'p' ? subs.slice(1) : '', direct = !!d?.direct && p.height === '0' && track === 0 && audio === 0 && !burn
  useEffect(() => {
    if (!d) return
    const m = media.current!, from = at.current, url = `/api/videos/${v.id}/play.m3u8?` + new URLSearchParams({ tab: tab.current, track: String(track), audio: String(audio), height: p.height, ...(burn && { burn }) })
    let hls: Hls | undefined, live = true
    setErr(''); setWait(true)
    const begin = () => { m.playbackRate = +p.speed; if (play.current) m.play().catch(() => {}) }
    const plain = (src: string) => { m.src = src; m.addEventListener('loadedmetadata', () => { if (from) m.currentTime = from; begin() }, { once: true }) }
    if (direct) plain(`/api/videos/${v.id}/file`)
    else import('hls.js/light').then(({ default: H }) => {
      if (!live) return
      if (!H.isSupported()) return plain(url)  // Safari on a phone plays such streams itself
      hls = new H({ startPosition: from, maxBufferLength: 30, maxMaxBufferLength: 60, enableWorker: false, fragLoadPolicy: { default: { maxTimeToFirstByteMs: 65000, maxLoadTimeMs: 90000,
        timeoutRetry: { maxNumRetry: 1, retryDelayMs: 0, maxRetryDelayMs: 0 }, errorRetry: { maxNumRetry: 3, retryDelayMs: 500, maxRetryDelayMs: 2000 } } } })
      hls.on(H.Events.ERROR, (_, e) => {
        if (!e.fatal || m.duration && m.currentTime > m.duration - 12) return  // the sound can end a little before the length the file claims
        if (e.type === H.ErrorTypes.MEDIA_ERROR && m.error === null) return hls!.recoverMediaError()
        setWait(false)
        const said = e.networkDetails instanceof XMLHttpRequest ? e.networkDetails : null
        let why = 'Playback was interrupted while loading.'; try { why = JSON.parse(typeof said?.response === 'string' ? said.response : new TextDecoder().decode(said?.response)).detail } catch { /* keep */ }
        setErr(why)
      })
      hls.on(H.Events.MANIFEST_PARSED, begin); hls.loadSource(url); hls.attachMedia(m)
    }, () => { setErr('The player could not be loaded. Reload the page.'); setWait(false) })
    return () => { live = false; hls?.destroy(); m.removeAttribute('src'); m.load() }
  }, [d, track, audio, burn, p.height, again])
  useEffect(() => { if (media.current) media.current.playbackRate = +p.speed }, [p.speed])
  const text = subs[0] === 't' ? `track=${subs.slice(1)}` : subs[0] === 's' ? `speech=${encodeURIComponent(subs.slice(1))}` : ''
  useEffect(() => { for (const t of media.current?.textTracks ?? []) t.mode = 'showing' }, [text, d])

  const keys = (e: React.KeyboardEvent) => {
    const m = media.current, on = e.target as HTMLElement
    if (!m || cut !== null || on.matches('select, input') || e.ctrlKey || e.metaKey || e.altKey) return
    const go = (s: number) => { m.currentTime = Math.max(0, Math.min(m.duration || 0, m.currentTime + s)) }, k = e.key.toLowerCase()
    const act: Record<string, () => void> = { j: () => go(-10), l: () => go(10), k: () => { m.paused ? m.play() : m.pause() }, ',': () => { m.pause(); go(-1 / (d?.video[0]?.fps || 25)) }, '.': () => { m.pause(); go(1 / (d?.video[0]?.fps || 25)) },
      f: () => { document.fullscreenElement ? document.exitFullscreen() : m.requestFullscreen() }, m: () => { m.muted = !m.muted }, ...(on !== m && !on.matches('button, a') && { ' ': () => { m.paused ? m.play() : m.pause() }, arrowleft: () => go(-5), arrowright: () => go(5) }) }
    if (act[k]) { e.preventDefault(); act[k]() }
  }
  const speech = d?.lines.filter(l => l.source === 'speech') ?? []
  const choices: [string, string][] = d ? [['off', 'Off'], ...d.subs.filter(t => t.kind !== 'other').map((t): [string, string] => [(t.kind === 'text' ? 't' : 'p') + t.index, trackName(t) + (t.forced ? ' (forced)' : '')]), ...speech.map((l): [string, string] => ['s' + l.lang, `${language(l.lang) || 'Speech'} (transcribed)`])] : []
  const move = (go?: () => void) => go && (() => go())
  return <Modal wide title={tidy(v.name)} close={close}><div className="player watch" onKeyDown={keys}>
    <div className="stage">{err ? <p className="error" role="alert">{err} <button onClick={() => setAgain(again + 1)}>Try again</button></p> : wait && <p>Loading</p>}
      <video ref={media} controls autoPlay playsInline poster={thumb(v.id, v.duration * 0.3, 960)} onPlaying={() => { setWait(false); setErr('') }} onCanPlay={() => setWait(false)} onWaiting={() => setWait(true)} onSeeking={() => setWait(true)} onSeeked={() => setWait(false)}
        onTimeUpdate={e => { if (e.currentTarget.currentTime) at.current = e.currentTarget.currentTime }} onPlay={() => { play.current = true }} onPause={e => { if (e.currentTarget.readyState > 2) play.current = false }}
        onError={e => { if (e.currentTarget.getAttribute('src')) { setWait(false); setErr('This video cannot be played.') } }}>
        {text && <track key={text} kind="subtitles" default src={`/api/videos/${v.id}/captions?${text}`} />}</video></div>
    <div className="export">
      {(d?.video.length ?? 0) > 1 && <Select label="Video" value={String(track)} set={s => setTrack(+s)} options={d!.video.map(t => [String(t.index), `${trackName(t)}, ${t.width} × ${t.height}`])} />}
      <Select label="Audio" value={String(audio)} disabled={(d?.audio.length ?? 0) < 2} set={s => { setAudio(+s); setP({ ...p, audio: d!.audio[+s].lang }) }} options={d?.audio.length ? d.audio.map(t => [String(t.index), trackName(t) + (t.channels ? `, ${t.channels > 2 ? t.layout : t.channels === 2 ? 'stereo' : 'mono'}` : '')]) : [['0', d ? 'No audio' : '']]} />
      <Select label="Subtitles" value={subs} disabled={choices.length < 2} set={s => { setSubs(s); setP({ ...p, subs: s[0] === 't' ? d!.subs[+s.slice(1)].lang : '' }) }} options={choices} />
      <Select label="Resolution" value={p.height} set={height => setP({ ...p, height })} options={[['0', 'Original'], ['1080', '1080p'], ['720', '720p'], ['480', '480p'], ['360', '360p']]} />
      <Select label="Speed" value={p.speed} set={speed => setP({ ...p, speed })} options={['0.5', '0.75', '1', '1.25', '1.5', '2'].map(s => [s, `${s}×`])} />
      {(d?.chapters.length ?? 0) > 1 && <Select label="Chapter" value="" set={s => { if (s) media.current!.currentTime = +s }} options={[['', 'Go to'], ...d!.chapters.map((c, i): [string, string] => [String(c.start), `${clock(c.start)} ${c.title || i + 1}`])]} />}</div>
    <small className="keys"><kbd>K</kbd> play <kbd>J</kbd><kbd>L</kbd> back / forward 10 s <kbd>,</kbd><kbd>.</kbd> step one frame <kbd>F</kbd> full screen</small>
    <div className="actions"><span><button onClick={move(prev)} disabled={!prev}>Previous</button> <button onClick={move(next)} disabled={!next}>Next</button></span><button onClick={() => download([v])}>Download</button><button title="Find shots visually similar to the current frame" onClick={() => { ask({ text: '', like: { video_id: v.id, name: v.name, time: media.current?.currentTime ?? 0 } }); close() }}>Similar to this frame</button>
      <button className="primary" onClick={() => { media.current?.pause(); setCut(media.current?.currentTime ?? 0) }}>Create clip here</button></div>
    {cut !== null && <Player h={{ video_id: v.id, name: v.name, start: cut, end: Math.min(v.duration, cut + 5), time: cut, duration: v.duration }} from={Math.min(cut, v.duration - 0.5)} to={Math.min(v.duration, cut + 5)} video={v} editor={editor} close={() => setCut(null)} />}
  </div></Modal>
}
