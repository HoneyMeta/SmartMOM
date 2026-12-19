// Light / dark mode: one dark palette (tokens.css html[data-theme='dark']), persisted in localStorage.
// index.html applies the stored choice before the first paint, so the page does not flash light.
// Stored values: 'cobalt' (light, the default) and 'dark'.
import { reactive } from 'vue';

export type ThemeId = 'cobalt' | 'dark';

const K_THEME = 'hm_theme';

function readStored(): ThemeId {
  try {
    return localStorage.getItem(K_THEME) === 'dark' ? 'dark' : 'cobalt';
  } catch { /* storage unavailable */ }
  return 'cobalt';
}

export const themeState = reactive<{ id: ThemeId; dark: boolean }>({ id: 'cobalt', dark: false });

function applyDom(id: ThemeId) {
  if (typeof document === 'undefined') return;
  const el = document.documentElement;
  const dark = id === 'dark';
  el.setAttribute('data-theme', id);
  el.classList.toggle('dark', dark);
  el.style.colorScheme = dark ? 'dark' : 'light';
  el.style.backgroundColor = '';
}

export function setTheme(id: ThemeId) {
  themeState.id = id;
  themeState.dark = id === 'dark';
  applyDom(id);
  try { localStorage.setItem(K_THEME, id); } catch { /* */ }
}

export function toggleDark(wantDark?: boolean) {
  const next = typeof wantDark === 'boolean' ? wantDark : !themeState.dark;
  if (next !== themeState.dark) setTheme(next ? 'dark' : 'cobalt');
}

/** Shows light or dark without storing it: a page with its own choice (the shop-floor display). initTheme() goes back to the stored one. */
export function showDark(dark: boolean) {
  const id: ThemeId = dark ? 'dark' : 'cobalt';
  if (themeState.id === id) return;
  themeState.id = id;
  themeState.dark = dark;
  applyDom(id);
}

export function initTheme() {
  const id = readStored();
  themeState.id = id;
  themeState.dark = id === 'dark';
  applyDom(id);
}
