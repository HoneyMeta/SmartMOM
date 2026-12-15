// System administration state shared by the shell: feature flags, disabled apps (menu groups), active announcements.
import { reactive } from 'vue';
import { get } from './api';

export const sys = reactive<{ flags: Record<string, boolean>; disabledNav: string[]; announcements: any[]; loaded: boolean }>({
  flags: {}, disabledNav: [], announcements: [], loaded: false,
});

/** Fetch flags, app switches and announcements (after login; failures leave the defaults: everything on, no banner). */
export async function loadSys() {
  const [f, a, n] = await Promise.allSettled([get('/api/sysadmin/flags', true), get('/api/sysadmin/apps', true), get('/api/sysadmin/announcements', true)]);
  if (f.status === 'fulfilled') sys.flags = f.value || {};
  if (a.status === 'fulfilled') sys.disabledNav = a.value?.disabled_nav || [];
  if (n.status === 'fulfilled') sys.announcements = n.value?.items || [];
  sys.loaded = true;
}

/** Feature flag for the current user (unknown flags are off). */
export const flag = (key: string) => !!sys.flags[key];
