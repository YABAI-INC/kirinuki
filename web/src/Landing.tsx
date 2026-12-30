import '@fontsource-variable/archivo/wdth.css'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Hello, SOURCE } from './api'
import { Scene } from './scenes'
import './landing.css'

const ASK: { say: string; by: string; hit: string; line?: string; next: string[] }[] = [
  { say: 'someone alone in the snow', by: 'Matched by visuals', hit: 'snow', next: ['umbrella'] },
  { say: 'train passing at night', by: 'Matched by visuals', hit: 'train', next: ['city'] },
  { say: 'we missed the last boat', by: 'Matched by dialogue', hit: 'boat', line: 'We missed the last boat.', next: [] },
  { say: 'yellow umbrella in the rain', by: 'Matched by visuals', hit: 'umbrella', next: ['snow'] },
]
const ORDER = ['city', 'kettle', 'snow', 'road', 'lamp', 'boat', 'fox', 'train', 'cat', 'umbrella', 'roof', 'bike']

/** Kirinuki means cutting out. The frame that matches is cut from the sheet and lands in the gap in the timeline. */
function Demo() {
  const [n, setN] = useState(0), box = useRef<HTMLDivElement>(null), first = useRef(true), ask = ASK[n]
  useLayoutEffect(() => {
    const from = box.current!.querySelector('.cut')!.getBoundingClientRect(), slot = box.current!.querySelector<HTMLElement>('.slot')!, to = slot.getBoundingClientRect()
    const wait = first.current ? 700 : 150; first.current = false
    if (matchMedia('(prefers-reduced-motion: reduce)').matches || !to.width) return
    const a = slot.animate([{ transform: `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width}, ${from.height / to.height})` }, { transform: 'none' }],
      { duration: 620, delay: wait, easing: 'cubic-bezier(.6, 0, .2, 1)', fill: 'backwards' })
    return () => a.cancel()
  }, [n])
  return <div className="demo" ref={box}>
    <div className="asks" role="group" aria-label="Try a search">{ASK.map((a, i) => <button key={a.say} aria-pressed={i === n} onClick={() => setN(i)}>{a.say}</button>)}</div>
    <div className="sheet-of" aria-hidden>{ORDER.map(s => <div key={s} className={s === ask.hit ? 'cut' : ask.next.includes(s) ? 'near' : ''}><Scene name={s} /></div>)}</div>
    <p className="found" role="status">{ask.by}{ask.line && <q>{ask.line}</q>}</p>
    <div className="line" aria-hidden><span>V1</span><div className="clip a"><Scene name="roof" /><Scene name="roof" /><Scene name="roof" /></div><div className="gap"><div className="slot" key={n}><Scene name={ask.hit} />{ask.line && <b>{ask.line}</b>}</div></div><div className="clip b">{[1, 2, 3, 4, 5].map(i => <Scene key={i} name="kettle" />)}</div></div>
  </div>
}

const Panel = () => <div className="mock" aria-hidden>
  <header><b>Kirinuki</b><i>Connected</i></header><div className="ask"><span>cat at a window</span><b>Search</b></div>
  <ul>{['cat', 'kettle', 'roof', 'lamp'].map((s, i) => <li key={s}><Scene name={s} /><small>{['12:04', '3:41', '27:19', '8:52'][i]}</small><div><b>Add</b><span>Look</span></div></li>)}</ul></div>

export function Landing({ hello }: { hello: Hello }) {
  const open = hello.signup === 'open'
  useEffect(() => { document.title = 'Kirinuki: find any shot in your own footage'; return () => { document.title = 'Kirinuki' } }, [])
  const join = open ? <a className="button primary" href="#/signup">Create an account</a> : <a className="button primary" href="#/signin">Sign in</a>
  const to = (id: string) => (e: React.MouseEvent) => { e.preventDefault(); document.getElementById(id)!.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }) }
  return <div className="landing">
    <header className="top"><a className="brand" href="#/">Kirinuki</a><nav aria-label="Main"><a href="#/" onClick={to('how')}>How it works</a><a href="#/" onClick={to('premiere')}>Integrations</a><a href="#/" onClick={to('questions')}>FAQ</a></nav>
      <div>{open && <a className="button quiet" href="#/signin">Sign in</a>}{join}</div></header>
    <main>
      <section className="hero"><h1>Describe the shot.<br />Cut it into your edit.</h1>
        <div><p>Kirinuki searches your footage by visual content and dialogue, and delivers clips to your timeline in Premiere Pro, DaVinci Resolve, Final Cut Pro or Avid.</p>{join}{!open && <small>{hello.signup === 'invite' ? 'Registration is by invitation only.' : 'Registration is currently closed.'}</small>}</div></section>
      <Demo />

      <section className="how" id="how"><h2>From raw footage to timeline</h2><ol>
        <li><h3>Upload your videos</h3><p>Supports MP4, MOV, MKV, AVI, WebM and more. Kirinuki detects shots and imports subtitles. Where none exist, it can transcribe the dialogue.</p></li>
        <li><h3>Search in natural language</h3><p>Describe the visual content or enter a line of dialogue. Refine results by collection and duration, or find shots similar to a reference.</p></li>
        <li><h3>Trim, organize, deliver</h3><p>Set in and out points to a tenth of a second, organize clips in bins, then download them or send them to your editing application.</p></li></ol></section>

      <section className="pr" id="premiere"><div><h2>Search without leaving Premiere Pro</h2><p>The panel docks next to your timeline. Search, preview the frames, select Add, and the clip is placed at the playhead.</p>
        <dl><div><dt>Premiere Pro</dt><dd>2018 (12.0) and later, on Windows and Mac</dd></div>
          <div><dt>DaVinci Resolve</dt><dd>The same workflow in Resolve Studio, through a script. The free edition imports a timeline file.</dd></div>
          <div><dt>Final Cut, Avid, others</dt><dd>Timeline export with media: FCPXML, AAF, OpenTimelineIO, XML or EDL</dd></div>
          <div><dt>Authorization</dt><dd>Select Connect and confirm a code in your browser. Your password is never entered in another application.</dd></div>
          <div><dt>Timeline placement</dt><dd>Clips are placed on an empty track by default. Undo works as usual.</dd></div>
          <div><dt>Formats</dt><dd>H.264, ProRes or DNxHR, with configurable handles for trimming</dd></div></dl></div><Panel /></section>

      <section className="qa" id="questions"><h2>FAQ</h2><div>
        <details><summary>Who can see my videos?</summary><p>Only your account can search, play or download them. In the app, administrators see your storage use but not your library. They do control the server on which the files are stored.{hello.bucket && ' Uploads are encrypted before they are transferred to cloud storage.'}</p></details>
        <details><summary>Can I download my videos?</summary><p>Yes, individually or as complete folders. {hello.compress_uploads && ' Downloads contain the compressed version described below.'}</p></details>
        {hello.compress_uploads && <details><summary>Are my files modified?</summary><p>Yes. To save space, uploaded videos are re-encoded and the originals are not retained. The quality loss is minimal, but the files are not identical, so keep a separate copy of any file you need in its original form.{!hello.compress_modern && ' Videos that are already HEVC or AV1 are not changed.'} Videos in linked network folders are not compressed.</p></details>}
        <details><summary>Can I use files without uploading them?</summary><p>Yes. Link a folder on your NAS, Google Drive, OneDrive or Dropbox to work with the files in place. Only index data is stored on this server.</p></details>
        <details><summary>What happens if the connection is lost during an upload?</summary><p>The upload resumes automatically. If you closed the page, select the same file again to continue from where it stopped.</p></details>
        <details><summary>What is the storage quota?</summary><p>{hello.quota_gb > 0 ? `${hello.quota_gb.toLocaleString()} GB per account. Administrators can grant more.` : 'Uploads are disabled by default on this server. Contact an administrator for a quota.'}</p></details>
        <details><summary>Why is an email address required?</summary><p>For account verification and password resets. It is not used for any other purpose.</p></details>
        <details><summary>Can AI assistants select clips?</summary><p>Yes, any AI assistant that supports MCP. With an API key from Settings it can search your library, view results, fill bins and place clips in Premiere Pro or DaVinci Resolve. It cannot delete videos or modify your account.</p></details>
        <details><summary>Can I export my data and delete my account?</summary><p>Yes. Both are available in Settings. The export contains your account details, bins and activity. Deleting the account removes your uploads and index data immediately. Backups of account and index data, if enabled, are retained for a limited period.</p></details></div></section>
      <section className="last"><h2>Find the shot you need.</h2>{join}</section>
    </main>
    <footer><span className="brand">Kirinuki</span><p>Kirinuki, <span lang="ja">切り抜き</span>, is Japanese for cutting something out.</p><a href={SOURCE} target="_blank" rel="noreferrer">Free and open source</a><a href="#/terms">Terms</a><a href="#/privacy">Privacy</a></footer></div>
}
