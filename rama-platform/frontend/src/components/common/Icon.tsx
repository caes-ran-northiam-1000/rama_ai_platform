import type { CSSProperties, SVGProps } from 'react'

/**
 * One consistent stroke-icon set (24px grid, 1.75 stroke, currentColor).
 * Replaces the Unicode glyphs / emoji used for nav, toolbar and composer
 * icons, which render differently per OS and font.
 *
 * Icons are decorative by default (aria-hidden). Pass `title` to make one
 * meaningful on its own; otherwise put the accessible name on the parent
 * button via aria-label.
 */

const P = {
  // ---- navigation / surfaces ----
  home: <><path d="M3 11.5 12 4l9 7.5" /><path d="M5.5 10v9.5h13V10" /><path d="M10 19.5v-5h4v5" /></>,
  chat: <path d="M4 5.5h16v10.5H9.5L5.5 19.5V16H4z" />,
  projects: <><rect x="3.5" y="4" width="7" height="7" rx="1.5" /><rect x="13.5" y="4" width="7" height="7" rx="1.5" /><rect x="3.5" y="13" width="7" height="7" rx="1.5" /><rect x="13.5" y="13" width="7" height="7" rx="1.5" /></>,
  sources: <><path d="M4 5.5C4 4.4 7.6 3.5 12 3.5s8 .9 8 2-3.6 2-8 2-8-.9-8-2Z" /><path d="M4 5.5v6.5c0 1.1 3.6 2 8 2s8-.9 8-2V5.5" /><path d="M4 12v6.5c0 1.1 3.6 2 8 2s8-.9 8-2V12" /></>,
  research: <><circle cx="10.5" cy="10.5" r="6" /><path d="m15 15 5.5 5.5" /><path d="M8 10.5h5M10.5 8v5" /></>,
  missions: <><circle cx="12" cy="12" r="8.5" /><circle cx="12" cy="12" r="4.5" /><circle cx="12" cy="12" r="1" /></>,
  shelf: <><path d="M5 4h4v16H5z" /><path d="M10.5 4h4v16h-4z" /><path d="m16 5.5 3.8-1 3 14.2-3.8 1z" transform="translate(-2.5 0)" /></>,
  compute: <><path d="M18 5H6.5l6 7-6 7H18" /></>,
  engineering: <><path d="m8 8-4.5 4L8 16" /><path d="m16 8 4.5 4L16 16" /><path d="m13.5 5-3 14" /></>,
  studio: <><path d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.5l-1.9-5.7L4.5 10.9 10.1 9z" /><path d="M19 3.5v3M17.5 5h3" /></>,
  ops: <><circle cx="12" cy="12" r="3" /><path d="M12 3.5v2.3M12 18.2v2.3M3.5 12h2.3M18.2 12h2.3M6 6l1.6 1.6M16.4 16.4 18 18M6 18l1.6-1.6M16.4 7.6 18 6" /></>,
  admin: <><path d="M12 3.5 19.5 6v5.5c0 4.4-3.1 7.6-7.5 9-4.4-1.4-7.5-4.6-7.5-9V6z" /><path d="m9 12 2.2 2.2L15.5 10" /></>,
  search: <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></>,
  activity: <path d="M3 12h4l2.5-6.5 4.5 13 2.5-6.5H21" />,
  settings: <><path d="M4 7h9M17 7h3M4 17h3M11 17h9" /><circle cx="15" cy="7" r="2" /><circle cx="9" cy="17" r="2" /></>,
  terminal: <><rect x="3" y="4.5" width="18" height="15" rx="2" /><path d="m7 9.5 3 3-3 3M12.5 15.5H17" /></>,
  clipboard: <><rect x="5" y="5" width="14" height="16" rx="2" /><path d="M9 5V3.5h6V5M8.5 10h7M8.5 14h7M8.5 18h4" /></>,
  presentation: <><rect x="3.5" y="4" width="17" height="12" rx="1.5" /><path d="M12 16v4M8 20h8M8 12l2.5-2.5 2 2 3.5-4" /></>,

  // ---- actions / chrome ----
  plus: <path d="M12 5v14M5 12h14" />,
  menu: <path d="M4 6.5h16M4 12h16M4 17.5h16" />,
  close: <path d="m6 6 12 12M18 6 6 18" />,
  more: <><circle cx="5.5" cy="12" r="1.1" fill="currentColor" /><circle cx="12" cy="12" r="1.1" fill="currentColor" /><circle cx="18.5" cy="12" r="1.1" fill="currentColor" /></>,
  'chevron-left': <path d="m14.5 6-6 6 6 6" />,
  'chevron-right': <path d="m9.5 6 6 6-6 6" />,
  'chevron-down': <path d="m6 9.5 6 6 6-6" />,
  'arrow-left': <><path d="M19.5 12h-15" /><path d="m10 6.5-5.5 5.5 5.5 5.5" /></>,
  'arrow-up': <><path d="M12 19.5v-14" /><path d="m6.5 10 5.5-5.5 5.5 5.5" /></>,
  'arrow-down': <><path d="M12 4.5v15" /><path d="m6.5 14 5.5 5.5 5.5-5.5" /></>,
  'arrow-right': <><path d="M4.5 12h15" /><path d="m14 6.5 5.5 5.5-5.5 5.5" /></>,
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2.8v2M12 19.2v2M2.8 12h2M19.2 12h2M5.5 5.5l1.4 1.4M17.1 17.1l1.4 1.4M5.5 18.5l1.4-1.4M17.1 6.9l1.4-1.4" /></>,
  moon: <path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z" />,
  user: <><circle cx="12" cy="8.5" r="3.5" /><path d="M5 20c.8-3.6 3.5-5.5 7-5.5s6.2 1.9 7 5.5" /></>,
  logout: <><path d="M10 4.5H5.5v15H10" /><path d="M9.5 12h10" /><path d="m16 8.5 3.5 3.5-3.5 3.5" /></>,
  keyboard: <><rect x="2.5" y="6" width="19" height="12" rx="2" /><path d="M6 10h.01M9.5 10h.01M13 10h.01M16.5 10h.01M7.5 14h9" /></>,
  help: <><circle cx="12" cy="12" r="9" /><path d="M9.6 9.4a2.5 2.5 0 1 1 3.4 2.3c-.7.3-1 .8-1 1.5" /><path d="M12 16.6h.01" /></>,
  panel: <><rect x="3.5" y="4.5" width="17" height="15" rx="2" /><path d="M14.5 4.5v15" /></>,
  canvas: <><path d="M3.5 8V6A2.5 2.5 0 0 1 6 3.5h2M16 3.5h2A2.5 2.5 0 0 1 20.5 6v2M20.5 16v2a2.5 2.5 0 0 1-2.5 2.5h-2M8 20.5H6A2.5 2.5 0 0 1 3.5 18v-2" /><path d="M12 12c-1-1.5-1.75-2-2.75-2-1.15 0-2 .9-2 2s.85 2 2 2c1 0 1.75-.5 2.75-2s1.75-2 2.75-2c1.15 0 2 .9 2 2s-.85 2-2 2c-1 0-1.75-.5-2.75-2Z" /></>,
  bell: <><path d="M18 9.5a6 6 0 1 0-12 0c0 4.5-1.5 5.5-2.5 6.5h17c-1-1-2.5-2-2.5-6.5" /><path d="M10.3 19.5a2 2 0 0 0 3.4 0" /></>,
  key: <><circle cx="8" cy="15" r="4" /><path d="m11 12 9-9M17 6l2.5 2.5M14.5 8.5 17 11" /></>,
  lock: <><rect x="4.5" y="10.5" width="15" height="10" rx="2" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" /></>,
  play: <path d="M7 4.5v15l12-7.5z" />,
  download: <><path d="M12 4v11M7.5 11 12 15.5 16.5 11M5 20h14" /></>,
  maximize: <><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" /></>,
  minimize: <><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" /></>,
  flask: <><path d="M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2" /><path d="M6.453 15h11.094" /><path d="M8.5 2h7" /></>,

  // ---- chat / composer ----
  paperclip: <path d="m20 11.5-8 8a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7L9.7 17.2a1.7 1.7 0 0 1-2.4-2.4L15 7" />,
  camera: <><rect x="3.5" y="6.5" width="17" height="13" rx="2" /><path d="m8 6.5 1.5-3h5l1.5 3" /><circle cx="12" cy="13" r="3.2" /></>,
  mic: <><rect x="9" y="3.5" width="6" height="11" rx="3" /><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3" /></>,
  record: <circle cx="12" cy="12" r="6" />,
  stop: <rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" />,
  send: <><path d="M12 19.5v-14" /><path d="m5.5 12 6.5-6.5 6.5 6.5" /></>,
  copy: <><rect x="8.5" y="8.5" width="11" height="11" rx="2" /><path d="M15.5 8.5v-2a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2" /></>,
  edit: <><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z" /><path d="m13.5 6.5 4 4" /></>,
  'edit-mark': <><path d="m3.8 20.6 1.8-6.2L16.3 3.7l3.9 3.9L9.7 18.1z" stroke="#11112f" /><path d="m3.8 20.6 6-2.5-4.2-3.7z" stroke="#11112f" /><path d="m16.3 3.7 2.2-2.1 4 4-2.3 2" stroke="#0b9f8c" /><path d="m12.2 12.8 4.2-4.2" stroke="#0b9f8c" /></>,
  refresh: <><path d="M19.5 12a7.5 7.5 0 0 1-13 5" /><path d="M4.5 12a7.5 7.5 0 0 1 13-5" /><path d="M17.5 3v4h-4M6.5 21v-4h4" /></>,
  branch: <><circle cx="6.5" cy="5.5" r="2" /><circle cx="6.5" cy="18.5" r="2" /><circle cx="17.5" cy="9" r="2" /><path d="M6.5 7.5v9M17.5 11c0 3-4 3-8.5 4.5" /></>,
  bookmark: <path d="M6.5 3.5h11v17L12 16.5l-5.5 4z" />,
  folder: <><path d="M3.5 6.5h6l2 2h9v9.5a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" /><path d="M3.5 8.5h17" /></>,
  speaker: <><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z" /><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11" /></>,
  star: <path d="m12 3.6 2.5 5.1 5.6.8-4 4 .9 5.6-5-2.7-5 2.7.9-5.6-4-4 5.6-.8z" />,
  'thumb-up': <><path d="M7.5 10.5V20h-3v-9.5z" /><path d="M7.5 10.5 11 4c1.7 0 2.5 1.2 2.2 2.8L12.7 9.5H18a2 2 0 0 1 2 2.4l-1.3 6.2a2 2 0 0 1-2 1.9H7.5" /></>,
  'thumb-down': <><path d="M7.5 13.5V4h-3v9.5z" /><path d="M7.5 13.5 11 20c1.7 0 2.5-1.2 2.2-2.8L12.7 14.5H18a2 2 0 0 0 2-2.4l-1.3-6.2a2 2 0 0 0-2-1.9H7.5" /></>,
  heart: <path d="M12 20.3C7.2 16.6 3.8 13.4 3.8 9.6 3.8 6.9 5.9 4.8 8.5 4.8c1.5 0 2.9.8 3.5 2 .6-1.2 2-2 3.5-2 2.6 0 4.7 2.1 4.7 4.8 0 3.8-3.4 7-8.2 10.7z" />,
  upload: <><path d="M12 15.5v-11" /><path d="m7 9.5 5-5 5 5" /><path d="M4.5 16v3.5h15V16" /></>,
  link: <><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1" /><path d="M14 10a4 4 0 0 0-5.7 0l-3 3A4 4 0 0 0 11 18.7l1-1" /></>,
  trash: <><path d="M4.5 6.5h15M9.5 6.5v-2h5v2" /><path d="m6.5 6.5 1 13h9l1-13" /></>,
  pin: <><path d="m14 3.5 6.5 6.5-3 .8-3.5 3.5.5 4.2-1.5 1.5-4-4-5 5" /><path d="m9.5 7.5 7 7" /></>,
  archive: <><rect x="3.5" y="4.5" width="17" height="4.5" rx="1" /><path d="M5.5 9v10h13V9M10 13h4" /></>,
} as const

export type IconName = keyof typeof P

export interface IconProps extends Omit<SVGProps<SVGSVGElement>, 'name' | 'title'> {
  name: IconName
  /** px size of the square icon (default 16). */
  size?: number
  /** Makes the icon meaningful to assistive tech; omit for decorative use. */
  title?: string
}

export default function Icon({ name, size = 16, title, style, ...rest }: IconProps) {
  const s: CSSProperties = { flex: 'none', display: 'block', ...style }
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      role={title ? 'img' : undefined}
      aria-hidden={title ? undefined : true}
      aria-label={title}
      focusable="false"
      style={s}
      {...rest}
    >
      {P[name]}
    </svg>
  )
}

/** True when `name` is a registered icon (guards string keys coming from the nav registry). */
export function isIconName(name: string): name is IconName {
  return Object.prototype.hasOwnProperty.call(P, name)
}
