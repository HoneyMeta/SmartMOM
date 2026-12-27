// Options of an option field for a drop-down: the ones switched off in Dictionaries (field.hide, cfgcenter.core.apply_dict) are left out,
// except the value the record already has, so an old record keeps showing its option and can be saved unchanged.
export function enumOpts(f: any, cur?: any): [string, string][] {
  const hide = new Set<string>((f?.hide || []).map(String));
  const keep = new Set<string>((Array.isArray(cur) ? cur : [cur]).filter((x) => x !== null && x !== undefined && x !== '').map(String));
  return Object.entries(f?.enum || {}).filter(([k]) => !hide.has(k) || keep.has(k)).map(([k, v]) => [k, String(v)]);
}
