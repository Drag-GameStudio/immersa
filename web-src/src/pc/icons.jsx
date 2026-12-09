// Тонкие линейные иконки в духе SF Symbols (stroke 1.6, скругления). Общий набор для PC и VR лежит в ../icons.js
import { ICONS } from '../icons.js';
const P = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round' };
const S = ({ children, size = 17 }) => <svg width={size} height={size} viewBox="0 0 24 24" {...P}>{children}</svg>;
export const Mic = p => <S {...p}><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" /></S>;
export const Gear = p => <S {...p}><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" /></S>;
export const Visor = p => <S {...p}><path d="M3 9.5C3 8 4 7 5.5 7h13C20 7 21 8 21 9.5v4c0 1.7-1.3 3-3 3h-2.2c-.8 0-1.5-.4-1.9-1.1l-.5-.9a1.6 1.6 0 0 0-2.8 0l-.5.9c-.4.7-1.1 1.1-1.9 1.1H6c-1.7 0-3-1.3-3-3z" /></S>;
export const Wifi = p => <S {...p}><path d="M2.5 9.5a14 14 0 0 1 19 0M5.5 13a9.5 9.5 0 0 1 13 0M8.6 16.4a5 5 0 0 1 6.8 0" /><circle cx="12" cy="19.6" r="1.1" fill="currentColor" /></S>;
export const Terminal = p => <S {...p}><rect x="3" y="4.5" width="18" height="15" rx="3" /><path d="M7 9.5l3 2.5-3 2.5M12.5 15H17" /></S>;
export const Home = p => <S {...p}><path d="M4 10.5L12 4l8 6.5V19a1 1 0 0 1-1 1h-4.5v-6h-5v6H5a1 1 0 0 1-1-1z" /></S>;
export const Close = p => <S {...p}><path d="M6.5 6.5l11 11M17.5 6.5l-11 11" /></S>;

export const Clip = p => <S {...p}><path d="M20 11.5l-7.8 7.8a5 5 0 0 1-7-7l8.2-8.2a3.4 3.4 0 0 1 4.8 4.8l-8.3 8.3a1.8 1.8 0 0 1-2.5-2.5l7.6-7.6" /></S>;
export const Key = p => <S {...p}><circle cx="8" cy="15" r="4" /><path d="M11 12l9-9M16 7l3 3M14 9l2 2" /></S>;

/** Any icon of the shared set by name: <Ico n="chat" size={16} />. Without a name (unknown) nothing is drawn. */
export const Ico = ({ n, size = 16, style, className }) => ICONS[n] ? <svg width={size} height={size} viewBox="0 0 24 24" {...P} style={{ flex: 'none', verticalAlign: '-0.2em', ...style }} className={className} aria-hidden="true"><path d={ICONS[n]} /></svg> : null;
