import '@fontsource-variable/archivo/wdth.css'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Hello, SOURCE } from './api'
import { Scene } from './scenes'
import './landing.css'

const ASK: { say: string; by: string; hit: string; line?: string; next: string[] }[] = [
  { say: 'someone alone in the snow', by: 'Found by picture', hit: 'snow', next: ['umbrella'] },
  { say: 'train passing at night', by: 'Found by picture', hit: 'train', next: ['city'] },
  { say: 'we missed the last boat', by: 'Found by dialogue', hit: 'boat', line: 'We missed the last boat.', next: [] },
  { say: 'yellow umbrella in the rain', by: 'Found by picture', hit: 'umbrella', next: ['snow'] },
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
    <header className="top"><a className="brand" href="#/">Kirinuki</a><nav aria-label="Main"><a href="#/" onClick={to('how')}>How it works</a><a href="#/" onClick={to('premiere')}>Your editor</a><a href="#/" onClick={to('questions')}>Questions</a></nav>
      <div>{open && <a className="button quiet" href="#/signin">Sign in</a>}{join}</div></header>
    <main>
      <section className="hero"><h1>Describe the shot.<br />Cut it into your edit.</h1>
        <div><p>Kirinuki searches your own footage by what is on screen or what is said, and puts the clip in your timeline, in Premiere Pro, DaVinci Resolve, Final Cut Pro or Avid.</p>{join}{!open && <small>{hello.signup === 'invite' ? 'New accounts need an invitation.' : 'New accounts are closed at the moment.'}</small>}</div></section>
      <Demo />

      <section className="how" id="how"><h2>From a pile of footage to a clip in place</h2><ol>
        <li><h3>Upload your videos</h3><p>MP4, MOV, MKV, AVI, WebM and more. Kirinuki splits them into shots and reads the subtitles. Where there are none, it can write down what is said.</p></li>
        <li><h3>Search in your own words</h3><p>Describe what you see, or type a line you remember. Then narrow it by collection and length, or ask for shots that look like one you chose.</p></li>
        <li><h3>Trim, collect, place</h3><p>Set the in and out points to a tenth of a second, keep clips in bins, and download them or send them to your editing program.</p></li></ol></section>

      <section className="pr" id="premiere"><div><h2>Search without leaving Premiere Pro</h2><p>The panel sits beside your timeline. Search, look at a row of frames, press Add, and the clip lands at the playhead.</p>
        <dl><div><dt>Premiere Pro</dt><dd>2018 (12.0) and later, on Windows and Mac</dd></div>
          <div><dt>DaVinci Resolve</dt><dd>The same in Resolve Studio, through a script. The free edition imports a timeline file.</dd></div>
          <div><dt>Final Cut, Avid, others</dt><dd>A timeline with its clips to import: FCPXML, AAF, OpenTimelineIO, XML or EDL</dd></div>
          <div><dt>Linking</dt><dd>Press Connect and confirm a code in your browser. You never type your password into another program.</dd></div>
          <div><dt>Your edit</dt><dd>Clips go on a free track unless you choose otherwise. Undo works as usual.</dd></div>
          <div><dt>Files</dt><dd>H.264, ProRes or DNxHR, with spare frames on each side for trimming</dd></div></dl></div><Panel /></section>

      <section className="qa" id="questions"><h2>Questions</h2><div>
        <details><summary>Who can see my videos?</summary><p>Only your account can search, play or download them. The people who run this server look after the computer the files are on. In the app they see how much space you use, not what your videos are.{hello.bucket && ' Uploads are kept in cloud storage, encrypted before they get there.'}</p></details>
        <details><summary>Can I get my videos back?</summary><p>Yes, one at a time or whole folders at once. {hello.compress_uploads && ' You get the compressed version described below.'}</p></details>
        {hello.compress_uploads && <details><summary>Are my files changed?</summary><p>Yes. To save space, uploaded videos are compressed again and the original is not kept. They look and sound almost the same, but they are not identical, so keep your own copy of anything you need untouched. Videos in a network folder you link are not compressed.</p></details>}
        <details><summary>Can I use files without uploading them?</summary><p>Yes. Link a folder on your NAS, Google Drive, OneDrive or Dropbox, and work directly on the files there. They stay in place. Only the search data is kept here.</p></details>
        <details><summary>What if my connection drops during an upload?</summary><p>It waits and carries on from where it stopped. If you closed the page, choose the same file again and only the rest is sent.</p></details>
        <details><summary>How much can I upload?</summary><p>{hello.quota_gb > 0 ? `${hello.quota_gb.toLocaleString()} GB for each account, unless an admin gives you more.` : 'Ask an admin. The usual limit on this server is zero.'}</p></details>
        <details><summary>Why do you need my email address?</summary><p>To check that the account is yours, and to let you choose a new password if you forget it. It is not used for anything else.</p></details>
        <details><summary>Can an AI assistant choose clips for me?</summary><p>Yes, any assistant that supports MCP. Make a key in Settings, and it can search your videos, look at the results, fill bins and place clips in Premiere Pro or DaVinci Resolve. It cannot delete videos or change your account.</p></details>
        <details><summary>Can I leave and take my data?</summary><p>Yes. In Settings you can download your account details, bins and activity, and delete the account. That removes your uploads and search data at once. Daily backups of accounts and search data are kept for a limited number of days.</p></details></div></section>
      <section className="last"><h2>That one shot is in there somewhere.</h2>{join}</section>
    </main>
    <footer><span className="brand">Kirinuki</span><p>Kirinuki, <span lang="ja">切り抜き</span>, is Japanese for cutting something out.</p><a href={SOURCE} target="_blank" rel="noreferrer">Free and open source</a><a href="#/terms">Terms</a><a href="#/privacy">Privacy</a></footer></div>
}
