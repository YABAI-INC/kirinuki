import { IndexOpts } from './api'
import { Range, Select, Toggle } from './ui'

export const WHO: [string, string][] = [['off', 'Off'], ['auto', 'Automatic (live action or animation, per shot)'], ['real', 'Live action only'], ['drawn', 'Animation only']]
const LANGS: [string, string][] = [['', 'Detect automatically'], ['ja', 'Japanese'], ['en', 'English'], ['zh', 'Chinese'], ['ko', 'Korean'], ['fr', 'French'], ['de', 'German'], ['es', 'Spanish']]

/** `photos`: only asked for folders, as an uploaded photo is clearly wanted. `compress`: which compression settings this person may choose, if any. Network folders are never compressed.
 *  `tracks`: the audio tracks to choose from, where the files are known. */
export function IndexOptions({ o, set, compress, photos, tracks }: { o: IndexOpts; set: (o: IndexOpts) => void; compress?: May | false; photos?: boolean; tracks?: [string, string][] }) {
  const up = (x: Partial<IndexOpts>) => set({ ...o, ...x })
  return <div className="option-groups">
    <fieldset><legend>Visuals</legend>
      <Toggle on={o.visual} set={visual => up({ visual })} hint="Enables search by visual content">Index visuals</Toggle>
      {photos && <Toggle on={o.photos} set={photos => up({ photos })} hint="Leave off for folders that contain cover art or posters">Include photos</Toggle>}
      {o.visual && <><Range label="Sampling interval" value={o.every} set={every => up({ every })} min={0.25} max={5} step={0.25} show={n => `${n} s`} hint="Every shot is sampled at least once. Shorter intervals capture brief moments within long shots and increase index size." />
        <Range label="Shot detection sensitivity" value={o.sensitivity} set={sensitivity => up({ sensitivity })} min={0} max={1} step={0.05} show={n => `${Math.round(n * 100)}%`} hint="Threshold for detecting cuts between consecutive frames. Higher values also detect soft cuts and cuts between similar images, but flashes and fast motion can split a shot. Lower values detect only hard cuts and can merge adjacent shots. Search results are whole shots. Default: 80%." />
        <Toggle on={o.dedupe} set={dedupe => up({ dedupe })} hint="Reduces index size for static shots">Skip near-identical frames</Toggle></>}
    </fieldset>
    <fieldset><legend>Dialogue</legend>
      <Toggle on={o.subtitles} set={subtitles => up({ subtitles })} hint="Imports subtitle tracks contained in the file">Use embedded subtitles</Toggle>
      {o.subtitles && <label className="field"><span>Subtitle languages</span><input value={o.sub_langs.join(', ')} onChange={e => up({ sub_langs: e.target.value.split(',').map(s => s.trim()) })} /><small>ISO 639-2 codes, such as eng, jpn. Leave empty for all languages.</small></label>}
      <Select label="Speech transcription" value={o.speech} set={speech => up({ speech })} options={[['off', 'Off'], ['auto', 'When no text subtitles exist'], ['always', 'Always']]} hint="Transcribes spoken dialogue from the selected audio track." />
      {o.speech !== 'off' && <><Select label="Transcription model" value={o.speech_model} set={speech_model => up({ speech_model })} options={[['tiny', 'Tiny (fastest)'], ['base', 'Base'], ['small', 'Small (balanced)'], ['medium', 'Medium (better translation)'], ['large-v3', 'Large v3 (most accurate, slowest)']]} />
        <Select label="Output language" value={o.speech_task} set={speech_task => up({ speech_task })} options={[['both', 'Original and English translation'], ['transcribe', 'Original language'], ['translate', 'English translation']]} />
        <Select label="Spoken language" value={o.speech_lang} set={speech_lang => up({ speech_lang })} options={LANGS} />
        {tracks ? <Select label="Audio track" value={tracks.some(t => t[0] === String(o.audio_track)) ? String(o.audio_track) : ''} disabled={tracks.length < 2} set={s => up({ audio_track: s ? +s : null })} options={tracks} hint={tracks.some(t => t[1].includes('not in all')) ? 'Videos without the selected track use their default track.' : undefined} />
          : <label className="field"><span>Audio track</span><input type="number" min={1} placeholder="Default track" value={o.audio_track === null ? '' : o.audio_track + 1} onChange={e => up({ audio_track: e.target.value ? Math.max(0, +e.target.value - 1) : null })} /><small>Files without this track use their default track.</small></label>}</>}
    </fieldset>
    <fieldset><legend>On-screen text</legend>
      <Toggle on={o.screen} set={screen => up({ screen })} hint="Detects signs, titles and burned-in captions in 50 languages using OCR. Processing takes about one minute per hour of video.">Recognize on-screen text</Toggle>
    </fieldset>
    <fieldset><legend>People</legend>
      <Select label="Face detection" value={o.people === 'both' ? 'auto' : o.people} set={people => up({ people })} options={WHO} hint="Groups detected faces by person to enable search by person. Face data is stored only on this server and can be deleted on the People page." />
    </fieldset>
    {compress && (compress.compress || compress.encode && o.compress) && <Compress o={o} set={set} may={compress} />}</div>
}

type May = { compress: boolean; encode: boolean }
export const SPEED: [string, string][] = [['fast', 'Fast (default)'], ['best', 'Smallest files (slower)']]
export const PRESET = '“Smallest files” takes about twice as long and produces video streams a few percent smaller at the same quality value.'
export const MODERN = ['hevc', 'av1']
export const packing = ({ compress, compress_modern, compress_quality, compress_speed }: IndexOpts) => ({ compress, compress_modern, compress_quality, compress_speed })

/** Whether and how the files are made smaller, as far as this person may choose. */
export function Compress({ o, set, may }: { o: IndexOpts; set: (o: IndexOpts) => void; may: May }) {
  const up = (x: Partial<IndexOpts>) => set({ ...o, ...x })
  return <fieldset><legend>Storage</legend>
      {may.compress && <Toggle on={o.compress} set={compress => up({ compress })} hint="Replaces the source file with an HEVC version if this saves at least 15% and leaves search results unchanged. The original is not retained.">Compress source files</Toggle>}
      {may.compress && o.compress && <Toggle on={o.compress_modern} set={compress_modern => up({ compress_modern })} hint="These formats are already compressed efficiently. HEVC videos can often still be reduced, AV1 videos rarely, and each additional pass lowers quality.">Include HEVC and AV1 videos</Toggle>}
      {may.encode && o.compress && <><Range label="Quality" value={44 - o.compress_quality} set={n => up({ compress_quality: 44 - n })} min={8} max={26} step={1} hint="Higher values preserve more detail and save less space." />
        <Select label="Encoder preset" value={o.compress_speed} set={compress_speed => up({ compress_speed })} options={SPEED} hint={PRESET} /></>}
    </fieldset>
}
