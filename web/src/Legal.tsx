/* The terms and the privacy notice. They describe what this app really does, so a change in the app may need a change here, and then a
   new date in config.TERMS. Who runs the service is filled in under Admin, Server. */
import { ReactNode, useEffect, useState } from 'react'
import { api, errorText, Hello, Me } from './api'
import { Form } from './ui'
import './legal.css'

const Sheet = ({ title, h, children }: { title: string; h: Hello; children: ReactNode }) => <div className="legal"><header><a className="brand" href="#/">Kirinuki</a><nav aria-label="Legal"><a href="#/terms">Terms</a><a href="#/privacy">Privacy</a></nav></header>
  <main><h1>{title}</h1><p className="dim">In force from {new Date(h.terms + 'T12:00').toLocaleDateString([], { dateStyle: 'long' })}</p>{children}</main></div>
const Part = ({ title, children }: { title: string; children: ReactNode }) => <section><h2>{title}</h2>{children}</section>
const Who = ({ h }: { h: Hello }) => h.operator ? <p>This service is run by <b>{h.operator}</b>{h.country && `, ${h.country}`}.{h.contact && <> Contact: <b>{h.contact}</b>.</>}</p> : <p>Whoever runs this server has not filled in their name yet. Ask them before you upload anything that matters.</p>

export function Legal({ page }: { page: 'terms' | 'privacy' }) {
  const [h, setH] = useState<Hello | null>(null), [err, setErr] = useState('')
  useEffect(() => { api<Hello>('GET', '/hello').then(setH, e => setErr(errorText(e))) }, [])
  if (!h) return <p className="empty">{err || 'Loading'}</p>
  return page === 'terms' ? <Terms h={h} /> : <Privacy h={h} />
}

const Terms = ({ h }: { h: Hello }) => <Sheet title="Terms of use" h={h}>
  <Part title="Who you are dealing with"><Who h={h} /><p>By creating an account you agree to these terms.</p></Part>
  <Part title="What you get"><p>Kirinuki stores and indexes videos you add, so that you can search them by picture and dialogue, cut clips and send them to editing programs. You can stop using it at any time.</p></Part>
  <Part title="Your videos stay yours"><p>You keep every right you have in your files. You allow the service to store, copy, convert, index and show them, only as far as that is needed to provide it to you.</p>
    <p>Add only videos you are allowed to use in this way. You are responsible for what you add and for what you do with the clips.</p></Part>
  {h.compress_uploads && <Part title="Uploads are altered"><p><b>To save space, uploaded videos are compressed again and the original file is not kept.</b> {h.user_compress ? 'This is the default, and you can turn it off for each upload.' : 'This cannot be turned off.'} A video is replaced only if that saves at least 15%.{!h.compress_modern && ' Videos that are already in HEVC or AV1 format are not changed.'} The result looks and sounds almost the same but is not identical, and it can have another file type.</p>
    <p>Keep your own copy of anything you need in its original form. This service is not a backup.</p></Part>}
  <Part title="Folders you link"><p>When you link a network or cloud folder, the videos stay there and are not compressed. If you rename, move or delete files through Kirinuki, or set up a sync, that happens to the real files in that folder. Search data, bins and settings are stored on this service.</p></Part>
  <Part title="What is not allowed"><ul><li>Content that is against the law, or that violates somebody else’s rights or privacy</li><li>Trying to reach other people’s accounts or files, or to disturb the service</li><li>Selling access to your account, or using it as general file storage for others</li></ul><p>An account used in this way can be suspended or closed. Unless the law or an emergency forbids it, you are told why and get the chance to download your files first.</p></Part>
  <Part title="If something goes wrong"><p>The service is looked after with care, but it can be interrupted, and files can be lost. As far as the law allows, it comes without a guarantee, and liability is limited to damage that was caused on purpose or by gross negligence. Rights you have as a consumer are not affected.</p></Part>
  <Part title="Changes and the end"><p>If these terms change in a way that matters, you are asked to agree again. You can delete your account under Settings at any time. If the service closes, you get reasonable notice to download your files.</p></Part>
</Sheet>

const Privacy = ({ h }: { h: Hello }) => <Sheet title="Privacy notice" h={h}>
  <Part title="Who is responsible"><Who h={h} /></Part>
  <Part title="What is stored, and why"><dl>
    <div><dt>Your account</dt><dd>Name, email address, and a one-way fingerprint of your password. Needed to sign you in and to reset the password.</dd></div>
    <div><dt>Your videos</dt><dd>The files you upload. For linked folders, only file names and details, and parts of files for a while when you play them.</dd></div>
    <div><dt>Search data</dt><dd>Numbers that describe the pictures, subtitles, and what was said if you use speech to text. All of it is worked out on machines the operator controls. It is not sent to an AI company and is not used to train anything.</dd></div>
    <div><dt>What you make</dt><dd>Bins, notes and settings.</dd></div>
    <div><dt>Keys to linked storage</dt><dd>If you connect a cloud service or network folder, what is needed to open it. It is used for nothing else and removed when you remove the connection.</dd></div>
    <div><dt>Security records</dt><dd>When and from which address and browser you signed in, and important changes to your account. Kept for 180 days to find misuse.</dd></div></dl>
    <p>This is needed to provide the service you asked for, and, for security records, to keep it safe.</p></Part>
  <Part title="Who can see it"><p>Other people who use the service cannot see your videos or search data. In the app, the operator sees your name, email, security records and how much space you use, but not your videos. Someone who looks after the server could technically reach the files on it. They do so only if you ask, if it is needed to fix a fault, or if the law requires it.</p>
    <p>Data is passed to others only as far as this needs it:</p><ul>{h.bucket && <li>The cloud storage that holds uploads. Files and their names are encrypted before they are sent there, so it cannot read them.</li>}{h.mail && <li>The mail service that delivers messages to you.</li>}<li>Services you connect yourself, and AI assistants or editing programs you give a key to.</li></ul></Part>
  <Part title="Cookies"><p>One cookie keeps you signed in. Your browser also remembers display settings. There are no advertising or tracking cookies.</p></Part>
  <Part title="How long"><p>Until you delete it. Deleting a video or your account removes the files and search data at once. Files you delete from a linked folder stay in that folder’s own trash for 30 days. {h.backups && <>Daily safety copies of accounts and search data, without videos, are kept for {h.keep_backups} days. </>}A copy made before an update of Kirinuki is kept for 30 days.</p></Part>
  <Part title="Your rights"><p>Under Settings, Account you can correct your details, download your data and delete the account. You can also ask{h.contact ? <> <b>{h.contact}</b></> : ' the operator'} for a copy, a correction or deletion, or object to a use. If you are not satisfied, you can complain to the data protection authority where you live.</p></Part>
</Sheet>

/** After the terms have changed, or for accounts from before there were any. */
export const Agree = ({ me, reload }: { me: Me; reload: () => Promise<void> }) => <div className="gate"><div><span className="brand">Kirinuki</span><h1>Terms and privacy</h1>
  <p>Before you go on, read the <a href="#/terms" target="_blank">terms of use</a> and the <a href="#/privacy" target="_blank">privacy notice</a>.{me.compress_uploads && ' They also explain that uploaded videos are compressed and the originals are not kept.'}</p>
  <Form button="I agree" send={async () => { await api('POST', '/me/agree', { to: 'terms' }); await reload() }}>{null}</Form>
  <p className="other"><a href="/api/me/export" download>Download my data</a><button className="link" onClick={() => api('POST', '/logout').finally(() => { location.hash = '#/'; reload() })}>Sign out</button></p></div></div>
