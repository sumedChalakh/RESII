import { ClassifiedField, FieldCategory } from '../shared/types';
import { FIELD_CLASSIFICATION_RULES, SENSITIVE_KEYWORDS, FORBIDDEN_SUBMIT_SELECTORS } from '../shared/constants';
import { FormAdapter } from './adapters/base-adapter';

export class FieldClassifier {
  private collectElements(root: ParentNode): HTMLElement[] {
    const selector = 'input, textarea, select, [role="textbox"], [role="combobox"], [role="listbox"], [role="radiogroup"], [aria-haspopup="listbox"], [contenteditable="true"]';
    const results: HTMLElement[] = [];
    const seen = new Set<HTMLElement>();

    const walk = (node: ParentNode | null | undefined) => {
      if (!node) return;
      if ((node as any).shadowRoot) {
        walk((node as any).shadowRoot);
      }
      if (typeof (node as any).querySelectorAll !== 'function') return;
      try {
        const matched = Array.from((node as any).querySelectorAll(selector) as Iterable<HTMLElement>);
        for (const el of matched) {
          if (!seen.has(el)) {
            seen.add(el);
            results.push(el);
          }
        }
      } catch (_) {}
      try {
        const all = Array.from((node as any).querySelectorAll('*') as Iterable<HTMLElement>);
        for (const child of all) {
          if ((child as any).shadowRoot) {
            walk((child as any).shadowRoot);
          }
        }
      } catch (_) {}
    };

    walk(root);
    return results;
  }

  classifyForm(form: HTMLElement, adapter?: FormAdapter): ClassifiedField[] {
    const fields: ClassifiedField[] = [];
    const elements = this.collectElements(form);

    let idx = 0;
    for (const el of elements) {
      if (this.shouldIgnoreElement(el)) {
        continue;
      }

      idx++;
      const elName = el.getAttribute('name') || (el as any).name || '';
      const fieldId = el.id || elName || `field_${idx}`;
      const label = this.extractLabel(el);
      const category = this.categorizeField(el, label, adapter);
      const isSensitive = category === 'sensitive_demographic';

      fields.push({
        id: fieldId,
        elementId: el.id || '',
        name: elName,
        type: (el as any).type || el.getAttribute('type') || el.tagName.toLowerCase(),
        category,
        label: label || elName || ('placeholder' in el ? (el as any).placeholder : '') || el.getAttribute('placeholder') || `Field ${idx}`,
        selector: this.generateSelector(el, idx),
        confidence: isSensitive ? 0.0 : this.computeConfidence(category, el, label),
        isRequired: Boolean((el as any).required) || el.getAttribute('aria-required') === 'true',
        proposedValue: '',
        provenance: isSensitive ? 'user_input_required' : 'verified_profile',
        requiresUserInput: isSensitive,
        approved: !isSensitive
      });
    }

    return fields;
  }

  private shouldIgnoreElement(el: HTMLElement): boolean {
    // 1. Submit or reset buttons
    const typeAttr = (el.getAttribute('type') || (el as any).type || '').toLowerCase();
    if (['submit', 'reset', 'button', 'image', 'hidden'].includes(typeAttr)) {
      return true;
    }

    // 2. Ignore internal token and CSRF fields (Google Forms / Microsoft Forms / SPA tokens)
    const nameOrId = `${el.getAttribute('name') || ''} ${el.getAttribute('id') || ''}`.toLowerCase();
    if (/(token|fbzx|flds|pagehistory|partialresponse|draftresponse|submissionhistory|entry_token)/i.test(nameOrId)) {
      return true;
    }

    // 3. Hidden inputs (unless specific file upload). Do NOT use offsetParent === null because
    //    position: fixed modals/drawers and Shadow DOM elements legitimately have offsetParent === null.
    if (typeAttr !== 'file') {
      if (el.getAttribute('aria-hidden') === 'true') {
        return true;
      }
      if (el.style?.display === 'none' || el.style?.visibility === 'hidden') {
        return true;
      }
      if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
        try {
          const cs = window.getComputedStyle(el);
          if (cs && (cs.display === 'none' || cs.visibility === 'hidden')) {
            return true;
          }
        } catch (_) {}
      }
    }

    // 4. Elements matching forbidden submit selectors
    for (const sel of FORBIDDEN_SUBMIT_SELECTORS) {
      try {
        if (typeof el.matches === 'function' && el.matches(sel)) return true;
      } catch (_) {}
    }
    return false;
  }

  public extractLabel(el: HTMLElement): string {
    // 1. Check Google Forms question heading
    const googleFormItem = el.closest('[role="listitem"], .Qr7Oae, .geS5n, .freebirdFormviewerViewNumberedItemContainer');
    if (googleFormItem) {
      const headingEl = googleFormItem.querySelector('[role="heading"], .M7eMe, div[dir="auto"].freebirdFormviewerComponentsQuestionBaseTitle, .HoNvd, .ahS7Le, .hoLwm');
      if (headingEl && headingEl.textContent) {
        const raw = headingEl.textContent.trim().replace(/\s+/g, ' ');
        return raw.replace(/[\*\:]+$/, '').trim();
      }
    }

    // 2. Check Microsoft Forms question heading
    const msFormItem = el.closest('[data-automation-id="questionItem"], .office-form-question');
    if (msFormItem) {
      const headingEl = msFormItem.querySelector('[data-automation-id="questionTitle"], .office-form-question-title');
      if (headingEl && headingEl.textContent) {
        const raw = headingEl.textContent.trim().replace(/\s+/g, ' ');
        return raw.replace(/[\*\:]+$/, '').trim();
      }
    }

    // 3. Check aria-label / aria-labelledby / data-label
    const ariaLabel = el.getAttribute('aria-label');
    if (ariaLabel && !ariaLabel.toLowerCase().includes('your answer')) {
      return ariaLabel.replace(/[\*\:]+$/, '').trim();
    }

    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const rootNode = typeof (el as any).getRootNode === 'function' ? (el as any).getRootNode() : el.ownerDocument;
      const texts: string[] = [];
      for (const refId of labelledBy.split(/\s+/).filter(Boolean)) {
        const refEl =
          (rootNode && typeof rootNode.getElementById === 'function' ? rootNode.getElementById(refId) : null) ||
          el.ownerDocument?.getElementById?.(refId);
        if (refEl && refEl.textContent) {
          texts.push(refEl.textContent.trim());
        }
      }
      if (texts.length > 0) {
        return texts.join(' ').replace(/\s+/g, ' ').replace(/[\*\:]+$/, '').trim();
      }
    }

    const dataLabel = el.getAttribute('data-label') || el.getAttribute('title');
    if (dataLabel && dataLabel.trim()) {
      return dataLabel.replace(/[\*\:]+$/, '').trim();
    }

    // 4. Check label element with "for" matching id
    if (el.id && el.ownerDocument) {
      const escapedId = typeof CSS !== 'undefined' && typeof CSS.escape === 'function' ? CSS.escape(el.id) : el.id;
      const rootNode = typeof (el as any).getRootNode === 'function' ? (el as any).getRootNode() : el.ownerDocument;
      const labelEl =
        (rootNode && typeof rootNode.querySelector === 'function' ? rootNode.querySelector(`label[for="${escapedId}"]`) : null) ||
        el.ownerDocument.querySelector(`label[for="${escapedId}"]`);
      if (labelEl && labelEl.textContent) {
        return labelEl.textContent.trim().replace(/\s+/g, ' ').replace(/[\*\:]+$/, '').trim();
      }
    }

    // 5. Check closest ancestor label
    const parentLabel = el.closest('label');
    if (parentLabel && parentLabel.textContent) {
      return parentLabel.textContent.trim().replace(/\s+/g, ' ');
    }

    // 6. Check placeholder
    if ('placeholder' in el && (el as HTMLInputElement).placeholder) {
      return (el as HTMLInputElement).placeholder.trim();
    }

    // 7. Check field container label or preceding sibling
    const fieldContainer = el.closest('.form-group, [class*="field-wrapper" i], [class*="form-group" i], [class*="formField" i], [class*="input-container" i], [class*="inputWrapper" i], [class*="csod" i], [data-tag*="field"]');
    if (fieldContainer) {
      const lbl = fieldContainer.querySelector('label, [class*="label" i], [data-tag*="label"], .title');
      if (lbl && lbl.textContent) {
        return lbl.textContent.trim().replace(/\s+/g, ' ');
      }
    }

    const parent = el.parentElement;
    if (parent) {
      const prev = el.previousElementSibling;
      if (prev && ['LABEL', 'SPAN', 'P', 'H3', 'H4', 'DIV'].includes(prev.tagName)) {
        const text = (prev.textContent || '').trim();
        if (text && text.length < 120) return text;
      }
    }

    // 8. Check table row label cell (legacy ATS portals)
    const tr = el.closest?.('tr');
    if (tr) {
      const labelCell = tr.querySelector('th, td:first-child');
      if (labelCell && labelCell !== el.closest('td') && labelCell.textContent) {
        const text = labelCell.textContent.trim().replace(/\s+/g, ' ').replace(/[\*\:]+$/, '').trim();
        if (text && text.length < 120) return text;
      }
    }

    return '';
  }

  private categorizeField(el: HTMLElement, label: string, adapter?: FormAdapter): FieldCategory {
    const nameAttr = el.getAttribute('name') || '';
    const idAttr = el.getAttribute('id') || '';
    const autocompleteAttr = el.getAttribute('autocomplete') || '';
    const placeholderAttr = el.getAttribute('placeholder') || '';
    const ariaLabelAttr = el.getAttribute('aria-label') || '';
    const testIdAttr = el.getAttribute('data-testid') || '';
    const combinedText = `${label} ${nameAttr} ${idAttr} ${autocompleteAttr} ${placeholderAttr} ${ariaLabelAttr} ${testIdAttr}`.toLowerCase();

    // 1. Check for sensitive demographic keywords -> NEVER AUTOFILL
    for (const sens of SENSITIVE_KEYWORDS) {
      if (combinedText.includes(sens)) {
        return 'sensitive_demographic';
      }
    }

    // 1b. Open-ended / behavioral screening questions & multiline textareas
    //     Must run BEFORE university_name / phone / location so words like "college" or "Tell"
    //     inside an essay prompt never misclassify as college_name or phone.
    const isMultilineInput =
      el.tagName === 'TEXTAREA' ||
      (el.getAttribute('role') === 'textbox' && el.getAttribute('aria-multiline') === 'true');
    const trimmedLabel = label.trim().toLowerCase();
    const isLongPrompt = trimmedLabel.length > 65;
    const isBehavioralPrompt = /^(tell\s+us|describe|explain|why\s+(?:do|are|did|would)|what\s+(?:made|did|changed|motivates|is\s+your)|how\s+(?:did|do|would)|share\s+a|give\s+an\s+example|in\s+your\s+opinion)/i.test(trimmedLabel);
    if (isMultilineInput || isLongPrompt || isBehavioralPrompt) {
      if (combinedText.includes('cover') && combinedText.includes('letter')) {
        return 'cover_letter';
      }
      if (FIELD_CLASSIFICATION_RULES.work_authorization.regex.test(combinedText)) {
        return 'work_authorization';
      }
      if (FIELD_CLASSIFICATION_RULES.requires_sponsorship.regex.test(combinedText)) {
        return 'requires_sponsorship';
      }
      return 'screening_question';
    }

    // 2. Specific intent overrides before broad regexes
    if (/(group|membership|referral[_\-\s]?group|community)/i.test(combinedText)) {
      return 'membership_group';
    }
    if (/(college|university|institution|institute|alma[_\-\s]?mater|\bschool\b)/i.test(combinedText) && !/(highest[_\-\s]?degree|degree[_\-\s]?level|education[_\-\s]?level)/i.test(combinedText)) {
      return 'university_name';
    }
    if (/(highest[_\-\s]?(?:level[_\-\s]?of[_\-\s]?)?education|highest[_\-\s]?degree|degree[_\-\s]?level|education[_\-\s]?level|qualification|\bdegree\b|\bcourse\b|\bmajor\b|\bbranch\b|\bspecialization\b|\bstream\b)/i.test(combinedText)) {
      return 'highest_education';
    }
    if (/(graduat|passing|passout|completion)[_\-\s]*(year|date)/i.test(combinedText) || /(year)[_\-\s]*(of)?[_\-\s]*(graduat|passing|passout)/i.test(combinedText)) {
      return 'graduation_year';
    }
    if (/(job|req|requisition)[_\-\s]?(id|number|no|code)/i.test(combinedText)) {
      return 'job_id';
    }

    // 3. File input -> resume or cover letter
    if (el.getAttribute('type') === 'file') {
      if (combinedText.includes('cover') || combinedText.includes('letter')) {
        return 'cover_letter';
      }
      return 'resume_file';
    }

    // 4. Rule-based regex matching (run before generic adapter selectors to avoid greedy *name* clobbering)
    for (const [cat, rule] of Object.entries(FIELD_CLASSIFICATION_RULES)) {
      if (rule.regex.test(combinedText)) {
        return cat as FieldCategory;
      }
    }

    // 5. Bare "name" label/attribute fallback -> full_name (only when not already matched above)
    const normalizedLabel = label.trim().toLowerCase().replace(/[\*\:]+$/, '').trim();
    if (
      normalizedLabel === 'name' ||
      nameAttr.trim().toLowerCase() === 'name' ||
      autocompleteAttr.trim().toLowerCase() === 'name'
    ) {
      return 'full_name';
    }

    // 6. Adapter specific selectors as fallback
    if (adapter) {
      const selectors = adapter.getFieldSelectors();
      for (const [cat, selList] of Object.entries(selectors)) {
        for (const sel of selList) {
          try {
            if (typeof el.matches === 'function' && el.matches(sel)) {
              return cat as FieldCategory;
            }
          } catch (_) {}
        }
      }
    }

    // 5. HTML5 element types
    if (el instanceof HTMLInputElement) {
      if (el.type === 'email') return 'email';
      if (el.type === 'tel') return 'phone';
      if (el.type === 'url') return 'portfolio_url';
    }

    // 6. Textareas that are not cover letters are likely screening questions
    if (el instanceof HTMLTextAreaElement) {
      return 'screening_question';
    }

    return 'unknown';
  }

  private computeConfidence(cat: FieldCategory, el: HTMLElement, label: string): number {
    if (cat === 'unknown') return 0.2;
    if (cat === 'sensitive_demographic') return 0.0;
    const rule = FIELD_CLASSIFICATION_RULES[cat];
    return rule ? rule.confidence : 0.8;
  }

  private generateSelector(el: HTMLElement, idx: number = 0): string {
    if (el.id) return `#${CSS.escape(el.id)}`;
    if (el.getAttribute('name')) return `${el.tagName.toLowerCase()}[name="${CSS.escape(el.getAttribute('name')!)}"]`;
    const resiiId = `resii_field_${idx}_${Date.now()}`;
    try {
      el.setAttribute('data-resii-id', resiiId);
      return `[data-resii-id="${resiiId}"]`;
    } catch {
      return el.tagName.toLowerCase();
    }
  }
}

export const fieldClassifier = new FieldClassifier();
