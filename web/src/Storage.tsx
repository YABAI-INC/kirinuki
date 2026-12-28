import { ReactNode, useEffect, useState } from 'react'
import { ago, api, bytes, errorText, IndexOpts, Me, plural, when } from './api'
import { Icon } from './icons'
import { IndexOptions } from './IndexOptions'
import { Place, Root, Sync } from './tree'
import { attempt, Confirm, Copy, Form, Modal, Select, Text, toast, Toggle, useStored } from './ui'

type Connection = { id: number; kind: string; name: string; host: string; account: string; folders: number; syncs: number }
type Overview = { tool: boolean; allowed: string[]; redirect: string; apps: Record<string, { ready: boolean; client_id: string }>; connections: Connection[] }
type Listing = { path: string; up: string | null; dirs: string[]; places: string[] }
export const KIND: Record<string, [string, string]> = {
  drive: ['Google Drive', 'Sign in with Google'], onedrive: ['OneDrive', 'Sign in with Microsoft'], dropbox: ['Dropbox', 'Sign in with Dropbox'],
  smb: ['Windows, Mac or NAS share', 'SMB. What Windows, macOS, Samba, Synology, QNAP and most others offer'], sftp: ['Linux, Mac or server over SSH', 'SFTP. Encrypted, and the best choice over the internet'],
  webdav: ['WebDAV or Nextcloud', 'Nextcloud, ownCloud and many NAS apps'], ftp: ['FTP', 'Older devices. Not encrypted unless you turn that on'], s3: ['S3 storage', 'Amazon S3, Backblaze B2, Cloudflare R2, MinIO'],
}
const CLOUD = ['drive', 'onedrive', 'dropbox']
const overview = () => api<Overview>('GET', '/storage')
const signIn = (kind: string, connection?: number) => attempt(async () => { location.href = (await api<{ url: string }>('POST', '/storage/signin', { kind, connection })).url })

/** Back from Google, Microsoft or Dropbox, at /connected. */
export function Connected({ done }: { done: (id: number) => void }) {
  const [err, setErr] = useState('')
  useEffect(() => {
    const q = new URLSearchParams(location.search), body = { state: q.get('state') ?? '', code: q.get('code') ?? '', error: q.get('error') ?? '' }
    history.replaceState(null, '', '/#/search')
    api<{ id: number }>('POST', '/storage/signedin', body).then(r => { toast('Connected'); done(r.id) }, e => setErr(errorText(e)))
  }, [])
  return <div className="empty"><p>{err || 'Finishing the sign-in'}</p>{err && <button onClick={() => done(0)}>Back to Kirinuki</button>}</div>
}

export function ConnectionsDialog({ me, close, pick }: { me: Me; close: () => void; pick: (id: number) => void }) {
  return <Modal title="Network and cloud folders" close={close} wide><Connections me={me} pick={pick} /></Modal>
}

export function Connections({ me, pick }: { me: Me; pick?: (id: number) => void }) {
  const [d, setD] = useState<Overview | null>(null), [err, setErr] = useState(''), [make, setMake] = useState(''), [edit, setEdit] = useState<Connection | null>(null), [drop, setDrop] = useState<Connection | null>(null), [busy, setBusy] = useState(false)
  const load = () => overview().then(setD, e => setErr(errorText(e)))
  useEffect(() => { load() }, [])
  if (!d) return <p className="empty">{err || 'Loading'}</p>
  if (!d.tool) return me.admin ? <div className="stack"><p>Kirinuki reaches network and cloud storage with rclone, a free program. It is downloaded once from rclone.org, checked, and kept in Kirinuki's own data folder.</p>
    <button className="primary" disabled={busy} onClick={async () => { setBusy(true); await attempt(() => api('POST', '/storage/tool'), 'Ready'); await load(); setBusy(false) }}>{busy ? 'Downloading' : 'Download rclone (25 MB)'}</button></div> : <p className="empty">An admin has to turn this on first.</p>
  if (make && CLOUD.includes(make)) return <Register kind={make} d={d} back={() => setMake('')} done={load} />
  if (make || edit) return <Server kind={make || edit!.kind} old={edit} back={() => { setMake(''); setEdit(null) }} done={async id => { await load(); setMake(''); setEdit(null); if (!edit) pick?.(id) }} />
  return <div className="stack">
    {d.connections.length > 0 && <ul className="table">{d.connections.map(c => <li key={c.id}><Icon name={c.kind} /><div><span className="name">{c.name}</span><small>{[KIND[c.kind][0] !== c.name && KIND[c.kind][0], c.account, c.host !== c.name && c.host, c.folders && `${plural(c.folders, 'folder')} in the tree`, c.syncs && plural(c.syncs, 'sync')].filter(Boolean).join(', ')}</small></div>
      {pick && <button className="primary" onClick={() => pick(c.id)}>Add a folder</button>}<button onClick={() => CLOUD.includes(c.kind) ? signIn(c.kind, c.id) : setEdit(c)}>{CLOUD.includes(c.kind) ? 'Sign in again' : 'Change'}</button><button onClick={() => setDrop(c)}>Remove</button></li>)}</ul>}
    <h3>{d.connections.length ? 'Connect something else' : 'What do you want to connect?'}</h3>
    {!d.allowed.length && <p>Connections are turned off on this server.</p>}
    <ul className="kinds">{Object.keys(KIND).filter(k => d.allowed.includes(k)).map(k => <li key={k}><button onClick={() => CLOUD.includes(k) && d.apps[k].ready ? signIn(k) : setMake(k)}><Icon name={k} /><span><b>{KIND[k][0]}</b><small>{CLOUD.includes(k) && !d.apps[k].ready ? me.admin ? 'Needs a one-time setup' : 'Not set up by an admin yet' : KIND[k][1]}</small></span></button>
      {me.admin && CLOUD.includes(k) && d.apps[k].ready && <button className="link" onClick={() => setMake(k)}>App ID</button>}</li>)}</ul>
    {drop && <Confirm title={`Remove ${drop.name}?`} button="Remove" close={() => setDrop(null)} go={async () => { await api('DELETE', `/storage/connections/${drop.id}`); await load() }}><p>The saved sign-in is deleted{drop.folders > 0 && `, and ${plural(drop.folders, 'folder')} with their search data and clips in bins`}{drop.syncs > 0 && `, and ${plural(drop.syncs, 'sync')} stops`}. No files are deleted on either side.</p></Confirm>}
  </div>
}

const STEPS: Record<string, { site: string; name: string; id: string; secret: string; steps: ReactNode[] }> = {
  drive: { site: 'https://console.cloud.google.com/', name: 'Google Cloud Console', id: 'Client ID', secret: 'Client secret', steps: ['Make a project, then under APIs & Services enable the Google Drive API.', 'Set up the consent screen for External users, and add the scope …/auth/drive under Data Access.',
    'Under Audience, publish the app. While it is in testing, Google ends every sign-in after 7 days.', 'Under Clients, create an OAuth client of the type Web application, with the redirect address below.'] },
  onedrive: { site: 'https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade', name: 'Microsoft Azure portal', id: 'Application (client) ID', secret: 'Client secret value', steps: ['Register an application for accounts in any organisation and personal Microsoft accounts, with a redirect of the type Web and the address below.',
    'Under API permissions, add the delegated Microsoft Graph permissions Files.ReadWrite.All, User.Read and offline_access.', 'Under Certificates & secrets, make a client secret and copy its value. It expires, so note the date.'] },
  dropbox: { site: 'https://www.dropbox.com/developers/apps', name: 'Dropbox App Console', id: 'App key', secret: 'App secret', steps: ['Create an app with scoped access to the full Dropbox.', 'Under Permissions, tick files.metadata.read, files.metadata.write, files.content.read, files.content.write and account_info.read, and submit.', 'Under Settings, add the redirect address below.'] },
}
function Register({ kind, d, back, done }: { kind: string; d: Overview; back: () => void; done: () => Promise<unknown> }) {
  const s = STEPS[kind], [id, setId] = useState(d.apps[kind].client_id), [secret, setSecret] = useState('')
  if (!d.apps[kind].ready && !d.allowed.includes('s3')) return <div className="stack"><p>An admin has to register Kirinuki with {KIND[kind][0]} first.</p><button onClick={back}>Back</button></div>
  return <div className="stack"><h3>Set up {KIND[kind][0]}, once for everybody</h3><p>{KIND[kind][0]} only lets registered apps in, so your Kirinuki needs its own free registration.</p>
    <ol className="steps"><li><b>1</b><div>Open the <a href={s.site} target="_blank" rel="noreferrer">{s.name}</a>.</div></li>{s.steps.map((x, i) => <li key={i}><b>{i + 2}</b><div>{x}</div></li>)}</ol>
    <div><span>Redirect address</span><Copy text={d.redirect} />{!/^https:|^http:\/\/localhost/.test(d.redirect) && <small>This service only accepts addresses that start with https:// or http://localhost. Open Kirinuki that way first.</small>}</div>
    <Form button="Save and sign in" send={async () => { await api('PUT', `/storage/apps/${kind}`, { client_id: id, client_secret: secret }); await done(); await signIn(kind) }}><Text label={s.id} required autoComplete="off" value={id} set={setId} /><Text label={s.secret} type="password" autoComplete="off" required={!d.apps[kind].ready} placeholder={d.apps[kind].ready ? 'Unchanged' : ''} value={secret} set={setSecret} /></Form>
    <button className="link" onClick={back}>Back</button></div>
}

type Field = [key: string, label: string, more?: { type?: string; hint?: string; placeholder?: string; need?: boolean; options?: [string, string][]; area?: boolean }]
const FIELDS: Record<string, Field[]> = {
  smb: [['host', 'Computer or address', { need: true, placeholder: '192.168.1.20', hint: 'You can paste \\\\nas\\videos or smb://nas/videos. If a name is not found, use the IP address.' }], ['share', 'Shared folder', { hint: 'Leave empty to choose from a list' }], ['user', 'User name', { hint: 'Leave empty for guest access' }], ['pass', 'Password', { type: 'password' }], ['domain', 'Domain', { hint: 'Only in company networks' }], ['port', 'Port', { placeholder: '445' }]],
  sftp: [['host', 'Computer or address', { need: true, placeholder: 'nas.example.com' }], ['user', 'User name', { need: true }], ['pass', 'Password', { type: 'password' }], ['key_pem', 'or private key', { area: true, placeholder: '-----BEGIN OPENSSH PRIVATE KEY-----' }], ['key_file_pass', 'Passphrase of the key', { type: 'password' }], ['port', 'Port', { placeholder: '22' }]],
  webdav: [['url', 'Address', { need: true, placeholder: 'https://cloud.example.com/remote.php/dav/files/me' }], ['vendor', 'Kind of server', { options: [['other', 'Other'], ['nextcloud', 'Nextcloud'], ['owncloud', 'ownCloud'], ['infinitescale', 'ownCloud Infinite Scale'], ['sharepoint', 'SharePoint'], ['fastmail', 'Fastmail']] }], ['user', 'User name'], ['pass', 'Password', { type: 'password', hint: 'For Nextcloud, make an app password under Security' }]],
  ftp: [['host', 'Computer or address', { need: true }], ['user', 'User name', { hint: 'Leave empty for anonymous access' }], ['pass', 'Password', { type: 'password' }], ['explicit_tls', 'Encryption', { options: [['false', 'None'], ['true', 'TLS']] }], ['port', 'Port', { placeholder: '21' }]],
  s3: [['provider', 'Service', { options: [['AWS', 'Amazon S3'], ['Backblaze', 'Backblaze B2'], ['Cloudflare', 'Cloudflare R2'], ['Wasabi', 'Wasabi'], ['DigitalOcean', 'DigitalOcean Spaces'], ['Minio', 'MinIO'], ['Other', 'Other']] }], ['endpoint', 'Endpoint', { placeholder: 's3.eu-central-003.backblazeb2.com', hint: 'Not needed for Amazon' }], ['region', 'Region', { placeholder: 'eu-central-1' }], ['access_key_id', 'Access key', { need: true }], ['secret_access_key', 'Secret key', { type: 'password', need: true }]],
}
function Server({ kind, old, back, done }: { kind: string; old: Connection | null; back: () => void; done: (id: number) => Promise<unknown> }) {
  const [v, setV] = useState<Record<string, string>>({ host: old?.host ?? '', user: old?.account ?? '', ...(kind === 'webdav' && { vendor: 'other' }), ...(kind === 's3' && { provider: 'AWS' }), ...(kind === 'ftp' && { explicit_tls: 'false' }) }), [name, setName] = useState(old?.name ?? '')
  const put = (k: string, x: string) => {
    const m = kind === 'smb' && k === 'host' && x.match(/^(?:smb:)?[\\/]{2}([^\\/]+)(?:[\\/]+(.*))?$/i)
    setV(m ? { ...v, host: m[1].replace(/^.*@/, ''), share: (m[2] ?? '').replace(/\\/g, '/').replace(/\/+$/, '') || v.share || '' } : { ...v, [k]: x })
  }
  const known = new Set(FIELDS[kind].map(f => f[0])), fields = () => Object.fromEntries(Object.entries(v).filter(([k, x]) => known.has(k) && x !== ''))
  return <><h3>{old ? `Change ${old.name}` : KIND[kind][0]}</h3>
    <Form button={old ? 'Save' : 'Connect'} send={async () => { const r = old ? await api('PATCH', `/storage/connections/${old.id}`, { name, fields: fields() }) : await api<{ id: number }>('POST', '/storage/connections', { kind, name, fields: fields() }); toast(old ? 'Saved' : 'Connected'); await done((r as { id: number } | null)?.id ?? 0) }}>
      <div className="pair">{FIELDS[kind].map(([k, label, m]) => m?.options ? <Select key={k} label={label} value={v[k] ?? ''} set={x => put(k, x)} options={m.options} /> : m?.area ? <label key={k} className="field"><span>{label}</span><textarea rows={3} spellCheck={false} placeholder={m.placeholder} value={v[k] ?? ''} onChange={e => put(k, e.target.value)} /></label>
        : <Text key={k} label={label} type={m?.type} required={m?.need && !(old && m.type)} placeholder={old && m?.type ? 'Unchanged' : m?.placeholder} hint={m?.hint} autoComplete="off" autoFocus={k === FIELDS[kind][0][0]} value={v[k] ?? ''} set={x => put(k, x)} />)}
        <Text label="Call it" maxLength={60} placeholder={v.host || 'Home NAS'} value={name} set={setName} /></div>
      {!old && ['smb', 'sftp', 'ftp', 'webdav'].includes(kind) && <details><summary>It is on another network</summary><small>The computer running Kirinuki makes the connection. If your storage is somewhere else, forward its port on that network's router and enter the public address here. Never forward SMB (port 445) to the open internet: use SFTP, or a private network such as Tailscale.</small></details>}</Form>
    <button className="link" onClick={back}>Back</button></>
}

/** Look around on a connection, or on this computer, and settle on a folder. */
function Browser({ connection, path, set, stop, fresh }: { connection?: number; path: string; set: (p: string) => void; stop: (busy: boolean) => void; fresh?: boolean }) {
  const [d, setD] = useState<Listing | null>(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true; setBusy(true); setErr(''); stop(true)
    const t = setTimeout(() => api<Listing>('GET', '/storage/browse?' + new URLSearchParams({ path, ...(connection && { connection: String(connection) }) })).then(r => { if (live) { setD(r); if (!connection && !path) set(r.path) } }, e => { if (live) setErr(errorText(e)) }).finally(() => { if (live) { setBusy(false); stop(false) } }), d ? 250 : 0)
    return () => { live = false; clearTimeout(t) }
  }, [connection, path])
  const into = (n: string) => set(path && path !== '/' ? `${path}/${n}` : connection ? n : `/${n}`)
  return <div className="browser" aria-busy={busy}><div className="row"><span className="name" title={d?.path}>{(d?.path ?? path) || 'Top'}</span>{d?.places.map(p => <button key={p} type="button" className="link" onClick={() => set(p)}>{/^\/mnt\/[a-z]$/.test(p) ? `${p[5].toUpperCase()}:` : p.startsWith('/home/') || p.startsWith('/Users/') ? 'Home' : p}</button>)}</div>
    {err && (fresh && /does not exist/.test(err) ? <p>This folder is not there yet. It will be made.</p> : <p className="error">{err}</p>)}
    <ul className="table pick folders">{(d?.up ?? null) !== null && <li><button type="button" onClick={() => set(d!.up!)}><span className="name">Up one level</span></button></li>}{!err && d?.dirs.map(n => <li key={n}><button type="button" onClick={() => into(n)}><span className="name"><Icon name="folder" /> {n}</span></button></li>)}{!err && d && !d.dirs.length && <li><span className="name">No folders in here</span></li>}</ul></div>
}

export function AddFolder({ me, connection, close, done }: { me: Me; connection?: number; close: () => void; done: () => Promise<unknown> }) {
  const [path, setPath] = useState(''), [name, setName] = useState(''), [only, setOnly] = useState(false), [o, setO] = useStored<IndexOpts>('index-opts', me.defaults), [wait, setWait] = useState(false)
  return <Modal title={connection ? 'Add a network or cloud folder' : 'Add a folder on the server'} close={close} wide><Browser connection={connection} path={path} set={setPath} stop={setWait} />
    <Form button={wait ? 'Wait for the list' : `Add ${path.split('/').pop() || 'everything here'}`} send={async () => {
      if (wait) throw new Error('This folder has not opened yet')
      if (connection) await api('POST', `/storage/connections/${connection}/folders`, { path, name, read_only: only, opts: { ...o, compress: false } })
      else { const r = await api<{ added: number; total: number; failed: string[] }>('POST', '/folders', { path, opts: o }); toast(`Found ${plural(r.total, 'video')}${r.failed.length ? `, ${r.failed.length} unreadable` : ''}`) }
      await done(); close()
    }}>
      {!connection && <Text label="Folder" required value={path} set={setPath} hint="Choose above, or type it. In WSL, D:\Videos works too." />}
      {connection && <div className="pair"><Text label="Call it" maxLength={80} placeholder={path.split('/').pop()} value={name} set={setName} /><Toggle on={only} set={setOnly} hint="Nobody can rename, move or delete files here through Kirinuki">Protect its files from changes</Toggle></div>}
      <details><summary>How to index the videos</summary><IndexOptions o={o} set={setO} photos compress={!connection} /></details>
      <small>{connection ? 'The videos stay where they are and are not compressed. Only search data is kept on our side. Renaming, moving or deleting here changes the real files. Indexing reads each video once over the network, and parts you play are kept on the server for a while.' : 'The videos stay where they are. Subfolders are included.'}</small></Form></Modal>
}

const EVERY: [string, string][] = [['0', 'Only when I ask'], ['5', 'Every 5 minutes'], ['15', 'Every 15 minutes'], ['60', 'Every hour'], ['360', 'Every 6 hours'], ['1440', 'Every day'], ['10080', 'Every week']]
const MODES: [Sync['mode'], string, string][] = [['up', 'Back up to the service', 'New and changed files here are copied there.'], ['down', 'Bring in from the service', 'New and changed files there are copied here and indexed.'], ['both', 'Keep both the same', 'Changes, new names and deletions go both ways. If a file changed on both sides, both versions are kept.']]
export function SyncDialog({ me, place, name, root, sync, close, done, connect }: { me: Me; place: Place; name: string; root: Root; sync?: Sync; close: () => void; done: () => Promise<unknown>; connect: () => void }) {
  const [d, setD] = useState<Overview | null>(null), [conn, setConn] = useState(sync?.connection_id ?? 0), [path, setPath] = useState(sync?.remote ?? ''), [mode, setMode] = useState<Sync['mode']>(sync?.mode ?? 'up'), [every, setEvery] = useState(String(sync?.every ?? 60)), [videos, setVideos] = useState(sync ? !!sync.videos_only : true), [deletes, setDeletes] = useState(!!sync?.deletes), [wait, setWait] = useState(false)
  useEffect(() => { overview().then(x => { setD(x); if (!sync && x.connections.length) setConn(x.connections[0].id) }, () => {}) }, [])
  if (!d) return <Modal title={`Sync ${name}`} close={close}><p className="empty">Loading</p></Modal>
  if (!d.connections.length) return <Modal title={`Sync ${name}`} close={close}><p>First connect the service or computer to sync with.</p><div className="actions"><button className="primary" onClick={connect}>Connect one</button></div></Modal>
  const trash = 'Nothing is lost by accident: files that are replaced or deleted go to a trash folder on their own side.'
  return <Modal title={`Sync ${name}`} close={close} wide>
    {sync && <div className="notice"><b>{sync.service}: {sync.remote || '/'}</b><br />{sync.running ? sync.running.state : sync.last_at ? `${sync.message}, ${ago(sync.last_at)}` : 'Not run yet'}</div>}
    <Form button={sync ? 'Save' : 'Start syncing'} send={async () => {
      if (wait && !sync) throw new Error('This folder has not opened yet')
      const o = { mode, every: +every, videos_only: videos, deletes: deletes && mode !== 'both' }
      await (sync ? api('PATCH', `/syncs/${sync.id}`, o) : api('POST', '/syncs', { ...place, connection: conn, remote: path, ...o })); await done(); close()
    }}>
      {!sync && <><Select label="With" value={String(conn)} set={x => { setConn(+x); setPath('') }} options={d.connections.map(c => [String(c.id), c.account ? `${c.name} (${c.account})` : c.name])} /><Browser key={conn} connection={conn} path={path} set={setPath} stop={setWait} fresh={mode !== 'down'} />
        <Text label="Folder on the service" value={path} set={setPath} hint="A new name at the end makes a new folder" /></>}
      <fieldset className="choices"><legend>Direction</legend>{MODES.filter(m => m[0] === 'up' || !root.read_only).map(([k, t, about]) => <label key={k}><input type="radio" name="mode" checked={mode === k} onChange={() => setMode(k)} /><span>{t}<small>{about}</small></span></label>)}</fieldset>
      <div className="pair"><Select label="When" value={every} set={setEvery} options={EVERY} /><div className="stack">{(me.admin || mode === 'up') && <Toggle on={videos} set={setVideos} hint="And their subtitle files">Only videos</Toggle>}{mode !== 'both' && <Toggle on={deletes} set={setDeletes} hint={mode === 'up' ? 'A file you delete here is deleted there' : 'A file deleted there is deleted here'}>Follow deletions</Toggle>}</div></div>
      <small>{trash}</small></Form>
    {sync && <div className="tools"><button onClick={() => attempt(async () => { await api('POST', `/syncs/${sync.id}/${sync.running ? 'stop' : 'run'}`); await done(); close() })}>{sync.running ? 'Stop now' : 'Sync now'}</button><button onClick={() => attempt(async () => { await api('DELETE', `/syncs/${sync.id}`); await done(); close() }, 'No longer synced. All files stay on both sides.')}>End this sync</button></div>}</Modal>
}

type Batch = { root: number; folder: string; batch: string; at: number; files: number; size: number; names: string[]; until: number }
export function TrashDialog({ close, done }: { close: () => void; done: () => Promise<unknown> }) {
  const [list, setList] = useState<Batch[] | null>(null), [drop, setDrop] = useState<Batch | null>(null), load = () => attempt(async () => setList(await api<Batch[]>('GET', '/files/trash')))
  useEffect(() => { load() }, [])
  return <Modal title="Trash" close={close} wide>{!list ? <p className="empty">Loading</p> : !list.length ? <p className="empty">The trash is empty. Files deleted from linked folders are kept here for 30 days.</p> : <ul className="table">{list.map(b => <li key={b.root + b.batch}><div><span className="name" title={b.names.join('\n')}>{b.names[0]}{b.files > 1 && ` and ${b.files - 1} more`}</span><small>{b.folder}, {bytes(b.size)}, {b.batch.endsWith('-sync') ? 'replaced or deleted by a sync' : 'deleted'} {when(b.at)}, kept until {when(b.until)}</small></div>
    <button onClick={() => attempt(async () => { const r = await api<{ left: number }>('POST', '/files/restore', { root: b.root, batch: b.batch }); toast(r.left ? `${plural(r.left, 'file')} could not go back, because something with that name is there` : 'Restored', r.left > 0); await done(); await load() })}>Restore</button><button onClick={() => setDrop(b)}>Delete for good</button></li>)}</ul>}
    {drop && <Confirm title="Delete for good?" button="Delete for good" close={() => setDrop(null)} go={async () => { await api('POST', '/files/trash/empty', { root: drop.root, batch: drop.batch }); await load() }}><p>{plural(drop.files, 'file')}, {bytes(drop.size)}. This cannot be undone.</p></Confirm>}</Modal>
}
