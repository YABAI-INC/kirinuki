import { ReactNode, useEffect, useState } from 'react'
import { ago, api, bytes, Editor, IndexOpts, Me, Nle, plural } from './api'
import { FORMATS, PLACING, PlacingOptions, SHORT } from './clips'
import { IndexOptions } from './IndexOptions'
import { SearchModel } from './Hardware'
import { LibraryPage } from './Library'
import { Computer } from './Local'
import { AddFolder, Connections, LinkedCompress, useLinked } from './Storage'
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
    <Section title="Profile"><Form button="Save" send={async () => { const r = await api<{ confirm: string | null }>('PATCH', '/me', { name, email: other ? email : undefined, password: pw }); setPw(''); await reload(); setEmail(e => r.confirm && me.email_ok ? me.email ?? '' : e); toast(r.confirm ? `Saved. A verification link was sent to ${r.confirm}.` : 'Saved') }}>
      <Text label="Name" required maxLength={40} autoComplete="username"  hint="Can be used to sign in, as can your email address" value={name} set={setName} />
      <Text label="Email" type="email" required={!!me.email} maxLength={200} autoComplete="email" value={email} set={setEmail} hint={!me.email ? 'Required for password resets' : me.email_ok ? 'Verified. A new address takes effect after verification.' : me.mail ? 'Not verified. It cannot be used to sign in or reset your password.' : 'Not verified. Email is not configured on this server.'} />
      {other && <Text label="Your password" type="password" required autoComplete="current-password" hint="Required to change your email address" value={pw} set={setPw} />}</Form>
      {me.mail && me.email && !me.email_ok && !other && <button onClick={() => attempt(() => api('POST', '/me/confirm'), 'Sent. Check your email.')}>Resend verification email</button>}</Section>
    <Section title="Storage" about="Videos in linked folders do not count toward your quota.">
      {me.quota !== null && <div className="meter big"><i style={{ width: `${Math.min(100, 100 * me.used / Math.max(1, me.quota))}%` }} /></div>}
      <dl><div><dt>Uploaded</dt><dd>{bytes(me.used)}{me.quota !== null && ` of ${bytes(me.quota)}`}</dd></div><div><dt>All videos</dt><dd>{plural(s.videos, 'video')}, {plural(Math.round(s.seconds / 3600), 'hour')}, {bytes(s.bytes)}</dd></div>
        <div><dt>Visually indexed</dt><dd>{s.indexed} of {plural(s.videos, 'video')}, {plural(s.shots, 'shot')}</dd></div><div><dt>Dialogue lines</dt><dd>{s.lines.toLocaleString()}</dd></div><div><dt>Search index</dt><dd>{bytes(s.index_bytes)}</dd></div></dl></Section>
    <Section title="Your data" about="Exports your account details, video list, bins and activity log."><a className="button" href="/api/me/export" download>Download my data</a><small><a href="#/terms">Terms of use</a> and <a href="#/privacy">privacy notice</a></small></Section>
    <Section title="Delete account" about="Permanently deletes your uploads, index data and bins. Files in linked folders are not affected."><button onClick={() => setGone(true)}>Delete my account</button></Section>
    {gone && <Confirm title="Delete your account?" button="Delete account" close={() => setGone(false)} go={async () => { await api('POST', '/me/delete', { password: pw }); await reload() }}><p>This cannot be undone.</p><Text label="Your password" type="password" required autoComplete="current-password" value={pw} set={setPw} /></Confirm>}</>
}

const browser = (a: string) => `${/^Kirinuki/.test(a) ? 'Command line' : /Edg\//.test(a) ? 'Edge' : /OPR\//.test(a) ? 'Opera' : /Firefox\//.test(a) ? 'Firefox' : /Chrome\//.test(a) ? 'Chrome' : /Safari\//.test(a) ? 'Safari' : 'Browser'} on ${/Windows/.test(a) ? 'Windows' : /Android/.test(a) ? 'Android' : /iPhone|iPad/.test(a) ? 'iOS' : /Mac OS/.test(a) ? 'Mac' : /Linux/.test(a) ? 'Linux' : 'unknown system'}`

function Security({ me, access, load, reload }: { me: Me; access: Access | null; load: () => void; reload: () => Promise<void> }) {
  const [pw, setPw] = useState({ old: '', new: '' })
  return <>
    <Section title="Password" about="Changing your password ends all sessions and disconnects your editing application and other apps."><Form button="Change password" send={async () => { await api('POST', '/password', pw); await reload(); toast('Password changed. Sign in again.') }}>
      <input type="text" hidden autoComplete="username" readOnly value={me.name} />
      <Text label="Current password" type="password" required autoComplete="current-password" value={pw.old} set={old => setPw({ ...pw, old })} />
      <Text label="New password" type="password" required minLength={8} autoComplete="new-password" hint="At least 8 characters" value={pw.new} set={n => setPw({ ...pw, new: n })} /></Form></Section>
    <Section title="Active sessions"><ul className="table">{access?.sessions.map(s => <li key={s.id}><div><span className="name">{browser(s.agent)}</span><small>{s.here ? 'Current session' : `Last used ${ago(s.seen)}`}{s.ip && `, from ${s.ip}`}</small></div>
      {!s.here && <button onClick={() => attempt(async () => { await api('DELETE', `/me/sessions/${s.id}`); load() }, 'Signed out')}>Sign out</button>}</li>)}</ul>
      {(access?.sessions.length ?? 0) > 1 && <button onClick={() => attempt(async () => { await api('POST', '/me/sessions/others'); load() }, 'All other sessions ended')}>Sign out all other sessions</button>}</Section>
    <Section title="Recent activity"><Activity events={access?.activity ?? []} /></Section></>
}

export const Activity = ({ events }: { events: (Event & { who?: string })[] }) =>
  <ul className="table events">{events.map((e, i) => <li key={i}><time title={new Date(e.at * 1000).toLocaleString()}>{ago(e.at)}</time><div><span>{e.who && <b>{e.who} </b>}{e.action}</span>{e.detail && <small>{e.detail}</small>}</div><small>{e.ip}</small></li>)}</ul>

const ABOUT: Record<Nle, string> = {
  premiere: 'Places clips directly on the timeline through an extension panel.', resolve: 'Places clips directly on the timeline in Resolve Studio through a script. The free edition imports a timeline file.',
  finalcut: 'Imports an FCPXML timeline, which opens automatically if Kirinuki runs on the same Mac.', avid: 'Imports an AAF timeline, or a clip list (ALE) with your notes.', other: 'Exports widely supported formats: OpenTimelineIO, XML, EDL and CSV.' }
const STEPS: Partial<Record<Nle, { title: string; about: string; url: string; run: ReactNode; open: ReactNode }>> = {
  premiere: { title: 'Install the panel', about: 'Works with Premiere Pro 2018 (12.0) and later, on Windows and Mac.', url: '/api/premiere/panel.zip',
    run: <>The installer enables unsigned extensions in Premiere Pro. The uninstaller can revert this.</>, open: <>Restart Premiere, then open Window &gt; Extensions &gt; Kirinuki.</> },
  resolve: { title: 'Install the script', about: 'For DaVinci Resolve Studio 18 and later, and the free edition up to version 21.0. On Windows, Mac and Linux.', url: '/api/editors/resolve.zip',
    run: <>Resolve requires Python 3 for scripting. If it is not installed, download it from <a href="https://www.python.org/downloads/" target="_blank" rel="noreferrer">python.org</a>.</>, open: <>In Resolve, open Workspace &gt; Scripts &gt; Kirinuki. Keep the script window open while you work.</> } }

function EditorPage({ editor: e, programs, load }: { editor: Editor; programs: Program[]; load: () => void }) {
  const [o, set] = useStored('placing', PLACING), mine = programs.filter(p => p.kind === e.to), s = STEPS[e.to], here = e.install.includes(e.to), [put, setPut] = useState('')
  const old = mine.some(p => p.online && p.version !== e.latest)
  return <>
    {old && <p className="notice">{e.short} has an outdated version of the Kirinuki {e.to === 'premiere' ? 'panel' : 'script'}. {here ? 'Install' : 'Download'} it again to update it.</p>}
    <Section title="Editing application" about="Destination for Send to. Stored in this browser."><div className="choices" role="radiogroup" aria-label="Editing application">{(Object.keys(e.programs) as Nle[]).map(k =>
      <label key={k}><input type="radio" name="nle" checked={e.to === k} onChange={() => { setPut(''); e.choose(k) }} /><span>{k === 'other' ? 'Other application' : e.programs[k]!.name}<small>{ABOUT[k]}</small></span></label>)}</div></Section>
    {s ? <>
      <Section title={s.title} about={s.about}>
        {e.to === 'resolve' && <p className="notice">The free edition of Resolve does not support external scripts from version 21.1 onward. No installation is needed there: Send to Resolve creates a timeline file instead.</p>}
        <ol className="steps">{here ? <li><b>1</b><div>Install it on this computer.<button className="primary" onClick={() => attempt(async () => setPut((await api<{ path: string }>('POST', '/editors/install', { to: e.to })).path), 'Installed')}>{put ? 'Reinstall' : 'Install'}</button>{put && <small>Installed in {put}.</small>}<small>{s.run}</small></div></li> :
          <><li><b>1</b><div>Download and extract the ZIP file.<a className="button primary" href={s.url} download>Download for {e.short}</a></div></li>
            <li><b>2</b><div>Run the installer for your operating system.<small>If Windows SmartScreen appears, choose More info, then Run anyway. {s.run}</small></div></li></>}
          <li><b>{here ? 2 : 3}</b><div>{s.open}</div></li>
          <li><b>{here ? 3 : 4}</b><div>Select Connect in the panel, then confirm the code shown in your browser.<small>If no page opens, <a href="#/link">enter the code manually</a>.</small></div></li></ol></Section>
      <Section title="Connected computers" about="If several are active, clips are sent to the one opened most recently."><Programs list={mine} none={`${e.short} is not connected.`} load={load} /></Section>
      <Section title="Send settings" about={`Applied by the ${e.short} button on search results.`}><PlacingOptions o={o} set={set} to={e.to} /></Section></> :
      <Section title="How it works" about={`No installation is required${e.to === 'other' ? '' : ` in ${e.short}`}.`}><ol className="steps">
        <li><b>1</b><div>Choose Send to {e.short} on a clip, a selection or a whole bin.<small>{e.beside ? 'The timeline and its clips are saved to the Kirinuki folder in your Videos folder.' : `A ZIP file is downloaded with the clips in ${FORMATS[e.programs[e.to]?.format ?? 'h264'].split(',')[0]} and the timeline (${e.programs[e.to]?.files.map(x => '.' + x).join(', ')}).`}</small></div></li>
        <li><b>2</b><div>Open it in {e.to === 'other' ? 'your application' : e.short}.<small>{e.programs[e.to]?.how}</small></div></li></ol></Section>}</>
}

function Programs({ list, none, load }: { list: Program[]; none: string; load: () => void }) {
  return list.length ? <ul className="table">{list.map(p => <li key={p.id}><div><span className="name">{p.detail || (p.kind === 'assistant' ? 'AI assistant' : SHORT[p.kind as Nle])}</span><small>{p.online ? 'Connected' : `Last used ${ago(p.seen)}`}, connected {ago(p.created)}</small></div>
    <button onClick={() => attempt(async () => { await api('DELETE', `/me/programs/${p.id}`); load() }, 'Disconnected')}>Disconnect</button></li>)}</ul> : <p>{none}</p>
}

function Apps({ programs, load }: { programs: Program[]; load: () => void }) {
  const [name, setName] = useState(''), [made, setMade] = useState<{ key: string; url: string } | null>(null)
  return <>
    <Section title="AI assistants" about="AI assistants that support MCP (Model Context Protocol) can search your library, view results, save clips to bins and place them in Premiere Pro or Resolve. They cannot delete videos or modify your account.">
      <Form className="inline" button="Create API key" send={async () => { setMade(await api('POST', '/me/assistant', { name })); load() }}><Text label="Name" required maxLength={60} placeholder="Label to identify the assistant" value={name} set={setName} /></Form></Section>
    <Section title="Active keys"><Programs list={programs} none="No active keys." load={load} /></Section>
    {made && <Modal title="New API key" close={() => setMade(null)}><p>Copy the key now. It is shown only once.</p>
      <div className="stack"><p>In your AI assistant, add a remote MCP server (streamable HTTP) with this URL and header.</p><div><span>Address</span><Copy text={made.url} /></div><div><span>Header</span><Copy text={`Authorization: Bearer ${made.key}`} /></div>
        <div><span>Or use this configuration file entry</span><Copy text={JSON.stringify({ mcpServers: { kirinuki: { type: 'http', url: made.url, headers: { Authorization: `Bearer ${made.key}` } } } })} /></div></div></Modal>}</>
}

function Network({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [pick, setPick] = useState(0)
  return <Section title="Network and cloud storage" about="Connect Google Drive, a NAS or a network share. Add remote folders to the file list to work with the files in place, or keep a folder in sync. Linked files are not moved or compressed; only index data is stored on the server.">
    <Connections me={me} pick={setPick} />{pick > 0 && <AddFolder me={me} connection={pick} close={() => setPick(0)} done={reload} />}</Section>
}

type Folder = { id: number; path: string; videos: number }
function Folders({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [folders, setFolders] = useState<Folder[]>([]), [linking, setLinking] = useState(false), [path, setPath] = useState(''), [opts, setOpts] = useState<IndexOpts>(me.defaults), [busy, setBusy] = useState(false), [drop, setDrop] = useState<Folder | null>(null), [small, setSmall] = useLinked(me)
  const load = async () => { setFolders(await api<Folder[]>('GET', '/folders')); await reload() }
  useEffect(() => { attempt(load) }, [])
  type Found = { total: number; added: number; removed: number; failed: string[] }
  const report = (r: Found) => toast(`Found ${plural(r.total, 'video')}: ${r.added} new, ${r.removed} removed${r.failed.length ? `, ${r.failed.length} unreadable` : ''}.`)
  return <Section title="Linked folders" about="Folders on the machine that runs Kirinuki. Linked videos are indexed in place and are visible only to you.">
    <ul className="table">{folders.map(f => <li key={f.id}><div><span className="name">{f.path}</span><small>{plural(f.videos, 'video')}</small></div><button disabled={busy} onClick={async () => { setBusy(true); await attempt(async () => { report(await api<Found>('POST', `/folders/${f.id}/scan`)); await load() }); setBusy(false) }}>Scan for changes</button><button disabled={busy} onClick={() => setDrop(f)}>Unlink</button></li>)}</ul>
    <button className="primary" onClick={() => setLinking(true)}>Link folder</button>
    {drop && <Confirm title="Unlink this folder?" button="Unlink" close={() => setDrop(null)} go={async () => { await api('DELETE', `/folders/${drop.id}`); await load() }}><p>{drop.path}</p><p>The files are not deleted. The index data for {plural(drop.videos, 'video')} is removed, along with associated clips in your bins.</p></Confirm>}
    {linking && <Modal title="Link folder" close={() => setLinking(false)} wide><Form button="Link folder" send={async () => { report(await api<Found>('POST', '/folders', { path, opts: { ...opts, ...small.pick } })); await load(); setLinking(false) }}>
      <Text label="Folder path" required autoFocus value={path} set={setPath} placeholder="/mnt/d/Videos" hint="Subfolders are included and mapped to collections. In WSL, D:\Videos is /mnt/d/Videos." /><IndexOptions o={opts} set={setOpts} photos /><LinkedCompress me={me} v={small} set={setSmall} /></Form></Modal>}</Section>
}

function Look() {
  const [l, setL] = useState(read), up = (x: Partial<typeof l>) => { const n = { ...l, ...x }; setL(n); keep(n) }
  return <Section title="Appearance" about="Stored in this browser."><Select label="Color scheme" value={l.mode} options={[['', 'Follow system setting'], ['dark', 'Dark'], ['light', 'Light']]} set={v => up({ mode: v as typeof l.mode })} />
    <Select label="Background" value={l.tone} options={TONES} set={tone => up({ tone })} />
    <fieldset className="swatches"><legend>Accent</legend>{ACCENTS.map(([c, n]) => <label key={c} title={n}><input type="radio" name="accent" aria-label={n} checked={l.accent === c} onChange={() => up({ accent: c })} /><i style={{ background: c }} /></label>)}
      <label title="Custom color" className="own"><input type="color" aria-label="Custom color" value={l.accent} onChange={e => up({ accent: e.target.value })} /></label></fieldset>
    <Range label="Text size" value={l.text} set={text => up({ text })} min={12} max={20} step={1} show={n => n === LOOK.text ? 'Default' : `${Math.round(100 * n / LOOK.text)}%`} />
    <button onClick={() => up(LOOK)}>Reset</button></Section>
}
