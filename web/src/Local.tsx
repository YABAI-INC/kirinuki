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
  if (!base || /\s/.test(base)) throw new Error('That does not look like a code or an address')
  return base + (code ? `/#/join/${code.length < 20 ? code.replace(/[^a-z0-9]/gi, '').toUpperCase() : code}` : '/')
}

export function Quit({ folded }: { folded: boolean }) {
  const [ask, setAsk] = useState(false)
  return <><button className="link" onClick={() => setAsk(true)} title={folded ? 'Quit Kirinuki' : undefined}><Icon name="out" /><span className="label">Quit</span></button>
    {ask && <Confirm title="Quit Kirinuki?" button="Quit" close={() => setAsk(false)} go={async () => { await api('POST', '/local/quit'); setTimeout(() => window.close(), 300) }}><p>Work in the queue stops and carries on next time. Premiere and other programs cannot reach it until you open it again.</p></Confirm>}</>
}

export function Computer({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [s, setS] = useState<State | null>(null), [ask, setAsk] = useState(false), [f, setF] = useState({ name: me.name === 'Me' ? '' : me.name, password: '' }), [made, setMade] = useState<{ code: string; url: string } | null>(null), [note, setNote] = useState('')
  const [join, setJoin] = useState(''), [name, setName] = useState('')
  const load = async () => setS(await api<State>('GET', '/local'))
  useEffect(() => { attempt(load) }, [])
  if (!s) return null
  const share = (on: boolean) => attempt(async () => { await api('POST', '/local/share', { on }); await load() }, on ? 'Others can connect now' : 'Only this computer can use it now')
  const keep = (instances: Instance[]) => api('PUT', '/local/instances', { all: instances }).then(load)
  return <>
    <Section title="Use Kirinuki on another computer" about="Paste the code or link you were given. You get an account there and see the videos you may use there.">
      {s.instances.length > 0 && <ul className="table">{s.instances.map(i => <li key={i.url}><div><span className="name">{i.name}</span><small>{i.url}</small></div><a className="button primary" href={i.url} target="_blank" rel="noreferrer">Open</a><button onClick={() => attempt(() => keep(s.instances.filter(x => x !== i)))}>Remove</button></li>)}</ul>}
      <Form button="Connect" send={async () => { const url = joinAt(join), base = new URL(url).origin; await keep([...s.instances.filter(i => i.url !== base), { name: name.trim(), url: base }]); window.open(url, '_blank', 'noopener'); setJoin(''); setName('') }}>
        <Text label="Code" required autoComplete="off" placeholder="192.168.1.20:8766/BCDF-GHJK-LM" value={join} set={setJoin} /><Text label="Call it" maxLength={60} placeholder="Optional" value={name} set={setName} /></Form></Section>
    <Section title="Let others use this one" about="People connect from a browser or their own Kirinuki. They get accounts of their own and cannot see your videos.">
      <Toggle on={s.share} set={on => { if (on && s.open) setAsk(true); else share(on) }} hint={s.share ? `On your network at ${s.addresses.join(' or ')}. It keeps running when you close the window.` : 'Computers on your network can then reach this one. Your system may ask whether to allow that.'}>Let people on my network connect</Toggle>
      {s.share && <><Form className="inline" button="Make a code" send={async () => { setMade(await api('POST', '/invites', { note })); setNote('') }}><Text label="Code for" placeholder="Name, optional" maxLength={60} value={note} set={setNote} /></Form>
        <small>Traffic inside your network is not encrypted. For use over the internet, put Kirinuki behind a web address with a certificate, or use a private network such as Tailscale; docs/HOSTING.md explains both. <a href="#/admin/people">People and invitations</a></small></>}</Section>
    <Section title="Running"><Toggle on={s.stay} set={stay => attempt(async () => { await api('POST', '/local/options', { stay }); await load() })} hint="Otherwise it closes by itself 15 minutes after the last window, once its work is done. Turn this on if you use the panel in your editing program without a window here.">Keep running when the window is closed</Toggle>
      {s.can_autostart && <Toggle on={s.autostart} set={start => attempt(async () => { await api('POST', '/local/options', { start }); await load() })}>Start with this computer</Toggle>}
      <dl><div><dt>Version</dt><dd>{s.version}</dd></div><div><dt>Data is kept in</dt><dd>{s.data}</dd></div></dl></Section>
    <NewsSection />
    {ask && <Modal title="Choose a name and password" close={() => setAsk(false)}><p>With others on the network you need an account of your own. On this computer you still get in without it.</p>
      <Form button="Save and let others in" send={async () => { await api('POST', '/local/share', { on: true, ...f }); setAsk(false); await load(); await reload(); toast('Others can connect now') }}><Text label="Name" required maxLength={40} pattern="[^@]*" autoFocus autoComplete="username" value={f.name} set={n => setF({ ...f, name: n })} /><Text label="Password" type="password" required minLength={8} autoComplete="new-password" hint="At least 8 characters" value={f.password} set={password => setF({ ...f, password })} /></Form></Modal>}
    {made && <Modal title="Code to connect" close={() => setMade(null)}><p>It works once, within 7 days. They type it in their Kirinuki under Settings, This computer, or open the link in a browser.</p><div className="stack"><div><span>Code</span><Copy text={made.code} /></div><div><span>Link</span><Copy text={made.url} /></div></div></Modal>}</>
}
