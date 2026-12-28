import { IndexOpts } from './api'
import { Range, Select, Toggle } from './ui'

export const WHO: [string, string][] = [['off', 'Off'], ['auto', 'Real or drawn, decided for each video'], ['real', 'Real people'], ['drawn', 'Drawn characters'], ['both', 'Both, slower']]
const LANGS: [string, string][] = [['', 'Detect automatically'], ['ja', 'Japanese'], ['en', 'English'], ['zh', 'Chinese'], ['ko', 'Korean'], ['fr', 'French'], ['de', 'German'], ['es', 'Spanish']]

/** `photos`: only asked for folders, as an uploaded photo is clearly wanted. `compress`: only an admin is asked, and only for folders on the server. Uploads are always compressed, network folders never. */
export function IndexOptions({ o, set, compress, photos }: { o: IndexOpts; set: (o: IndexOpts) => void; compress?: boolean; photos?: boolean }) {
  const up = (x: Partial<IndexOpts>) => set({ ...o, ...x })
  return <div className="option-groups">
    <fieldset><legend>Visuals</legend>
      <Toggle on={o.visual} set={visual => up({ visual })} hint="Find scenes by what is on screen">Index visuals</Toggle>
      {photos && <Toggle on={o.photos} set={photos => up({ photos })} hint="Leave this off for film folders with cover pictures">Index photos as well</Toggle>}
      {o.visual && <><Range label="Look every" value={o.every} set={every => up({ every })} min={0.25} max={5} step={0.25} show={n => `${n} s`} hint="Every shot always gets at least one look. Shorter catches brief moments in long shots and stores more." />
        <Range label="Cut sensitivity" value={o.sensitivity} set={sensitivity => up({ sensitivity })} min={0} max={1} step={0.05} show={n => `${Math.round(n * 100)}%`} hint="Higher splits footage into more, shorter shots." />
        <Toggle on={o.dedupe} set={dedupe => up({ dedupe })} hint="Saves space on still shots">Skip frames that look the same</Toggle></>}
    </fieldset>
    <fieldset><legend>Dialogue</legend>
      <Toggle on={o.subtitles} set={subtitles => up({ subtitles })} hint="Reads text tracks already in the file">Use embedded subtitles</Toggle>
      {o.subtitles && <label className="field"><span>Subtitle languages</span><input value={o.sub_langs.join(', ')} onChange={e => up({ sub_langs: e.target.value.split(',').map(s => s.trim()) })} /><small>Three-letter codes, such as eng, jpn. Leave empty for all.</small></label>}
      <Select label="Speech to text" value={o.speech} set={speech => up({ speech })} options={[['off', 'Off'], ['auto', 'Only when there are no text subtitles'], ['always', 'Always']]} hint="Runs once. Listens to the audio and writes down what is said." />
      {o.speech !== 'off' && <><Select label="Accuracy" value={o.speech_model} set={speech_model => up({ speech_model })} options={[['tiny', 'Tiny, fastest'], ['base', 'Base'], ['small', 'Small, balanced'], ['medium', 'Medium, better for translation'], ['large-v3', 'Large, most accurate and slowest']]} />
        <Select label="Write in" value={o.speech_task} set={speech_task => up({ speech_task })} options={[['both', 'Original language and English'], ['transcribe', 'Original language'], ['translate', 'English']]} />
        <Select label="Spoken language" value={o.speech_lang} set={speech_lang => up({ speech_lang })} options={LANGS} />
        <label className="field"><span>Audio track</span><input type="number" min={1} placeholder="Default track" value={o.audio_track === null ? '' : o.audio_track + 1} onChange={e => up({ audio_track: e.target.value ? Math.max(0, +e.target.value - 1) : null })} /></label></>}
    </fieldset>
    <fieldset><legend>Text on screen</legend>
      <Toggle on={o.screen} set={screen => up({ screen })} hint="Signs, titles, letters and captions that are part of the picture, in 50 languages. Takes about a minute for each hour of video.">Read text in the picture</Toggle>
    </fieldset>
    <fieldset><legend>People</legend>
      <Select label="Find faces" value={o.people} set={people => up({ people })} options={WHO} hint="Sorts the faces it sees into people, so you can search for them. Everything stays on this computer or server, and you can delete it all on the People page." />
    </fieldset>
    {compress && <fieldset><legend>Storage</legend>
      <Toggle on={o.compress} set={compress => up({ compress })} hint="Replaces the file itself with a smaller HEVC version, only if it saves at least 15% and search results stay the same. The original is not kept.">Compress the video</Toggle>
      {o.compress && <Range label="Quality" value={44 - o.compress_quality} set={n => up({ compress_quality: 44 - n })} min={8} max={26} step={1} hint="Higher looks better and saves less." />}
    </fieldset>}</div>
}
