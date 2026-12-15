// "By system" scheme wording for documents: the document lifecycle is called drafting → submit → approve → close order / return to draft. Only labels change — action and state codes stay as they are
// (the backend, tests and other packages use the codes). The default "by domain" scheme keeps the backend labels.
import { $t } from '../i18n';
import { bySystem } from './nav';

const DOC_ACT: Record<string, string> = { submit: 'docWord.submit', unsubmit: 'docWord.unsubmit', approve: 'docWord.approve', reject: 'docWord.reject',
  close: 'docWord.close', void: 'docWord.void' };
const DOC_ST: Record<string, string> = { draft: 'docWord.stDraft', submitted: 'docWord.stSubmitted', approved: 'docWord.stApproved', closed: 'docWord.stClosed' };
// Work orders have no submit step here: release = the approval that hands the order to production; close = closing the order
const WO_ACT: Record<string, string> = { release: 'docWord.release', close: 'docWord.close' };

/** A document with the submit / approve lifecycle (or the work order). */
export const isDoc = (e: any) => !!e && (e.name === 'work_order' || 'submit' in (e.actions || {}));

const memo = new WeakMap<object, any>();
/** The entity meta with document wording applied (system scheme only; otherwise the meta itself). */
export function worded(e: any) {
  if (!e || !bySystem() || !isDoc(e)) return e;
  const hit = memo.get(e);
  if (hit) return hit;
  const acts = e.name === 'work_order' ? WO_ACT : DOC_ACT;
  const stField = e.lifecycle?.field || 'status';
  const out = {
    ...e,
    actions: Object.fromEntries(Object.entries(e.actions || {}).map(([a, lab]) => [a, acts[a] ? $t(acts[a]) : lab])),
    fields: (e.fields || []).map((f: any) => (f.name === stField && f.enum
      ? { ...f, enum: Object.fromEntries(Object.entries(f.enum).map(([k, lab]) => [k, DOC_ST[k] ? $t(DOC_ST[k]) : lab])) } : f)),
  };
  memo.set(e, out);
  return out;
}
