/* Appearance, kept in this browser. Colours somebody picks are shifted until text on and in them can be read. */
export type Look = { mode: '' | 'dark' | 'light'; accent: string; tone: string; text: number }
export const LOOK: Look = { mode: '', accent: '#cf3f29', tone: 'cool', text: 14 }
export const ACCENTS: [string, string][] = [['#cf3f29', 'Cut red'], ['#b26a00', 'Amber'], ['#2f7d4f', 'Green'], ['#0f7c86', 'Teal'], ['#2f6fd0', 'Blue'], ['#7a55c7', 'Violet'], ['#c23a7a', 'Pink'], ['#5b6570', 'Grey']]
export const TONES: [string, string][] = [['cool', 'Cool grey'], ['plain', 'Plain grey'], ['warm', 'Warm grey'], ['black', 'Black, for OLED screens']]
/** Hue and strength of the greys */
const HUE: Record<string, [number, number]> = { plain: [0, 0], warm: [38, 1] }

export const read = (): Look => {
  try { const l = { ...LOOK, ...JSON.parse(localStorage.getItem('look') ?? '{}') }, old = localStorage.getItem('theme'); if (old && !localStorage.getItem('look')) l.mode = old; return l } catch { return LOOK }
}
const parts = (c: string) => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16))
const light = (c: number[]) => { const [r, g, b] = c.map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4 }); return .2126 * r + .7152 * g + .0722 * b }
export const contrast = (a: number[], b: number[]) => { const [x, y] = [light(a), light(b)].sort((p, q) => q - p); return (x + .05) / (y + .05) }
const hex = (c: number[]) => '#' + c.map(v => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('')
/** The colour, moved towards black or white until it stands out from `on` */
export function shifted(c: string, on: number[], to: number, least = 4.6) {
  const from = parts(c); let now = from
  for (let k = 0; k <= 1 && contrast(now, on) < least; k += .02) now = from.map(v => v + (to - v) * k)
  return hex(now)
}
/** The usual greys are cool. Others keep their lightness and change their tint. */
const GREYS = { '--bg': ['#eef0f2', '#111315'], '--panel': ['#ffffff', '#191c1f'], '--raise': ['#e2e5e9', '#262a2f'], '--well': ['#ffffff', '#0c0e10'], '--line': ['#cbd0d6', '#30353b'], '--edge': ['#8d95a0', '#59616b'], '--ink': ['#15181b', '#eceff1'], '--dim': ['#545c66', '#9ba4ae'] }
const tint = (c: string, [, on]: [number, number]) => { const p = parts(c), m = (p[0] + p[1] + p[2]) / 3, s = Math.max(...p) - Math.min(...p); return hex(on ? [m + s * .5, m + s * .08, m - s * .55] : [m, m, m]) }
const BLACK: Record<string, string> = { '--bg': '#000000', '--panel': '#0b0c0d', '--well': '#000000', '--raise': '#1d2023' }

export function apply(l: Look) {
  const d = document.documentElement, s = d.style
  if (l.mode) d.dataset.theme = l.mode; else delete d.dataset.theme
  for (const k of [...Object.keys(GREYS), '--cut', '--fill', '--fill-over']) s.removeProperty(k)
  s.fontSize = l.text === LOOK.text ? '' : `${l.text}px`
  if (l.tone !== 'cool') for (const [k, [a, b]] of Object.entries(GREYS)) s.setProperty(k, l.tone === 'black' ? `light-dark(${a}, ${BLACK[k] ?? b})` : `light-dark(${tint(a, HUE[l.tone] ?? [0, 0])}, ${tint(b, HUE[l.tone] ?? [0, 0])})`)
  if (l.accent !== LOOK.accent) {
    const fill = shifted(l.accent, [255, 255, 255], 0)
    s.setProperty('--fill', fill); s.setProperty('--fill-over', hex(parts(fill).map(v => v * .86)))
    s.setProperty('--cut', `light-dark(${shifted(l.accent, [238, 240, 242], 0)}, ${shifted(l.accent, [38, 42, 47], 255)})`)
  }
}
export const keep = (l: Look) => { localStorage.setItem('look', JSON.stringify(l)); localStorage.removeItem('theme'); apply(l) }
