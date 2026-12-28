/* Square, one line weight, drawn on a 16 px grid. */
const P: Record<string, string> = {
  folder: 'M1.5 3.5h5l1.5 2h6.5v8h-13z', open: 'M1.5 13.5v-10h5l1.5 2h5.5v2M1.5 13.5l2-6h11.5l-2 6z',
  video: 'M1.5 2.5h13v11h-13zM4.5 2.5v11M11.5 2.5v11M1.5 6.2h3M1.5 9.8h3M11.5 6.2h3M11.5 9.8h3',
  uploads: 'M1.5 9.5v4h13v-4M8 11V2.5M4.5 6L8 2.5 11.5 6', local: 'M1.5 9.5h13v4h-13zM3.5 2.5h9l2 7h-13zM11 11.5h1.5',
  cloud: 'M4 12.5h8.5v-1h2v-4h-2v-2h-2v-2h-5v3h-2v1h-2v4h2v1z', server: 'M1.5 2.5h13v4.5h-13zM1.5 9h13v4.5h-13zM4 4.7h2M4 11.2h2',
  sync: 'M2.5 6.5h10M9.5 3.5l3 3M13.5 9.5h-10M6.5 12.5l-3-3', add: 'M8 2.5v11M2.5 8h11', more: 'M3 8h.01M8 8h.01M13 8h.01', twist: 'M6 3.5L10.5 8 6 12.5',
  refresh: 'M13.5 2.5v4h-4M2.5 13.5v-4h4M13 6.5a5.5 5.5 0 0 0-10-1M3 9.5a5.5 5.5 0 0 0 10 1', fold: 'M3 8h10M5 2.5L8 5.5 11 2.5M5 13.5L8 10.5 11 13.5', view: 'M1.5 4h13M1.5 8h13M1.5 12h13M5 2.5v3M11 6.5v3M7 10.5v3', bin: 'M2.5 4.5h11M6 4.5v-2h4v2M4 4.5v9h8v-9M6.5 7v4M9.5 7v4',
}
Object.assign(P, {
  search: 'M7 2.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM10.5 10.5l3.5 3.5', bins: 'M2.5 6.5h11v7h-11zM4 4.5h8M5.5 2.5h5',
  people: 'M5.5 2.5h5v5h-5zM2.5 13.5v-3.5h11v3.5', picture: 'M1.5 2.5h13v11h-13zM1.5 11l3.5-3.5 3 3 2-2 4.5 4M10.5 5.5h.01', close: 'M4 4l8 8M12 4l-8 8',
  queue: 'M2.5 3.5h2v2h-2zM2.5 10.5h2v2h-2zM7 4.5h7M7 11.5h7', settings: 'M1.5 4.5h7M11.5 4.5h3M8.5 2.5h3v4h-3zM1.5 11.5h3M7.5 11.5h7M4.5 9.5h3v4h-3z',
  admin: 'M8 1.5l5.5 2v4c0 3.5-2.5 6-5.5 7-3-1-5.5-3.5-5.5-7v-4z', out: 'M6.5 2.5h-4v11h4M7 8h7M11 5l3 3-3 3', side: 'M1.5 2.5h13v11h-13zM5.5 2.5v11',
})
const CLOUD = ['drive', 'onedrive', 'dropbox', 's3']
export const Icon = ({ name, className }: { name: string; className?: string }) =>
  <svg className={'icon' + (className ? ' ' + className : '')} viewBox="0 0 16 16" aria-hidden><path d={P[name] ?? P[CLOUD.includes(name) ? 'cloud' : 'server']} strokeWidth={name === 'more' ? 2.4 : undefined} /></svg>
