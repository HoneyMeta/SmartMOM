// Favourite menu items (star on any menu item): order, groups and own names, kept on the server per user (/api/home/prefs/fav), so they follow the account to any computer.
// p = menu path, l = menu name when it was starred, n = the user's own name for it, g = the group it is in (none: above the groups)
import { reactive } from 'vue';
import { call, session } from '../api';

export type Fav = { p: string; l: string; n?: string; g?: string };
export const FAV_MAX = 40, GROUP_MAX = 12;          // same limits as the server
export const favs = reactive<{ items: Fav[]; groups: string[]; loaded: boolean }>({ items: [], groups: [], loaded: false });
let owner = '', queue: Promise<unknown> = Promise.resolve();

export async function loadFavs() {
  const u = session.user?.username || '';
  if (u !== owner) { owner = u; Object.assign(favs, { items: [], groups: [], loaded: false }); }
  if (!u) return;
  const p = await call('GET', '/api/home/prefs', undefined, true).catch(() => null);
  if (!p || u !== owner) return;
  Object.assign(favs, { items: Array.isArray(p.fav) ? p.fav : [], groups: Array.isArray(p.fav_groups) ? p.fav_groups : [], loaded: true });
}
/** One change after another, each on top of what the server returned. The whole list is saved, so it is never saved before it was loaded (that would wipe the
 *  earlier favourites). Resolves to false when it was not saved: the list is then as it was before. fn returns null to change nothing. */
export function changeFavs(fn: (items: Fav[], groups: string[]) => { items: Fav[]; groups?: string[] } | null): Promise<boolean> {
  const run = async () => {
    if (!favs.loaded) await loadFavs();
    if (!favs.loaded) return false;
    const before = { items: favs.items, groups: favs.groups }, next = fn([...favs.items], [...favs.groups]);
    if (!next) return true;
    Object.assign(favs, { items: next.items, groups: next.groups || favs.groups });
    try { const r = await call('PUT', '/api/home/prefs/fav', { fav: favs.items, groups: favs.groups }, true); Object.assign(favs, { items: r.fav, groups: r.fav_groups || [] }); return true; }
    catch { Object.assign(favs, before); return false; }
  };
  const res = queue.then(run, run);
  queue = res.catch(() => { /* the next one still runs */ });
  return res;
}
/** Put an item before / after another one (and into its group), or at the end of a group when there is no other one. */
export function moveFav(items: Fav[], p: string, group: string | undefined, other?: string, after = false): Fav[] {
  const it = items.find((x) => x.p === p);
  if (!it || p === other) return items;
  const rest = items.filter((x) => x.p !== p), moved: Fav = { ...it, g: group || undefined };
  const i = other ? rest.findIndex((x) => x.p === other) : -1;
  rest.splice(i < 0 ? rest.length : i + (after ? 1 : 0), 0, moved);
  return rest;
}
