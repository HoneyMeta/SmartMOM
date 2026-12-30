// Column widths of every table (el-table) on every page: drag the right edge of a header cell, double-click it to fit the widest text of the column.
// Element Plus only lets columns be dragged on tables with borders, so borders are on by default and drawn as before (no lines between columns) unless the page
// asked for them (data-lines). The widths a user set are kept in this browser per user, page, table and column.
import { ElTable } from 'element-plus';
import { getCurrentInstance, onBeforeUnmount, onMounted, watch } from 'vue';
import { session } from './api';

const KEY = 'hm_col_w', MAX = 600, EDGE = 10;
const read = (): Record<string, number> => { try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch { return {}; } };
function write(m: Record<string, number>) {
  const ks = Object.keys(m);
  for (const k of ks.slice(0, Math.max(0, ks.length - MAX))) delete m[k];          // the oldest ones go first
  try { localStorage.setItem(KEY, JSON.stringify(m)); } catch { /* private mode: not kept */ }
}
const page = (path = location.pathname) => `${session.user?.username || ''}|${path}|`;
/** Forget the widths set on a page. */
export function resetWidths(path = location.pathname) { const m = read(); for (const k of Object.keys(m)) if (k.startsWith(page(path))) delete m[k]; write(m); }
export const hasWidths = (path = location.pathname) => Object.keys(read()).some((k) => k.startsWith(page(path)));

const colKey = (c: any) => c.property || c.label || '';
function textWidth(cell: HTMLElement) {
  const { width, whiteSpace, display } = cell.style;
  Object.assign(cell.style, { width: 'max-content', whiteSpace: 'nowrap', display: 'inline-block' });
  const w = cell.getBoundingClientRect().width;
  Object.assign(cell.style, { width, whiteSpace, display });
  return w;
}

export function installTableResize() {
  const T = ElTable as any, setup = T.setup;
  if (T.__resizable) return;
  T.__resizable = true;
  T.props = { ...T.props, border: { type: Boolean, default: true } };
  T.setup = (props: any, ctx: any) => {
    const me = getCurrentInstance() as any, given = me.vnode.props || {}, lines = 'border' in given && given.border !== false;
    const path = page();          // of the page the table was opened on, not of the one being left for
    const name = () => `${path}${given['data-test'] || ''}${me.vnode.el?.closest?.('.el-drawer, .el-dialog') ? '~' : ''}|`;
    const emit = me.emit;
    const keep = (c: any) => { const k = colKey(c); if (!k) return; const m = read(); delete m[name() + k]; m[name() + k] = Math.round(c.width); write(m); };
    me.emit = (ev: string, ...a: any[]) => { if (ev === 'header-dragend') keep(a[2]); return emit(ev, ...a); };
    const out = setup(props, ctx);
    const apply = () => {
      const m = read(), pre = name();
      let n = 0;
      for (const c of me.store?.states.columns.value || []) { const w = m[pre + colKey(c)]; if (w && c.resizable !== false && c.width !== w) { c.width = c.realWidth = w; n++; } }
      if (n) me.store.scheduleLayout(false, true);
    };
    // Double-click on the edge: as wide as the longest text (up to 900 px)
    const fit = (e: MouseEvent) => {
      const th = (e.target as HTMLElement)?.closest?.('th') as HTMLElement | null;
      if (!th || !me.vnode.el.contains(th) || th.closest('.el-table') !== me.vnode.el || th.getBoundingClientRect().right - e.clientX > EDGE) return;
      const c = (me.store?.states.columns.value || []).find((x: any) => th.classList.contains(x.id));
      if (!c || c.resizable === false || c.children?.length) return;
      e.stopPropagation();
      const cells = [...me.vnode.el.querySelectorAll(`.${c.id} > .cell`)] as HTMLElement[];
      const w = Math.ceil(Math.max(48, ...cells.slice(0, 400).map(textWidth))) + 2;
      c.width = c.realWidth = Math.min(900, w);
      me.store.scheduleLayout(false, true);
      keep(c);
    };
    onMounted(() => {
      if (!lines) me.vnode.el.setAttribute('data-nolines', '');
      me.vnode.el.addEventListener('dblclick', fit, true);
      apply();
    });
    onBeforeUnmount(() => me.vnode.el?.removeEventListener('dblclick', fit, true));
    watch(() => me.store?.states.columns.value, apply, { flush: 'post' });
    return out;
  };
}
