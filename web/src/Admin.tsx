import { useEffect, useState } from 'react'
import { ago, api, bytes, Me, plural, when } from './api'
import { HardwareSection, SearchModel } from './Hardware'
import { NewsSection } from './News'
import { Machines, StorageSection } from './Service'
import { Activity } from './Settings'
import { attempt, Confirm, Copy, Form, Modal, Range, Section, Select, Tabs, Text, toast, Toggle } from './ui'

const TABS = { people: 'Accounts', server: 'Server', storage: 'Storage', backups: 'Backups', activity: 'Activity', hardware: 'Hardware', log: 'Log' }
type Tab = keyof typeof TABS
type Person = { id: number; name: string; email: string | null; email_ok: number; waiting: number; admin: number; active: number; quota: number | null; created: number; seen: number | null; videos: number; uploaded: number }
type Values = { signup: string; quota_gb: number; keep_backups: number; scan_hours: number; compress_uploads: boolean; compress_quality: number; storage: string; paused: boolean; work_here: boolean; operator: string; contact: string; country: string }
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
      : at === 'activity' ? <Section title="Activity" about="Kept for 180 days."><Activity events={d.activity} /></Section> : at === 'hardware' ? <><Machines here={d.settings.work_here} load={load} /><SearchModel /><HardwareSection /></> : at === 'storage' ? <StorageSection /> : <Log />}</div>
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
    <Section title="Joining"><Select label="Who can create an account" value={d.settings.signup} set={signup => set({ signup })} options={[['open', 'Anybody who can open this page'], ['invite', 'People with an invitation'], ['off', 'Nobody']]} hint={d.mail ? 'New people confirm their email address before they can do anything.' : 'Email is not set up, so people who sign up wait here until you let them in. People you invite do not.'} />
      <Form className="inline" button="Make invitation" send={async () => { const r = await api<{ url: string; code: string }>('POST', '/invites', nu); setLink(['Invitation', r.url, r.code]); setNu({ note: '', admin: false }); await get() }}><Text label="Invitation for" placeholder="Name, optional" maxLength={60} value={nu.note} set={note => setNu({ ...nu, note })} /><Toggle on={nu.admin} set={admin => setNu({ ...nu, admin })}>As admin</Toggle></Form>
      {invites.length > 0 && <ul className="table">{invites.map(i => <li key={i.id}><div><span className="name">{i.note || 'Invitation'}{i.admin ? ', as admin' : ''}</span><small>Not used yet, expires {when(i.expires)}</small></div><button onClick={() => act(() => api('DELETE', `/invites/${i.id}`), 'Invitation cancelled')}>Cancel</button></li>)}</ul>}</Section>
    <Section title={plural(people.length, 'person', 'people')} about="You see how much space people use, not what their videos are."><ul className="table">{people.map(p => <li key={p.id} className={p.active ? '' : 'dim'}><div><span className="name">{p.name}{p.id === me.id && ' (you)'}</span><small>{[p.admin ? 'Admin' : '', p.active ? '' : 'Suspended', p.waiting ? (d.mail ? 'Has not confirmed their email' : 'Waiting for you to let them in') : '', plural(p.videos, 'video'), `${bytes(p.uploaded)} uploaded`, `last seen ${ago(p.seen)}`].filter(Boolean).join(', ')}</small></div>
      {p.waiting > 0 && <button onClick={() => act(() => api('PATCH', `/users/${p.id}`, { let_in: true }), `${p.name} can use Kirinuki now`)}>Let in</button>}<button onClick={() => { setOpen(p); setQuota(p.quota === null ? '' : String(p.quota / 1e9)) }}>Manage</button></li>)}</ul></Section>
    {link && <Modal title={link[0]} close={() => setLink(null)}><p>It works once. Send it to them privately.</p><div className="stack"><div><span>Link</span><Copy text={link[1]} /></div>{link[2] && <div><span>Or a code, for the Kirinuki program</span><Copy text={link[2]} /></div>}</div></Modal>}
    {open && <Modal title={open.name} close={() => setOpen(null)}><p>{open.email ? `${open.email}, ${open.email_ok ? 'confirmed' : 'not confirmed'}` : 'No email'}, joined {when(open.created)}</p>
      <Form className="inline" button="Save limit" send={() => act(() => api('PATCH', `/users/${open.id}`, { quota: quota === '' ? -1 : +quota * 1e9 }), 'Saved')}><Text label="Storage limit in GB" type="number" min={0} step="any" placeholder={open.admin ? 'No limit' : `Usual: ${d.settings.quota_gb}`} value={quota} set={setQuota} /></Form>
      {open.id !== me.id && <div className="tools"><button onClick={() => attempt(async () => { const r = await api<{ url: string }>('POST', `/users/${open.id}/reset`); setOpen(null); setLink(['Password reset link', r.url]) })}>Password reset link</button>
        <button onClick={() => act(() => api('PATCH', `/users/${open.id}`, { admin: !open.admin }), 'Saved')}>{open.admin ? 'Remove as admin' : 'Make admin'}</button>
        <button onClick={() => act(() => api('PATCH', `/users/${open.id}`, { active: !open.active }), 'Saved')}>{open.active ? 'Suspend' : 'Let back in'}</button><button onClick={() => { setDrop(open); setOpen(null) }}>Delete</button></div>}</Modal>}
    {drop && <Confirm title={`Delete ${drop.name}?`} button="Delete account" close={() => setDrop(null)} go={async () => { await api('DELETE', `/users/${drop.id}`); await get() }}><p>Their account, bins, search data and {bytes(drop.uploaded)} of uploaded videos are deleted for good.</p></Confirm>}</>
}

function Server({ me, d, load }: { me: Me; d: Overview; load: () => void }) {
  const [v, setV] = useState(d.settings), [to, setTo] = useState(me.email ?? '')
  return <>
    <Section title="State"><dl><div><dt>Version</dt><dd>{d.version}</dd></div>
      <div><dt>Address</dt><dd>{d.url}<small>{d.secure ? 'Encrypted' : /\/\/(localhost|127\.)/.test(d.url) ? 'Only this computer can reach it' : 'Not encrypted. See docs/HOSTING.md.'}</small></dd></div>
      <div><dt>Email</dt><dd>{d.mail ? 'Set up' : 'Not set up'}<small>{!d.mail && 'You have to let in new people yourself, and give them a link if they forget their password.'}</small></dd></div>
      <div><dt>Worker</dt><dd>{d.settings.paused ? 'Paused' : d.working ? 'Running' : 'Asleep until there is work'}<small>{plural((d.queue.queued ?? 0) + (d.queue.running ?? 0), 'task')} left{d.queue.error ? `, ${d.queue.error} failed` : ''}</small></dd></div>
      <div><dt>Disk</dt><dd>{bytes(d.disk.free)} free of {bytes(d.disk.total)}<small>Uploads {bytes(d.disk.uploads)}, database {bytes(d.disk.database)}, backups {bytes(d.disk.backups)}, temporary clips {bytes(d.disk.cache)}</small></dd></div></dl></Section>
    <NewsSection />
    <Section title="Email" about="Confirms new addresses and resets passwords.">{d.mail ? <Form className="inline" button="Send a test" send={async () => { await api('POST', '/admin/mail', { to }); toast(`Sent to ${to}`) }}><Text label="Send a test message to" type="email" required value={to} set={setTo} /></Form>
      : <p>Put your mail server in <code>data/env</code> as below, then restart Kirinuki. In the password, write special characters as codes, such as %40 for @.<code className="sample">KIRINUKI_SMTP=smtp://user:password@mail.example.com:587?from=clips@example.com</code></p>}</Section>
    <Section title="Who runs this service" about={<>Shown in the <a href="#/terms">terms</a> and the <a href="#/privacy">privacy notice</a>. Those texts describe what the app does, but they are a starting point and not legal advice. Have a lawyer check them before you open the service to the public.</>}>
      <Form button="Save" send={async () => { await api('POST', '/admin/settings', { values: { operator: v.operator, contact: v.contact, country: v.country } }); load(); toast('Saved') }}><Text label="Person or company" maxLength={200} value={v.operator} set={operator => setV({ ...v, operator })} /><Text label="Contact" maxLength={200} value={v.contact} set={contact => setV({ ...v, contact })} hint="An email address people can write to" /><Text label="Address and country" maxLength={200} value={v.country} set={country => setV({ ...v, country })} /></Form></Section>
    <Section title="Settings"><Form button="Save" send={async () => { await api('POST', '/admin/settings', { values: { quota_gb: v.quota_gb, keep_backups: v.keep_backups, scan_hours: v.scan_hours, compress_uploads: v.compress_uploads, compress_quality: v.compress_quality, storage: v.storage } }); load() }}>
      <Text label="Upload limit per person, in GB" type="number" min={0} step="any" required value={String(v.quota_gb)} set={s => setV({ ...v, quota_gb: +s })} hint="Admins have no limit. You can set another one for a single person." />
      <Select label="Look for new files in linked folders" value={String(v.scan_hours)} set={s => setV({ ...v, scan_hours: +s })} options={[['0', 'Only when asked'], ['1', 'Every hour'], ['6', 'Every 6 hours'], ['24', 'Every day']]} hint="Automatic scans only add videos. They never remove any." />
      <Toggle on={v.compress_uploads} set={compress_uploads => setV({ ...v, compress_uploads })} hint="For everybody. People are told before they upload, and cannot turn it off. A video is replaced only if that saves at least 15% and search results stay the same.">Compress uploads</Toggle>
      {v.compress_uploads && <Range label="Picture quality of compressed uploads" value={44 - v.compress_quality} set={n => setV({ ...v, compress_quality: 44 - n })} min={8} max={26} step={1} hint="Higher looks better and saves less. 18 is the usual choice." />}
      <Select label="What people who are not admins may connect" value={v.storage} set={storage => setV({ ...v, storage })} options={[['off', 'Nothing'], ['cloud', 'Google Drive, OneDrive and Dropbox'], ['public', 'Those, and servers with a public address'], ['any', 'Anything, including this network']]} hint="The last one lets them reach other devices on this server's own network, so choose it only if you trust everybody here." />
      <Range label="Daily backups to keep" min={1} max={30} step={1} value={v.keep_backups} set={n => setV({ ...v, keep_backups: n })} /></Form></Section></>
}

function Backups({ d, load }: { d: Overview; load: () => void }) {
  return <Section title="Backups" about="A copy of accounts, bins and search data is made every day. Videos are not included, and the copies are on the same disk, so download one now and then.">
    <ul className="table">{d.backups.map(b => <li key={b.name}><div><span className="name">{when(b.at)}</span><small>{bytes(b.size)}{b.name.startsWith('before-upgrade') && ', before an upgrade'}</small></div><a className="button" href={`/api/admin/backups/${b.name}`} download>Download</a></li>)}</ul>
    <Form button="Back up now" send={async () => { await api('POST', '/admin/backup'); load() }}>{null}</Form><p>To go back to one, stop the app and run <code>./python.sh -m kirinuki restore FILE</code></p></Section>
}

function Log() {
  const [which, setWhich] = useState('kirinuki'), [lines, setLines] = useState<string[]>([])
  const load = () => attempt(async () => setLines(await api<string[]>('GET', `/admin/log?which=${which}`)))
  useEffect(() => { load() }, [which])
  return <Section title="Log" about="When something fails, people see a reference number. Look it up here."><div className="inline"><Select label="From" value={which} set={setWhich} options={[['kirinuki', 'The app'], ['worker', 'The worker']]} /><button onClick={load}>Refresh</button></div>
    <pre className="log" tabIndex={0}>{lines.length ? [...lines].join('\n') : 'Nothing has been written yet.'}</pre></Section>
}
