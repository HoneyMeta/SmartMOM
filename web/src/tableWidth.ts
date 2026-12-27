// Column widths that follow the text. Element Plus wants plain pixels, but the text grows with the screen density (--hm-scale, see design/tokens.css):
// a fixed width that just fits on a laptop is too narrow on a large screen, and the browser then draws "…" next to a status pill, which looks like a button.
let at = 0, k = 1;
/** Density of the current window: 1 / 1.125 / 1.25 */
export function density() {
  if (at !== window.innerWidth) {
    at = window.innerWidth;
    try { k = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hm-scale')) || 1; } catch { k = 1; }
  }
  return k;
}
/** Text width at 12px (CJK 12, Latin 6.8 on average), at the current density. size: font size in px at density 1 */
export const textPx = (s: any, size = 12) => Array.from(String(s ?? '')).reduce((w, c) => w + (c.charCodeAt(0) >= 0x2e80 ? size : size * 0.57), 0) * density();
export const widest = (labels: any[], size = 12) => Math.max(0, ...labels.map((s) => textPx(s, size)));
/** Width of the longest status pill: .tag-st has a dot in front (11px), HmTag has none */
export const pillPx = (labels: any[], dot = true) => Math.ceil(widest(labels)) + (dot ? 27 : 18);
