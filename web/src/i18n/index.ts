// UI language (vue-i18n). Defaults to the browser language (zh-TW / zh-HK / zh-Hant -> zh-TW, other zh* -> zh-CN,
// vi* -> vi, otherwise English); switchable.
// Messages live in ../locales/{en,zh-CN,zh-TW,vi}.json, namespaced per page/component ("home.planAttainment").
// zh-TW.json is generated from zh-CN.json (python tools/gen_zh_tw.py); vi.json is machine-translated (tools/translate_locale.py)
// and may miss keys: those fall back to English.
// Placeholders are positional: "{0} pcs" -> $t(key, [n]). Named ECharts templates such as "{b}: {c}" pass through untouched.
// Switching language stores the choice and reloads the page, so module-level labels (menus, enums) are rebuilt in the new language.
import { createI18n } from 'vue-i18n';
import en from '../locales/en.json';
import zhCN from '../locales/zh-CN.json';
import zhTW from '../locales/zh-TW.json';
import vi from '../locales/vi.json';

export type Lang = 'en' | 'zh-CN' | 'zh-TW' | 'vi';
export const LANG_KEY = 'hm_lang';
/** Language names are shown in their own language. */
export const LANGS: { code: Lang; label: string; short: string }[] = [
  { code: 'en', label: 'English', short: 'EN' },
  { code: 'zh-CN', label: '\u7b80\u4f53\u4e2d\u6587', short: '\u7b80' },
  { code: 'zh-TW', label: '\u7e41\u9ad4\u4e2d\u6587', short: '\u7e41' },
  { code: 'vi', label: 'Ti\u1ebfng Vi\u1ec7t', short: 'VI' },
];
const CODES = LANGS.map((l) => l.code) as string[];

/** Any language tag -> a supported UI language (null if none fits). */
export function normLang(v: string | null | undefined): Lang | null {
  const s = String(v || '').trim().toLowerCase().replace(/_/g, '-');
  if (!s) return null;
  if (s.startsWith('zh')) {
    const parts = s.split('-').slice(1);
    return parts.includes('hant') || (!parts.includes('hans') && parts.some((p) => p === 'tw' || p === 'hk' || p === 'mo')) ? 'zh-TW' : 'zh-CN';
  }
  if (s.startsWith('vi')) return 'vi';
  if (s.startsWith('en')) return 'en';
  return null;
}

function initial(): Lang {
  try {
    const q = new URLSearchParams(location.search).get('lang');
    const ql = normLang(q);
    if (ql) localStorage.setItem(LANG_KEY, ql);
    const v = q || localStorage.getItem(LANG_KEY);
    if (v && CODES.includes(v)) return v as Lang;
    const vl = normLang(v);
    if (vl) return vl;
  } catch { /* storage blocked */ }
  // No stored choice: follow the browser language, else English.
  try {
    const l = normLang((navigator.languages && navigator.languages[0]) || navigator.language);
    if (l) return l;
  } catch { /* no navigator */ }
  return 'en';
}

export const lang: Lang = initial();
/** Chinese UI (Simplified or Traditional): CJK typography, 10^4 / 10^8 number units. */
export const isZh = lang === 'zh-CN' || lang === 'zh-TW';
/** BCP-47 tag for Intl / toLocaleString. */
export const intlLocale = ({ en: 'en-US', 'zh-CN': 'zh-CN', 'zh-TW': 'zh-TW', vi: 'vi-VN' } as Record<Lang, string>)[lang];
/** Number formatting: vi keeps "1,234.5" (vi-VN would write "1.234,5", which clashes with the many values formatted with toFixed). */
export const numLocale = lang === 'vi' ? 'en-US' : intlLocale;

// Minimal message format: {0} / {name} are replaced when a value is given, everything else is literal
// (so "@", "|", "{b}" and HTML need no escaping in the locale files).
function compile(msg: any) {
  const s = typeof msg === 'string' ? msg : String(msg ?? '');
  return (ctx: any) => s.replace(/\{(\w+)\}/g, (m: string, k: string) => {
    const v = /^\d+$/.test(k) ? ctx.list(Number(k)) : ctx.named(k);
    return v === undefined || v === null ? m : String(v);
  });
}

export const i18n = createI18n({
  legacy: false,
  globalInjection: true,
  locale: lang,
  fallbackLocale: { 'zh-TW': ['zh-CN', 'en'], default: ['en'] },
  messages: { en, 'zh-CN': zhCN, 'zh-TW': zhTW, vi } as any,
  messageCompiler: compile as any,
  missingWarn: false,
  fallbackWarn: false,
  warnHtmlMessage: false,
});

const gt = i18n.global.t as any;
/** Translate in scripts (templates use the global $t). */
export function $t(key: string, list?: unknown[]): string {
  return list ? gt(key, list) : gt(key);
}

export function setLang(l: Lang) {
  try { localStorage.setItem(LANG_KEY, l); } catch { /* ignore */ }
  const u = new URL(location.href);
  if (u.searchParams.has('lang')) { u.searchParams.delete('lang'); location.replace(u.toString()); } else location.reload();
}

try { document.documentElement.lang = lang; } catch { /* ssr / tests */ }
