import { ReactNode, useEffect, useState } from 'react'
import { api, errorText, Hello, Me } from './api'
import { joinAt } from './Local'
import { Form, Text, toast } from './ui'

const Gate = ({ title, about, children }: { title: string; about?: ReactNode; children: ReactNode }) =>
  <div className="gate"><div><a className="brand" href="#/">Kirinuki</a><h1>{title}</h1>{about && <p>{about}</p>}{children}</div></div>

/** Signing in, joining, and setting up a new server, whichever applies. */
export function Enter({ hello, invite, fresh, link, done }: { hello: Hello; invite: string; fresh: boolean; link: boolean; done: () => Promise<void> }) {
  const [mode, setMode] = useState<'in' | 'up' | 'forgot' | 'sent' | 'code'>(hello.setup || invite || fresh ? 'up' : 'in')
  const [f, setF] = useState({ name: '', password: '', email: '' }), [agree, setAgree] = useState(false), [bad, setBad] = useState('')
  const field = (k: keyof typeof f) => ({ value: f[k], set: (v: string) => setF({ ...f, [k]: v }) })
  useEffect(() => { if (invite) api('GET', '/invite/' + encodeURIComponent(invite)).catch(e => setBad(errorText(e))) }, [invite])
  const can = hello.setup || !!invite || hello.signup === 'open'

  if (mode === 'forgot') return <Gate title="Forgot your password?" about={hello.mail ? 'Enter your verified email address to receive a reset link.' : 'Email is not configured on this server. Request a reset link from an administrator.'}>
    {hello.mail && <Form button="Send link" send={async () => { await api('POST', '/forgot', { email: f.email }); setMode('sent') }}><Text label="Email" type="email" required autoFocus autoComplete="email" {...field('email')} /></Form>}
    <p className="other"><button className="link" onClick={() => setMode('in')}>Back to sign in</button></p></Gate>
  if (mode === 'code') return <Gate title="Enter connection code" about="Issued by the administrator of this server.">
    <Form button="Continue" send={async () => { location.assign(joinAt(f.name, location.origin)) }}><Text label="Code" required autoFocus autoComplete="off" {...field('name')} /></Form>
    <p className="other"><button className="link" onClick={() => setMode('in')}>Back to sign in</button></p></Gate>
  if (mode === 'sent') return <Gate title="Check your email" about="If the address belongs to a verified account, a reset link has been sent. It is valid for one hour.">
    <p className="other"><button className="link" onClick={() => setMode('in')}>Back to sign in</button></p></Gate>
  if (mode === 'up' && can) return <Gate title={hello.setup ? 'Set up Kirinuki' : 'Create your account'} about={hello.setup ? 'The first account is the administrator, who manages the server and its users.' : invite ? 'You have been invited to this server.' : 'Search your footage by visual content, dialogue or people.'}>
    {bad ? <p className="error" role="alert">{bad}</p> : <Form button={hello.setup ? 'Create admin account' : 'Create account'} send={async () => { await api('POST', '/signup', { ...f, invite, agree }); await done() }}>
      <Text label="Name" required maxLength={40} pattern="[^@]*" title="A name cannot contain @" autoFocus autoComplete="username" {...field('name')} />
      <Text label="Email" type="email" required={hello.need_email} maxLength={200} autoComplete="email" hint={!hello.need_email ? 'Optional' : hello.setup || !hello.mail ? 'Used to sign in and to reset your password' : 'A verification link is sent to this address. Also used for password resets.'} {...field('email')} />
      <Text label="Password" type="password" required minLength={8} autoComplete="new-password" hint="At least 8 characters" {...field('password')} />
      {!hello.setup && !hello.local && <label className="agree"><input type="checkbox" required checked={agree} onChange={e => setAgree(e.target.checked)} /><span>I agree to the <a href="#/terms" target="_blank">terms of use</a> and have read the <a href="#/privacy" target="_blank">privacy notice</a>{hello.compress_uploads && <small>Uploaded videos are re-encoded to save space, and the originals are not retained.</small>}</span></label>}</Form>}
    {!hello.setup && <p className="other">Already have an account? <button className="link" onClick={() => setMode('in')}>Sign in</button></p>}</Gate>
  return <Gate title="Sign in" about={link ? 'Sign in to connect your editing application.' : 'Search your footage by visual content, dialogue or people.'}>
    <Form button="Sign in" send={async () => { await api('POST', '/login', { name: f.name, password: f.password }); await done() }}>
      <Text label="Name or email" required autoFocus autoComplete="username" {...field('name')} />
      <Text label="Password" type="password" required autoComplete="current-password" {...field('password')} /></Form>
    <p className="other">{can && <>New here? <button className="link" onClick={() => setMode('up')}>Create an account</button></>}{!can && hello.signup === 'invite' && <button className="link" onClick={() => setMode('code')}>Use a connection code</button>}<button className="link" onClick={() => setMode('forgot')}>Forgot password</button></p></Gate>
}

/** The app's own window arrives here with a key that works once. */
export function Arrive({ token, done }: { token: string; done: () => Promise<void> }) {
  const [bad, setBad] = useState('')
  useEffect(() => { api('POST', '/local/enter', { token }).then(async () => { history.replaceState(null, '', '#/search'); dispatchEvent(new HashChangeEvent('hashchange')); await done() }, e => setBad(errorText(e))) }, [token])
  return bad ? <Gate title="Session link expired" about={bad}><p>Launch Kirinuki again from its shortcut to open a new session.</p></Gate> : <p className="empty">Opening</p>
}

export function Reset({ token, done }: { token: string; done: () => Promise<void> }) {
  const [pw, setPw] = useState(''), [name, setName] = useState('')
  if (name) return <Gate title="Password changed" about={`Sign in as ${name} with your new password. Connected applications, such as Premiere Pro or Resolve, must be reconnected.`}><p className="other"><a href="#/search" onClick={() => done()}>Sign in</a></p></Gate>
  return <Gate title="Choose a new password"><Form button="Save password" send={async () => setName((await api<{ name: string }>('POST', '/reset', { token, password: pw })).name)}>
    <Text label="New password" type="password" required minLength={8} autoFocus autoComplete="new-password" hint="At least 8 characters" value={pw} set={setPw} /></Form></Gate>
}

export function Verify({ token, done }: { token: string; done: () => Promise<void> }) {
  const [ok, setOk] = useState(false)
  return <Gate title={ok ? 'Email verified' : 'Verify your email'} about={ok ? 'This address can now be used to sign in and to reset your password.' : 'Confirm that this address belongs to you.'}>
    {ok ? <p className="other"><a href="#/search" onClick={() => done()}>Continue</a></p> : <Form button="Confirm" send={async () => { await api('POST', '/verify', { token }); setOk(true) }}>{null}</Form>}</Gate>
}

/** After signing up, until the address is confirmed. Opening the link on any device lets this page continue by itself. */
export function Waiting({ me, reload }: { me: Me; reload: () => Promise<void> }) {
  const [other, setOther] = useState(false), [email, setEmail] = useState(''), [pw, setPw] = useState('')
  const out = <button className="link" onClick={() => api('POST', '/logout').finally(() => { location.hash = '#/'; reload() })}>Sign out</button>
  if (other) return <Gate title="Use another address">
    <Form button={me.mail ? 'Send link' : 'Save'} send={async () => { await api('PATCH', '/me', { email, password: pw }); await reload(); setPw(''); setOther(false) }}>
      <Text label="Email" type="email" required autoFocus autoComplete="email" value={email} set={setEmail} />
      <Text label="Your password" type="password" required autoComplete="current-password" value={pw} set={setPw} /></Form>
    <p className="other"><button className="link" onClick={() => setOther(false)}>Back</button></p></Gate>
  if (!me.mail) return <Gate title="Pending approval" about={<>Email is not configured on this server, so an administrator must approve your account. Your address is <b>{me.email}</b>. This page updates automatically.</>}>
    <p className="other"><button className="link" onClick={() => setOther(true)}>Use another address</button>{out}</p></Gate>
  return <Gate title="Check your email" about={<>A verification link was sent to <b>{me.email}</b>. Open it to activate your account. This page updates automatically.</>}>
    <p>If it does not arrive, check your spam folder or resend it.</p>
    <Form button="Resend" send={async () => { await api('POST', '/me/confirm'); toast('Sent') }}>{null}</Form>
    <p className="other"><button className="link" onClick={() => setOther(true)}>Use another address</button>{out}</p></Gate>
}

/** Opened by the panel or script in an editing program. The person checks the code, so nobody can slip in a program of their own. */
export function LinkPage({ code, me }: { code: string; me: Me }) {
  const [typed, setTyped] = useState(code), [found, setFound] = useState<{ computer: string; program: string } | null>(null), [ok, setOk] = useState(false), [bad, setBad] = useState('')
  const look = async (c: string) => { setFound(await api('GET', '/link/' + encodeURIComponent(c.trim()))) }
  useEffect(() => { setTyped(code); setFound(null); setOk(false); setBad(''); if (code) look(code).catch(e => setBad(errorText(e))) }, [code])
  const shown = typed.toUpperCase().replace(/[^A-Z0-9]/g, '').replace(/(.{4})(?=.)/, '$1-')
  if (ok) return <Gate title={`${found?.program} is connected`} about="Return to the application. Clips can now be sent to it from Kirinuki."><p className="other"><a href="#/search">Open Kirinuki</a></p></Gate>
  if (found) return <Gate title={`Connect ${found.program}?`} about={<>Signed in as <b>{me.name}</b>. Verify that the Kirinuki panel{found.computer && <> on <b>{found.computer}</b></>} shows this code:</>}>
    <p className="code">{shown}</p><p>It will be able to search your library and to save and place clips. It cannot delete videos or modify your account.</p>
    <Form button="Connect" send={async () => { await api('POST', '/link/approve', { code: typed }); setOk(true) }}>{null}</Form>
    <p className="other"><a href="#/search">I did not request this</a></p></Gate>
  return <Gate title="Connect an editing application" about="Enter the code shown in its Kirinuki panel.">{bad && <p className="error" role="alert">{bad}</p>}
    <Form button="Continue" send={() => look(typed)}><Text label="Code" required autoFocus autoComplete="off" value={typed} set={setTyped} /></Form><p className="other"><a href="#/search">Cancel</a></p></Gate>
}
