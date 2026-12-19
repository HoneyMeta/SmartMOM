// Numbers shown with at least `dec` decimals (/api/meta field.dec). dec 0 = every decimal the number has (BOM usage: 0.02563 stays 0.02563,
// the list would round it to 0.0256 otherwise). Zeros are only added, nothing is rounded; the stored value is the same number.
export function decText(v: unknown, dec: number): string {
  if (v === null || v === undefined || v === '') return '';
  const n = typeof v === 'number' ? v : Number(v);
  if (!Number.isFinite(n)) return String(v);
  const s = String(n);
  if (!/^-?\d+(\.\d*)?$/.test(s)) return s;        // exponent form (very large / very small): as is
  const [i, f = ''] = s.split('.');
  return dec > 0 ? `${i}.${f.padEnd(dec, '0')}` : s;
}
