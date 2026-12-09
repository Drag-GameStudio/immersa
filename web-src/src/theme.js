// Light / dark / follow the system. The dark theme is the designed one; the light theme inverts it (see theme.css), so every screen has both with no second stylesheet.
const KEY = 'immersa-theme';
const mq = typeof matchMedia === 'function' ? matchMedia('(prefers-color-scheme: light)') : null;
export const themeMode = () => { try { return localStorage.getItem(KEY) || 'auto'; } catch { return 'auto'; } };
const resolved = m => (m === 'auto' ? (mq && mq.matches ? 'light' : 'dark') : m);
export function applyTheme(m = themeMode()) {
  const r = resolved(m);
  document.documentElement.dataset.theme = r;
  document.documentElement.style.colorScheme = r;
  return r;
}
export function setTheme(m) { try { localStorage.setItem(KEY, m); } catch { /* private mode */ } applyTheme(m); window.dispatchEvent(new Event('immersa-theme')); }
export const nextTheme = m => ({ auto: 'light', light: 'dark', dark: 'auto' }[m] || 'auto');
applyTheme();
if (mq && mq.addEventListener) mq.addEventListener('change', () => { if (themeMode() === 'auto') applyTheme(); });
