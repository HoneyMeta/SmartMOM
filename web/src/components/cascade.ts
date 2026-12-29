// Cascading fields (schema.py HIER, F.by): a child field lists only what belongs to the parent chosen in the same form.
// by = [[parent field, column of the child's entity (or link.parent_col.child_col through a link table) / query parameter], ...], nearest parent first.
// Special entries (schema.py CASCADE_BY): parent "=value" is a fixed value (line-side warehouses only); column "same:<col>" = records whose <col> equals
// that column of the chosen parent record (same inventory org); column "lines@<type field>" = records used on the lines of the chosen document,
// whose entity is in <type field> (materials of the chosen source document).
// head: the document header, for line fields whose parent is left empty on the line (it defaults to the header's).
export type ByFilter = { col: string; value: any } | null;
const has = (v: any) => v !== null && v !== undefined && v !== '';
function parentVal(p: string, c: string, row: any, head?: any) {
  if (p.startsWith('=')) return p.slice(1);
  const v = has(row?.[p]) ? row[p] : head?.[p];
  if (!c.startsWith('lines@') || !has(v)) return v;
  const k = c.slice(6), t = has(row?.[k]) ? row[k] : head?.[k];
  return has(t) ? `${t}:${v}` : undefined;
}
export function byVals(f: any, row: any, head?: any): [string, any][] {
  return (f?.by || []).map(([p, c]: string[]) => [c, parentVal(p, c, row, head)] as [string, any]).filter(([, v]: [string, any]) => has(v));
}
// A reference field: filter by the nearest parent that has a value
export function refFilter(f: any, row: any, head?: any): ByFilter {
  const v = byVals(f, row, head)[0];
  return v ? { col: v[0], value: v[1] } : null;
}
// A pick list (batches, statuses, dataset fields): all parent values as parameters
export function byCtx(f: any, row: any, head?: any): Record<string, any> | undefined {
  return f?.by ? Object.fromEntries(byVals(f, row, head)) : undefined;
}
export function filterQs(flt: ByFilter): string {
  if (!flt) return '';
  if (flt.col.startsWith('lines@')) return `&lines=${encodeURIComponent(flt.value)}`;
  if (flt.col.startsWith('same:')) return `&same=${encodeURIComponent(flt.col.slice(5) + ':' + flt.value)}`;
  return flt.col.includes('.') ? `&via=${encodeURIComponent(flt.col + ':' + flt.value)}` : `&f_${flt.col}=${encodeURIComponent(flt.value)}`;
}
