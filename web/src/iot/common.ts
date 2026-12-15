// IoT platform pages (smartmom/iot): shared helpers — enum labels from /api/meta, state tones, value / age formatting.
import { $t } from '../i18n';
import { ent } from '../api';

/** Enum label of an entity field (labels come translated from /api/meta). */
export function enumLab(entity: string, field: string, v: any): string {
  const f = (ent(entity)?.fields || []).find((x: any) => x.name === field);
  return (f?.enum || {})[v] ?? (v === null || v === undefined || v === '' ? '—' : String(v));
}
export function enumOpts(entity: string, field: string): { value: string; label: string }[] {
  const f = (ent(entity)?.fields || []).find((x: any) => x.name === field);
  return Object.entries(f?.enum || {}).map(([value, label]) => ({ value, label: String(label) }));
}
export type Tone = 'neutral' | 'primary' | 'amber' | 'ok' | 'warn' | 'bad' | 'ai';
export const STATE_TONE: Record<string, Tone> = { online: 'ok', offline: 'bad', never: 'neutral', disabled: 'neutral' };
export const CMD_TONE: Record<string, Tone> = { pending: 'neutral', sent: 'primary', acked: 'ok', failed: 'bad', timeout: 'warn' };
export const OTA_TONE: Record<string, Tone> = { pending: 'neutral', notified: 'primary', downloading: 'primary', installing: 'amber', success: 'ok', failed: 'bad',
  cancelled: 'neutral', timeout: 'warn', draft: 'neutral', running: 'primary', done: 'ok' };
export const LEVEL_TONE: Record<string, Tone> = { info: 'neutral', warn: 'warn', fault: 'bad', critical: 'bad' };

/** Seconds → "12 s ago" / "5 min ago" / "3 h ago" / "2 d ago". */
export function ago(s: number | null | undefined): string {
  if (s === null || s === undefined || !Number.isFinite(+s)) return '—';
  const v = Math.max(0, +s);
  if (v < 60) return $t('iot.agoS', [Math.round(v)]);
  if (v < 3600) return $t('iot.agoM', [Math.round(v / 60)]);
  if (v < 86400) return $t('iot.agoH', [Math.round(v / 3600)]);
  return $t('iot.agoD', [Math.round(v / 86400)]);
}
/** Property value → display text (enum label, bool, number with unit). */
export function show(p: any, v: any): string {
  if (v === null || v === undefined || v === '') return '—';
  const en = p?.enum || {};
  const k = typeof v === 'boolean' ? String(v) : String(v).replace(/\.0$/, '');
  if (en[k] !== undefined) return en[k];
  if (typeof v === 'boolean') return v ? $t('iot.on') : $t('iot.off');
  const u = p?.unit ? ' ' + p.unit : '';
  if (typeof v === 'number') return (Number.isInteger(v) ? String(v) : String(+v.toPrecision(5))) + u;
  return String(v) + u;
}
export const short = (t: any) => (t ? String(t).slice(5, 19) : '—');
export const PROTO_TONE: Record<string, Tone> = { mqtt: 'primary', tags: 'amber', sim: 'ai' };
/** Parse "k=v" lines (enum editor) into an object; inverse of enumText. */
export function parseEnum(s: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of String(s || '').split(/\n|;/)) {
    const m = line.split('=');
    if (m.length >= 2 && m[0].trim() !== '') out[m[0].trim()] = m.slice(1).join('=').trim();
  }
  return out;
}
export const enumText = (e: any) => Object.entries(e || {}).map(([k, v]) => `${k}=${v}`).join('\n');
/** Short label of a product's connection type (cards, lists). */
export const protoLab = (p: string) => ({ mqtt: $t('iot.proto_mqtt'), tags: $t('iot.proto_tags'), sim: $t('iot.proto_sim') } as Record<string, string>)[p] || p;
