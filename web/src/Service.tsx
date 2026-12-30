/* The admin's side of running this as a service: where uploads are kept, other machines, and who is behind it. */
import { useEffect, useState } from 'react'
import { ago, api, plural } from './api'
import { Browser } from './Storage'
import { attempt, Confirm, Copy, Form, Modal, Section, Select, Text, toast, Toggle } from './ui'

type Bucket = { root: string; own_root: boolean; root_ready: boolean; ready: boolean; tool: boolean; used: boolean; online: boolean; error: string; provider: string; endpoint: string; region: string; bucket: string; prefix: string }
const KINDS: [string, string][] = [['AWS', 'Amazon S3'], ['Cloudflare', 'Cloudflare R2'], ['Other', 'Backblaze B2 or another S3 service'], ['Wasabi', 'Wasabi'], ['DigitalOcean', 'DigitalOcean Spaces'], ['Minio', 'MinIO']]
const EMPTY = { provider: 'AWS', endpoint: '', region: '', bucket: '', prefix: '', access_key_id: '', secret_access_key: '', recovery: '' }

export function StorageSection() {
  const [b, setB] = useState<Bucket | null>(null), [f, setF] = useState(EMPTY), [edit, setEdit] = useState(false), [key, setKey] = useState(''), [ask, setAsk] = useState<'' | 'move' | 'key' | 'forget' | 'root' | 'default'>(''), [pw, setPw] = useState(''), [path, setPath] = useState(''), [wait, setWait] = useState(false)
  const load = async () => { const r = await api<Bucket>('GET', '/bucket'); setB(r); return r }
  useEffect(() => { attempt(load); const t = setInterval(() => { if (!document.hidden) load().catch(() => {}) }, 5000); return () => clearInterval(t) }, [])
  if (!b) return null
  const field = (k: keyof typeof f) => ({ value: f[k], set: (v: string) => setF({ ...f, [k]: v }) }), form = edit || !b.ready
  const shift = async (path: string) => { await api('POST', '/bucket/root', { path }); setAsk(''); toast('Started', false, ['View progress', '#/search']); await load() }
  return <><Section title="User folder root" about="Contains one private folder per user, named by account ID. Users can only access their own folder and the services they connect. Linking other server folders is limited to administrators.">
    <dl><div><dt>Root</dt><dd>{b.root}<small>{b.used ? 'Not in use while uploads are stored in the bucket' : !b.root_ready ? 'Disconnected. Uploads are suspended until this folder is available.' : b.own_root ? 'Custom location' : 'Default location in the Kirinuki data folder'}</small></dd></div></dl>
    <div className="tools"><button disabled={b.used || !b.root_ready} onClick={() => { setPath(''); setAsk('root') }}>Change root…</button>{b.own_root && <button disabled={b.used || !b.root_ready} onClick={() => setAsk('default')}>Reset to default</button>}</div></Section>
    {ask === 'root' && <Modal title="Change the user folder root" close={() => setAsk('')} wide><Browser path={path} set={setPath} stop={setWait} fresh />
      <Form button="Move user folders" send={async () => { if (wait) throw new Error('This folder is still loading'); await shift(path) }}><Text label="Folder" required value={path} set={setPath} hint="Must be empty. If the folder does not exist, it is created. In WSL, D:\Videos is also accepted." />
        <p>All existing user folders are moved to this location. The service remains available during the transfer, and uploads are briefly locked at the end.</p></Form></Modal>}
    {ask === 'default' && <Confirm title="Reset the user folder root?" button="Move user folders" close={() => setAsk('')} go={() => shift('')}><p>All user folders are moved from {b.root} back to the Kirinuki data folder.</p></Confirm>}
    <Section title="Upload storage" about="Uploads are stored on the server disk or in S3-compatible object storage. File contents and names are encrypted on this server before they are transferred to object storage.">
    <dl><div><dt>Location</dt><dd>{b.used ? <>Object storage bucket {b.bucket}<small>{b.online ? 'Connected' : b.error || 'Disconnected. Processing and uploads are suspended.'}</small></> : <>Server disk{b.ready && <small>The bucket {b.bucket} is {b.online ? 'ready' : b.error || 'connecting'}</small>}</>}</dd></div></dl>
    {b.ready && <div className="tools"><button className={b.used ? '' : 'primary'} disabled={!b.online} onClick={() => setAsk('move')}>{b.used ? 'Move uploads to the server disk' : 'Move uploads to the bucket'}</button><button onClick={() => { setF({ ...EMPTY, provider: b.provider, endpoint: b.endpoint, region: b.region, bucket: b.bucket, prefix: b.prefix }); setEdit(!edit) }}>{edit ? 'Cancel' : 'Change access'}</button><button onClick={() => setAsk('key')}>Show recovery key</button>{!b.used && <button onClick={() => setAsk('forget')}>Remove</button>}</div>}
    {!b.tool ? <p>Requires rclone. Install it first under Settings, Folders.</p> : form && <Form button="Test and save" send={async () => { const r = await api<{ recovery: string | null }>('PUT', '/bucket', f); await load(); setEdit(false); setF(EMPTY); if (r.recovery) setKey(r.recovery); else toast('Saved') }}>
      <Select label="Service" value={f.provider} set={provider => setF({ ...f, provider })} options={KINDS} />
      <div className="pair"><Text label="Bucket" required {...field('bucket')} /><Text label="Path prefix" placeholder="Optional" {...field('prefix')} /></div>
      <div className="pair"><Text label="Endpoint" required={f.provider !== 'AWS'} placeholder={f.provider === 'AWS' ? 'Not required' : 'https://'} {...field('endpoint')} /><Text label="Region" placeholder={f.provider === 'AWS' ? 'eu-central-1' : 'Usually not required'} {...field('region')} /></div>
      <div className="pair"><Text label="Access key ID" required={!b.ready} autoComplete="off" placeholder={b.ready ? 'Unchanged' : ''} {...field('access_key_id')} /><Text label="Secret access key" type="password" required={!b.ready} autoComplete="new-password" placeholder={b.ready ? 'Unchanged' : ''} {...field('secret_access_key')} /></div>
      {!b.ready && <Text label="Recovery key" autoComplete="off" placeholder="Required only if the bucket already contains Kirinuki uploads" {...field('recovery')} />}<small>Keep the bucket private and restrict this key to the bucket.</small></Form>}</Section>
    {key && <Modal title="Save the recovery key" close={() => setKey('')}><p>Uploads in the bucket are encrypted with this key. <b>If the server is lost, the uploads cannot be decrypted without this key.</b> The key is not included in backups. Store it securely outside this server.</p><Copy text={key} /></Modal>}
    {ask === 'key' && <Modal title="Show the recovery key" close={() => setAsk('')}><Form button="Show" send={async () => { const r = await api<{ recovery: string }>('POST', '/bucket/recovery', { password: pw }); setPw(''); setAsk(''); setKey(r.recovery) }}><Text label="Your password" type="password" required autoFocus autoComplete="current-password" value={pw} set={setPw} /></Form></Modal>}
    {ask === 'move' && <Modal title={b.used ? 'Move all uploads back to this server?' : 'Move all uploads to the bucket?'} close={() => setAsk('')}><Form button="Move uploads" send={async () => { await api('POST', '/bucket/move', { there: !b.used }); setAsk(''); toast('Started', false, ['View progress', '#/search']) }}>
      <p>The service remains available during the transfer. Uploads are briefly locked at the end for verification, after which the copies {b.used ? 'in the bucket' : 'on this server'} are removed.</p>{!b.used && <p>Make sure the recovery key has been saved.</p>}</Form></Modal>}
    {ask === 'forget' && <Confirm title="Remove this bucket?" button="Remove" close={() => setAsk('')} go={async () => { await api('DELETE', '/bucket'); await load() }}><p>The access and encryption keys are deleted from this server. The bucket and its contents are not changed.</p></Confirm>}</>
}

type Machine = { id: number; name: string; created: number; seen: number | null; detail: string; online: boolean; busy: number }
const LANES: [string, string][] = [['1', 'One at a time'], ['2', 'Two: GPU tasks alongside faces and on-screen text'], ['3', 'Three: also video compression in parallel']]
export function Machines({ here, lanes, load }: { here: boolean; lanes: number; load: () => void }) {
  const [cpu, setCpu] = useState(false)
  useEffect(() => { api<{ ai_kind: string }>('GET', '/hardware').then(h => setCpu(h.ai_kind === 'cpu'), () => {}) }, [])
  const [all, setAll] = useState<Machine[]>([]), [name, setName] = useState(''), [made, setMade] = useState<{ key: string; server: string } | null>(null), [drop, setDrop] = useState<Machine | null>(null)
  const get = async () => setAll(await api<Machine[]>('GET', '/workers'))
  useEffect(() => { attempt(get); const t = setInterval(() => { if (!document.hidden) get().catch(() => {}) }, 5000); return () => clearInterval(t) }, [])
  return <Section title="Worker machines" about="Indexing, transcription and compression can be offloaded to other machines with a GPU. Workers download each video from this server and return the results.">
    <Toggle on={here} set={work_here => attempt(async () => { await api('POST', '/admin/settings', { values: { work_here } }); load() }, 'Saved')} hint="Turn off if this server has no GPU and other workers are connected">Process tasks on this server</Toggle>
    <Select label="Simultaneous tasks per machine" value={String(lanes)} set={n => attempt(async () => { await api('POST', '/admin/settings', { values: { lanes: +n } }); load() }, 'Saved')} options={LANES} hint={(cpu ? 'This server has no supported GPU and always processes one at a time. The setting applies to workers that have one. ' : '') + 'Requires a GPU. Uses the GPU for visuals and speech, the CPU for faces and on-screen text, and the video encoder for compression at the same time. The computer is less responsive while tasks run, and individual tasks take longer. Another task starts only while at least 3 GB of memory is free. Takes effect with the next task.'} />
    {all.length > 0 && <ul className="table">{all.map(m => <li key={m.id}><div><span className="name">{m.name}</span><small>{m.online ? m.busy ? `Working on ${plural(m.busy, 'task')}` : 'Connected' : m.seen ? `Last contact ${ago(m.seen)}` : 'Never connected'}{m.detail && `. ${m.detail}`}</small></div><button onClick={() => setDrop(m)}>Remove</button></li>)}</ul>}
    <Form className="inline" button="Add worker" send={async () => { setMade(await api('POST', '/workers', { name })); setName(''); await get() }}><Text label="Name" required maxLength={60} placeholder="For example GPU server 1" value={name} set={setName} /></Form>
    {!here && !all.some(m => m.online) && <p className="error">No active workers. Queued tasks are not being processed.</p>}
    {made && <Modal title="Connect the worker" close={() => setMade(null)}><div className="stack"><p>Install the same version of Kirinuki on the worker. Add these two lines to its <code>data/env</code>, then run <code>./install-service.sh --worker</code></p><Copy text={`KIRINUKI_SERVER=${made.server}`} /><Copy text={`KIRINUKI_KEY=${made.key}`} />
      <p>The key is shown only once. It grants access to all queued videos, so use it only on machines you control.</p></div></Modal>}
    {drop && <Confirm title={`Remove ${drop.name}?`} button="Remove" close={() => setDrop(null)} go={async () => { await api('DELETE', `/workers/${drop.id}`); await get() }}><p>Its key is revoked, and its current task is reassigned to another worker.</p></Confirm>}</Section>
}
