import submitBlocklist from '../../submit_blocklist.json';

export interface SubmitBlocklistConfig {
  blocked_selectors: string[];
  blocked_keywords: string[];
}

export const SUBMIT_BLOCKLIST: SubmitBlocklistConfig = submitBlocklist as SubmitBlocklistConfig;

/**
 * Returns true if the target element looks like a final form submission / apply control
 * based on configurable selector & keyword rules in submit_blocklist.json.
 */
export function isFinalSubmitElement(
  el: Element | null | undefined,
  config: SubmitBlocklistConfig = SUBMIT_BLOCKLIST
): boolean {
  if (!el) return false;

  const tag = (el.tagName || '').toLowerCase();
  const typeAttr = ((el as HTMLInputElement).type || el.getAttribute?.('type') || '').toLowerCase();
  if ((tag === 'button' || tag === 'input') && typeAttr === 'submit') {
    return true;
  }

  for (const sel of config.blocked_selectors) {
    try {
      if (typeof (el as Element).matches === 'function' && el.matches(sel)) {
        return true;
      }
    } catch {
      // Ignore invalid selector in non-browser stubs
    }
  }

  const label = [
    el.textContent || '',
    (el as HTMLInputElement).value || '',
    el.getAttribute?.('aria-label') || '',
    el.getAttribute?.('data-automation-id') || '',
  ]
    .join(' ')
    .toLowerCase()
    .trim();

  if (!label) return false;
  return config.blocked_keywords.some((kw) => label.includes(kw.toLowerCase()));
}

/**
 * Hard guard: throws an error if any adapter or UI helper attempts to programmatically
 * click or submit a final application submission control.
 */
export function assertNotSubmitAction(
  el: Element | null | undefined,
  config: SubmitBlocklistConfig = SUBMIT_BLOCKLIST
): void {
  if (isFinalSubmitElement(el, config)) {
    throw new Error('Blocked automated submission: final application submit controls must be clicked manually by the user.');
  }
}

/**
 * Highlights and scrolls to the page's final submit button for human inspection without ever clicking it.
 */
export function safeHighlightSubmitTarget(
  doc: Document,
  config: SubmitBlocklistConfig = SUBMIT_BLOCKLIST
): HTMLElement | null {
  const candidates: HTMLElement[] = [];
  for (const sel of config.blocked_selectors) {
    try {
      candidates.push(...Array.from(doc.querySelectorAll<HTMLElement>(sel)));
    } catch {
      // Ignore selector errors
    }
  }
  try {
    candidates.push(...Array.from(doc.querySelectorAll<HTMLElement>('button, [role="button"], input[type="submit"]')));
  } catch {
    // Ignore
  }

  const target = candidates.find((el) => isFinalSubmitElement(el, config)) || null;
  if (target) {
    try {
      target.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      target.focus?.();
      target.style.outline = '3px solid #16a34a';
      target.style.outlineOffset = '3px';
    } catch {
      // Ignore styling errors in headless DOMs
    }
  }
  return target;
}
