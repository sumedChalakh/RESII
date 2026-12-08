import { BaseAdapter } from './base-adapter';
import { JobContext } from '../../shared/types';

export class SmartRecruitersAdapter extends BaseAdapter {
  name = 'SmartRecruiters';

  detect(url: string, doc: Document): boolean {
    return (
      url.includes('smartrecruiters.com') ||
      !!doc.querySelector('[data-qa="oneclick-ui"], oc-app, smart-apply, [class*="smartrecruiters"]')
    );
  }

  extractJobContext(url: string, doc: Document): JobContext {
    // 1. Extract job title (e.g. "Prototypes Engineer")
    const titleEl = doc.querySelector(
      'h1, .job-title, [data-qa="job-title"], h2.title, .oneclick-header-title, [class*="jobTitle"]'
    );
    let title = this.getCleanText(titleEl);
    if (!title && doc.title) {
      title = doc.title.split(/[-|–]/)[0].trim();
    }

    // 2. Extract company name (e.g. "Bosch" / "BoschGroup")
    const companyEl = doc.querySelector(
      '.company-name, [data-qa="company-name"], .brand-logo, [class*="companyName"]'
    );
    let company = this.getCleanText(companyEl);
    if (!company) {
      const match = url.match(/company\/([^/]+)/i);
      if (match) {
        company = decodeURIComponent(match[1]).replace(/([a-z])([A-Z])/g, '$1 $2');
      } else {
        company = 'Employer';
      }
    }

    // 3. Extract location
    const locEl = doc.querySelector(
      '.job-location, [data-qa="job-location"], [class*="location"]'
    );
    const location = this.getCleanText(locEl) || 'On-site / Remote';

    return {
      adapterName: this.name,
      title: title || 'Job Application',
      company,
      location,
      url,
      formDetected: true,
      jobDescription: '',
      hasJobDescription: false,
      isDirectApplyForm: true,
      isActiveSession: true
    };
  }

  findForm(doc: Document): HTMLFormElement | HTMLElement | null {
    const forms = Array.from(doc.querySelectorAll<HTMLFormElement>('form'));
    let bestForm: HTMLFormElement | null = null;
    let bestCount = 0;
    for (const form of forms) {
      const count = form.querySelectorAll('input:not([type="hidden"]), textarea, select').length;
      if (count > bestCount) {
        bestCount = count;
        bestForm = form;
      }
    }
    if (bestForm && bestCount >= 2) {
      return bestForm;
    }
    return (
      doc.querySelector<HTMLElement>('[data-qa="oneclick-ui"], oc-app, .oneclick-ui, main, #app') ||
      doc.body
    );
  }

  getFieldSelectors(): Record<string, string[]> {
    return {
      first_name: [
        'input[name*="firstName" i]',
        'input[id*="first-name" i]',
        'input[id*="firstName" i]',
        'input[aria-label*="first name" i]',
        'input[placeholder*="first name" i]'
      ],
      last_name: [
        'input[name*="lastName" i]',
        'input[id*="last-name" i]',
        'input[id*="lastName" i]',
        'input[aria-label*="last name" i]',
        'input[placeholder*="last name" i]'
      ],
      full_name: [
        'input[name*="fullName" i]',
        'input[id*="fullName" i]',
        'input[aria-label*="full name" i]'
      ],
      email: [
        'input[type="email"]',
        'input[name*="email" i]',
        'input[id*="email" i]'
      ],
      phone: [
        'input[type="tel"]',
        'input[name*="phone" i]',
        'input[id*="phone" i]',
        'input[name*="mobile" i]'
      ],
      location: [
        'input[name*="city" i]',
        'input[id*="city" i]',
        'input[name*="location" i]'
      ],
      resume_file: [
        'input[type="file"]',
        '[data-qa="file-upload"] input[type="file"]'
      ],
      linkedin_url: [
        'input[name*="linkedin" i]',
        'input[id*="linkedin" i]'
      ]
    };
  }
}
