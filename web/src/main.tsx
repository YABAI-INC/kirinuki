import { Component, ReactNode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Admin } from './Admin'
import { api, ApiError, bytes, Hello, Editor, Link, Me, Nle, Video } from './api'
import { Arrive, Enter, LinkPage, Reset, Verify, Waiting } from './Auth'
import { Bins } from './Bins'
import { SHORT } from './clips'
import { Landing } from './Landing'
import { Quit } from './Local'
import { Agree, Legal } from './Legal'
import { People } from './People'
import { QueuePage } from './Queue'
import { Review } from './Review'
import { Search } from './Search'
import { SettingsPage } from './Settings'
import { Connected } from './Storage'
import { Icon } from './icons'
import { Toasts, useStored } from './ui'
import { apply, read } from './theme'
import './style.css'

const PAGES = { search: 'Search', people: 'People', bins: 'Bins', queue: 'Queue', settings: 'Settings', admin: 'Admin' }
type Page = keyof typeof PAGES
const route = () => location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent)

apply(read())

type Now = { editors: Partial<Record<Nle, Link>>; latest: string; beside: boolean; system: Editor['system'] }

function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined), [hello, setHello] = useState<Hello | null>(null)
  const [videos, setVideos] = useState<Video[]>([]), [at, setAt] = useState(route), [down, setDown] = useState(false)
  const [back, setBack] = useState(location.pathname === '/connected'), [start, setStart] = useState<{ connection: number } | null>(null)  // back from signing in to a cloud service
  const [now, setNow] = useState<Now | null>(null), [offer, setOffer] = useState<Pick<Editor, 'programs' | 'install'>>({ programs: {}, install: [] }), [wanted, choose] = useStored<Nle | ''>('editor', ''), [folded, setFolded] = useStored('side-folded', false)
  const load = useCallback(async () => {
    try {
      const m = await api<Me>('GET', '/me'); setVideos(m.waiting ? [] : await api<Video[]>('GET', '/videos')); setMe(m); setDown(false)
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) return setDown(true)
      try { setHello(await api<Hello>('GET', '/hello')); setMe(null); setVideos([]); setNow(null); setDown(false) } catch { setDown(true) }
    }
  }, [])
  useEffect(() => { load(); const f = () => { setAt(route()); scrollTo(0, 0) }; addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [load])
  const left = videos.reduce((n, v) => n + Object.values(v.jobs).filter(j => j.status === 'queued' || j.status === 'running').length, 0)
  useEffect(() => { if (!me && !down) return; const t = setInterval(() => { if (!document.hidden) load() }, down ? 5000 : left || me?.waiting ? 4000 : 30000); return () => clearInterval(t) }, [!!me, me?.waiting, !!left, down, load])
  useEffect(() => {
    if (!me || me.waiting) return
    const look = () => { if (!document.hidden) api<Now>('GET', '/editors').then(setNow, () => {}) }
    api<typeof offer>('GET', '/editors/programs').then(setOffer, () => {})
    look(); const t = setInterval(look, 5000); return () => clearInterval(t)
  }, [me?.id, me?.waiting])

  useEffect(() => {  // the program behind this window closes when no window has spoken up for a while
    if (!me?.local) return
    const t = setInterval(() => { if (document.hidden) api('GET', '/health').catch(() => {}) }, 60_000); return () => clearInterval(t)
  }, [me?.local])

  const [first, second] = at
  if (first === 'review') return <Review key={second} token={second ?? ''} />
  if (first === 'reset') return <Reset token={second} done={load} />
  if (first === 'enter') return <Arrive token={second} done={load} />
  if (first === 'verify') return <Verify token={second} done={load} />
  if (first === 'terms' || first === 'privacy') return <Legal page={first} />
  if (me === undefined) return <p className="empty">{down ? 'Kirinuki is not running. This page reconnects automatically when it starts.' : 'Loading'}</p>
  if (!me && hello && !hello.setup && !hello.local && (!first || first === 'welcome')) return <Landing hello={hello} />
  if (!me) return hello && <Enter key={first} hello={hello} invite={first === 'join' ? second : ''} fresh={first === 'signup'} link={first === 'link'} done={async () => { if (first !== 'link') location.hash = '#/search'; await load() }} />
  if (me.waiting) return <Waiting me={me} reload={load} />
  if (!me.agreed) return <Agree me={me} reload={load} />
  if (back) return <Connected done={id => { setBack(false); setAt(route()); if (id) setStart({ connection: id }) }} />
  if (first === 'link') return <LinkPage code={second ?? ''} me={me} />

  const page: Page = first in PAGES && (first !== 'admin' || me.admin) ? first as Page : 'search'
  const full = me.quota === null ? 0 : me.used / Math.max(1, me.quota)
  const own = me.local && ['localhost', '127.0.0.1'].includes(location.hostname)
  // until somebody chooses, it is the program that is open, else one that was linked before
  const kinds = Object.keys(now?.editors ?? {}) as Nle[], to = wanted || kinds.find(k => now!.editors[k]?.connected) || kinds.find(k => now!.editors[k]?.linked) || 'premiere'
  const editor: Editor | null = now && { connected: false, linked: false, version: null, ...now.editors[to], to, chosen: !!wanted, name: offer.programs[to]?.name ?? SHORT[to], short: SHORT[to], panel: to in now.editors, latest: now.latest, beside: now.beside, system: now.system, ...offer, choose }
  const link = editor?.connected ? `${editor.short} connected` : editor?.linked ? `${editor.short} closed` : editor?.panel ? `Connect ${editor.short}` : editor?.to === 'other' ? 'Timeline files' : `${editor?.short ?? 'Editor'}: timeline files`
  return <div className={'shell' + (folded ? ' folded' : '')}>
    <aside className="side">
      <div className="side-top"><a className="brand" href="#/search">Kirinuki</a>
        <button className="fold" onClick={() => setFolded(!folded)} aria-expanded={!folded} aria-label={folded ? 'Expand sidebar' : 'Collapse sidebar'} title={folded ? 'Expand sidebar' : 'Collapse sidebar'}><Icon name="side" /></button></div>
      <nav aria-label="Main">{(Object.keys(PAGES) as Page[]).filter(p => p !== 'admin' || me.admin).map(p =>
        <a key={p} href={'#/' + p} aria-current={p === page ? 'page' : undefined} title={folded ? PAGES[p] : undefined}><Icon name={p} /><span className="label">{PAGES[p]}</span>{p === 'queue' && left > 0 && <span className="count">{left}</span>}</a>)}</nav>
      <footer>
        <a className="light" href="#/settings/editor" title={folded ? link : undefined}><i className={editor?.connected ? 'on' : ''} /><span className="label">{link}</span></a>
        {me.quota !== null && <a className="space" href="#/settings/account" title="Storage used by your uploads"><span className="meter"><i style={{ width: `${Math.min(100, full * 100)}%` }} /></span>{bytes(me.used)} of {bytes(me.quota)}</a>}
        <span className="who"><b title={me.name}>{me.name}</b>{own ? <Quit folded={folded} /> : <button className="link" onClick={() => api('POST', '/logout').finally(() => { location.hash = '#/'; load() })} title={folded ? `Sign out ${me.name}` : undefined}><Icon name="out" /><span className="label">Sign out</span></button>}</span>
      </footer>
    </aside>
    <main>
      {down && <p className="notice bad" role="alert">Connection to Kirinuki lost. Reconnecting.</p>}
      <div hidden={page !== 'search'}><Search {...{ videos, me, editor, start }} reload={load} active={page === 'search'} /></div>
      {page === 'people' && <People id={second ? +second : null} {...{ videos, editor }} reload={load} />}
      {page === 'bins' && <Bins id={second ? +second : null} editor={editor} />}
      {page === 'queue' && <QueuePage me={me} />}
      {page === 'settings' && <SettingsPage {...{ me, editor }} tab={second} reload={load} />}
      {page === 'admin' && <Admin me={me} tab={second} />}
    </main></div>
}

/** One broken page should say so, and not leave an empty screen. */
class Safe extends Component<{ children: ReactNode }, { bad: boolean }> {
  state = { bad: false }
  static getDerivedStateFromError() { return { bad: true } }
  render() { return this.state.bad ? <div className="empty"><p>An error occurred on this page.</p><button onClick={() => location.reload()}>Reload</button></div> : this.props.children }
}
createRoot(document.getElementById('root')!).render(<Safe><App /><Toasts /></Safe>)
