declare const __RESII_API_URL__: string | undefined;
declare const __RESII_APP_URL__: string | undefined;
declare const __RESII_STORAGE_TTL_SECONDS__: number | undefined;
export const RESII_API_DEFAULT =
  typeof __RESII_API_URL__ !== 'undefined' ? __RESII_API_URL__ : '';
export const RESII_APP_DEFAULT =
  typeof __RESII_APP_URL__ !== 'undefined' ? __RESII_APP_URL__ : '';
export const RESII_STORAGE_CACHE_TTL_SECONDS =
  typeof __RESII_STORAGE_TTL_SECONDS__ !== 'undefined' ? __RESII_STORAGE_TTL_SECONDS__ : 900;

export const SENSITIVE_KEYWORDS = [
  'gender',
  'race',
  'ethnicity',
  'veteran',
  'disability',
  'sexual orientation',
  'religion',
  'marital status',
  'eeo',
  'demographic'
];

export const FORBIDDEN_SUBMIT_SELECTORS = [
  'button[type="submit"]',
  'input[type="submit"]',
  'button.application-submit',
  'button#submit_app',
  'button.submit-button',
  'button[data-qa="submit-button"]',
  'button[data-automation-id="bottom-navigation-next-button"]'
];

export const FIELD_CLASSIFICATION_RULES: Record<string, { regex: RegExp; confidence: number }> = {
  first_name: {
    regex: /(first[_\-\s]?name|given[_\-\s]?name|forename|fname)/i,
    confidence: 0.95
  },
  last_name: {
    regex: /(last[_\-\s]?name|family[_\-\s]?name|surname|sir[_\-\s]?name|second[_\-\s]?name|lname)/i,
    confidence: 0.95
  },
  full_name: {
    regex: /(?:^|\b)(?:full[_\-\s]?name|candidate[_\-\s]?name|your[_\-\s]?name|applicant[_\-\s]?name|legal[_\-\s]?name|preferred[_\-\s]?name|display[_\-\s]?name)(?:\b|$)/i,
    confidence: 0.90
  },
  email: {
    regex: /(e[_\-\s]?mail)/i,
    confidence: 0.98
  },
  phone: {
    regex: /(phone|mobile|\btel\b|telephone|\bcell\b|contact[_\-\s]?number|whatsapp[_\-\s]?number)/i,
    confidence: 0.95
  },
  work_authorization: {
    regex: /(work[_\-\s]?auth|authorized[_\-\s]?to[_\-\s]?work|citizenship|legal[_\-\s]?right)/i,
    confidence: 0.95
  },
  requires_sponsorship: {
    regex: /(sponsor|sponsorship|visa)/i,
    confidence: 0.95
  },
  location: {
    regex: /(location|\bcity\b|address|postal|zip|\bstate\b|residence)/i,
    confidence: 0.85
  },
  linkedin_url: {
    regex: /(linkedin)/i,
    confidence: 0.99
  },
  github_url: {
    regex: /(github)/i,
    confidence: 0.99
  },
  portfolio_url: {
    regex: /(portfolio|personal[_\-\s]?site|website|url)/i,
    confidence: 0.85
  },
  resume_file: {
    regex: /(resume|cv|curriculum[_\-\s]?vitae)/i,
    confidence: 0.95
  },
  cover_letter: {
    regex: /(cover[_\-\s]?letter|letter)/i,
    confidence: 0.90
  },
  years_experience: {
    regex: /(years[_\-\s]?(?:of[_\-\s]?(?:work[_\-\s]?)?)?experience|total[_\-\s]?experience|experience[_\-\s]?years)/i,
    confidence: 0.90
  },
  university_name: {
    regex: /(college[_\-\s]?(?:or[_\-\s]?)?university[_\-\s]?name|college[_\-\s]?name|university[_\-\s]?name|institution[_\-\s]?name|educational[_\-\s]?institution|\bcollege\b|\buniversity\b|\binstitute\b|\balma[_\-\s]?mater)/i,
    confidence: 0.95
  },
  graduation_year: {
    regex: /(graduation[_\-\s]?year|year[_\-\s]?of[_\-\s]?graduation|passing[_\-\s]?year|year[_\-\s]?of[_\-\s]?passing|passout[_\-\s]?year|completion[_\-\s]?year|\bgrad[_\-\s]?year\b)/i,
    confidence: 0.95
  },
  job_id: {
    regex: /(job[_\-\s]?id|req[_\-\s]?(?:id|no|number)?|requisition[_\-\s]?(?:id|no|number)?|job[_\-\s]?code|reference[_\-\s]?(?:id|no|number))/i,
    confidence: 0.95
  },
  membership_group: {
    regex: /(membership[_\-\s]?(?:group)?|referral[_\-\s]?group|group[_\-\s]?name|community[_\-\s]?name)/i,
    confidence: 0.90
  },
  highest_education: {
    regex: /(highest[_\-\s]?(?:level[_\-\s]?of[_\-\s]?)?education|highest[_\-\s]?degree|degree[_\-\s]?level|education[_\-\s]?level|qualification|\bdegree\b|\bcourse\b|\bmajor\b|\bbranch\b|\bspecialization\b|\bstream\b)/i,
    confidence: 0.88
  },
  notice_period: {
    regex: /(notice[_\-\s]?period|available[_\-\s]?to[_\-\s]?start|start[_\-\s]?date)/i,
    confidence: 0.90
  },
  salary_expectation: {
    regex: /(salary|compensation|expected[_\-\s]?salary|desired[_\-\s]?salary)/i,
    confidence: 0.88
  }
};
