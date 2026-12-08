import { BaseAdapter } from './base-adapter';
import { JobContext } from '../../shared/types';

const EXCLUDED_HOSTS = [
  'chatgpt.com',
  'claude.ai',
  'gemini.google.com',
  'copilot.microsoft.com',
  'youtube.com',
  'google.com',
  'bing.com',
  'yahoo.com',
  'reddit.com',
  'twitter.com',
  'x.com',
  'facebook.com',
  'instagram.com',
  'netflix.com',
  'spotify.com',
  'amazon.com',
  'wikipedia.org'
];

export class GenericFormAdapter extends BaseAdapter {
  name = 'Generic Career Portal';

  detect(url: string, doc: Document): boolean {
    try {
      // Do not exclude Google Forms or Microsoft Forms
      if (url.includes('docs.google.com/forms') || url.includes('forms.gle') || url.includes('forms.office.com') || url.includes('forms.microsoft.com') || url.includes('careers.google.com')) {
        return false;
      }
      const parsed = new URL(url);
      const host = parsed.hostname.toLowerCase();
      // Never activate on excluded general web applications or chat interfaces
      if (EXCLUDED_HOSTS.some((h) => host === h || host.endsWith('.' + h))) {
        return false;
      }
    } catch (_) {}

    const form = this.findForm(doc);
    return !!form;
  }

  extractJobContext(url: string, doc: Document): JobContext {
    const isJobUrl = /(job|career|apply|application|requisition|candidate|recruiting|vacancy|opening|position|work-with-us)/i.test(url);
    const form = this.findForm(doc);

    const titleEl = doc.querySelector('h1, h2.job-title, .job-title, .title, meta[property="og:title"]');
    const companyEl = doc.querySelector('.company, .employer, .company-name, meta[property="og:site_name"]');

    let title = '';
    if (titleEl instanceof HTMLMetaElement) {
      title = titleEl.content;
    } else {
      title = this.getCleanText(titleEl);
    }

    let company = '';
    if (companyEl instanceof HTMLMetaElement) {
      company = companyEl.content;
    } else {
      company = this.getCleanText(companyEl) || doc.title.split(/[-|–]/)[0].trim();
    }

    const jdEl = doc.querySelector('.job-description, .description, #job-description, [itemprop="description"], article');
    const jobDescription = jdEl ? this.getCleanText(jdEl) : '';
    const hasJobDescription = jobDescription.length > 50;

    return {
      adapterName: this.name,
      title: title || (isJobUrl ? 'Job Application' : 'Application Form'),
      company: company || 'Employer',
      location: 'Remote',
      url,
      formDetected: !!form,
      jobDescription,
      hasJobDescription,
      isDirectApplyForm: !hasJobDescription || url.includes('/apply') || url.includes('/application'),
      isActiveSession: !!form || (isJobUrl && (hasJobDescription || !!doc.querySelector('input:not([type="hidden"])')))
    };
  }

  private collectElementsDeep(root: ParentNode | null | undefined, selector: string): HTMLElement[] {
    const results: HTMLElement[] = [];
    if (!root || typeof (root as any).querySelectorAll !== 'function') return results;
    try {
      results.push(...Array.from((root as any).querySelectorAll(selector) as Iterable<HTMLElement>));
    } catch (_) {}
    try {
      const allNodes = Array.from((root as any).querySelectorAll('*') as Iterable<HTMLElement>);
      for (const node of allNodes) {
        if ((node as any).shadowRoot) {
          results.push(...this.collectElementsDeep((node as any).shadowRoot, selector));
        }
      }
    } catch (_) {}
    return results;
  }

  findForm(doc: Document): HTMLFormElement | HTMLElement | null {
    try {
      const host = typeof window !== 'undefined' && window.location ? window.location.hostname.toLowerCase() : '';
      if (host && EXCLUDED_HOSTS.some((h) => host === h || host.endsWith('.' + h))) {
        return null;
      }
    } catch (_) {}

    const href = typeof window !== 'undefined' && window.location ? window.location.href : '';
    const isJobUrl = /(job|career|apply|application|requisition|candidate|recruiting|vacancy|opening|talent|hiring|position)/i.test(href);
    const controlSelector = 'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="reset"]), textarea, select, [role="textbox"], [role="combobox"]';

    // 1. Look for forms (or [role="form"]) that specifically contain job application signatures
    const forms = this.collectElementsDeep(doc, 'form, [role="form"]');
    for (const form of forms) {
      const text = (form.textContent || '').toLowerCase();
      const inputs = this.collectElementsDeep(form, controlSelector);
      if (inputs.length < 2) continue;

      const hasResumeUpload = this.collectElementsDeep(form, 'input[type="file"]').length > 0;
      const hasJobKeywords = (
        text.includes('resume') ||
        text.includes('curriculum vitae') ||
        text.includes('cover letter') ||
        text.includes('submit application') ||
        text.includes('job application') ||
        text.includes('employment application') ||
        text.includes('work authorization') ||
        text.includes('years of experience') ||
        text.includes('submit your application') ||
        text.includes('recruiting') ||
        text.includes('applicant') ||
        text.includes('college') ||
        text.includes('university') ||
        text.includes('degree') ||
        text.includes('graduation')
      );

      const inputSig = inputs
        .map((i) => `${i.getAttribute('name') || ''} ${i.getAttribute('id') || ''} ${i.getAttribute('placeholder') || ''} ${i.getAttribute('aria-label') || ''}`.toLowerCase())
        .join(' ');
      const hasCandidateField = (
        text.includes('first name') ||
        text.includes('full name') ||
        text.includes('last name') ||
        text.includes('surname') ||
        text.includes('sirname') ||
        /\b(name|email|phone|college|university|degree|linkedin|github)\b/i.test(inputSig) ||
        inputs.some((i) => i.getAttribute('type') === 'email' || i.getAttribute('type') === 'tel')
      );

      // Must have authentic job signals or be on a career/apply URL with candidate fields
      if ((hasResumeUpload && hasCandidateField) || (hasJobKeywords && hasCandidateField) || (isJobUrl && hasCandidateField)) {
        return form;
      }
    }

    // 2. Check for container sections with job application markers (including Shadow DOM)
    const applySections = this.collectElementsDeep(
      doc,
      '.application-form, #application-form, [data-testid*="application" i], [class*="application" i], [class*="requisition" i], [id*="application" i]'
    );
    for (const section of applySections) {
      const inputs = this.collectElementsDeep(section, controlSelector);
      if (inputs.length >= 2) {
        return section as HTMLElement;
      }
    }

    // 3. Fallback for custom SPA applicant forms on legitimate job URLs (e.g. CSOD, SuccessFactors, custom portals)
    if (isJobUrl) {
      const allInputs = this.collectElementsDeep(doc, controlSelector);
      let candidateSignals = 0;
      for (const inp of allInputs) {
        const str = `${inp.getAttribute('name') || ''} ${inp.getAttribute('id') || ''} ${inp.getAttribute('aria-label') || ''} ${inp.getAttribute('placeholder') || ''}`.toLowerCase();
        const typeAttr = (inp.getAttribute('type') || '').toLowerCase();
        if (/\b(name|first|last|surname|sirname|email|phone|mobile|college|university|degree|education|resume|linkedin|github)\b/i.test(str) || typeAttr === 'email' || typeAttr === 'tel' || typeAttr === 'file') {
          candidateSignals += 1;
        }
      }
      if (candidateSignals >= 2 && allInputs.length >= 2) {
        const appContainer = this.collectElementsDeep(doc, '[class*="application" i], [class*="requisition" i], [class*="form" i], [role="main"], main')[0];
        return appContainer || doc.body;
      }
    }

    // Never return doc.body or random forms on non-job websites
    return null;
  }

  getFieldSelectors(): Record<string, string[]> {
    return {
      first_name: ['input[name*="first" i]', 'input[id*="first" i]'],
      last_name: ['input[name*="last" i]', 'input[id*="last" i]', 'input[name*="surname" i]', 'input[name*="sirname" i]'],
      full_name: ['input[name="name" i]', 'input[id="name" i]', 'input[name*="full" i][name*="name" i]', 'input[id*="full" i][id*="name" i]'],
      email: ['input[type="email"]', 'input[name*="email" i]'],
      phone: ['input[type="tel"]', 'input[name*="phone" i]'],
      resume_file: ['input[type="file"][name*="resume" i]', 'input[type="file"]'],
      linkedin_url: ['input[name*="linkedin" i]'],
      github_url: ['input[name*="github" i]'],
      portfolio_url: ['input[name*="portfolio" i]', 'input[name*="website" i]']
    };
  }
}
