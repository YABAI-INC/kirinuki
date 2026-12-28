/* The admin's side of running this as a service: where uploads are kept, other machines, and who is behind it. */
import { useEffect, useState } from 'react'
import { ago, api, plural } from './api'
import { attempt, Confirm, Copy, Form, Modal, Section, Select, Text, toast, Toggle } from './ui'

type Bucket = { ready: boolean; tool: boolean; used: boolean; online: boolean; error: string; provider: string; endpoint: string; region: string; bucket: string; prefix: string }
const KINDS: [string, string][] = [['AWS', 'Amazon S3'], ['Cloudflare', 'Cloudflare R2'], ['Other', 'Backblaze B2 or another S3 service'], ['Wasabi', 'Wasabi'], ['DigitalOcean', 'DigitalOcean Spaces'], ['Minio', 'MinIO']]
const EMPTY = { provider: 'AWS', endpoint: '', region: '', bucket: '', prefix: '', access_key_id: '', secret_access_key: '', recovery: '' }

export function StorageSection() {
  const [b, setB] = useState<Bucket | null>(null), [f, setF] = useState(EMPTY), [edit, setEdit] = useState(false), [key, setKey] = useState(''), [ask, setAsk] = useState<'' | 'move' | 'key' | 'forget'>(''), [pw, setPw] = useState('')
  const load = async () => { const r = await api<Bucket>('GET', '/bucket'); setB(r); return r }
  useEffect(() => { attempt(load); const t = setInterval(() => { if (!document.hidden) load().catch(() => {}) }, 5000); return () => clearInterval(t) }, [])
  if (!b) return null
  const field = (k: keyof typeof f) => ({ value: f[k], set: (v: string) => setF({ ...f, [k]: v }) }), form = edit || !b.ready
  return <><Section title="Where uploads are kept" about="On this server’s disk, or in cloud storage that speaks the S3 protocol. In the cloud everything is encrypted before it leaves this server, names included.">
    <dl><div><dt>Uploads are</dt><dd>{b.used ? <>In the bucket {b.bucket}<small>{b.online ? 'Connected' : b.error || 'Not connected right now. Work and uploads wait.'}</small></> : <>On this server’s disk{b.ready && <small>The bucket {b.bucket} is {b.online ? 'ready' : b.error || 'connecting'}</small>}</>}</dd></div></dl>
    {b.ready && <div className="tools"><button className={b.used ? '' : 'primary'} disabled={!b.online} onClick={() => setAsk('move')}>{b.used ? 'Move uploads back here' : 'Move uploads to the bucket'}</button><button onClick={() => { setF({ ...EMPTY, provider: b.provider, endpoint: b.endpoint, region: b.region, bucket: b.bucket, prefix: b.prefix }); setEdit(!edit) }}>{edit ? 'Cancel' : 'Change access'}</button><button onClick={() => setAsk('key')}>Show recovery key</button>{!b.used && <button onClick={() => setAsk('forget')}>Remove</button>}</div>}
    {!b.tool ? <p>This needs rclone, which connects network folders too. Install it under Settings, Folders first.</p> : form && <Form button="Check and save" send={async () => { const r = await api<{ recovery: string | null }>('PUT', '/bucket', f); await load(); setEdit(false); setF(EMPTY); if (r.recovery) setKey(r.recovery); else toast('Saved') }}>
      <Select label="Service" value={f.provider} set={provider => setF({ ...f, provider })} options={KINDS} />
      <div className="pair"><Text label="Bucket" required {...field('bucket')} /><Text label="Folder in it" placeholder="Optional" {...field('prefix')} /></div>
      <div className="pair"><Text label="Endpoint" required={f.provider !== 'AWS'} placeholder={f.provider === 'AWS' ? 'Not needed' : 'https://'} {...field('endpoint')} /><Text label="Region" placeholder={f.provider === 'AWS' ? 'eu-central-1' : 'Often not needed'} {...field('region')} /></div>
      <div className="pair"><Text label="Access key ID" required={!b.ready} autoComplete="off" placeholder={b.ready ? 'As before' : ''} {...field('access_key_id')} /><Text label="Secret access key" type="password" required={!b.ready} autoComplete="new-password" placeholder={b.ready ? 'As before' : ''} {...field('secret_access_key')} /></div>
      {!b.ready && <Text label="Recovery key" autoComplete="off" placeholder="Only if the bucket already holds Kirinuki uploads" {...field('recovery')} />}<small>Make the bucket private, and give this key access to nothing but the bucket.</small></Form>}</Section>
    {key && <Modal title="Save the recovery key" close={() => setKey('')}><p>Uploads in the bucket are encrypted with this key. <b>If this server is lost and you do not have the key, nobody can read them again.</b> It is not part of the daily backups. Keep it somewhere safe that is not this server.</p><Copy text={key} /></Modal>}
    {ask === 'key' && <Modal title="Show the recovery key" close={() => setAsk('')}><Form button="Show" send={async () => { const r = await api<{ recovery: string }>('POST', '/bucket/recovery', { password: pw }); setPw(''); setAsk(''); setKey(r.recovery) }}><Text label="Your password" type="password" required autoFocus autoComplete="current-password" value={pw} set={setPw} /></Form></Modal>}
    {ask === 'move' && <Modal title={b.used ? 'Move all uploads back to this server?' : 'Move all uploads to the bucket?'} close={() => setAsk('')}><Form button="Move uploads" send={async () => { await api('POST', '/bucket/move', { there: !b.used }); setAsk(''); toast('Started', false, ['See progress', '#/search']) }}>
      <p>Everybody can go on working. At the end, changes to uploads wait for a moment while everything is compared, and only then are the copies {b.used ? 'in the bucket' : 'on this server'} removed.</p>{!b.used && <p>Make sure you have saved the recovery key.</p>}</Form></Modal>}
    {ask === 'forget' && <Confirm title="Remove this bucket?" button="Remove" close={() => setAsk('')} go={async () => { await api('DELETE', '/bucket'); await load() }}><p>Its access and encryption keys are deleted from this server. The bucket itself stays as it is.</p></Confirm>}</>
}

type Machine = { id: number; name: string; created: number; seen: number | null; detail: string; online: boolean; busy: number }
export function Machines({ here, load }: { here: boolean; load: () => void }) {
  const [all, setAll] = useState<Machine[]>([]), [name, setName] = useState(''), [made, setMade] = useState<{ key: string; server: string } | null>(null), [drop, setDrop] = useState<Machine | null>(null)
  const get = async () => setAll(await api<Machine[]>('GET', '/workers'))
  useEffect(() => { attempt(get); const t = setInterval(() => { if (!document.hidden) get().catch(() => {}) }, 5000); return () => clearInterval(t) }, [])
  return <Section title="Machines that do the work" about="Indexing, speech and compression can run on other computers with a graphics card. They fetch each video from here and send back the result.">
    <Toggle on={here} set={work_here => attempt(async () => { await api('POST', '/admin/settings', { values: { work_here } }); load() }, 'Saved')} hint="Turn this off when the server has no graphics card and other machines are connected">This server does work too</Toggle>
    {all.length > 0 && <ul className="table">{all.map(m => <li key={m.id}><div><span className="name">{m.name}</span><small>{m.online ? m.busy ? `Working on ${plural(m.busy, 'task')}` : 'Connected' : m.seen ? `Last heard of ${ago(m.seen)}` : 'Not connected yet'}{m.detail && `. ${m.detail}`}</small></div><button onClick={() => setDrop(m)}>Remove</button></li>)}</ul>}
    <Form className="inline" button="Add a machine" send={async () => { setMade(await api('POST', '/workers', { name })); setName(''); await get() }}><Text label="Name" required maxLength={60} placeholder="Such as GPU server 1" value={name} set={setName} /></Form>
    {!here && !all.some(m => m.online) && <p className="error">Nothing is doing any work at the moment.</p>}
    {made && <Modal title="Connect the machine" close={() => setMade(null)}><div className="stack"><p>Install the same version of Kirinuki there. Put these two lines in its <code>data/env</code>, then run <code>./install-service.sh --worker</code></p><Copy text={`KIRINUKI_SERVER=${made.server}`} /><Copy text={`KIRINUKI_KEY=${made.key}`} />
      <p>The key is not shown again. It gives access to every video that is waiting for work, so use it only on machines you control.</p></div></Modal>}
    {drop && <Confirm title={`Remove ${drop.name}?`} button="Remove" close={() => setDrop(null)} go={async () => { await api('DELETE', `/workers/${drop.id}`); await get() }}><p>Its key stops working. What it is doing now is given to another machine.</p></Confirm>}</Section>
}
