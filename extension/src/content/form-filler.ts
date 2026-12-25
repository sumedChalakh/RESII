import { ClassifiedField, AutofillReport, AutofillResultItem } from '../shared/types';
import { FORBIDDEN_SUBMIT_SELECTORS } from '../shared/constants';
import { inPageAnimator } from './in-page-animator';

export class FormFiller {
  /**
   * Animated sequential form filler with mascot movement, floating pill progress,
   * typing effects, and badges.
   */
  async fillApprovedFieldsAnimated(
    doc: Document,
    fields: ClassifiedField[],
    onProgress?: (current: number, total: number, currentField?: ClassifiedField) => void
  ): Promise<AutofillReport> {
    const eligibleFields = fields.filter(
      (f) => f.approved && !f.requiresUserInput && !!f.proposedValue && f.category !== 'resume_file' && f.type !== 'file'
    );

    let filled = 0;
    let skipped = 0;
    let verified = 0;
    const items: AutofillResultItem[] = [];

    inPageAnimator.startSession(eligibleFields.length);

    for (let i = 0; i < eligibleFields.length; i++) {
      if (inPageAnimator.getIsStopped()) {
        break;
      }

      const field = eligibleFields[i];
      const el = this.findElement(doc, field);

      if (!el || !this.isElementInteractable(el) || this.isSubmitElement(el)) {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: !el ? 'Element not found' : this.isSubmitElement(el) ? 'Submit button guard' : 'Not interactable'
        });
        continue;
      }

      // 1. Move cute mascot to field
      const isAiAnswered = !!field.answeredByAi;
      await inPageAnimator.travelToField(el, isAiAnswered);

      // 2. Smart element-type dispatch (select / radio / checkbox / custom ARIA dropdown / text)
      let res: { success: boolean; verified: boolean; actualValue?: string; error?: string };
      const role = (el.getAttribute('role') || '').toLowerCase();
      const hasListbox = (el.getAttribute('aria-haspopup') || '').toLowerCase() === 'listbox';
      const elWidth = (() => {
        try { return el.getBoundingClientRect().width || 0; } catch { return 0; }
      })();

      // For country-code dropdowns/narrow inputs classified as 'phone', extract ONLY the dial code (e.g. "+91")
      let valueToUse = field.proposedValue;
      const isPhoneCountryCodeBox =
        field.category === 'phone' &&
        (el instanceof HTMLSelectElement ||
          role === 'combobox' ||
          role === 'listbox' ||
          hasListbox ||
          (elWidth > 0 && elWidth <= 140 && el instanceof HTMLInputElement));
      if (isPhoneCountryCodeBox) {
        const dialMatch = valueToUse.trim().match(/^(\+\d{1,4})/);
        if (dialMatch) {
          valueToUse = dialMatch[1];
        }
      } else if (field.category === 'phone' && el instanceof HTMLInputElement) {
        // If there is a sibling country-code <select> / input next to this phone input, strip duplicate "+91"
        const container = el.parentElement?.parentElement || el.parentElement;
        const siblingCode = container
          ? Array.from(container.querySelectorAll<HTMLElement>('select, input')).find((sib) => {
              if (sib === el) return false;
              const txt = sib instanceof HTMLSelectElement
                ? (sib.options[sib.selectedIndex]?.text || sib.value || '')
                : ((sib as HTMLInputElement).value || '');
              return /^\+\d{1,4}\b/.test(txt.trim());
            })
          : null;
        if (siblingCode) {
          const sibTxt = siblingCode instanceof HTMLSelectElement
            ? (siblingCode.options[siblingCode.selectedIndex]?.text || siblingCode.value || '')
            : ((siblingCode as HTMLInputElement).value || '');
          const codeMatch = sibTxt.trim().match(/^(\+\d{1,4})/);
          if (codeMatch) {
            const escaped = codeMatch[1].replace('+', '\\+');
            valueToUse = valueToUse.replace(new RegExp(`^\\s*${escaped}[\\s\\-]*`), '').trim();
          }
        }
      }

      if (el instanceof HTMLSelectElement) {
        res = this.fillSelect(el, valueToUse);
      } else if (el instanceof HTMLInputElement && el.type === 'radio') {
        res = this.fillRadio(el, valueToUse);
      } else if (el instanceof HTMLInputElement && el.type === 'checkbox') {
        res = this.fillCheckbox(el, valueToUse);
      } else if (role === 'radiogroup') {
        res = this.fillAriaRadioGroup(el, valueToUse);
      } else if (role === 'listbox' || role === 'combobox' || hasListbox) {
        res = await this.fillCustomDropdown(doc, el, valueToUse);
      } else {
        await inPageAnimator.typeValueIntoElement(el, valueToUse, isAiAnswered);
        res = { success: true, verified: true, actualValue: (el as any).value || el.textContent || '' };
      }

      if (res.success) {
        this.highlightFilledField(el);
        filled++;
        if (res.verified) verified++;
        const updatedField = valueToUse !== field.proposedValue ? { ...field, proposedValue: res.actualValue || valueToUse } : field;
        items.push({
          fieldId: field.id,
          status: 'filled',
          verifiedValue: res.actualValue || valueToUse
        });
        // Update progress callback with exact value written
        inPageAnimator.updatePillProgress(filled, eligibleFields.length);
        if (onProgress) {
          onProgress(filled, eligibleFields.length, updatedField);
        }
        await new Promise((resolve) => setTimeout(resolve, 200));
        continue;
      } else {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: res.error || 'Could not match option'
        });
      }

      // 4. Update in-page pill progress
      inPageAnimator.updatePillProgress(filled, eligibleFields.length);
      if (onProgress) {
        onProgress(filled, eligibleFields.length, field);
      }

      // Gentle pause before next field
      await new Promise((resolve) => setTimeout(resolve, 200));
    }

    inPageAnimator.finishSession(filled, eligibleFields.length);
    return { filled, skipped, verified, items };
  }
  /**
   * Injects approved values into page form elements.
   * Dispatches synthetic native events to trigger React/Angular/Vue change listeners.
   * Verifies each value in the live DOM after dispatch.
   * 
   * NON-NEGOTIABLE INVARIANT: Prohibits any interaction with submit buttons.
   */
  fillApprovedFields(doc: Document, fields: ClassifiedField[]): AutofillReport {
    let filled = 0;
    let skipped = 0;
    let verified = 0;
    const items: AutofillResultItem[] = [];

    for (const field of fields) {
      if (!field.approved || field.requiresUserInput || !field.proposedValue) {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: 'Field not approved or requires candidate input'
        });
        continue;
      }

      // File inputs handled via attachFileToInput
      if (field.category === 'resume_file' || field.type === 'file') {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: 'File input handled via resume attachment engine'
        });
        continue;
      }

      const el = this.findElement(doc, field);
      if (!el) {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: 'Element not found in DOM'
        });
        continue;
      }

      // Check visibility & disabled status
      if (!this.isElementInteractable(el)) {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: 'Element is hidden or disabled'
        });
        continue;
      }

      // Check invariant: Never touch submit buttons
      if (this.isSubmitElement(el)) {
        console.warn('[RESII Invariant Guard] Prevented interaction with submission button:', el);
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'skipped',
          reason: 'Element is a submit button (prohibited invariant)'
        });
        continue;
      }

      const setResult = this.setElementValueWithVerification(el, field.proposedValue);
      if (setResult.success) {
        filled++;
        if (setResult.verified) {
          verified++;
        }
        this.highlightFilledField(el);
        items.push({
          fieldId: field.id,
          status: 'filled',
          verifiedValue: setResult.actualValue
        });
      } else {
        skipped++;
        items.push({
          fieldId: field.id,
          status: 'failed',
          reason: setResult.error || 'DOM rejected value assignment'
        });
      }
    }

    return { filled, skipped, verified, items };
  }

  /**
   * Attaches a genuine downloaded resume artifact to an ATS file input element
   * using the web-standard DataTransfer API. Dispatches native change & input events.
   * Verifies that the file was accepted into input.files.
   * 
   * NON-NEGOTIABLE INVARIANT: Prohibits form submission or submit-button interaction.
   */
  attachFileToInput(
    doc: Document,
    selector: string,
    dataBase64: string,
    filename: string,
    mimeType: string = 'application/pdf'
  ): { success: boolean; verified: boolean; filename: string; error?: string } {
    const input = doc.querySelector<HTMLInputElement>(selector);
    if (!input || input.type !== 'file') {
      return { success: false, verified: false, filename, error: 'File input element not found' };
    }
    return this.attachFileToElement(input, dataBase64, filename, mimeType);
  }

  attachFileToElement(
    input: HTMLInputElement,
    dataBase64: string,
    filename: string,
    mimeType: string = 'application/pdf'
  ): { success: boolean; verified: boolean; filename: string; error?: string } {
    if (!input || input.type !== 'file') {
      return { success: false, verified: false, filename, error: 'File input element not found' };
    }

    // Check invariant: Never touch submit buttons
    if (this.isSubmitElement(input)) {
      console.warn('[RESII Invariant Guard] Prevented interaction with submission button:', input);
      return { success: false, verified: false, filename, error: 'Target element is a submit button' };
    }

    try {
      const binaryStr = atob(dataBase64);
      const len = binaryStr.length;
      const bytes = new Uint8Array(len);
      for (let i = 0; i < len; i++) {
        bytes[i] = binaryStr.charCodeAt(i);
      }
      const file = new File([bytes], filename, { type: mimeType });

      const dt = new DataTransfer();
      dt.items.add(file);
      input.files = dt.files;

      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));

      // Live DOM verification of file attachment
      const hasFile = input.files && input.files.length > 0;
      const verified = hasFile && input.files[0].name === filename;

      if (verified) {
        this.highlightFilledField(input);
      }

      return {
        success: hasFile,
        verified,
        filename
      };
    } catch (err: any) {
      console.warn('[RESII FormFiller] Failed to attach file to input:', err);
      return {
        success: false,
        verified: false,
        filename,
        error: err?.message || 'File attachment failed'
      };
    }
  }

  private isElementInteractable(el: HTMLElement): boolean {
    if ((el as any).disabled) return false;
    // Basic visibility check
    try {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0 && el.offsetParent === null) {
        // May be offscreen or hidden in an unrendered tab
        const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
        if (style && (style.display === 'none' || style.visibility === 'hidden')) {
          return false;
        }
      }
    } catch (_) {}
    return true;
  }

  private querySelectorDeep(root: ParentNode | null | undefined, selector: string): HTMLElement | null {
    if (!root || typeof (root as any).querySelector !== 'function') return null;
    try {
      const direct = (root as any).querySelector(selector) as HTMLElement | null;
      if (direct) return direct;
    } catch (_) {}
    try {
      const all = Array.from((root as any).querySelectorAll('*') as Iterable<HTMLElement>);
      for (const el of all) {
        if ((el as any).shadowRoot) {
          const found = this.querySelectorDeep((el as any).shadowRoot, selector);
          if (found) return found;
        }
      }
    } catch (_) {}
    return null;
  }

  private findElement(doc: Document, field: ClassifiedField): HTMLElement | null {
    if (field.elementId) {
      const byId = doc.getElementById(field.elementId);
      if (byId) return byId;
      const escapedId = typeof CSS !== 'undefined' && typeof CSS.escape === 'function' ? CSS.escape(field.elementId) : field.elementId;
      const deepById = this.querySelectorDeep(doc, `#${escapedId}`);
      if (deepById) return deepById;
    }
    try {
      if (field.selector) {
        const bySel = this.querySelectorDeep(doc, field.selector);
        if (bySel) return bySel;
      }
    } catch {
      // Ignore invalid CSS selector query
    }
    if (field.name) {
      try {
        const escapedName = typeof CSS !== 'undefined' && typeof CSS.escape === 'function' ? CSS.escape(field.name) : field.name;
        const byName = this.querySelectorDeep(doc, `[name="${escapedName}"]`);
        if (byName) return byName;
      } catch (_) {}
    }
    return null;
  }

  private setElementValueWithVerification(
    el: HTMLElement,
    value: string
  ): { success: boolean; verified: boolean; actualValue?: string; error?: string } {
    try {
      // 1. Text input & Textarea
      if (el instanceof HTMLInputElement && ['text', 'email', 'tel', 'url', 'search', 'password', ''].includes(el.type)) {
        return this.fillTextInput(el, value);
      }
      if (el instanceof HTMLTextAreaElement) {
        return this.fillTextarea(el, value);
      }

      // 2. Radio button
      if (el instanceof HTMLInputElement && el.type === 'radio') {
        return this.fillRadio(el, value);
      }

      // 3. Checkbox
      if (el instanceof HTMLInputElement && el.type === 'checkbox') {
        return this.fillCheckbox(el, value);
      }

      // 4. Select dropdown
      if (el instanceof HTMLSelectElement) {
        return this.fillSelect(el, value);
      }

      // 5. Fallback for custom components (contenteditable or custom inputs)
      if (el.isContentEditable) {
        el.textContent = value;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        return { success: true, verified: el.textContent === value, actualValue: el.textContent || '' };
      }

      // Generic input fallback
      if (el instanceof HTMLInputElement) {
        return this.fillTextInput(el, value);
      }
    } catch (err: any) {
      console.warn('[RESII FormFiller] Error setting value on element:', err);
      return { success: false, verified: false, error: err?.message };
    }
    return { success: false, verified: false, error: 'Unsupported element type' };
  }

  private fillTextInput(el: HTMLInputElement, value: string) {
    try { el.focus(); } catch (_) {}
    if ((el as any)._valueTracker) {
      try { (el as any)._valueTracker.setValue(''); } catch (_) {}
    }
    const prototype = window.HTMLInputElement.prototype;
    const nativeValueSetter = Object.getOwnPropertyDescriptor(prototype, 'value')?.set;
    if (nativeValueSetter) {
      nativeValueSetter.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
    el.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true, composed: true }));

    const verified = el.value === value;
    return { success: true, verified, actualValue: el.value };
  }

  private fillTextarea(el: HTMLTextAreaElement, value: string) {
    try { el.focus(); } catch (_) {}
    if ((el as any)._valueTracker) {
      try { (el as any)._valueTracker.setValue(''); } catch (_) {}
    }
    const prototype = window.HTMLTextAreaElement.prototype;
    const nativeValueSetter = Object.getOwnPropertyDescriptor(prototype, 'value')?.set;
    if (nativeValueSetter) {
      nativeValueSetter.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
    el.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true, composed: true }));

    const verified = el.value === value;
    return { success: true, verified, actualValue: el.value };
  }

  private expandOptionAliases(value: string): string[] {
    const low = value.toLowerCase().trim();
    const aliases = new Set<string>([low]);
    const map: Record<string, string[]> = {
      india: ['india', '+91', 'in', 'ind'],
      '+91': ['+91', '91', 'india', 'india (+91)', 'in'],
      'united states': ['united states', 'usa', 'u.s.', 'us', '+1'],
      '+1': ['+1', 'united states', 'usa', 'canada', 'us'],
      'united kingdom': ['united kingdom', 'uk', 'great britain', 'gb', '+44'],
      '+44': ['+44', '44', 'united kingdom', 'uk', 'gb'],
      canada: ['canada', 'ca', '+1'],
      australia: ['australia', 'au', '+61'],
      '+61': ['+61', '61', 'australia', 'au'],
      germany: ['germany', 'de', '+49'],
      '+49': ['+49', '49', 'germany', 'de'],
      singapore: ['singapore', 'sg', '+65'],
      '+65': ['+65', '65', 'singapore', 'sg'],
      yes: ['yes', 'true', 'y', 'agree', 'authorized', 'i am'],
      no: ['no', 'false', 'n', 'disagree', 'do not'],
    };
    if (map[low]) {
      for (const a of map[low]) aliases.add(a);
    }
    return Array.from(aliases);
  }

  private scoreOptionMatch(candidateText: string, candidateValue: string, target: string): number {
    const text = (candidateText || '').toLowerCase().trim();
    const val = (candidateValue || '').toLowerCase().trim();
    const aliases = this.expandOptionAliases(target);
    let best = 0;
    for (const alias of aliases) {
      if (!alias) continue;
      if (val === alias || text === alias) best = Math.max(best, 100);
      else if (text.includes(`(${alias})`) || text.startsWith(`${alias} `)) best = Math.max(best, 90);
      else if (alias.length >= 2 && (text.includes(alias) || val.includes(alias))) best = Math.max(best, 75);
      else if (text.length >= 3 && alias.includes(text)) best = Math.max(best, 60);
    }
    return best;
  }

  private fillRadio(el: HTMLInputElement, value: string) {
    // Normalize verbose AI answers starting with Yes/No so radio buttons actually get ticked
    const vTrim = (value || '').trim();
    let targetVal = vTrim;
    if (/^(yes|yeah|yep|sure|definitely|absolutely)\b/i.test(vTrim)) {
      targetVal = 'yes';
    } else if (/^(no|nope|not\s+really)\b/i.test(vTrim)) {
      targetVal = 'no';
    }

    // Check sibling radios in the same name group first so we pick the exact best option
    if (el.name && el.ownerDocument) {
      const group = Array.from(el.ownerDocument.querySelectorAll<HTMLInputElement>(`input[type="radio"][name="${el.name}"]`));
      let bestEl: HTMLInputElement | null = null;
      let bestScore = 0;
      for (const radio of group) {
        const lbl = radio.id ? el.ownerDocument.querySelector(`label[for="${radio.id}"]`)?.textContent || '' : '';
        const parentLbl = radio.closest('label')?.textContent || '';
        const sc = this.scoreOptionMatch(lbl || parentLbl, radio.value, targetVal);
        if (sc > bestScore) {
          bestScore = sc;
          bestEl = radio;
        }
      }
      if (bestEl && bestScore >= 60) {
        bestEl.checked = true;
        bestEl.click();
        bestEl.dispatchEvent(new Event('input', { bubbles: true }));
        bestEl.dispatchEvent(new Event('change', { bubbles: true }));
        return { success: true, verified: bestEl.checked, actualValue: bestEl.value || targetVal };
      }
    }

    const sc = this.scoreOptionMatch(el.closest('label')?.textContent || '', el.value, targetVal);
    if (sc >= 60) {
      el.checked = true;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return { success: true, verified: el.checked, actualValue: String(el.checked) };
    }
    return { success: false, verified: false, error: 'Radio option mismatch' };
  }

  private fillAriaRadioGroup(groupEl: HTMLElement, value: string) {
    const radios = Array.from(groupEl.querySelectorAll<HTMLElement>('[role="radio"], [role="option"]'));
    let bestEl: HTMLElement | null = null;
    let bestScore = 0;
    for (const r of radios) {
      const txt = r.getAttribute('data-value') || r.getAttribute('aria-label') || r.textContent || '';
      const sc = this.scoreOptionMatch(txt, r.getAttribute('data-value') || '', value);
      if (sc > bestScore) {
        bestScore = sc;
        bestEl = r;
      }
    }
    if (bestEl && bestScore >= 60) {
      if (bestEl.getAttribute('aria-checked') !== 'true') {
        bestEl.click();
      }
      return { success: true, verified: true, actualValue: (bestEl.textContent || value).trim() };
    }
    return { success: false, verified: false, error: `No radio option matching "${value}"` };
  }

  private async fillCustomDropdown(doc: Document, el: HTMLElement, value: string) {
    try {
      // Open Google Forms / React / Workday custom listbox
      el.click();
      await new Promise((r) => setTimeout(r, 220));
      const optionNodes = Array.from(doc.querySelectorAll<HTMLElement>('[role="option"]')).filter((opt) => {
        const style = window.getComputedStyle ? window.getComputedStyle(opt) : null;
        return !style || (style.display !== 'none' && style.visibility !== 'hidden');
      });
      let bestOpt: HTMLElement | null = null;
      let bestScore = 0;
      for (const opt of optionNodes) {
        const txt = opt.getAttribute('data-value') || opt.textContent || '';
        const sc = this.scoreOptionMatch(txt, opt.getAttribute('data-value') || '', value);
        if (sc > bestScore) {
          bestScore = sc;
          bestOpt = opt;
        }
      }
      if (bestOpt && bestScore >= 60) {
        bestOpt.click();
        await new Promise((r) => setTimeout(r, 120));
        return { success: true, verified: true, actualValue: (bestOpt.textContent || value).trim() };
      }
      // Close popup if no match found
      doc.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      return { success: false, verified: false, error: `Dropdown option matching "${value}" not found` };
    } catch (err: any) {
      return { success: false, verified: false, error: err?.message || 'Custom dropdown selection failed' };
    }
  }

  private fillCheckbox(el: HTMLInputElement, value: string) {
    const valLower = value.toLowerCase().trim();
    const shouldCheck = ['yes', 'true', '1', 'authorized', 'agree'].includes(valLower);
    el.checked = shouldCheck;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return { success: true, verified: el.checked === shouldCheck, actualValue: String(el.checked) };
  }

  private fillSelect(el: HTMLSelectElement, value: string) {
    // Never overwrite a currency dropdown (INR/USD/EUR/GBP) with non-currency text like "Data Science"
    const optTexts = Array.from(el.options).map((o) => `${o.value} ${o.text}`.toUpperCase());
    const looksLikeCurrencySelect = optTexts.filter((t) => /\b(INR|USD|EUR|GBP|AUD|CAD|SGD)\b/.test(t)).length >= 2;
    if (looksLikeCurrencySelect && !/\b(INR|USD|EUR|GBP|AUD|CAD|SGD)\b/i.test(value || '')) {
      return { success: false, verified: false, error: 'Skipped non-currency value for currency dropdown' };
    }

    let bestIdx = -1;
    let bestScore = 0;
    for (let i = 0; i < el.options.length; i++) {
      const opt = el.options[i];
      if (!opt.value && /^(select|choose|--|\s*$)/i.test(opt.text || '')) continue;
      const sc = this.scoreOptionMatch(opt.text || '', opt.value || '', value);
      if (sc > bestScore) {
        bestScore = sc;
        bestIdx = i;
      }
    }
    if (bestIdx >= 0 && bestScore >= 60) {
      const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value')?.set;
      el.selectedIndex = bestIdx;
      if (nativeSetter) {
        nativeSetter.call(el, el.options[bestIdx].value);
      }
      el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
      el.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
      el.dispatchEvent(new Event('blur', { bubbles: true, composed: true }));
      return {
        success: true,
        verified: el.selectedIndex === bestIdx,
        actualValue: el.options[bestIdx]?.text || el.value
      };
    }
    return { success: false, verified: false, error: `Select option matching "${value}" not found` };
  }

  private isSubmitElement(el: HTMLElement): boolean {
    if (el instanceof HTMLInputElement && ['submit', 'button'].includes(el.type)) return true;
    if (el instanceof HTMLButtonElement) {
      if (el.type === 'submit') return true;
      const text = (el.textContent || '').toLowerCase();
      if (text.includes('submit') || text.includes('apply now') || text.includes('send application')) return true;
    }
    for (const sel of FORBIDDEN_SUBMIT_SELECTORS) {
      if (el.matches(sel)) return true;
    }
    return false;
  }

  private highlightFilledField(el: HTMLElement) {
    const originalOutline = el.style.outline;
    const originalTransition = el.style.transition;
    el.style.transition = 'outline 0.3s ease';
    el.style.outline = '2px solid #10b981'; // Green border indicator

    setTimeout(() => {
      el.style.outline = originalOutline;
      el.style.transition = originalTransition;
    }, 2500);
  }
}

export const formFiller = new FormFiller();
