// Validation rules picked from lists instead of typed: a rule is a list of conditions "field - comparison - value (or another field)", all or any of which must hold.
// It is stored as the same expression text the rule engine evaluates (smartmom/rules/formula.py), so rules written by hand keep working; the ones simple enough
// open here as conditions again (parse), anything else stays a formula (parse returns null).
import { $t } from '../i18n';
import { ent, session } from '../api';

export type Cond = { f: string; op: string; kind: 'val' | 'field' | 'today'; v: any; pct: number };
export type Rule = { all: boolean; conds: Cond[] };
export type FieldDef = { name: string; label: string; t: string; ref?: string; enum?: Record<string, string>; hide?: string[] };

const NUM = ['int', 'float'], DATE = ['date', 'datetime'];
export const isNum = (d?: FieldDef | null) => !!d && NUM.includes(d.t);
export const isDate = (d?: FieldDef | null) => !!d && DATE.includes(d.t);
const usable = (f: any) => !['text', 'json', 'file'].includes(f.t) && f.name !== 'password_hash';
const def = (f: any, name: string, label: string): FieldDef => ({ name, label, t: f.t || 'str', ref: f.ref, enum: f.enum, hide: f.hide });

/** The field groups to choose from: the record's own fields, then (one level) the fields of the records it refers to; lines: totals of the detail lines. */
export function fieldGroups(entity: string, lines = false): { label: string; options: FieldDef[] }[] {
  const e = ent(entity);
  if (!e) return [];
  const own = (e.fields || []).filter(usable);
  const out = [{ label: e.label, options: own.map((f: any) => def(f, f.name, f.label)) }];
  const kid = lines && e.children?.length ? ent(e.children[0][0]) : null;
  if (kid) out.push({ label: $t('ruleBuilder.lineTotal', [kid.label]), options: kid.fields.filter((f: any) => NUM.includes(f.t) && f.name !== 'seq')
    .map((f: any) => ({ name: `SUM(lines.${f.name})`, label: $t('ruleBuilder.lineSum', [f.label]), t: 'float' })) });
  for (const f of own) {
    const r = f.t === 'ref' && f.ref ? ent(f.ref) : null;
    if (r) out.push({ label: f.label, options: (r.fields || []).filter(usable).map((x: any) => def(x, `${f.name}.${x.name}`, `${f.label} \u203a ${x.label}`)) });
  }
  return out;
}
export function fieldDef(entity: string, name: string): FieldDef | null {
  for (const g of fieldGroups(entity, true)) { const d = g.options.find((x) => x.name === name); if (d) return d; }
  return null;
}

/** Comparisons that make sense for the type of the field. */
export function opsOf(d?: FieldDef | null): [string, string][] {
  const eq: [string, string][] = [['=', $t('ruleBuilder.eq')], ['<>', $t('ruleBuilder.ne')]];
  const has: [string, string][] = [['filled', $t('ruleBuilder.filled')], ['blank', $t('ruleBuilder.blank')]];
  if (!d) return [...eq, ...has];
  if (isNum(d) || isDate(d)) return [['>=', isDate(d) ? $t('ruleBuilder.notBefore') : $t('ruleBuilder.ge')], ['<=', isDate(d) ? $t('ruleBuilder.notAfter') : $t('ruleBuilder.le')],
    ['>', isDate(d) ? $t('ruleBuilder.after') : $t('ruleBuilder.gt')], ['<', isDate(d) ? $t('ruleBuilder.before') : $t('ruleBuilder.lt')], ...eq, ...has];
  if (d.t === 'bool') return [['yes', $t('ruleBuilder.yes')], ['no', $t('ruleBuilder.no')]];
  if (d.t === 'enum') return [['=', $t('ruleBuilder.eq')], ['<>', $t('ruleBuilder.ne')], ['in', $t('ruleBuilder.in')], ['notin', $t('ruleBuilder.notin')], ...has];
  if (d.t === 'ref') return [...eq, ...has];
  return [...eq, ['has', $t('ruleBuilder.contains')], ['hasnot', $t('ruleBuilder.notContains')], ...has];
}
export const noValue = (op: string) => ['filled', 'blank', 'yes', 'no'].includes(op);
export const canCompareField = (op: string) => ['>=', '<=', '>', '<', '=', '<>'].includes(op);
const set = (v: any) => v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length);
export const complete = (c: Cond) => !!c.f && !!c.op && (noValue(c.op) || c.kind === 'today' || (set(c.v) && (c.kind !== 'field' || c.pct > 0)));

// ---------- conditions -> expression ----------
const lit = (v: any, d?: FieldDef | null): string => (typeof v === 'number' ? String(v) : typeof v === 'boolean' ? (v ? 'TRUE' : 'FALSE')
  : isNum(d) && /^-?\d+(\.\d+)?$/.test(String(v)) ? String(v) : JSON.stringify(String(v)));
// A field with a time of day is compared with a day by its day only: "not after today" includes the whole of today
const day = (name: string, d?: FieldDef | null) => (d?.t === 'datetime' ? `DATEVALUE(${name})` : name);
const factor = (pct: number) => String(+(pct / 100).toFixed(6));
export function build(r: Rule, entity: string): string {
  const one = (c: Cond) => {
    const d = fieldDef(entity, c.f);
    if (c.op === 'filled') return `NOT(ISBLANK(${c.f}))`;
    if (c.op === 'blank') return `ISBLANK(${c.f})`;
    if (c.op === 'yes') return `${c.f} = TRUE`;
    if (c.op === 'no') return `NOT(${c.f})`;
    if (c.op === 'has') return `CONTAINS(${c.f}, ${JSON.stringify(String(c.v))})`;
    if (c.op === 'hasnot') return `NOT(CONTAINS(${c.f}, ${JSON.stringify(String(c.v))}))`;
    if (c.op === 'in' || c.op === 'notin') { const s = `IN(${c.f}, ${(Array.isArray(c.v) ? c.v : [c.v]).map((x: any) => JSON.stringify(String(x))).join(', ')})`; return c.op === 'in' ? s : `NOT(${s})`; }
    if (c.kind === 'today') return `${day(c.f, d)} ${c.op} TODAY()`;
    const o = c.kind === 'field' ? fieldDef(entity, c.v) : null;
    if (o && isDate(d) && o.t !== d!.t) return `${day(c.f, d)} ${c.op} ${day(c.v, o)}`;
    if (c.kind === 'field') return `${c.f} ${c.op} ${c.v}${isNum(d) && c.pct !== 100 ? ' * ' + factor(c.pct) : ''}`;
    return `${day(c.f, d)} ${c.op} ${lit(c.v, d)}`;
  };
  return r.conds.map(one).join(r.all ? ' and ' : ' or ');
}

// ---------- expression -> conditions (null: not a plain list of conditions) ----------
const TOK = /\s*(?:("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(-?\d+(?:\.\d+)?)|(SUM\(\s*lines\.\w+\s*\))|([A-Za-z_]\w*(?:\.\w+)?)|(>=|<=|<>|!=|==|[=<>*(),]))/y;
type T = { k: 'str' | 'num' | 'fld' | 'sym'; v: any };
function tokens(s: string): T[] | null {
  const out: T[] = [];
  TOK.lastIndex = 0;
  while (TOK.lastIndex < s.length) {
    if (!s.slice(TOK.lastIndex).trim()) break;
    const m = TOK.exec(s);
    if (!m) return null;
    if (m[1] !== undefined) out.push({ k: 'str', v: m[1].slice(1, -1).replace(/\\(.)/g, '$1') });
    else if (m[2] !== undefined) out.push({ k: 'num', v: Number(m[2]) });
    else if (m[3] !== undefined) out.push({ k: 'fld', v: m[3].replace(/\s+/g, '') });
    else if (m[4] !== undefined) out.push({ k: 'fld', v: m[4] });
    else out.push({ k: 'sym', v: m[5] === '==' ? '=' : m[5] === '!=' ? '<>' : m[5] });
  }
  return out;
}
export function parse(expr: string, entity: string): Rule | null {
  const s = (expr || '').trim().replace(/^=/, '');
  if (!s) return { all: true, conds: [] };
  const ts = tokens(s);
  if (!ts) return null;
  let i = 0;
  const word = (t?: T) => (t?.k === 'fld' ? String(t.v).toLowerCase() : ''), sym = (v: string) => ts[i]?.k === 'sym' && ts[i].v === v;
  const need = (v: string) => { if (!sym(v)) throw 0; i++; };
  const field = () => { const t = ts[i++]; if (t?.k !== 'fld' || !fieldDef(entity, t.v)) throw 0; return t.v as string; };
  const base = { kind: 'val' as const, v: null, pct: 100 };
  // A function call by name, or a comparison
  const term = (): Cond => {
    if (sym('(')) { i++; const c = term(); need(')'); return c; }
    const w = word(ts[i]), call = ts[i + 1]?.k === 'sym' && ts[i + 1].v === '(';
    if (w === 'not') {
      i++;
      const c = term(), flip: Record<string, string> = { blank: 'filled', has: 'hasnot', in: 'notin', yes: 'no' };
      if (!flip[c.op]) throw 0;
      return { ...c, op: flip[c.op] };
    }
    if (call && w === 'isblank') { i += 2; const f = field(); need(')'); return { ...base, f, op: 'blank' }; }
    if (call && (w === 'contains' || w === 'in')) {
      i += 2;
      const f = field(), vs: any[] = [];
      while (sym(',')) { i++; const t = ts[i++]; if (t?.k !== 'str' && t?.k !== 'num') throw 0; vs.push(t.v); }
      need(')');
      if (!vs.length || (w === 'contains' && vs.length > 1)) throw 0;
      return { ...base, f, op: w === 'in' ? 'in' : 'has', v: w === 'in' ? vs.map(String) : String(vs[0]) };
    }
    const dayOf = () => { if (word(ts[i]) !== 'datevalue' || ts[i + 1]?.v !== '(') return null; i += 2; const x = field(); need(')'); return x; };
    const ld = dayOf(), f = ld || field(), d = fieldDef(entity, f)!;
    // Whether each side is cut to the day must be exactly as build() writes it, otherwise the rule means something else than the lists would show
    const plain = (rd: boolean, o?: FieldDef | null) => { if (!!ld !== (d.t === 'datetime' && o?.t !== 'datetime') || rd !== (o?.t === 'datetime' && d.t !== 'datetime')) throw 0; };
    const t = ts[i];
    if (t?.k !== 'sym' || !['>=', '<=', '>', '<', '=', '<>'].includes(t.v)) { if (d.t === 'bool') return { ...base, f, op: 'yes' }; throw 0; }
    i++;
    const op = t.v as string, rd = dayOf();
    if (rd) { const o = fieldDef(entity, rd); if (!isDate(d)) throw 0; plain(true, o); return { ...base, f, op, kind: 'field', v: rd }; }
    const r = ts[i++];
    if (!r) throw 0;
    if (r.k === 'num' || r.k === 'str') { plain(false); return { ...base, f, op, v: r.v }; }
    if (r.k !== 'fld') throw 0;
    const rw = word(r);
    if (rw === 'today' && sym('(')) { i++; need(')'); plain(false); return { ...base, f, op, kind: 'today' }; }
    if (rw === 'true' || rw === 'false') { if (d.t !== 'bool' || !['=', '<>'].includes(op)) throw 0; return { ...base, f, op: (rw === 'true') === (op === '=') ? 'yes' : 'no' }; }
    const o = fieldDef(entity, r.v);
    if (!o) throw 0;
    plain(false, isDate(d) ? o : null);
    let pct = 100;
    if (sym('*')) { i++; const n = ts[i++]; if (n?.k !== 'num' || !(n.v > 0)) throw 0; pct = +(n.v * 100).toFixed(4); }
    return { ...base, f, op, kind: 'field', v: r.v, pct };
  };
  try {
    const w = word(ts[0]), wrap = (w === 'and' || w === 'or') && ts[1]?.v === '(';
    const conds: Cond[] = [];
    let all = true;
    if (wrap) {
      all = w === 'and'; i = 2;
      for (;;) { conds.push(term()); if (sym(',')) { i++; continue; } need(')'); break; }
    } else {
      conds.push(term());
      let join = '';
      while (i < ts.length) {
        const j = word(ts[i]);
        if ((j !== 'and' && j !== 'or') || (join && j !== join)) throw 0;
        join = j; i++;
        conds.push(term());
      }
      all = join !== 'or';
    }
    if (i !== ts.length) return null;
    // A comparison the lists do not offer for this type of field stays a formula
    return conds.every((c) => opsOf(fieldDef(entity, c.f)).some(([k]) => k === c.op)) ? { all, conds } : null;
  } catch { return null; }
}

/** The rule in words, e.g. "Good ≤ Operation › Planned and Remark is filled in". */
export function words(r: Rule, entity: string, names: Record<string, string> = {}): string {
  return r.conds.map((c) => {
    const d = fieldDef(entity, c.f), op = opsOf(d).find(([k]) => k === c.op)?.[1] || c.op;
    const val = (v: any) => d?.enum?.[v] || names[`${d?.ref}:${v}`] || String(v);
    const right = noValue(c.op) ? '' : c.kind === 'today' ? $t('common.today') : c.kind === 'field' ? (fieldDef(entity, c.v)?.label || c.v) + (c.pct !== 100 && isNum(d) ? ` \u00d7 ${c.pct}%` : '')
      : Array.isArray(c.v) ? c.v.map(val).join(' / ') : val(c.v);
    return [d?.label || c.f, op, right].filter(Boolean).join(' ');
  }).join(` ${r.all ? $t('ruleBuilder.and') : $t('ruleBuilder.or')} `);
}
export const known = (entity: string) => (session.meta?.entities || []).some((e: any) => e.name === entity);
