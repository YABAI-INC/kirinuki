import { ReactNode, useEffect, useState } from 'react'
import { ago, api, bytes, Editor, IndexOpts, Me, Nle, plural } from './api'
import { FORMATS, PLACING, PlacingOptions, SHORT } from './clips'
import { IndexOptions } from './IndexOptions'
import { SearchModel } from './Hardware'
import { LibraryPage } from './Library'
import { Computer } from './Local'
import { AddFolder, Connections } from './Storage'
import { ACCENTS, keep, LOOK, read, TONES } from './theme'
import { attempt, Confirm, Copy, Form, Modal, Range, Section, Select, Tabs, Text, toast, useStored } from './ui'

const TABS = { account: 'Account', computer: 'This computer', security: 'Security', editor: 'Editor', apps: 'Apps', folders: 'Folders', library: 'Library', look: 'Appearance' }
type Tab = keyof typeof TABS
type Session = { id: number; agent: string; ip: string; created: number; seen: number; here: boolean }
type Program = { id: number; kind: string; detail: string; created: number; seen: number | null; online: boolean; version: string | null }
type Event = { at: number; action: string; detail: string; ip: string }
type Access = { sessions: Session[]; programs: Program[]; activity: Event[] }

export function SettingsPage({ me, editor, tab: wanted, reload }: { me: Me; editor: Editor | null; tab?: string; reload: () => Promise<void> }) {
  const own = me.local && ['localhost', '127.0.0.1'].includes(location.hostname)
  const tabs = Object.fromEntries(Object.entries(TABS).filter(([k]) => k !== 'computer' || own)) as typeof TABS
  const tab = wanted === 'premiere' ? 'editor' : wanted  // older panels link to that name
  const at: Tab = tab && tab in tabs ? tab as Tab : 'account'
  const [access, setAccess] = useState<Access | null>(null)
  const load = () => attempt(async () => setAccess(await api<Access>('GET', '/me/access')))
  useEffect(() => { load() }, [at, editor?.linked, editor?.connected])
  return <div className="settings"><header className="head"><h1>Settings</h1></header><Tabs at={at} tabs={tabs} base="settings" />
    {at === 'account' && <Account me={me} reload={reload} />}
    {at === 'computer' && <Computer me={me} reload={reload} />}
    {at === 'security' && <Security me={me} access={access} load={load} reload={reload} />}
    {at === 'editor' && editor && <EditorPage editor={editor} programs={access?.programs ?? []} load={load} />}
    {at === 'apps' && <Apps programs={access?.programs.filter(p => p.kind === 'assistant') ?? []} load={load} />}
    {at === 'folders' && <>{me.admin && <Folders me={me} reload={reload} />}<Network me={me} reload={reload} /></>}
    {at === 'library' && <>{me.admin && <SearchModel />}<LibraryPage reload={reload} /></>}
    {at === 'look' && <Look />}</div>
}

function Account({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [name, setName] = useState(me.name), [email, setEmail] = useState(me.email ?? ''), [pw, setPw] = useState(''), [gone, setGone] = useState(false)
  const s = me.stats, other = email.trim() !== (me.email ?? '')
  return <>
    <Section title="Profile"><Form button="Save" send={async () => { const r = await api<{ confirm: string | null }>('PATCH', '/me', { name, email: other ? email : undefined, password: pw }); setPw(''); await reload(); setEmail(e => r.confirm && me.email_ok ? me.email ?? '' : e); toast(r.confirm ? `Saved. Open the link we sent to ${r.confirm} to confirm it.` : 'Saved') }}>
      <Text label="Name" required maxLength={40} autoComplete="username"  hint="You can sign in with this or your email" value={name} set={setName} />
      <Text label="Email" type="email" required={!!me.email} maxLength={200} autoComplete="email" value={email} set={setEmail} hint={!me.email ? 'Add one, so you can reset your password' : me.email_ok ? 'Confirmed. A new address replaces it once you confirm that one.' : me.mail ? 'Not confirmed, so it cannot be used to sign in or reset your password' : 'Not confirmed. This server cannot send email.'} />
      {other && <Text label="Your password" type="password" required autoComplete="current-password" hint="Needed to change your email" value={pw} set={setPw} />}</Form>
      {me.mail && me.email && !me.email_ok && !other && <button onClick={() => attempt(() => api('POST', '/me/confirm'), 'Sent. Check your email.')}>Send the confirmation again</button>}</Section>
    <Section title="Storage" about="Videos in linked folders do not count towards your limit.">
      {me.quota !== null && <div className="meter big"><i style={{ width: `${Math.min(100, 100 * me.used / Math.max(1, me.quota))}%` }} /></div>}
      <dl><div><dt>Uploaded</dt><dd>{bytes(me.used)}{me.quota !== null && ` of ${bytes(me.quota)}`}</dd></div><div><dt>All videos</dt><dd>{plural(s.videos, 'video')}, {plural(Math.round(s.seconds / 3600), 'hour')}, {bytes(s.bytes)}</dd></div>
        <div><dt>Searchable by picture</dt><dd>{s.indexed} of {plural(s.videos, 'video')}, {plural(s.shots, 'shot')}</dd></div><div><dt>Lines of dialogue</dt><dd>{s.lines.toLocaleString()}</dd></div><div><dt>Search data</dt><dd>{bytes(s.index_bytes)}</dd></div></dl></Section>
    <Section title="Your data" about="A file with your account details, video list, bins and activity."><a className="button" href="/api/me/export" download>Download my data</a><small><a href="#/terms">Terms of use</a> and <a href="#/privacy">privacy notice</a></small></Section>
    <Section title="Delete account" about="Removes your uploads, search data and bins for good. Files in linked folders stay where they are."><button onClick={() => setGone(true)}>Delete my account</button></Section>
    {gone && <Confirm title="Delete your account?" button="Delete everything" close={() => setGone(false)} go={async () => { await api('POST', '/me/delete', { password: pw }); await reload() }}><p>This cannot be undone.</p><Text label="Your password" type="password" required autoComplete="current-password" value={pw} set={setPw} /></Confirm>}</>
}

const browser = (a: string) => `${/^Kirinuki/.test(a) ? 'Command line' : /Edg\//.test(a) ? 'Edge' : /OPR\//.test(a) ? 'Opera' : /Firefox\//.test(a) ? 'Firefox' : /Chrome\//.test(a) ? 'Chrome' : /Safari\//.test(a) ? 'Safari' : 'Browser'} on ${/Windows/.test(a) ? 'Windows' : /Android/.test(a) ? 'Android' : /iPhone|iPad/.test(a) ? 'iOS' : /Mac OS/.test(a) ? 'Mac' : /Linux/.test(a) ? 'Linux' : 'an unknown system'}`

function Security({ me, access, load, reload }: { me: Me; access: Access | null; load: () => void; reload: () => Promise<void> }) {
  const [pw, setPw] = useState({ old: '', new: '' })
  return <>
    <Section title="Password" about="Changing it signs you out everywhere and disconnects your editing program and other apps."><Form button="Change password" send={async () => { await api('POST', '/password', pw); await reload(); toast('Password changed. Sign in again.') }}>
      <input type="text" hidden autoComplete="username" readOnly value={me.name} />
      <Text label="Current password" type="password" required autoComplete="current-password" value={pw.old} set={old => setPw({ ...pw, old })} />
      <Text label="New password" type="password" required minLength={8} autoComplete="new-password" hint="At least 8 characters" value={pw.new} set={n => setPw({ ...pw, new: n })} /></Form></Section>
    <Section title="Where you are signed in"><ul className="table">{access?.sessions.map(s => <li key={s.id}><div><span className="name">{browser(s.agent)}</span><small>{s.here ? 'This browser' : `Last used ${ago(s.seen)}`}{s.ip && `, from ${s.ip}`}</small></div>
      {!s.here && <button onClick={() => attempt(async () => { await api('DELETE', `/me/sessions/${s.id}`); load() }, 'Signed out')}>Sign out</button>}</li>)}</ul>
      {(access?.sessions.length ?? 0) > 1 && <button onClick={() => attempt(async () => { await api('POST', '/me/sessions/others'); load() }, 'Signed out everywhere else')}>Sign out everywhere else</button>}</Section>
    <Section title="Recent activity"><Activity events={access?.activity ?? []} /></Section></>
}

export const Activity = ({ events }: { events: (Event & { who?: string })[] }) =>
  <ul className="table events">{events.map((e, i) => <li key={i}><time title={new Date(e.at * 1000).toLocaleString()}>{ago(e.at)}</time><div><span>{e.who && <b>{e.who} </b>}{e.action}</span>{e.detail && <small>{e.detail}</small>}</div><small>{e.ip}</small></li>)}</ul>

const ABOUT: Record<Nle, string> = {
  premiere: 'Clips go straight onto your timeline, through a panel you install once.', resolve: 'Straight onto your timeline in Resolve Studio, through a script. The free edition imports a timeline file.',
  finalcut: 'Imports a timeline file. On the Mac that Kirinuki runs on, it opens by itself.', avid: 'Imports a timeline, or a list of clips with your notes.', other: 'Timeline files that most programs can import: OpenTimelineIO, XML, EDL and a spreadsheet.' }
const STEPS: Partial<Record<Nle, { title: string; about: string; url: string; run: ReactNode; open: ReactNode }>> = {
  premiere: { title: 'Install the panel', about: 'Works with Premiere Pro 2018 (12.0) and later, on Windows and Mac.', url: '/api/premiere/panel.zip',
    run: <>The installer turns on Premiere's setting for panels from outside Adobe's store; the uninstaller can turn it off again.</>, open: <>Restart Premiere, then open Window &gt; Extensions &gt; Kirinuki.</> },
  resolve: { title: 'Install the script', about: 'For DaVinci Resolve Studio 18 and later, and the free edition up to version 21.0. On Windows, Mac and Linux.', url: '/api/editors/resolve.zip',
    run: <>Resolve needs Python 3 to run scripts. Get it from <a href="https://www.python.org/downloads/" target="_blank" rel="noreferrer">python.org</a> if you do not have it.</>, open: <>In Resolve, open Workspace &gt; Scripts &gt; Kirinuki. Leave its small window open while you work.</> } }

function EditorPage({ editor: e, programs, load }: { editor: Editor; programs: Program[]; load: () => void }) {
  const [o, set] = useStored('placing', PLACING), mine = programs.filter(p => p.kind === e.to), s = STEPS[e.to], here = e.install.includes(e.to), [put, setPut] = useState('')
  const old = mine.some(p => p.online && p.version !== e.latest)
  return <>
    {old && <p className="notice">{e.short} has an older version of Kirinuki's {e.to === 'premiere' ? 'panel' : 'script'}. {here ? 'Install' : 'Download'} it again to update it.</p>}
    <Section title="Editing program" about="Where Send to puts your clips. This browser remembers it."><div className="choices" role="radiogroup" aria-label="Editing program">{(Object.keys(e.programs) as Nle[]).map(k =>
      <label key={k}><input type="radio" name="nle" checked={e.to === k} onChange={() => { setPut(''); e.choose(k) }} /><span>{k === 'other' ? 'Another program' : e.programs[k]!.name}<small>{ABOUT[k]}</small></span></label>)}</div></Section>
    {s ? <>
      <Section title={s.title} about={s.about}>
        {e.to === 'resolve' && <p className="notice">From version 21.1 on, the free edition of Resolve no longer runs scripts like this one. Skip this part there: Send to Resolve makes a timeline file instead.</p>}
        <ol className="steps">{here ? <li><b>1</b><div>Install it on this computer.<button className="primary" onClick={() => attempt(async () => setPut((await api<{ path: string }>('POST', '/editors/install', { to: e.to })).path), 'Installed')}>{put ? 'Install again' : 'Install'}</button>{put && <small>It is in {put}.</small>}<small>{s.run}</small></div></li> :
          <><li><b>1</b><div>Download and extract the zip file.<a className="button primary" href={s.url} download>Download for {e.short}</a></div></li>
            <li><b>2</b><div>Run the installer for your system.<small>Windows may warn that the file is from the internet: choose More info, then Run anyway. {s.run}</small></div></li></>}
          <li><b>{here ? 2 : 3}</b><div>{s.open}</div></li>
          <li><b>{here ? 3 : 4}</b><div>Press Connect there and confirm the code that opens here.<small>Nothing opened? <a href="#/link">Type the code yourself</a>.</small></div></li></ol></Section>
      <Section title="Linked computers" about="If several are open, clips go to the one opened last."><Programs list={mine} none={`${e.short} is not linked yet.`} load={load} /></Section>
      <Section title="When you send a clip" about={`Used by the ${e.short} button on search results.`}><PlacingOptions o={o} set={set} to={e.to} /></Section></> :
      <Section title="How it works" about={`There is nothing to install${e.to === 'other' ? '' : ` in ${e.short}`}.`}><ol className="steps">
        <li><b>1</b><div>Choose Send to {e.short} on a clip, a selection or a whole bin.<small>{e.beside ? 'The timeline and its clips are written to the Kirinuki folder in your videos.' : `You get a zip file with the clips in ${FORMATS[e.programs[e.to]?.format ?? 'h264'].split(',')[0]} and the timeline (${e.programs[e.to]?.files.map(x => '.' + x).join(', ')}).`}</small></div></li>
        <li><b>2</b><div>Open it in {e.to === 'other' ? 'your program' : e.short}.<small>{e.programs[e.to]?.how}</small></div></li></ol></Section>}</>
}

function Programs({ list, none, load }: { list: Program[]; none: string; load: () => void }) {
  return list.length ? <ul className="table">{list.map(p => <li key={p.id}><div><span className="name">{p.detail || (p.kind === 'assistant' ? 'AI assistant' : SHORT[p.kind as Nle])}</span><small>{p.online ? 'Connected now' : `Last used ${ago(p.seen)}`}, linked {ago(p.created)}</small></div>
    <button onClick={() => attempt(async () => { await api('DELETE', `/me/programs/${p.id}`); load() }, 'Disconnected')}>Disconnect</button></li>)}</ul> : <p>{none}</p>
}

function Apps({ programs, load }: { programs: Program[]; load: () => void }) {
  const [name, setName] = useState(''), [made, setMade] = useState<{ key: string; url: string } | null>(null)
  return <>
    <Section title="AI assistants" about="Any AI assistant that supports MCP (Model Context Protocol) can search your videos, look at the results, save clips to bins and place them in Premiere or Resolve. It cannot delete videos or change your account.">
      <Form className="inline" button="Make a key" send={async () => { setMade(await api('POST', '/me/assistant', { name })); load() }}><Text label="Name" required maxLength={60} placeholder="Which assistant this is for" value={name} set={setName} /></Form></Section>
    <Section title="Keys in use"><Programs list={programs} none="No AI assistant has a key." load={load} /></Section>
    {made && <Modal title="Your new key" close={() => setMade(null)}><p>Copy it now. It is not shown again.</p>
      <div className="stack"><p>In your assistant's settings, add a remote MCP server (streamable HTTP) with this address and header.</p><div><span>Address</span><Copy text={made.url} /></div><div><span>Header</span><Copy text={`Authorization: Bearer ${made.key}`} /></div>
        <div><span>Or, for assistants with a settings file</span><Copy text={JSON.stringify({ mcpServers: { kirinuki: { type: 'http', url: made.url, headers: { Authorization: `Bearer ${made.key}` } } } })} /></div></div></Modal>}</>
}

function Network({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [pick, setPick] = useState(0)
  return <Section title="Network and cloud" about="Storage somewhere else: Google Drive, a NAS, a shared folder. Add its folders to the file list on the Search page to work directly on the files there, or keep a folder in sync with it. Linked files stay where they are and are not compressed; only search data is kept on our side.">
    <Connections me={me} pick={setPick} />{pick > 0 && <AddFolder me={me} connection={pick} close={() => setPick(0)} done={reload} />}</Section>
}

type Folder = { id: number; path: string; videos: number }
function Folders({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [folders, setFolders] = useState<Folder[]>([]), [linking, setLinking] = useState(false), [path, setPath] = useState(''), [opts, setOpts] = useState<IndexOpts>(me.defaults), [busy, setBusy] = useState(false), [drop, setDrop] = useState<Folder | null>(null)
  const load = async () => { setFolders(await api<Folder[]>('GET', '/folders')); await reload() }
  useEffect(() => { attempt(load) }, [])
  type Found = { total: number; added: number; removed: number; failed: string[] }
  const report = (r: Found) => toast(`Found ${plural(r.total, 'video')}: ${r.added} new, ${r.removed} gone${r.failed.length ? `, ${r.failed.length} unreadable` : ''}.`)
  return <Section title="Linked folders" about="On the server Kirinuki runs on. Videos in a linked folder stay where they are. Only you can see them.">
    <ul className="table">{folders.map(f => <li key={f.id}><div><span className="name">{f.path}</span><small>{plural(f.videos, 'video')}</small></div><button disabled={busy} onClick={async () => { setBusy(true); await attempt(async () => { report(await api<Found>('POST', `/folders/${f.id}/scan`)); await load() }); setBusy(false) }}>Scan for changes</button><button disabled={busy} onClick={() => setDrop(f)}>Unlink</button></li>)}</ul>
    <button className="primary" onClick={() => setLinking(true)}>Link a folder</button>
    {drop && <Confirm title="Unlink this folder?" button="Unlink" close={() => setDrop(null)} go={async () => { await api('DELETE', `/folders/${drop.id}`); await load() }}><p>{drop.path}</p><p>Files stay on disk. The search data for {plural(drop.videos, 'video')} is removed, along with any clips from them in your bins.</p></Confirm>}
    {linking && <Modal title="Link a folder" close={() => setLinking(false)} wide><Form button="Link folder" send={async () => { report(await api<Found>('POST', '/folders', { path, opts })); await load(); setLinking(false) }}>
      <Text label="Folder path" required autoFocus value={path} set={setPath} placeholder="/mnt/d/Videos" hint="Subfolders are included and become collections. In WSL, D:\Videos is /mnt/d/Videos." /><IndexOptions o={opts} set={setOpts} photos compress /></Form></Modal>}</Section>
}

function Look() {
  const [l, setL] = useState(read), up = (x: Partial<typeof l>) => { const n = { ...l, ...x }; setL(n); keep(n) }
  return <Section title="Appearance" about="For this browser only."><Select label="Colours" value={l.mode} options={[['', 'Same as this computer'], ['dark', 'Dark'], ['light', 'Light']]} set={v => up({ mode: v as typeof l.mode })} />
    <Select label="Background" value={l.tone} options={TONES} set={tone => up({ tone })} />
    <fieldset className="swatches"><legend>Accent</legend>{ACCENTS.map(([c, n]) => <label key={c} title={n}><input type="radio" name="accent" aria-label={n} checked={l.accent === c} onChange={() => up({ accent: c })} /><i style={{ background: c }} /></label>)}
      <label title="Another colour" className="own"><input type="color" aria-label="Another colour" value={l.accent} onChange={e => up({ accent: e.target.value })} /></label></fieldset>
    <Range label="Text size" value={l.text} set={text => up({ text })} min={12} max={20} step={1} show={n => n === LOOK.text ? 'Usual' : `${Math.round(100 * n / LOOK.text)}%`} />
    <button onClick={() => up(LOOK)}>Reset</button></Section>
}
