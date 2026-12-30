import { useEffect, useState } from 'react'
import { ago, api, bytes, Me, plural, when } from './api'
import { HardwareSection, SearchModel } from './Hardware'
import { NewsSection } from './News'
import { Machines, StorageSection } from './Service'
import { Activity } from './Settings'
import { PRESET, SPEED } from './IndexOptions'
import { attempt, Confirm, Copy, Form, Modal, Range, Section, Select, Tabs, Text, toast, Toggle } from './ui'

const TABS = { people: 'Accounts', server: 'Server', storage: 'Storage', backups: 'Backups', activity: 'Activity', hardware: 'Hardware', log: 'Log' }
type Tab = keyof typeof TABS
type Person = { id: number; name: string; email: string | null; email_ok: number; waiting: number; admin: number; active: number; quota: number | null; created: number; seen: number | null; videos: number; uploaded: number; folder: string }
type Values = { signup: string; quota_gb: number; backups: boolean; keep_backups: number; scan_hours: number; compress_uploads: boolean; user_compress: boolean; compress_modern: boolean; compress_quality: number; compress_speed: string; user_encoder: boolean; lanes: number; storage: string; paused: boolean; work_here: boolean; operator: string; contact: string; country: string }
type Backup = { name: string; size: number; at: number }
type Overview = { version: string; settings: Values; mail: boolean; url: string; secure: boolean; working: boolean; queue: Record<string, number>; backups: Backup[]
  disk: Record<'free' | 'total' | 'database' | 'uploads' | 'cache' | 'backups', number>; activity: { at: number; who: string; action: string; detail: string; ip: string }[] }

export function Admin({ me, tab }: { me: Me; tab?: string }) {
  const at: Tab = tab && tab in TABS ? tab as Tab : 'people'
  const [d, setD] = useState<Overview | null>(null)
  const load = () => attempt(async () => setD(await api<Overview>('GET', '/admin')))
  useEffect(() => { load() }, [at])
  return <div className="settings"><header className="head"><h1>Admin</h1></header><Tabs at={at} tabs={TABS} base="admin" />
    {!d ? <p className="empty">Loading</p> : at === 'people' ? <People me={me} d={d} load={load} /> : at === 'server' ? <Server me={me} d={d} load={load} /> : at === 'backups' ? <Backups d={d} load={load} />
      : at === 'activity' ? <Section title="Activity" about="Retained for 180 days."><Activity events={d.activity} /></Section> : at === 'hardware' ? <><Machines here={d.settings.work_here} lanes={d.settings.lanes} load={load} /><SearchModel /><HardwareSection /></> : at === 'storage' ? <StorageSection /> : <Log />}</div>
}

type Invite = { id: number; note: string; admin: number; created: number; expires: number }
function People({ me, d, load }: { me: Me; d: Overview; load: () => void }) {
  const [people, setPeople] = useState<Person[]>([]), [invites, setInvites] = useState<Invite[]>([]), [link, setLink] = useState<[string, string, string?] | null>(null), [open, setOpen] = useState<Person | null>(null), [drop, setDrop] = useState<Person | null>(null)
  const [nu, setNu] = useState({ note: '', admin: false }), [quota, setQuota] = useState('')
  const get = async () => { setPeople(await api('GET', '/users')); setInvites(await api('GET', '/invites')) }
  useEffect(() => { attempt(get) }, [])
  const act = (f: () => Promise<unknown>, done: string) => attempt(async () => { await f(); await get(); setOpen(null) }, done)
  const set = (values: Partial<Values>) => attempt(async () => { await api('POST', '/admin/settings', { values }); load() }, 'Saved')
  return <>
    <Section title="Registration"><Select label="Account registration" value={d.settings.signup} set={signup => set({ signup })} options={[['open', 'Open registration'], ['invite', 'Invitation only'], ['off', 'Registration closed']]} hint={d.mail ? 'New users must verify their email address before they get access.' : 'Email is not configured, so new registrations require manual approval here. Invited users are approved automatically.'} />
      <Form className="inline" button="Create invitation" send={async () => { const r = await api<{ url: string; code: string }>('POST', '/invites', nu); setLink(['Invitation', r.url, r.code]); setNu({ note: '', admin: false }); await get() }}><Text label="Recipient" placeholder="Name, optional" maxLength={60} value={nu.note} set={note => setNu({ ...nu, note })} /><Toggle on={nu.admin} set={admin => setNu({ ...nu, admin })}>Grant administrator rights</Toggle></Form>
      {invites.length > 0 && <ul className="table">{invites.map(i => <li key={i.id}><div><span className="name">{i.note || 'Invitation'}{i.admin ? ', as admin' : ''}</span><small>Unused, expires {when(i.expires)}</small></div><button onClick={() => act(() => api('DELETE', `/invites/${i.id}`), 'Invitation revoked')}>Cancel</button></li>)}</ul>}</Section>
    <Section title={plural(people.length, 'user')} about="Shows storage use only. The contents of user libraries are not visible to administrators."><ul className="table">{people.map(p => <li key={p.id} className={p.active ? '' : 'dim'}><div><span className="name">{p.name}{p.id === me.id && ' (you)'}</span><small>{[p.admin ? 'Admin' : '', p.active ? '' : 'Suspended', p.waiting ? (d.mail ? 'Email not verified' : 'Pending approval') : '', plural(p.videos, 'video'), `${bytes(p.uploaded)} uploaded`, `last seen ${ago(p.seen)}`].filter(Boolean).join(', ')}</small></div>
      {p.waiting > 0 && <button onClick={() => act(() => api('PATCH', `/users/${p.id}`, { let_in: true }), `${p.name} approved`)}>Approve</button>}<button onClick={() => { setOpen(p); setQuota(p.quota === null ? '' : String(p.quota / 1e9)) }}>Manage</button></li>)}</ul></Section>
    {link && <Modal title={link[0]} close={() => setLink(null)}><p>Single use. Send it over a private channel.</p><div className="stack"><div><span>Link</span><Copy text={link[1]} /></div>{link[2] && <div><span>Or as a connection code for the desktop app</span><Copy text={link[2]} /></div>}</div></Modal>}
    {open && <Modal title={open.name} close={() => setOpen(null)}><p>{open.email ? `${open.email}, ${open.email_ok ? 'verified' : 'not verified'}` : 'No email'}, registered {when(open.created)}</p>{open.folder && <p><small>User folder: {open.folder}</small></p>}
      <Form className="inline" button="Save limit" send={() => act(() => api('PATCH', `/users/${open.id}`, { quota: quota === '' ? -1 : +quota * 1e9 }), 'Saved')}><Text label="Storage limit in GB" type="number" min={0} step="any" placeholder={open.admin ? 'No limit' : `Default: ${d.settings.quota_gb}`} value={quota} set={setQuota} /></Form>
      {open.id !== me.id && <div className="tools"><button onClick={() => attempt(async () => { const r = await api<{ url: string }>('POST', `/users/${open.id}/reset`); setOpen(null); setLink(['Password reset link', r.url]) })}>Password reset link</button>
        <button onClick={() => act(() => api('PATCH', `/users/${open.id}`, { admin: !open.admin }), 'Saved')}>{open.admin ? 'Revoke administrator rights' : 'Grant administrator rights'}</button>
        <button onClick={() => act(() => api('PATCH', `/users/${open.id}`, { active: !open.active }), 'Saved')}>{open.active ? 'Suspend' : 'Reactivate'}</button><button onClick={() => { setDrop(open); setOpen(null) }}>Delete</button></div>}</Modal>}
    {drop && <Confirm title={`Delete ${drop.name}?`} button="Delete account" close={() => setDrop(null)} go={async () => { await api('DELETE', `/users/${drop.id}`); await get() }}><p>{drop.name}’s account, bins, index data and {bytes(drop.uploaded)} of uploaded videos are permanently deleted.</p></Confirm>}</>
}

function Server({ me, d, load }: { me: Me; d: Overview; load: () => void }) {
  const [v, setV] = useState(d.settings), [to, setTo] = useState(me.email ?? '')
  return <>
    <Section title="State"><dl><div><dt>Version</dt><dd>{d.version}</dd></div>
      <div><dt>Address</dt><dd>{d.url}<small>{d.secure ? 'Encrypted' : /\/\/(localhost|127\.)/.test(d.url) ? 'Reachable from this computer only' : 'Not encrypted. See docs/HOSTING.md.'}</small></dd></div>
      <div><dt>Email</dt><dd>{d.mail ? 'Configured' : 'Not configured'}<small>{!d.mail && 'New accounts need manual approval, and password resets require a link that you issue.'}</small></dd></div>
      <div><dt>Worker</dt><dd>{d.settings.paused ? 'Paused' : d.working ? 'Running' : 'Idle'}<small>{plural((d.queue.queued ?? 0) + (d.queue.running ?? 0), 'task')} remaining{d.queue.error ? `, ${d.queue.error} failed` : ''}</small></dd></div>
      <div><dt>Disk</dt><dd>{bytes(d.disk.free)} free of {bytes(d.disk.total)}<small>Uploads {bytes(d.disk.uploads)}, database {bytes(d.disk.database)}, backups {bytes(d.disk.backups)}, clip cache {bytes(d.disk.cache)}</small></dd></div></dl></Section>
    <NewsSection />
    <Section title="Email" about="Used for address verification and password resets.">{d.mail ? <Form className="inline" button="Send test email" send={async () => { await api('POST', '/admin/mail', { to }); toast(`Sent to ${to}`) }}><Text label="Recipient" type="email" required value={to} set={setTo} /></Form>
      : <p>Add your SMTP server to <code>data/env</code> as shown below, then restart Kirinuki. Percent-encode special characters in the password, for example %40 for @.<code className="sample">KIRINUKI_SMTP=smtp://user:password@mail.example.com:587?from=clips@example.com</code></p>}</Section>
    <Section title="Service operator" about={<>Shown in the <a href="#/terms">terms</a> and the <a href="#/privacy">privacy notice</a>. Both texts are templates that describe how the app handles data, not legal advice. Have them reviewed before you offer the service publicly.</>}>
      <Form button="Save" send={async () => { await api('POST', '/admin/settings', { values: { operator: v.operator, contact: v.contact, country: v.country } }); load(); toast('Saved') }}><Text label="Name or company" maxLength={200} value={v.operator} set={operator => setV({ ...v, operator })} /><Text label="Contact" maxLength={200} value={v.contact} set={contact => setV({ ...v, contact })} hint="Public contact email address" /><Text label="Address and country" maxLength={200} value={v.country} set={country => setV({ ...v, country })} /></Form></Section>
    <Section title="Settings"><Form button="Save" send={async () => { await api('POST', '/admin/settings', { values: { quota_gb: v.quota_gb, backups: v.backups, keep_backups: v.keep_backups, scan_hours: v.scan_hours, compress_uploads: v.compress_uploads, user_compress: v.user_compress, compress_modern: v.compress_modern, compress_quality: v.compress_quality, compress_speed: v.compress_speed, user_encoder: v.user_encoder, storage: v.storage } }); load() }}>
      <Text label="Default upload quota per user (GB)" type="number" min={0} step="any" required value={String(v.quota_gb)} set={s => setV({ ...v, quota_gb: +s })} hint="Administrators are exempt. The quota can be overridden for individual accounts." />
      <Select label="Scan linked folders for new files" value={String(v.scan_hours)} set={s => setV({ ...v, scan_hours: +s })} options={[['0', 'Manually'], ['1', 'Every hour'], ['6', 'Every 6 hours'], ['24', 'Every day']]} hint="Automatic scans add new videos and never remove existing entries." />
      <Toggle on={v.compress_uploads} set={compress_uploads => setV({ ...v, compress_uploads })} hint="The default for all uploads. Users are informed before uploading. A video is replaced only if this saves at least 15% and leaves search results unchanged.">Compress uploads</Toggle>
      <Toggle on={v.compress_modern} set={compress_modern => setV({ ...v, compress_modern })} hint="Applies wherever compression is on. These formats are already compressed efficiently. HEVC videos can often still be reduced, AV1 videos rarely, and each additional pass lowers quality.">Compress HEVC and AV1 videos</Toggle>
      <Range label="Compression quality (CQ)" value={44 - v.compress_quality} set={n => setV({ ...v, compress_quality: 44 - n })} min={8} max={26} step={1} hint="Higher values preserve more detail and save less space. Default: 18." />
      <Select label="Encoder preset" value={v.compress_speed} set={compress_speed => setV({ ...v, compress_speed })} options={SPEED} hint={PRESET} />
      <Toggle on={v.user_compress} set={user_compress => setV({ ...v, user_compress })} hint="Lets users turn compression on or off for their own uploads, include HEVC and AV1 videos, and cancel queued compression. When off, only administrators can.">Allow users to turn compression on or off</Toggle>
      <Toggle on={v.user_encoder} set={user_encoder => setV({ ...v, user_encoder })} hint="Lets users choose the compression quality and encoder preset for their own videos. When off, the values above apply.">Allow users to change encoder settings</Toggle>
      <Select label="Storage connections allowed for non-administrators" value={v.storage} set={storage => setV({ ...v, storage })} options={[['off', 'None'], ['cloud', 'Google Drive, OneDrive and Dropbox'], ['public', 'Cloud services and servers with a public address'], ['near', 'Also devices on the local network, for users on that network'], ['any', 'All, including the local network from anywhere']]} hint="Users on the same network as this server can reach its devices anyway, so they may add them by default. The last option also lets users from outside reach devices on this network. Enable it only if you trust all users." />
      <Toggle on={v.backups} set={backups => setV({ ...v, backups })} hint="Covers accounts, bins, names and the search index, but not videos. A backup is always created before an update, regardless of this setting.">Daily backups</Toggle>
      {v.backups && <Range label="Backups to retain" min={1} max={30} step={1} value={v.keep_backups} set={n => setV({ ...v, keep_backups: n })} />}</Form></Section></>
}

function Backups({ d, load }: { d: Overview; load: () => void }) {
  return <Section title="Backups" about="Snapshots of accounts, bins and the search index. Videos are not included. Snapshots are stored on the same disk, so download a copy regularly.">
    <Toggle on={d.settings.backups} set={backups => attempt(async () => { await api('POST', '/admin/settings', { values: { backups } }); load() })} hint={d.settings.backups ? `The newest ${d.settings.keep_backups} are retained. Configure this under Server.` : 'Existing backups are kept until newer ones replace them.'}>Daily backups</Toggle>
    <ul className="table">{d.backups.map(b => <li key={b.name}><div><span className="name">{when(b.at)}</span><small>{bytes(b.size)}{b.name.startsWith('before-upgrade') && ', before upgrade'}</small></div><a className="button" href={`/api/admin/backups/${b.name}`} download>Download</a></li>)}</ul>
    <Form button="Back up now" send={async () => { await api('POST', '/admin/backup'); load() }}>{null}</Form><p>To restore a backup, stop the app and run <code>./python.sh -m kirinuki restore FILE</code></p></Section>
}

function Log() {
  const [which, setWhich] = useState('kirinuki'), [lines, setLines] = useState<string[]>([])
  const load = () => attempt(async () => setLines(await api<string[]>('GET', `/admin/log?which=${which}`)))
  useEffect(() => { load() }, [which])
  return <Section title="Log" about="Error messages include a reference ID. Search for it here."><div className="inline"><Select label="Source" value={which} set={setWhich} options={[['kirinuki', 'Application'], ['worker', 'Worker']]} /><button onClick={load}>Refresh</button></div>
    <pre className="log" tabIndex={0}>{lines.length ? [...lines].join('\n') : 'The log is empty.'}</pre></Section>
}
