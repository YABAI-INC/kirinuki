import { useCallback, useEffect, useRef, useState } from 'react'
import { ago, api, ApiError, clock, errorText, Feedback, plural, SOURCE, tidy } from './api'
import { attempt, Confirm, Copy, Form, Modal, Select, Text, Thumb, Toggle, useStored } from './ui'

type Seen = { id: number; seconds: number; note: string; name: string; photo: number }
type Note = Feedback & { mine: boolean }
type Show = { title: string; download: boolean; comments: boolean; expires: number | null; clips: Seen[]; notes: Note[] }
const VERDICT = { yes: 'Approved', no: 'Rejected' } as const
const moment = (t: number) => clock(t, true)

/** What somebody without an account sees after opening a review link. */
export function Review({ token }: { token: string }) {
  const [show, setShow] = useState<Show | null>(null), [err, setErr] = useState(''), [locked, setLocked] = useState(false), [pw, setPw] = useState('')
  const [name, setName] = useStored('review-name', ''), [me] = useStored('review-visitor', [...crypto.getRandomValues(new Uint8Array(16))].map(b => b.toString(16).padStart(2, '0')).join(''))
  const [at, setAt] = useState(0), [text, setText] = useState(''), [here, setHere] = useState(true), [time, setTime] = useState(0), video = useRef<HTMLVideoElement>(null)
  const base = `/review/${encodeURIComponent(token)}`, media = '/api' + base
  const load = useCallback(async () => {
    try { setShow(await api<Show>('GET', `${base}?visitor=${me}`)); setLocked(false); setErr('') }
    catch (e) { if (e instanceof ApiError && e.status === 401) setLocked(true); else if (e instanceof ApiError && e.status === 404) { setShow(null); setErr(e.message) } else setErr(errorText(e)) }
  }, [base, me])
  useEffect(() => { load(); const t = setInterval(() => { if (!document.hidden) load() }, 20000); return () => clearInterval(t) }, [load])
  useEffect(() => setTime(0), [at])
  useEffect(() => { if (show) document.title = `${show.title} - Kirinuki` }, [show?.title])
  const count = show?.clips.length ?? 0
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if ((e.target as HTMLElement).closest('input, textarea, select, video')) return; if (e.key === 'ArrowRight') setAt(i => Math.min(count - 1, i + 1)); if (e.key === 'ArrowLeft') setAt(i => Math.max(0, i - 1)) }
    addEventListener('keydown', f); return () => removeEventListener('keydown', f)
  }, [count])
  if (locked) return <main className="review-door"><h1>This link is password-protected</h1><p>Request the password from the sender of the link.</p>
    <Form button="Open" send={async () => { await api('POST', `${base}/unlock`, { password: pw }); await load() }}><Text label="Password" type="password" autoFocus required value={pw} set={setPw} /></Form></main>
  if (!show) return <p className="empty">{err || 'Loading'}</p>
  if (!count) return <p className="empty">This bin contains no clips.</p>
  const i = Math.min(at, count - 1), c = show.clips[i], notes = show.notes.filter(n => n.clip_id === c.id), words = notes.filter(n => !n.verdict), votes = notes.filter(n => n.verdict)
  const mine = votes.find(n => n.mine)?.verdict, decided = new Set(show.notes.filter(n => n.mine && n.verdict).map(n => n.clip_id)).size
  const say = (what: object) => { const n = name.trim(); if (!n) { document.getElementById('review-name')?.focus(); throw new Error('Enter your name to identify your feedback') } return api('POST', `${base}/notes`, { clip: c.id, name: n, visitor: me, ...what }).then(load) }
  const title = (x: Seen, n: number) => x.name ? tidy(x.name) : `Clip ${n + 1}`
  return <main className="review">
    <header className="head"><h1>{show.title}</h1><span>{plural(count, 'clip')}{show.comments && decided > 0 && `, ${decided} decided`}</span>
      <div className="tools">{show.comments && <label className="as">Your name<input id="review-name" maxLength={40} value={name} onChange={e => setName(e.target.value)} autoComplete="name" /></label>}</div></header>
    <div className="review-body">
      <section aria-label={title(c, i)}>
        <video key={c.id} ref={video} src={`${media}/clip/${c.id}`} poster={`${media}/thumb/${c.id}`} controls playsInline onTimeUpdate={e => setTime(e.currentTarget.currentTime)} />
        <div className="review-bar"><button disabled={!i} onClick={() => setAt(i - 1)}>Previous</button><button disabled={i === count - 1} onClick={() => setAt(i + 1)}>Next</button>
          <span className="name">{i + 1}. {title(c, i)}<small>{c.photo ? 'Photo' : `${c.seconds.toFixed(1)} s`}{c.note && `, ${c.note}`}</small></span>
          {show.download && <a className="button" href={`${media}/clip/${c.id}?download=true`}>Download</a>}
          {show.comments && (['yes', 'no'] as const).map(v => <button key={v} className={v + (mine === v ? ' on' : '')} aria-pressed={mine === v} onClick={() => attempt(async () => say(mine === v ? { clear: true } : { verdict: v }))}>{v === 'yes' ? 'Approve' : 'Reject'}</button>)}</div>
      </section>
      {(show.comments || notes.length > 0) && <aside aria-label="Comments">
        {votes.length > 0 && <p className="votes">{(['yes', 'no'] as const).map(v => { const who = votes.filter(n => n.verdict === v); return who.length > 0 && <span key={v} className={v}>{VERDICT[v]} by {who.map(n => n.name).join(', ')}</span> })}</p>}
        <ol>{words.map(n => <li key={n.id}><b>{n.name}</b>{n.at !== null && <button className="link" onClick={() => { const v = video.current!; v.currentTime = n.at!; v.pause() }}>{moment(n.at)}</button>}<small>{ago(n.created)}</small><p>{n.text}</p>
          {n.mine && <button className="link" onClick={() => attempt(() => api('DELETE', `${base}/notes/${n.id}?visitor=${me}`).then(load))}>Delete</button>}</li>)}</ol>
        {!words.length && <p className="hint">No comments on this clip yet.</p>}
        {show.comments && <Form button="Comment" send={async () => { await say({ text, at: here && !c.photo ? time : null }); setText('') }}>
          <label className="field"><span>Comment</span><textarea rows={3} required maxLength={1000} value={text} onFocus={() => video.current?.pause()} onChange={e => setText(e.target.value)} /></label>
          {!c.photo && <label className="check"><input type="checkbox" checked={here} onChange={e => setHere(e.target.checked)} />At {moment(time)}</label>}</Form>}
      </aside>}
    </div>
    <ol className="strip">{show.clips.map((x, n) => { const v = show.notes.filter(k => k.clip_id === x.id), own = v.find(k => k.mine && k.verdict)?.verdict, said = v.filter(k => !k.verdict).length
      return <li key={x.id}><button className="shot" aria-current={n === i || undefined} aria-label={`${title(x, n)}${own ? ', ' + VERDICT[own as 'yes'].toLowerCase() : ''}`} onClick={() => setAt(n)}><Thumb src={`${media}/thumb/${x.id}`} /><span className="len">{x.seconds.toFixed(1)} s</span>{own && <i className={own} />}</button>
        <small>{n + 1}{said > 0 && `, ${plural(said, 'comment')}`}</small></li> })}</ol>
    <footer>{show.expires && <span>This link expires on {new Date(show.expires * 1000).toLocaleDateString()}. </span>}<a href={SOURCE} target="_blank" rel="noreferrer">Powered by Kirinuki</a></footer>
  </main>
}

type Made = { id: number; title: string; url: string; password: boolean; expires: number | null; over: boolean; download: number; comments: number; details: number; created: number; seen: number | null; said: number }
/** The window in which somebody makes and ends the links to one of their bins. */
export function ShareBin({ id, close }: { id: number; close: () => void }) {
  const [all, setAll] = useState<{ reachable: boolean; local: boolean; links: Made[] } | null>(null), [err, setErr] = useState(''), [ending, setEnding] = useState<Made | null>(null)
  const [days, setDays] = useState('14'), [password, setPassword] = useState(''), [download, setDownload] = useState(false), [comments, setComments] = useState(true), [details, setDetails] = useState(true), [title, setTitle] = useState('')
  const load = useCallback(() => api<NonNullable<typeof all>>('GET', `/bins/${id}/reviews`).then(setAll, e => setErr(errorText(e))), [id])
  useEffect(() => { load() }, [load])
  return <Modal title="Review links" wide close={close}>
    <p>Anyone with the link can view the clips in this bin without an account. The link always shows the current contents and grants no other access.</p>
    {all && !all.reachable && <p className="notice">{all.local ? <>Kirinuki is currently reachable from this computer only. Enable network sharing under <a href="#/settings/computer">Settings, This computer</a> first.</> : 'This address may be reachable from this computer only.'}</p>}
    {err && <p className="error">{err}</p>}
    {all?.links.map(l => <div key={l.id} className="review-link">
      {l.over ? <p><b>{l.title || 'Link'}</b> has expired.</p> : <>{l.title && <b>{l.title}</b>}<Copy text={l.url} label="Copy link" /></>}
      <p className="row"><small>Created {ago(l.created)}, {l.seen ? `last opened ${ago(l.seen)}` : 'not opened'}, {plural(l.said, 'comment')}{l.password && ', password'}{l.download ? ', downloads' : ''}{!l.over && (l.expires ? `, expires ${new Date(l.expires * 1000).toLocaleDateString()}` : ', no expiry')}</small>
        <button className="link" onClick={() => setEnding(l)}>Delete</button></p></div>)}
    <h3>New link</h3>
    <Form button="Create link" send={async () => { await api('POST', `/bins/${id}/reviews`, { days: days ? +days : null, password, download, comments, details, title }); setPassword(''); setTitle(''); await load() }}>
      <div className="pair"><Text label="Title (defaults to the bin name)" maxLength={80} value={title} set={setTitle} /><Select label="Expires after" value={days} set={setDays} options={[['1', '1 day'], ['7', '7 days'], ['14', '14 days'], ['30', '30 days'], ['90', '90 days'], ['365', '1 year'], ['', 'Never']]} /></div>
      <Text label="Password (optional)" maxLength={200} autoComplete="new-password" value={password} set={setPassword} />
      <Toggle on={comments} set={setComments}>Allow comments and approval</Toggle>
      <Toggle on={download} set={setDownload}>Allow downloads</Toggle>
      <Toggle on={details} set={setDetails} hint="When off, clips are identified by number only">Show file names and notes</Toggle></Form>
    {ending && <Confirm title="Delete this link?" button="Delete link" close={() => setEnding(null)} go={async () => { await api('DELETE', `/bins/${id}/reviews/${ending.id}`); await load() }}><p>The link stops working immediately. {ending.said > 0 && `Its ${plural(ending.said, 'comment')} will be deleted too.`}</p></Confirm>}
  </Modal>
}

/** Under a clip in its owner's bin: what reviewers said. */
export const Said = ({ all, forget }: { all: Feedback[]; forget: (id: number) => void }) => all.length ? <ul className="said">{all.map(n =>
  <li key={n.id} className={n.verdict}><b>{n.name}</b> {n.verdict ? VERDICT[n.verdict].toLowerCase() + ' this' : <>{n.at !== null && <time>{moment(n.at)} </time>}{n.text}</>}<button className="quiet" aria-label={`Delete the feedback from ${n.name}`} onClick={() => forget(n.id)}>Delete</button></li>)}</ul> : null
