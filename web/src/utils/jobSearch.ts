export interface ScoreBreakdown {
  overall: number;
  query_relevance?: number | null;
  skills_match?: number | null;
  role_title_match?: number | null;
  experience_compatibility?: number | null;
  resume_compatibility?: number | null;
  preference_compatibility?: number | null;
  posting_freshness?: number | null;
  score_type?: string;
  disclaimer?: string;
}

export interface InterpretedIntent {
  raw_query?: string;
  role?: string | null;
  role_terms?: string[];
  skills?: string[];
  experience_levels?: string[];
  employment_types?: string[];
  workplace_types?: string[];
  locations?: string[];
  functions?: string[];
  excluded_terms?: string[];
}

export interface SearchMeta {
  backend?: string;
  fallback_used?: boolean;
  fuzzy_used?: boolean;
  trigram_used?: boolean;
  corrected_query?: string | null;
  retrieval_scope?: string;
  parsed_warnings?: string[];
}

export interface SourceProvenanceEntry {
  job_id?: string | null;
  source_name: string;
  external_job_id?: string;
  application_url?: string;
}

export interface TaxonomyItem {
  id: string;
  label: string;
}

export interface TaxonomyCatalog {
  functions: TaxonomyItem[];
  industries: TaxonomyItem[];
}

export interface JobSearchFilterState {
  countries: string[];
  locations: string[];
  workplaceTypes: string[];
  experienceLevels: string[];
  employmentTypes: string[];
  functionIds: string[];
  sources: string[];
  postedWithinDays: number | null;
  excludeApplied: boolean;
}

export interface ActiveFilterChip {
  category: keyof JobSearchFilterState | 'query';
  value: string;
  label: string;
}

export const INITIAL_FILTER_STATE: JobSearchFilterState = {
  countries: [],
  locations: [],
  workplaceTypes: [],
  experienceLevels: [],
  employmentTypes: [],
  functionIds: [],
  sources: [],
  postedWithinDays: null,
  excludeApplied: false,
};

export const SUGGESTED_SEARCHES: string[] = [
  'AI Engineer India',
  '"Generative AI" Remote',
  'GenAI Intern -Senior',
  'Python LangGraph',
  'Machine Learning OR Data Scientist',
];

export const EXPERIENCE_OPTIONS: TaxonomyItem[] = [
  { id: 'internship', label: 'Internship' },
  { id: 'fresher', label: 'Fresher / New Grad' },
  { id: 'entry_level', label: 'Entry-Level' },
  { id: 'associate', label: 'Associate' },
  { id: 'mid', label: 'Mid-Level' },
  { id: 'senior', label: 'Senior' },
  { id: 'lead', label: 'Lead / Staff' },
];

export const WORKPLACE_OPTIONS: TaxonomyItem[] = [
  { id: 'remote', label: 'Remote' },
  { id: 'hybrid', label: 'Hybrid' },
  { id: 'on_site', label: 'On-Site' },
];

export const EMPLOYMENT_OPTIONS: TaxonomyItem[] = [
  { id: 'full_time', label: 'Full-Time' },
  { id: 'internship', label: 'Internship' },
  { id: 'contract', label: 'Contract' },
  { id: 'part_time', label: 'Part-Time' },
  { id: 'co_op', label: 'Co-op' },
];

export const COUNTRY_OPTIONS: TaxonomyItem[] = [
  { id: 'India', label: 'India' },
  { id: 'United States', label: 'United States' },
  { id: 'United Kingdom', label: 'United Kingdom' },
  { id: 'Germany', label: 'Germany' },
  { id: 'Global', label: 'Global / Remote Anywhere' },
];

export const LOCATION_PRESETS: string[] = [
  'Bengaluru',
  'Hyderabad',
  'Pune',
  'Mumbai',
  'Delhi NCR',
  'London',
  'Remote',
];

export const SOURCE_OPTIONS: TaxonomyItem[] = [
  { id: 'greenhouse', label: 'Greenhouse' },
  { id: 'lever', label: 'Lever' },
  { id: 'ashby', label: 'Ashby' },
  { id: 'smartrecruiters', label: 'SmartRecruiters' },
  { id: 'workable', label: 'Workable' },
  { id: 'adzuna', label: 'Adzuna' },
  { id: 'remotive', label: 'Remotive' },
  { id: 'arbeitnow', label: 'Arbeitnow' },
  { id: 'jobicy', label: 'Jobicy' },
  { id: 'linkedin', label: 'LinkedIn' },
];

export const POSTED_WITHIN_OPTIONS: Array<{ value: number | null; label: string }> = [
  { value: null, label: 'Any Time' },
  { value: 1, label: 'Last 24 hours' },
  { value: 3, label: 'Last 3 days' },
  { value: 7, label: 'Last 7 days' },
  { value: 14, label: 'Last 14 days' },
  { value: 30, label: 'Last 30 days' },
];

export const DEFAULT_FUNCTION_CATALOG: TaxonomyItem[] = [
  { id: 'AI_ML', label: 'AI & Machine Learning' },
  { id: 'NLP_LLM', label: 'NLP & LLMs' },
  { id: 'AI_RESEARCH', label: 'AI Research' },
  { id: 'APPLIED_ML', label: 'Applied ML' },
  { id: 'COMPUTER_VISION', label: 'Computer Vision' },
  { id: 'DATA_SCIENCE', label: 'Data Science' },
  { id: 'DATA_ENGINEERING', label: 'Data Engineering' },
  { id: 'DATA_ANALYTICS', label: 'Data Analytics' },
  { id: 'BACKEND', label: 'Backend Engineering' },
  { id: 'FULL_STACK', label: 'Full-Stack Engineering' },
  { id: 'SOFTWARE_ENGINEERING', label: 'Software Engineering' },
  { id: 'CLOUD_DEVOPS', label: 'Cloud & DevOps' },
  { id: 'CYBERSECURITY', label: 'Cybersecurity' },
];

export function buildJobFeedQueryParams(
  query: string,
  filters: JobSearchFilterState,
  sortBy: string,
  resumeId: string,
  page: number,
  pageSize: number
): URLSearchParams {
  const params = new URLSearchParams();
  const trimmed = query.trim();
  if (trimmed) params.append('query', trimmed);
  if (filters.countries.length > 0) params.append('countries', filters.countries.join(','));
  if (filters.locations.length > 0) params.append('locations', filters.locations.join(','));
  if (filters.workplaceTypes.length > 0) params.append('workplace_types', filters.workplaceTypes.join(','));
  if (filters.experienceLevels.length > 0) params.append('experience_levels', filters.experienceLevels.join(','));
  if (filters.employmentTypes.length > 0) params.append('employment_types', filters.employmentTypes.join(','));
  if (filters.functionIds.length > 0) params.append('function_ids', filters.functionIds.join(','));
  if (filters.sources.length > 0) params.append('sources', filters.sources.join(','));
  if (filters.postedWithinDays !== null) params.append('posted_within_days', String(filters.postedWithinDays));
  if (filters.excludeApplied) params.append('exclude_applied', 'true');
  if (sortBy) params.append('sort_by', sortBy);
  if (resumeId) params.append('resume_id', resumeId);
  params.append('page', String(page));
  params.append('page_size', String(pageSize));
  return params;
}

export function buildActiveFilterChips(
  query: string,
  filters: JobSearchFilterState,
  functionCatalog: TaxonomyItem[]
): ActiveFilterChip[] {
  const chips: ActiveFilterChip[] = [];
  if (query.trim()) {
    chips.push({ category: 'query', value: query.trim(), label: `Query: "${query.trim()}"` });
  }
  const fnMap = new Map(functionCatalog.map((f) => [f.id, f.label]));
  const expMap = new Map(EXPERIENCE_OPTIONS.map((e) => [e.id, e.label]));
  const wpMap = new Map(WORKPLACE_OPTIONS.map((w) => [w.id, w.label]));
  const empMap = new Map(EMPLOYMENT_OPTIONS.map((e) => [e.id, e.label]));
  const srcMap = new Map(SOURCE_OPTIONS.map((s) => [s.id, s.label]));

  for (const c of filters.countries) chips.push({ category: 'countries', value: c, label: `Country: ${c}` });
  for (const l of filters.locations) chips.push({ category: 'locations', value: l, label: `Location: ${l}` });
  for (const w of filters.workplaceTypes) chips.push({ category: 'workplaceTypes', value: w, label: wpMap.get(w) || w });
  for (const e of filters.experienceLevels) chips.push({ category: 'experienceLevels', value: e, label: expMap.get(e) || e });
  for (const emp of filters.employmentTypes) chips.push({ category: 'employmentTypes', value: emp, label: empMap.get(emp) || emp });
  for (const f of filters.functionIds) chips.push({ category: 'functionIds', value: f, label: `Function: ${fnMap.get(f) || f}` });
  for (const s of filters.sources) chips.push({ category: 'sources', value: s, label: `Source: ${srcMap.get(s) || s}` });
  if (filters.postedWithinDays !== null) {
    chips.push({
      category: 'postedWithinDays',
      value: String(filters.postedWithinDays),
      label: `Posted: Last ${filters.postedWithinDays}d`,
    });
  }
  if (filters.excludeApplied) {
    chips.push({ category: 'excludeApplied', value: 'true', label: 'Hiding Applied Jobs' });
  }
  return chips;
}

const HISTORY_STORAGE_KEY = 'resii_job_search_history_v1';
const MAX_HISTORY_ITEMS = 5;

export function loadSearchHistory(): string[] {
  try {
    const raw = window.localStorage.getItem(HISTORY_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string' && x.trim().length > 0).slice(0, MAX_HISTORY_ITEMS) : [];
  } catch {
    return [];
  }
}

export function saveSearchHistoryTerm(term: string): string[] {
  const clean = term.trim();
  if (!clean) return loadSearchHistory();
  try {
    const prev = loadSearchHistory().filter((t) => t.toLowerCase() !== clean.toLowerCase());
    const next = [clean, ...prev].slice(0, MAX_HISTORY_ITEMS);
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(next));
    return next;
  } catch {
    return [];
  }
}

export function removeSearchHistoryTerm(term: string): string[] {
  const clean = term.trim().toLowerCase();
  if (!clean) return loadSearchHistory();
  try {
    const next = loadSearchHistory().filter((t) => t.toLowerCase() !== clean);
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(next));
    return next;
  } catch {
    return [];
  }
}

export function clearSearchHistory(): string[] {
  try {
    window.localStorage.removeItem(HISTORY_STORAGE_KEY);
  } catch {
    // ignore storage failures
  }
  return [];
}
