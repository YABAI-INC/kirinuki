/* Kirinuki as a program on somebody's own computer: letting others in, and going to other people's. */
import { useEffect, useState } from 'react'
import { api, Me } from './api'
import { Icon } from './icons'
import { NewsSection } from './News'
import { attempt, Confirm, Copy, Form, Modal, Section, Text, toast, Toggle } from './ui'

type Instance = { name: string; url: string }
type State = { open: boolean; share: boolean; addresses: string[]; stay: boolean; autostart: boolean; can_autostart: boolean; instances: Instance[]; data: string; version: string }

/** Where a code leads. `at` is used for a code without an address. Computers on a home network have no certificate, so they get http. */
export function joinAt(text: string, at = '') {
  const t = text.trim().replace(/^https?:\/\//i, ''), scheme = /^http:/i.test(text.trim()) ? 'http' : /^https:/i.test(text.trim()) ? 'https' : ''
  const cut = t.indexOf('/'), host = cut < 0 ? (at ? '' : t) : t.slice(0, cut), code = (cut < 0 ? (at ? t : '') : t.slice(cut + 1)).replace(/^#?\/?(join\/)?/i, '')
  const near = /^(\d+\.){3}\d+(:\d+)?$|^localhost|\.local(:|$)|^[^.]+(:\d+)?$/i.test(host)
  const base = host ? `${scheme || (near ? 'http' : 'https')}://${host}` : at
  if (!base || /\s/.test(base)) throw new Error('Invalid connection code or address')
  return base + (code ? `/#/join/${code.length < 20 ? code.replace(/[^a-z0-9]/gi, '').toUpperCase() : code}` : '/')
}

export function Quit({ folded }: { folded: boolean }) {
  const [ask, setAsk] = useState(false)
  return <><button className="link" onClick={() => setAsk(true)} title={folded ? 'Quit Kirinuki' : undefined}><Icon name="out" /><span className="label">Quit</span></button>
    {ask && <Confirm title="Quit Kirinuki?" button="Quit" close={() => setAsk(false)} go={async () => { await api('POST', '/local/quit'); setTimeout(() => window.close(), 300) }}><p>Processing stops and resumes at the next start. Premiere Pro and other connected applications cannot access Kirinuki while it is closed.</p></Confirm>}</>
}

export function Computer({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [s, setS] = useState<State | null>(null), [ask, setAsk] = useState(false), [f, setF] = useState({ name: me.name === 'Me' ? '' : me.name, password: '' }), [made, setMade] = useState<{ code: string; url: string } | null>(null), [note, setNote] = useState('')
  const [join, setJoin] = useState(''), [name, setName] = useState('')
  const load = async () => setS(await api<State>('GET', '/local'))
  useEffect(() => { attempt(load) }, [])
  if (!s) return null
  const share = (on: boolean) => attempt(async () => { await api('POST', '/local/share', { on }); await load() }, on ? 'Network access enabled' : 'Network access disabled')
  const keep = (instances: Instance[]) => api('PUT', '/local/instances', { all: instances }).then(load)
  return <>
    <Section title="Connect to another server" about="Enter the connection code or link provided by its administrator. You receive a separate account on that server.">
      {s.instances.length > 0 && <ul className="table">{s.instances.map(i => <li key={i.url}><div><span className="name">{i.name}</span><small>{i.url}</small></div><a className="button primary" href={i.url} target="_blank" rel="noreferrer">Open</a><button onClick={() => attempt(() => keep(s.instances.filter(x => x !== i)))}>Remove</button></li>)}</ul>}
      <Form button="Connect" send={async () => { const url = joinAt(join), base = new URL(url).origin; await keep([...s.instances.filter(i => i.url !== base), { name: name.trim(), url: base }]); window.open(url, '_blank', 'noopener'); setJoin(''); setName('') }}>
        <Text label="Code" required autoComplete="off" placeholder="192.168.1.20:8766/BCDF-GHJK-LM" value={join} set={setJoin} /><Text label="Display name" maxLength={60} placeholder="Optional" value={name} set={setName} /></Form></Section>
    <Section title="Network sharing" about="Other users connect from a browser or their own Kirinuki installation. Each user has a separate account and cannot see your library.">
      <Toggle on={s.share} set={on => { if (on && s.open) setAsk(true); else share(on) }} hint={s.share ? `Available at ${s.addresses.join(' or ')}. Kirinuki keeps running when the window is closed.` : 'Makes Kirinuki reachable from your local network. Your firewall may ask for permission.'}>Allow connections from the local network</Toggle>
      {s.share && <><Form className="inline" button="Create connection code" send={async () => { setMade(await api('POST', '/invites', { note })); setNote('') }}><Text label="Recipient" placeholder="Name, optional" maxLength={60} value={note} set={setNote} /></Form>
        <small>Local network traffic is not encrypted. For access over the internet, use a domain with a TLS certificate or a VPN such as Tailscale. See docs/HOSTING.md. <a href="#/admin/people">Manage users and invitations</a></small></>}</Section>
    <Section title="Background operation"><Toggle on={s.stay} set={stay => attempt(async () => { await api('POST', '/local/options', { stay }); await load() })} hint="When off, Kirinuki exits 15 minutes after the last window is closed and all processing is complete. Turn this on if you use the panel in your editing application without an open window.">Keep running in the background</Toggle>
      {s.can_autostart && <Toggle on={s.autostart} set={start => attempt(async () => { await api('POST', '/local/options', { start }); await load() })}>Launch at system startup</Toggle>}
      <dl><div><dt>Version</dt><dd>{s.version}</dd></div><div><dt>Data folder:</dt><dd>{s.data}</dd></div></dl></Section>
    <NewsSection />
    {ask && <Modal title="Set a user name and password" close={() => setAsk(false)}><p>Network access requires a password-protected account. On this computer you remain signed in automatically.</p>
      <Form button="Save and enable" send={async () => { await api('POST', '/local/share', { on: true, ...f }); setAsk(false); await load(); await reload(); toast('Network access enabled') }}><Text label="Name" required maxLength={40} pattern="[^@]*" autoFocus autoComplete="username" value={f.name} set={n => setF({ ...f, name: n })} /><Text label="Password" type="password" required minLength={8} autoComplete="new-password" hint="At least 8 characters" value={f.password} set={password => setF({ ...f, password })} /></Form></Modal>}
    {made && <Modal title="Connection code" close={() => setMade(null)}><p>Single use, valid for 7 days. The recipient enters it under Settings, This computer in their Kirinuki installation, or opens the link in a browser.</p><div className="stack"><div><span>Code</span><Copy text={made.code} /></div><div><span>Link</span><Copy text={made.url} /></div></div></Modal>}</>
}
