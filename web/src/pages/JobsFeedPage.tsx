import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useDispatch } from 'react-redux';
import { addXp } from '../store/seasonSlice';
import { getCsrfToken } from '../utils/csrf';
import { fetchJsonCached } from '../utils/apiCache';
import {
  ActiveFilterChip,
  COUNTRY_OPTIONS,
  DEFAULT_FUNCTION_CATALOG,
  EMPLOYMENT_OPTIONS,
  EXPERIENCE_OPTIONS,
  INITIAL_FILTER_STATE,
  InterpretedIntent,
  JobSearchFilterState,
  LOCATION_PRESETS,
  POSTED_WITHIN_OPTIONS,
  SUGGESTED_SEARCHES,
  SOURCE_OPTIONS,
  ScoreBreakdown,
  SearchMeta,
  SourceProvenanceEntry,
  TaxonomyItem,
  WORKPLACE_OPTIONS,
  buildActiveFilterChips,
  buildJobFeedQueryParams,
  clearSearchHistory,
  loadSearchHistory,
  removeSearchHistoryTerm,
  saveSearchHistoryTerm,
} from '../utils/jobSearch';
import {
  Search,
  MapPin,
  Sparkles,
  ExternalLink,
  Briefcase,
  ArrowRight,
  BookmarkCheck,
  Building2,
  Globe,
  ShieldCheck,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  AlertCircle,
  X,
  CheckCircle2,
  AlertTriangle,
  FileText,
  Star,
  SlidersHorizontal,
  History,
  Info,
  Clock,
} from 'lucide-react';

interface MatchReport {
  status?: string;
  message?: string;
  match_percentage?: number;
  match_strength?: string;
  matched_skills?: string[];
  missing_required_skills?: string[];
  missing_preferred_skills?: string[];
  role_compatibility?: { score?: number; status?: string; label?: string };
  experience_compatibility?: { score?: number; level?: string; label?: string };
  education_compatibility?: { score?: number; label?: string };
  location_compatibility?: { score?: number; label?: string };
  seniority_mismatch?: boolean;
  total_candidate_skills?: number;
  explanation?: string;
  recommendation?: string;
  score_breakdown?: ScoreBreakdown;
}

interface UserResumeSummary {
  id: string;
  title: string;
  is_primary: boolean;
  target_role?: string;
  ats_score?: number;
  total_skills?: number;
}

interface JobItem {
  id: string;
  external_job_id?: string;
  title: string;
  company: string;
  company_website?: string;
  logo_url?: string;
  location: string;
  city?: string;
  state?: string;
  country?: string;
  is_remote: boolean;
  workplace_type?: string;
  employment_type?: string;
  experience_level?: string;
  salary_range: string;
  skills: string[];
  required_skills?: string[];
  preferred_skills?: string[];
  normalized_skills?: string[];
  functions?: string[];
  industries?: string[];
  internship_duration?: string | null;
  is_paid?: boolean | null;
  graduation_batch?: string | null;
  match_percentage: number | null;
  relevance_score?: number | null;
  score_breakdown?: ScoreBreakdown;
  match_report?: MatchReport;
  posted_at: string;
  description: string;
  apply_url: string;
  source_name?: string;
  source_display_name?: string;
  source_job_url?: string;
  source_attribution_url?: string;
  source_provenance?: SourceProvenanceEntry[];
  verification_status?: string;
  last_verified_at?: string;
}

const SCORE_LABELS: Array<{ key: keyof ScoreBreakdown; label: string }> = [
  { key: 'query_relevance', label: 'Query' },
  { key: 'skills_match', label: 'Skills' },
  { key: 'role_title_match', label: 'Role' },
  { key: 'experience_compatibility', label: 'Experience' },
  { key: 'resume_compatibility', label: 'Resume' },
  { key: 'preference_compatibility', label: 'Preferences' },
  { key: 'posting_freshness', label: 'Freshness' },
];

function toggleMultiValue(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

export const JobsFeedPage: React.FC = () => {
  const dispatch = useDispatch();
  const navigate = useNavigate();

  // Search Input (immediate + debounced query)
  const [rawQuery, setRawQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [searchHistory, setSearchHistory] = useState<string[]>(() => loadSearchHistory());

  // Multi-Value Simplify-Style Filters & Sort
  const [filters, setFilters] = useState<JobSearchFilterState>(INITIAL_FILTER_STATE);
  const [customLocationInput, setCustomLocationInput] = useState('');
  const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
  const [sortBy, setSortBy] = useState('best_match');
  const [functionCatalog, setFunctionCatalog] = useState<TaxonomyItem[]>(DEFAULT_FUNCTION_CATALOG);

  // Resume Personalization State
  const [activeResume, setActiveResume] = useState<UserResumeSummary | null>(null);
  const [userResumes, setUserResumes] = useState<UserResumeSummary[]>([]);
  const [selectedResumeId, setSelectedResumeId] = useState<string>('');
  const [isSettingPrimary, setIsSettingPrimary] = useState(false);
  const [switchFeedback, setSwitchFeedback] = useState<string | null>(null);

  // Pagination & Telemetry State
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize] = useState(10);
  const [totalPages, setTotalPages] = useState(1);
  const [totalJobs, setTotalJobs] = useState(0);
  const [facets, setFacets] = useState({ total_active: 0, remote_count: 0, india_count: 0 });
  const [interpretedIntent, setInterpretedIntent] = useState<InterpretedIntent | null>(null);
  const [searchMeta, setSearchMeta] = useState<SearchMeta | null>(null);

  // Data & UI State
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [appliedJobs, setAppliedJobs] = useState<Set<string>>(new Set());
  const [selectedJob, setSelectedJob] = useState<JobItem | null>(null);
  const [isSyncing, setIsSyncing] = useState(false);

  const abortRef = useRef<AbortController | null>(null);

  // Debounce search typing cleanly (280ms)
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery((prev) => {
        if (prev !== rawQuery) {
          setCurrentPage(1);
        }
        return rawQuery;
      });
    }, 280);
    return () => window.clearTimeout(timer);
  }, [rawQuery]);

  // Load taxonomy options & tracked job IDs once on mount
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const taxData = await fetchJsonCached<{ functions?: TaxonomyItem[] }>(
          '/api/jobs/taxonomy',
          { ttlMs: 300_000, init: { credentials: 'include' } }
        );
        if (active && Array.isArray(taxData.functions) && taxData.functions.length > 0) {
          setFunctionCatalog(taxData.functions);
        }
      } catch {
        // Fallback to DEFAULT_FUNCTION_CATALOG
      }

      try {
        const appRes = await fetch('/api/jobs/applications', { credentials: 'include' });
        if (appRes.ok && active) {
          const appData = await appRes.json();
          const ids = new Set<string>();
          for (const a of appData.applications || []) {
            if (a.job_id) ids.add(String(a.job_id));
          }
          setAppliedJobs(ids);
        }
      } catch {
        // Unauthenticated users have no tracker records
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const commitQueryNow = useCallback((nextQuery: string) => {
    setRawQuery(nextQuery);
    setDebouncedQuery(nextQuery);
    setCurrentPage(1);
    if (nextQuery.trim()) {
      setSearchHistory(saveSearchHistoryTerm(nextQuery));
    }
  }, []);

  // Load feed from backend
  const fetchFeed = useCallback(async () => {
    if (abortRef.current) {
      abortRef.current.abort();
    }
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    setError(null);
    try {
      const params = buildJobFeedQueryParams(
        debouncedQuery,
        filters,
        sortBy,
        selectedResumeId,
        currentPage,
        pageSize
      );
      const res = await fetch(`/api/jobs/feed?${params.toString()}`, {
        credentials: 'include',
        signal: controller.signal,
      });
      if (res.ok) {
        const data = await res.json();
        setJobs(data.jobs || data.results || []);
        setTotalJobs(data.total || 0);
        setTotalPages(data.total_pages || 0);
        if (data.facets) setFacets(data.facets);
        setActiveResume(data.active_resume || null);
        if (data.user_resumes) setUserResumes(data.user_resumes);
        setInterpretedIntent(data.interpreted_intent || null);
        setSearchMeta(data.search_meta || null);
      } else {
        setError('Failed to retrieve active job postings from the server.');
      }
    } catch (err: any) {
      if (err?.name === 'AbortError') return;
      console.error('Error fetching jobs:', err);
      setError('Connection error while reaching the jobs discovery service.');
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [debouncedQuery, filters, sortBy, selectedResumeId, currentPage, pageSize]);

  useEffect(() => {
    fetchFeed();
  }, [fetchFeed]);

  const updateFilter = <K extends keyof JobSearchFilterState>(key: K, value: JobSearchFilterState[K]) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
    setCurrentPage(1);
  };

  const handleToggleArrayFilter = (
    key: 'countries' | 'locations' | 'workplaceTypes' | 'experienceLevels' | 'employmentTypes' | 'functionIds' | 'sources',
    val: string
  ) => {
    setFilters((prev) => ({
      ...prev,
      [key]: toggleMultiValue(prev[key], val),
    }));
    setCurrentPage(1);
  };

  const handleAddCustomLocation = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = customLocationInput.trim();
    if (!cleaned) return;
    if (!filters.locations.includes(cleaned)) {
      updateFilter('locations', [...filters.locations, cleaned]);
    }
    setCustomLocationInput('');
  };

  const handleResetFilters = () => {
    setRawQuery('');
    setDebouncedQuery('');
    setCustomLocationInput('');
    setFilters(INITIAL_FILTER_STATE);
    setSortBy('best_match');
    setCurrentPage(1);
  };

  const handleRemoveChip = (chip: ActiveFilterChip) => {
    if (chip.category === 'query') {
      setRawQuery('');
      setDebouncedQuery('');
      setCurrentPage(1);
      return;
    }
    if (chip.category === 'postedWithinDays') {
      updateFilter('postedWithinDays', null);
      return;
    }
    if (chip.category === 'excludeApplied') {
      updateFilter('excludeApplied', false);
      return;
    }
    const key = chip.category;
    setFilters((prev) => ({
      ...prev,
      [key]: prev[key].filter((v) => v !== chip.value),
    }));
    setCurrentPage(1);
  };

  const activeChips = useMemo(
    () => buildActiveFilterChips(debouncedQuery, filters, functionCatalog),
    [debouncedQuery, filters, functionCatalog]
  );

  const handleResumeSwitch = (newResumeId: string) => {
    setSelectedResumeId(newResumeId);
    setCurrentPage(1);
    const target = userResumes.find((r) => r.id === newResumeId);
    setSwitchFeedback(`Job feed updated for "${target?.title || 'Selected Resume'}"`);
    setTimeout(() => setSwitchFeedback(null), 3500);
  };

  const handleMakePrimary = async (resumeId: string) => {
    setIsSettingPrimary(true);
    try {
      const csrfToken = getCsrfToken();
      const res = await fetch(`/api/v3/resumes/${resumeId}/set-primary`, {
        method: 'POST',
        headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {},
        credentials: 'include',
      });
      if (res.ok) {
        setSwitchFeedback('Set as your default active resume across RESII.');
        setTimeout(() => setSwitchFeedback(null), 3500);
        await fetchFeed();
      }
    } catch (e) {
      console.error('Failed to set primary resume:', e);
    } finally {
      setIsSettingPrimary(false);
    }
  };

  const handleApply = async (job: JobItem) => {
    try {
      const csrfToken = getCsrfToken();
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (csrfToken) headers['X-CSRF-Token'] = csrfToken;

      const res = await fetch('/api/jobs/applications', {
        method: 'POST',
        headers,
        credentials: 'include',
        body: JSON.stringify({
          job_id: job.id,
          title: job.title,
          company: job.company,
          location: job.location,
          salary_range: job.salary_range,
          stage: 'applied',
          match_percentage: job.match_percentage,
          notes: `Tracked application via RESII Job Engine for ${job.company}.`,
        }),
      });
      if (res.ok) {
        setAppliedJobs((prev) => new Set(prev).add(job.id));
        dispatch(addXp({ amount: 40, reason: `Applied to ${job.company}` }));
        if (filters.excludeApplied) {
          fetchFeed();
        }
      }
    } catch (e) {
      console.error('Application failed:', e);
    }
  };

  const handleTailorNavigate = (job: JobItem) => {
    navigate('/tailor', {
      state: {
        jobDescription: job.description,
        targetCompany: job.company,
        targetRole: job.title,
      },
    });
  };

  const triggerLiveSync = async () => {
    setIsSyncing(true);
    try {
      const csrfToken = getCsrfToken();
      await fetch('/api/jobs/sync', {
        method: 'POST',
        headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {},
        credentials: 'include',
      });
      await fetchFeed();
    } catch (e) {
      console.error('Manual sync failed:', e);
    } finally {
      setIsSyncing(false);
    }
  };

  const startIdx = totalJobs === 0 ? 0 : (currentPage - 1) * pageSize + 1;
  const endIdx = Math.min(totalJobs, currentPage * pageSize);

  const filterPillStyle = (active: boolean): React.CSSProperties => ({
    padding: '5px 11px',
    borderRadius: 'var(--radius-full)',
    border: `1px solid ${active ? 'var(--color-primary)' : 'var(--color-border)'}`,
    background: active ? 'var(--color-primary-light)' : 'var(--color-surface-elevated)',
    color: active ? 'var(--color-primary)' : 'var(--color-ink)',
    fontSize: 12,
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'all 0.15s ease',
  });

  const hasIntentDetails = Boolean(
    interpretedIntent &&
      (interpretedIntent.role ||
        (interpretedIntent.skills && interpretedIntent.skills.length > 0) ||
        (interpretedIntent.experience_levels && interpretedIntent.experience_levels.length > 0) ||
        (interpretedIntent.workplace_types && interpretedIntent.workplace_types.length > 0) ||
        (interpretedIntent.locations && interpretedIntent.locations.length > 0) ||
        (interpretedIntent.functions && interpretedIntent.functions.length > 0) ||
        (interpretedIntent.excluded_terms && interpretedIntent.excluded_terms.length > 0))
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20, maxWidth: 1120, margin: '0 auto', paddingBottom: 60 }}>
      {/* Header & Actions */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 16 }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--color-primary)', fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
            <Briefcase size={16} />
            <span>RESII INTELLIGENT JOB SEARCH ENGINE</span>
          </div>
          <h1 style={{ fontSize: 26, fontWeight: 700, margin: '0 0 6px' }}>Jobs Feed & AI Match Ranking</h1>
          <p style={{ margin: 0, fontSize: 14, color: 'var(--color-muted)' }}>
            Search across {facets.total_active || totalJobs} active opportunities with phrase matching, exclusions, multi-select taxonomy filters, and verified fit breakdowns.
          </p>
        </div>

        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <button
            onClick={triggerLiveSync}
            disabled={isSyncing}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              background: 'var(--color-surface-elevated)',
              color: 'var(--color-ink)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
              padding: '7px 12px',
              fontSize: 12,
              fontWeight: 600,
              cursor: isSyncing ? 'default' : 'pointer',
            }}
          >
            <RefreshCw size={13} className={isSyncing ? 'spin' : ''} />
            <span>{isSyncing ? 'Syncing...' : 'Sync Live Boards'}</span>
          </button>

          <Link
            to="/jobs/applications"
            style={{
              background: 'var(--color-primary)',
              color: '#fff',
              borderRadius: 'var(--radius-md)',
              padding: '7px 14px',
              fontSize: 12,
              fontWeight: 600,
              textDecoration: 'none',
              display: 'flex',
              alignItems: 'center',
              gap: 6,
            }}
          >
            <span>Kanban Tracker</span>
            <ArrowRight size={14} />
          </Link>
        </div>
      </div>

      {/* Active Resume / Candidate Profile Selector Bar */}
      <div
        style={{
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-lg)',
          padding: '16px 20px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 16,
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, flex: '1 1 260px', minWidth: 0 }}>
          <div
            style={{
              background: 'rgba(37, 99, 235, 0.12)',
              color: 'var(--color-primary)',
              padding: 10,
              borderRadius: 'var(--radius-md)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <FileText size={22} />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, flex: 1 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                Active Matching Profile
              </span>
              {activeResume?.is_primary && (
                <span
                  style={{
                    background: 'rgba(16, 185, 129, 0.12)',
                    color: '#10b981',
                    fontSize: 10,
                    fontWeight: 700,
                    padding: '2px 7px',
                    borderRadius: 'var(--radius-full)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 3,
                  }}
                >
                  <Star size={10} fill="#10b981" />
                  <span>PRIMARY</span>
                </span>
              )}
              {activeResume?.target_role && (
                <span
                  style={{
                    background: 'var(--color-surface-elevated)',
                    border: '1px solid var(--color-border)',
                    color: 'var(--color-ink)',
                    fontSize: 11,
                    fontWeight: 600,
                    padding: '1px 8px',
                    borderRadius: 'var(--radius-full)',
                  }}
                >
                  Target: {activeResume.target_role}
                </span>
              )}
              {activeResume?.total_skills ? (
                <span
                  style={{
                    background: 'rgba(59, 130, 246, 0.1)',
                    color: '#2563eb',
                    fontSize: 11,
                    fontWeight: 600,
                    padding: '1px 8px',
                    borderRadius: 'var(--radius-full)',
                  }}
                >
                  {activeResume.total_skills} Verified Skills
                </span>
              ) : null}
            </div>

            {userResumes.length > 0 ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <select
                  value={selectedResumeId || activeResume?.id || ''}
                  onChange={(e) => handleResumeSwitch(e.target.value)}
                  style={{
                    padding: '6px 12px',
                    borderRadius: 'var(--radius-md)',
                    border: '1px solid var(--color-border)',
                    background: 'var(--color-surface-elevated)',
                    color: 'var(--color-ink)',
                    fontSize: 14,
                    fontWeight: 600,
                    cursor: 'pointer',
                    maxWidth: 380,
                  }}
                >
                  {userResumes.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.title} {r.is_primary ? '★ (Primary)' : ''}
                    </option>
                  ))}
                </select>

                {!activeResume?.is_primary && activeResume?.id && (
                  <button
                    onClick={() => handleMakePrimary(activeResume.id)}
                    disabled={isSettingPrimary}
                    style={{
                      background: 'transparent',
                      border: '1px solid var(--color-border)',
                      borderRadius: 'var(--radius-md)',
                      color: 'var(--color-ink)',
                      padding: '5px 10px',
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: isSettingPrimary ? 'default' : 'pointer',
                    }}
                  >
                    {isSettingPrimary ? 'Setting...' : 'Set as Primary'}
                  </button>
                )}
              </div>
            ) : (
              <div style={{ fontSize: 13, color: 'var(--color-muted)' }}>
                No resume detected. Upload your resume to unlock personalized relevance rankings and skill-gap breakdowns.
              </div>
            )}
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          {switchFeedback && (
            <span style={{ fontSize: 12, color: '#10b981', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4 }}>
              <CheckCircle2 size={14} />
              {switchFeedback}
            </span>
          )}
          <button
            onClick={() => navigate('/resume')}
            style={{
              background: 'var(--color-surface-elevated)',
              color: 'var(--color-ink)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
              padding: '7px 12px',
              fontSize: 12,
              fontWeight: 600,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: 6,
            }}
          >
            <FileText size={13} />
            <span>Manage Resumes</span>
          </button>
        </div>
      </div>

      {/* Discovery KPI Metrics Bar */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12 }}>
        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '12px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
          <div style={{ background: 'rgba(37, 99, 235, 0.1)', color: '#2563eb', padding: 8, borderRadius: 'var(--radius-sm)' }}>
            <Briefcase size={18} />
          </div>
          <div>
            <div style={{ fontSize: 11, color: 'var(--color-muted)', fontWeight: 600, textTransform: 'uppercase' }}>Total Active Openings</div>
            <div style={{ fontSize: 18, fontWeight: 700 }}>{facets.total_active || totalJobs}</div>
          </div>
        </div>

        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '12px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
          <div style={{ background: 'rgba(16, 185, 129, 0.1)', color: '#10b981', padding: 8, borderRadius: 'var(--radius-sm)' }}>
            <Globe size={18} />
          </div>
          <div>
            <div style={{ fontSize: 11, color: 'var(--color-muted)', fontWeight: 600, textTransform: 'uppercase' }}>India Tech Hub Roles</div>
            <div style={{ fontSize: 18, fontWeight: 700 }}>{facets.india_count}</div>
          </div>
        </div>

        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '12px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
          <div style={{ background: 'rgba(139, 92, 246, 0.1)', color: '#8b5cf6', padding: 8, borderRadius: 'var(--radius-sm)' }}>
            <Building2 size={18} />
          </div>
          <div>
            <div style={{ fontSize: 11, color: 'var(--color-muted)', fontWeight: 600, textTransform: 'uppercase' }}>Remote Global Roles</div>
            <div style={{ fontSize: 18, fontWeight: 700 }}>{facets.remote_count}</div>
          </div>
        </div>

        <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '12px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
          <div style={{ background: 'rgba(245, 158, 11, 0.1)', color: '#f59e0b', padding: 8, borderRadius: 'var(--radius-sm)' }}>
            <ShieldCheck size={18} />
          </div>
          <div>
            <div style={{ fontSize: 11, color: 'var(--color-muted)', fontWeight: 600, textTransform: 'uppercase' }}>Verified External Links</div>
            <div style={{ fontSize: 18, fontWeight: 700 }}>100% Genuine</div>
          </div>
        </div>
      </div>

      {/* Intelligent Search & Simplify-Style Filter Panel */}
      <div
        style={{
          background: 'var(--color-surface)',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-lg)',
          padding: 18,
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        {/* Search Input + Sort + Advanced Toggle Row */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            commitQueryNow(rawQuery);
          }}
          style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}
        >
          <div style={{ flex: '1 1 240px', minWidth: 0, position: 'relative' }}>
            <Search size={16} style={{ position: 'absolute', left: 12, top: 11, color: 'var(--color-muted)' }} />
            <input
              type="text"
              value={rawQuery}
              onChange={(e) => setRawQuery(e.target.value)}
              placeholder='Search: AI Engineer, "Machine Learning", Python -Senior, AI OR ML...'
              aria-label="Search jobs"
              style={{
                width: '100%',
                padding: '9px 36px 9px 36px',
                borderRadius: 'var(--radius-md)',
                border: '1px solid var(--color-border)',
                background: 'var(--color-surface-elevated)',
                fontSize: 14,
                color: 'var(--color-ink)',
                boxSizing: 'border-box',
              }}
            />
            {rawQuery && (
              <button
                type="button"
                aria-label="Clear search query"
                onClick={() => commitQueryNow('')}
                style={{
                  position: 'absolute',
                  right: 10,
                  top: 9,
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--color-muted)',
                  cursor: 'pointer',
                  padding: 2,
                }}
              >
                <X size={15} />
              </button>
            )}
          </div>

          <button
            type="submit"
            style={{
              padding: '9px 16px',
              borderRadius: 'var(--radius-md)',
              border: 'none',
              background: 'var(--color-primary)',
              color: '#fff',
              fontSize: 13,
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            Search
          </button>

          <select
            value={sortBy}
            onChange={(e) => {
              setSortBy(e.target.value);
              setCurrentPage(1);
            }}
            aria-label="Sort jobs"
            style={{
              padding: '9px 12px',
              borderRadius: 'var(--radius-md)',
              border: '1px solid var(--color-border)',
              background: 'var(--color-surface-elevated)',
              fontSize: 13,
              fontWeight: 600,
              color: 'var(--color-ink)',
            }}
          >
            <option value="best_match">Sort: Best Match</option>
            <option value="relevance">Sort: Search Relevance</option>
            <option value="newest">Sort: Most Recent</option>
            <option value="oldest">Sort: Oldest First</option>
            <option value="salary_high">Sort: Highest Salary</option>
            <option value="company">Sort: Company (A–Z)</option>
            <option value="location">Sort: Location (A–Z)</option>
          </select>

          <button
            type="button"
            onClick={() => setShowAdvancedFilters((s) => !s)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              padding: '9px 12px',
              borderRadius: 'var(--radius-md)',
              border: `1px solid ${showAdvancedFilters ? 'var(--color-primary)' : 'var(--color-border)'}`,
              background: showAdvancedFilters ? 'var(--color-primary-light)' : 'var(--color-surface-elevated)',
              color: showAdvancedFilters ? 'var(--color-primary)' : 'var(--color-ink)',
              fontSize: 13,
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            <SlidersHorizontal size={14} />
            <span>Filters</span>
            {activeChips.length > 0 && (
              <span style={{ background: 'var(--color-primary)', color: '#fff', borderRadius: 'var(--radius-full)', padding: '0 6px', fontSize: 11 }}>
                {activeChips.length}
              </span>
            )}
          </button>
        </form>

        {/* Syntax Help & Suggested / Recent Queries */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12, color: 'var(--color-muted)' }}>
            <span style={{ fontWeight: 600 }}>Syntax:</span>
            <span><code>"exact phrase"</code> · <code>-Senior</code> exclude · <code>AI OR ML</code></span>
            <span style={{ marginLeft: 8, fontWeight: 600 }}>Try:</span>
            {SUGGESTED_SEARCHES.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => commitQueryNow(s)}
                style={{
                  padding: '2px 9px',
                  borderRadius: 'var(--radius-full)',
                  border: '1px solid var(--color-border)',
                  background: 'var(--color-surface-elevated)',
                  color: 'var(--color-ink)',
                  fontSize: 11,
                  fontWeight: 600,
                  cursor: 'pointer',
                }}
              >
                {s}
              </button>
            ))}
          </div>

          {searchHistory.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12, color: 'var(--color-muted)' }}>
              <History size={13} />
              <span style={{ fontWeight: 600 }}>Recent:</span>
              {searchHistory.map((h) => (
                <span
                  key={h}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    padding: '2px 8px',
                    borderRadius: 'var(--radius-full)',
                    border: '1px dashed var(--color-border)',
                    background: 'transparent',
                  }}
                >
                  <button
                    type="button"
                    onClick={() => commitQueryNow(h)}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      padding: 0,
                      color: 'var(--color-ink)',
                      fontSize: 11,
                      cursor: 'pointer',
                    }}
                  >
                    {h}
                  </button>
                  <button
                    type="button"
                    aria-label={`Remove "${h}" from history`}
                    onClick={() => setSearchHistory(removeSearchHistoryTerm(h))}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      padding: 0,
                      display: 'inline-flex',
                      alignItems: 'center',
                      color: 'var(--color-muted)',
                      cursor: 'pointer',
                    }}
                  >
                    <X size={11} />
                  </button>
                </span>
              ))}
              <button
                type="button"
                onClick={() => setSearchHistory(clearSearchHistory())}
                style={{ background: 'transparent', border: 'none', color: 'var(--color-muted)', fontSize: 11, textDecoration: 'underline', cursor: 'pointer' }}
              >
                Clear history
              </button>
            </div>
          )}
        </div>

        {/* Quick Inline Filter Strip (Experience, Workplace, Posted Date, Exclude Applied) */}
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', paddingTop: 4, borderTop: '1px solid var(--color-border-subtle)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Mode:</span>
            {WORKPLACE_OPTIONS.map((wp) => (
              <button
                key={wp.id}
                type="button"
                onClick={() => handleToggleArrayFilter('workplaceTypes', wp.id)}
                style={filterPillStyle(filters.workplaceTypes.includes(wp.id))}
              >
                {wp.label}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Level:</span>
            {EXPERIENCE_OPTIONS.slice(0, 5).map((exp) => (
              <button
                key={exp.id}
                type="button"
                onClick={() => handleToggleArrayFilter('experienceLevels', exp.id)}
                style={filterPillStyle(filters.experienceLevels.includes(exp.id))}
              >
                {exp.label}
              </button>
            ))}
          </div>

          <select
            value={filters.postedWithinDays === null ? '' : String(filters.postedWithinDays)}
            onChange={(e) => updateFilter('postedWithinDays', e.target.value ? Number(e.target.value) : null)}
            aria-label="Posted date range"
            style={{
              padding: '5px 10px',
              borderRadius: 'var(--radius-full)',
              border: '1px solid var(--color-border)',
              background: 'var(--color-surface-elevated)',
              fontSize: 12,
              fontWeight: 600,
              color: 'var(--color-ink)',
            }}
          >
            {POSTED_WITHIN_OPTIONS.map((opt) => (
              <option key={String(opt.value)} value={opt.value === null ? '' : String(opt.value)}>
                Date: {opt.label}
              </option>
            ))}
          </select>

          <label
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              fontSize: 12,
              fontWeight: 600,
              cursor: 'pointer',
              padding: '5px 11px',
              borderRadius: 'var(--radius-full)',
              border: `1px solid ${filters.excludeApplied ? 'var(--color-primary)' : 'var(--color-border)'}`,
              background: filters.excludeApplied ? 'var(--color-primary-light)' : 'var(--color-surface-elevated)',
              color: filters.excludeApplied ? 'var(--color-primary)' : 'var(--color-ink)',
            }}
          >
            <input
              type="checkbox"
              checked={filters.excludeApplied}
              onChange={(e) => updateFilter('excludeApplied', e.target.checked)}
              style={{ margin: 0, cursor: 'pointer' }}
            />
            <span>Hide Applied</span>
          </label>
        </div>

        {/* Collapsible Multi-Select Advanced Taxonomy & Source Filters */}
        {showAdvancedFilters && (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
              gap: 16,
              padding: 14,
              borderRadius: 'var(--radius-md)',
              background: 'var(--color-surface-elevated)',
              border: '1px solid var(--color-border)',
            }}
          >
            {/* Countries */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Countries / Regions</span>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {COUNTRY_OPTIONS.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => handleToggleArrayFilter('countries', c.id)}
                    style={filterPillStyle(filters.countries.includes(c.id))}
                  >
                    {c.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Locations */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Cities & Locations</span>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {LOCATION_PRESETS.map((loc) => (
                  <button
                    key={loc}
                    type="button"
                    onClick={() => handleToggleArrayFilter('locations', loc)}
                    style={filterPillStyle(filters.locations.includes(loc))}
                  >
                    {loc}
                  </button>
                ))}
              </div>
              <form onSubmit={handleAddCustomLocation} style={{ display: 'flex', gap: 6, marginTop: 4 }}>
                <input
                  type="text"
                  value={customLocationInput}
                  onChange={(e) => setCustomLocationInput(e.target.value)}
                  placeholder="Add city (e.g. Chennai, Austin)..."
                  style={{
                    flex: 1,
                    padding: '5px 8px',
                    borderRadius: 'var(--radius-sm)',
                    border: '1px solid var(--color-border)',
                    background: 'var(--color-surface)',
                    fontSize: 12,
                    color: 'var(--color-ink)',
                  }}
                />
                <button
                  type="submit"
                  style={{
                    padding: '5px 10px',
                    borderRadius: 'var(--radius-sm)',
                    border: '1px solid var(--color-border)',
                    background: 'var(--color-surface)',
                    fontSize: 12,
                    fontWeight: 600,
                    cursor: 'pointer',
                  }}
                >
                  Add
                </button>
              </form>
            </div>

            {/* Employment Type & Full Experience */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Employment & Seniority</span>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {EMPLOYMENT_OPTIONS.map((emp) => (
                  <button
                    key={emp.id}
                    type="button"
                    onClick={() => handleToggleArrayFilter('employmentTypes', emp.id)}
                    style={filterPillStyle(filters.employmentTypes.includes(emp.id))}
                  >
                    {emp.label}
                  </button>
                ))}
                {EXPERIENCE_OPTIONS.slice(5).map((exp) => (
                  <button
                    key={exp.id}
                    type="button"
                    onClick={() => handleToggleArrayFilter('experienceLevels', exp.id)}
                    style={filterPillStyle(filters.experienceLevels.includes(exp.id))}
                  >
                    {exp.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Job Functions Taxonomy */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, gridColumn: '1 / -1' }}>
              <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Job Functions Taxonomy</span>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {functionCatalog.map((fn) => (
                  <button
                    key={fn.id}
                    type="button"
                    onClick={() => handleToggleArrayFilter('functionIds', fn.id)}
                    style={filterPillStyle(filters.functionIds.includes(fn.id))}
                  >
                    {fn.label}
                  </button>
                ))}
              </div>
            </div>

            {/* ATS & Job Feed Sources */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, gridColumn: '1 / -1' }}>
              <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', textTransform: 'uppercase' }}>Sources (ATS & Feeds)</span>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {SOURCE_OPTIONS.map((src) => (
                  <button
                    key={src.id}
                    type="button"
                    onClick={() => handleToggleArrayFilter('sources', src.id)}
                    style={filterPillStyle(filters.sources.includes(src.id))}
                  >
                    {src.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* Active Filter Chips & Result Summary */}
        {(activeChips.length > 0 || !loading) && (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
              {activeChips.map((chip) => (
                <button
                  key={`${chip.category}:${chip.value}`}
                  type="button"
                  onClick={() => handleRemoveChip(chip)}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 4,
                    padding: '3px 9px',
                    borderRadius: 'var(--radius-full)',
                    border: '1px solid var(--color-primary)',
                    background: 'var(--color-primary-light)',
                    color: 'var(--color-primary)',
                    fontSize: 11,
                    fontWeight: 600,
                    cursor: 'pointer',
                  }}
                >
                  <span>{chip.label}</span>
                  <X size={12} />
                </button>
              ))}
              {activeChips.length > 0 && (
                <button
                  type="button"
                  onClick={handleResetFilters}
                  style={{
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--color-primary)',
                    fontSize: 12,
                    fontWeight: 600,
                    cursor: 'pointer',
                    textDecoration: 'underline',
                  }}
                >
                  Clear all
                </button>
              )}
            </div>

            <div style={{ fontSize: 12, color: 'var(--color-muted)', fontWeight: 600 }}>
              {loading ? 'Searching...' : `Showing ${startIdx}–${endIdx} of ${totalJobs.toLocaleString()} results`}
            </div>
          </div>
        )}
      </div>

      {/* Typo Correction, Query Warnings & Interpreted Intent Banners */}
      {searchMeta?.parsed_warnings && searchMeta.parsed_warnings.length > 0 && (
        <div
          style={{
            background: 'var(--color-surface-elevated)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '8px 14px',
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            flexWrap: 'wrap',
            fontSize: 12,
            color: 'var(--color-muted)',
          }}
        >
          <AlertTriangle size={14} color="var(--color-warn)" />
          <span>Query syntax adjusted safely: {searchMeta.parsed_warnings.join('; ')}</span>
        </div>
      )}

      {searchMeta?.fuzzy_used && searchMeta.corrected_query && (
        <div
          style={{
            background: 'var(--color-warn-bg)',
            border: '1px solid rgba(180, 83, 9, 0.25)',
            borderRadius: 'var(--radius-md)',
            padding: '10px 14px',
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            fontSize: 13,
            color: 'var(--color-warn)',
          }}
        >
          <Info size={15} />
          <span>
            No exact matches for <strong>"{debouncedQuery}"</strong> — showing typo-corrected matches for{' '}
            <strong>"{searchMeta.corrected_query}"</strong>.
          </span>
        </div>
      )}

      {hasIntentDetails && interpretedIntent && (
        <div
          style={{
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
            padding: '9px 14px',
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            flexWrap: 'wrap',
            fontSize: 12,
            color: 'var(--color-muted)',
          }}
        >
          <Sparkles size={14} color="var(--color-primary)" />
          <span style={{ fontWeight: 700, color: 'var(--color-ink)' }}>Understood Query:</span>
          {interpretedIntent.role && (
            <span style={filterPillStyle(false)}>Role: {interpretedIntent.role}</span>
          )}
          {(interpretedIntent.experience_levels || []).map((lvl) => (
            <span key={`int_exp_${lvl}`} style={filterPillStyle(false)}>Level: {lvl}</span>
          ))}
          {(interpretedIntent.workplace_types || []).map((wp) => (
            <span key={`int_wp_${wp}`} style={filterPillStyle(false)}>Mode: {wp}</span>
          ))}
          {(interpretedIntent.locations || []).map((loc) => (
            <span key={`int_loc_${loc}`} style={filterPillStyle(false)}>Loc: {loc}</span>
          ))}
          {(interpretedIntent.skills || []).map((sk) => (
            <span key={`int_sk_${sk}`} style={filterPillStyle(false)}>Skill: {sk}</span>
          ))}
          {(interpretedIntent.excluded_terms || []).map((ex) => (
            <span key={`int_ex_${ex}`} style={{ ...filterPillStyle(false), color: 'var(--color-danger)' }}>
              Exclude: -{ex}
            </span>
          ))}
        </div>
      )}

      {/* Error Banner */}
      {error && (
        <div
          style={{
            background: 'var(--color-danger-bg)',
            border: '1px solid rgba(185, 28, 28, 0.25)',
            borderRadius: 'var(--radius-md)',
            padding: '14px 18px',
            display: 'flex',
            alignItems: 'center',
            gap: 12,
            color: 'var(--color-danger)',
          }}
        >
          <AlertCircle size={18} />
          <span style={{ fontSize: 13, flex: 1 }}>{error}</span>
          <button
            onClick={fetchFeed}
            style={{
              background: 'var(--color-danger)',
              color: '#fff',
              border: 'none',
              borderRadius: 'var(--radius-sm)',
              padding: '5px 10px',
              fontSize: 12,
              cursor: 'pointer',
            }}
          >
            Retry
          </button>
        </div>
      )}

      {/* Job Postings Cards */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {loading ? (
          [1, 2, 3].map((n) => (
            <div
              key={n}
              style={{
                background: 'var(--color-surface)',
                border: '1px solid var(--color-border)',
                borderRadius: 'var(--radius-lg)',
                padding: 24,
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
              }}
            >
              <div style={{ width: '40%', height: 20, background: 'var(--color-surface-elevated)', borderRadius: 4 }} />
              <div style={{ width: '25%', height: 14, background: 'var(--color-surface-elevated)', borderRadius: 4 }} />
              <div style={{ width: '80%', height: 14, background: 'var(--color-surface-elevated)', borderRadius: 4 }} />
            </div>
          ))
        ) : jobs.length === 0 ? (
          <div
            style={{
              background: 'var(--color-surface)',
              border: '1px dashed var(--color-border)',
              borderRadius: 'var(--radius-lg)',
              padding: '48px 24px',
              textAlign: 'center',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 12,
            }}
          >
            <Briefcase size={36} color="var(--color-muted)" />
            <h3 style={{ margin: 0, fontSize: 18, fontWeight: 700 }}>No Vacancies Match Your Filters</h3>
            <p style={{ margin: 0, fontSize: 14, color: 'var(--color-muted)', maxWidth: 460 }}>
              Try broadening your keyword query, removing exclusions, or resetting active filters to view additional opportunities.
            </p>
            <button
              onClick={handleResetFilters}
              style={{
                marginTop: 6,
                background: 'var(--color-primary)',
                color: '#fff',
                border: 'none',
                borderRadius: 'var(--radius-md)',
                padding: '8px 16px',
                fontSize: 13,
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              Clear All Filters
            </button>
          </div>
        ) : (
          jobs.map((job) => {
            const isApplied = appliedJobs.has(job.id);
            const hasMatch = typeof job.match_percentage === 'number';
            const matchScore = job.match_percentage;
            const breakdown = job.score_breakdown || job.match_report?.score_breakdown;
            const matchedCount = job.match_report?.matched_skills?.length || 0;
            const uniqueSources = Array.from(
              new Set((job.source_provenance || []).map((p) => p.source_name).filter(Boolean))
            );

            return (
              <div
                key={job.id}
                style={{
                  background: 'var(--color-surface)',
                  border: '1px solid var(--color-border)',
                  borderRadius: 'var(--radius-lg)',
                  padding: 22,
                  display: 'flex',
                  alignItems: 'flex-start',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 16,
                  boxShadow: 'var(--shadow-sm)',
                }}
              >
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, flex: '1 1 260px', minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 18, fontWeight: 700, color: 'var(--color-ink)' }}>{job.title}</span>

                    {/* Truthful Match Score Badge */}
                    {hasMatch && matchScore !== null ? (
                      <span
                        title={breakdown?.disclaimer || 'Ranking relevance score (0-100), not a hiring probability.'}
                        style={{
                          padding: '3px 10px',
                          borderRadius: 'var(--radius-full)',
                          background: matchScore >= 80 ? 'rgba(16, 185, 129, 0.12)' : matchScore >= 65 ? 'rgba(59, 130, 246, 0.12)' : matchScore >= 50 ? 'rgba(245, 158, 11, 0.12)' : 'rgba(100, 116, 139, 0.12)',
                          color: matchScore >= 80 ? '#10b981' : matchScore >= 65 ? '#2563eb' : matchScore >= 50 ? '#d97706' : '#64748b',
                          fontSize: 12,
                          fontWeight: 700,
                          display: 'flex',
                          alignItems: 'center',
                          gap: 4,
                        }}
                      >
                        <Sparkles size={12} />
                        <span>{matchScore}% {job.match_report?.match_strength ? job.match_report.match_strength.toUpperCase() : 'MATCH'}</span>
                      </span>
                    ) : typeof job.relevance_score === 'number' && debouncedQuery.trim() ? (
                      <span
                        title={breakdown?.disclaimer || 'Search ranking relevance (0-100)'}
                        style={{
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-full)',
                          background: 'var(--color-accent-light)',
                          color: 'var(--color-accent)',
                          fontSize: 11,
                          fontWeight: 700,
                        }}
                      >
                        Relevance: {job.relevance_score}%
                      </span>
                    ) : (
                      <span
                        title="Upload or select an active resume to calculate verified compatibility"
                        style={{
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-full)',
                          background: 'var(--color-surface-elevated)',
                          border: '1px solid var(--color-border)',
                          color: 'var(--color-muted)',
                          fontSize: 11,
                          fontWeight: 600,
                        }}
                      >
                        Upload Resume to Match
                      </span>
                    )}

                    {/* Seniority Warning */}
                    {job.match_report?.seniority_mismatch && (
                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-full)',
                          background: 'rgba(239, 68, 68, 0.1)',
                          color: '#ef4444',
                          fontSize: 11,
                          fontWeight: 600,
                          display: 'flex',
                          alignItems: 'center',
                          gap: 4,
                        }}
                      >
                        <AlertTriangle size={11} />
                        <span>Seniority Mismatch</span>
                      </span>
                    )}

                    {/* Workplace Pill */}
                    <span
                      style={{
                        padding: '2px 8px',
                        borderRadius: 'var(--radius-full)',
                        background: 'var(--color-surface-elevated)',
                        border: '1px solid var(--color-border)',
                        fontSize: 11,
                        fontWeight: 600,
                        color: 'var(--color-muted)',
                      }}
                    >
                      {job.workplace_type === 'remote' ? 'Remote' : job.workplace_type === 'hybrid' ? 'Hybrid' : 'On-Site'}
                    </span>

                    {/* Source Attribution & Cross-Source Provenance */}
                    {(job.source_attribution_url || job.apply_url) ? (
                      <a
                        href={job.source_attribution_url || job.apply_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        style={{
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-full)',
                          background: 'var(--color-surface-elevated)',
                          fontSize: 11,
                          fontWeight: 600,
                          color: 'var(--color-muted)',
                          textDecoration: 'underline',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                        }}
                      >
                        Source: {job.source_display_name || job.source_name || 'Direct ATS'}
                        {uniqueSources.length > 1 ? ` (+${uniqueSources.length - 1})` : ''}
                        <ExternalLink size={10} />
                      </a>
                    ) : (
                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-full)',
                          background: 'var(--color-surface-elevated)',
                          fontSize: 11,
                          fontWeight: 600,
                          color: 'var(--color-muted)',
                          textTransform: 'capitalize',
                        }}
                      >
                        Source: {job.source_display_name || job.source_name || 'Direct ATS'}
                      </span>
                    )}
                  </div>

                  <div style={{ fontSize: 13, color: 'var(--color-muted)', display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
                    <strong style={{ color: 'var(--color-ink)', fontSize: 14 }}>{job.company}</strong>
                    <span>•</span>
                    <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                      <MapPin size={13} />
                      {job.location}
                    </span>
                    <span>•</span>
                    <span style={{ color: 'var(--color-primary)', fontWeight: 600 }}>{job.salary_range}</span>
                    {job.experience_level && (
                      <>
                        <span>•</span>
                        <span style={{ textTransform: 'capitalize' }}>Level: {job.experience_level}</span>
                      </>
                    )}
                    {job.posted_at && (
                      <>
                        <span>•</span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          <Clock size={12} />
                          {job.posted_at.slice(0, 10)}
                        </span>
                      </>
                    )}
                  </div>

                  {/* Why Recommended */}
                  {job.match_report?.explanation && (
                    <div
                      style={{
                        fontSize: 12,
                        color: 'var(--color-ink)',
                        background: 'rgba(37, 99, 235, 0.04)',
                        borderLeft: '3px solid var(--color-primary)',
                        padding: '6px 12px',
                        borderRadius: '0 var(--radius-sm) var(--radius-sm) 0',
                        lineHeight: 1.45,
                      }}
                    >
                      <span style={{ fontWeight: 600, color: 'var(--color-primary)' }}>Why Recommended: </span>
                      <span>{job.match_report.explanation}</span>
                    </div>
                  )}

                  {/* Compact Component Score Breakdown Pills */}
                  {breakdown && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                      {SCORE_LABELS.map(({ key, label }) => {
                        const val = breakdown[key];
                        if (typeof val !== 'number') return null;
                        return (
                          <span
                            key={String(key)}
                            style={{
                              fontSize: 11,
                              padding: '1px 7px',
                              borderRadius: 'var(--radius-sm)',
                              background: 'var(--color-surface-elevated)',
                              border: '1px solid var(--color-border)',
                              color: 'var(--color-muted)',
                              fontWeight: 600,
                            }}
                          >
                            {label}: <strong style={{ color: 'var(--color-ink)' }}>{val}%</strong>
                          </span>
                        );
                      })}
                    </div>
                  )}

                  {/* Matched & Missing Skills Summary Chips */}
                  {matchedCount > 0 && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                      <span style={{ fontSize: 11, fontWeight: 700, color: '#10b981' }}>Demonstrated:</span>
                      {(job.match_report?.matched_skills || []).slice(0, 4).map((skill) => (
                        <span
                          key={skill}
                          style={{
                            fontSize: 11,
                            padding: '1px 7px',
                            borderRadius: 'var(--radius-sm)',
                            background: 'rgba(16, 185, 129, 0.1)',
                            border: '1px solid rgba(16, 185, 129, 0.25)',
                            color: '#10b981',
                            fontWeight: 600,
                          }}
                        >
                          ✓ {skill}
                        </span>
                      ))}
                      {(job.match_report?.missing_required_skills || []).slice(0, 2).map((skill) => (
                        <span
                          key={skill}
                          style={{
                            fontSize: 11,
                            padding: '1px 7px',
                            borderRadius: 'var(--radius-sm)',
                            background: 'rgba(245, 158, 11, 0.1)',
                            border: '1px solid rgba(245, 158, 11, 0.25)',
                            color: '#d97706',
                            fontWeight: 600,
                          }}
                        >
                          ⚠ Missing: {skill}
                        </span>
                      ))}
                    </div>
                  )}

                  <p style={{ margin: '4px 0 6px', fontSize: 13, color: 'var(--color-ink)', lineHeight: 1.5, maxHeight: 62, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {job.description}
                  </p>

                  {/* Truthful Skills Count & Tags */}
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                    {hasMatch && matchedCount > 0 ? (
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 700,
                          color: '#059669',
                          background: 'rgba(16, 185, 129, 0.12)',
                          border: '1px solid rgba(16, 185, 129, 0.25)',
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-sm)',
                        }}
                      >
                        Matched {matchedCount} of {job.skills.length} listed skills
                      </span>
                    ) : (
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 600,
                          color: 'var(--color-muted)',
                          background: 'var(--color-surface-elevated)',
                          border: '1px solid var(--color-border)',
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-sm)',
                        }}
                      >
                        {job.skills.length} listed skills
                      </span>
                    )}

                    {job.skills.slice(0, 7).map((skill) => (
                      <span
                        key={skill}
                        style={{
                          fontSize: 11,
                          padding: '2px 8px',
                          borderRadius: 'var(--radius-sm)',
                          background: 'var(--color-surface-elevated)',
                          border: '1px solid var(--color-border)',
                          color: 'var(--color-muted)',
                          fontWeight: 600,
                        }}
                      >
                        {skill}
                      </span>
                    ))}
                    {job.skills.length > 7 && (
                      <span style={{ fontSize: 11, color: 'var(--color-muted)', alignSelf: 'center' }}>
                        +{job.skills.length - 7} more
                      </span>
                    )}
                  </div>
                </div>

                {/* Actions Column */}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, alignItems: 'flex-end', minWidth: 160 }}>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      onClick={() => setSelectedJob(job)}
                      style={{
                        background: 'var(--color-surface-elevated)',
                        color: 'var(--color-ink)',
                        border: '1px solid var(--color-border)',
                        borderRadius: 'var(--radius-md)',
                        padding: '8px 12px',
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      Details
                    </button>

                    <button
                      onClick={() => handleTailorNavigate(job)}
                      style={{
                        background: '#0e6245',
                        color: '#ffffff',
                        border: 'none',
                        borderRadius: 'var(--radius-md)',
                        padding: '8px 14px',
                        fontSize: 12,
                        fontWeight: 700,
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                        boxShadow: '0 2px 5px rgba(14, 98, 69, 0.25)',
                      }}
                    >
                      <Sparkles size={13} />
                      <span>Tailor Resume</span>
                    </button>
                  </div>

                  <div style={{ display: 'flex', gap: 8 }}>
                    <a
                      href={job.apply_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{
                        background: 'var(--color-surface-elevated)',
                        color: 'var(--color-ink)',
                        border: '1px solid var(--color-border)',
                        borderRadius: 'var(--radius-md)',
                        padding: '8px 12px',
                        fontSize: 12,
                        fontWeight: 600,
                        textDecoration: 'none',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 4,
                      }}
                    >
                      <span>Apply Direct</span>
                      <ExternalLink size={12} />
                    </a>

                    <button
                      onClick={() => handleApply(job)}
                      disabled={isApplied}
                      style={{
                        background: isApplied ? 'var(--color-success)' : 'var(--color-primary)',
                        color: '#fff',
                        border: 'none',
                        borderRadius: 'var(--radius-md)',
                        padding: '8px 14px',
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: isApplied ? 'default' : 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                      }}
                    >
                      {isApplied ? (
                        <>
                          <BookmarkCheck size={14} />
                          <span>Tracked</span>
                        </>
                      ) : (
                        <>
                          <Briefcase size={13} />
                          <span>Track</span>
                        </>
                      )}
                    </button>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Pagination Footer */}
      {totalPages > 1 && (
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 10,
            marginTop: 12,
            padding: '12px 16px',
            background: 'var(--color-surface)',
            border: '1px solid var(--color-border)',
            borderRadius: 'var(--radius-md)',
          }}
        >
          <div style={{ fontSize: 13, color: 'var(--color-muted)' }}>
            Showing page <strong>{currentPage}</strong> of <strong>{totalPages}</strong> ({totalJobs} total jobs)
          </div>

          <div style={{ display: 'flex', gap: 8 }}>
            <button
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              disabled={currentPage === 1}
              style={{
                background: 'var(--color-surface-elevated)',
                border: '1px solid var(--color-border)',
                borderRadius: 'var(--radius-md)',
                padding: '6px 12px',
                fontSize: 12,
                cursor: currentPage === 1 ? 'not-allowed' : 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: 4,
              }}
            >
              <ChevronLeft size={14} />
              <span>Previous</span>
            </button>

            <button
              onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
              disabled={currentPage === totalPages}
              style={{
                background: 'var(--color-surface-elevated)',
                border: '1px solid var(--color-border)',
                borderRadius: 'var(--radius-md)',
                padding: '6px 12px',
                fontSize: 12,
                cursor: currentPage === totalPages ? 'not-allowed' : 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: 4,
              }}
            >
              <span>Next</span>
              <ChevronRight size={14} />
            </button>
          </div>
        </div>
      )}

      {/* Job Detail Modal */}
      {selectedJob && (
        <div
          style={{
            position: 'fixed',
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            background: 'rgba(0, 0, 0, 0.6)',
            backdropFilter: 'blur(3px)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 24,
            zIndex: 1000,
          }}
        >
          <div
            style={{
              background: 'var(--color-surface)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-lg)',
              width: '100%',
              maxWidth: 740,
              maxHeight: '88vh',
              overflowY: 'auto',
              padding: 28,
              boxShadow: 'var(--shadow-lg)',
              display: 'flex',
              flexDirection: 'column',
              gap: 20,
            }}
          >
            {/* Modal Header */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
              <div>
                <span style={{ fontSize: 12, color: 'var(--color-primary)', fontWeight: 700, textTransform: 'uppercase' }}>
                  {selectedJob.company} • {selectedJob.location}
                </span>
                <h2 style={{ margin: '4px 0', fontSize: 22, fontWeight: 700 }}>{selectedJob.title}</h2>
                <div style={{ display: 'flex', gap: 10, fontSize: 13, color: 'var(--color-muted)', alignItems: 'center', flexWrap: 'wrap' }}>
                  <span>{selectedJob.salary_range}</span>
                  <span>•</span>
                  <span>Mode: {selectedJob.workplace_type}</span>
                  <span>•</span>
                  {(selectedJob.source_attribution_url || selectedJob.apply_url) ? (
                    <a
                      href={selectedJob.source_attribution_url || selectedJob.apply_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{ color: 'var(--color-primary)', textDecoration: 'underline', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                    >
                      Source: {selectedJob.source_display_name || selectedJob.source_name || 'Direct ATS'}
                      <ExternalLink size={12} />
                    </a>
                  ) : (
                    <span>Source: {selectedJob.source_display_name || selectedJob.source_name || 'Direct ATS'}</span>
                  )}
                </div>
                {selectedJob.source_provenance && selectedJob.source_provenance.length > 1 && (
                  <div style={{ marginTop: 6, fontSize: 11, color: 'var(--color-muted)' }}>
                    Verified across sources:{' '}
                    {Array.from(new Set(selectedJob.source_provenance.map((p) => p.source_name))).join(', ')}
                  </div>
                )}
              </div>

              <button
                onClick={() => setSelectedJob(null)}
                aria-label="Close job details"
                style={{
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--color-muted)',
                  cursor: 'pointer',
                  padding: 4,
                }}
              >
                <X size={20} />
              </button>
            </div>

            {/* Ranking Score Breakdown Panel */}
            {(selectedJob.score_breakdown || selectedJob.match_report?.score_breakdown) && (() => {
              const bd = selectedJob.score_breakdown || selectedJob.match_report!.score_breakdown!;
              return (
                <div
                  style={{
                    background: 'var(--color-surface-elevated)',
                    border: '1px solid var(--color-border)',
                    borderRadius: 'var(--radius-md)',
                    padding: 14,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                    <span style={{ fontSize: 13, fontWeight: 700, color: 'var(--color-ink)' }}>
                      Ranking Component Breakdown (Overall: {bd.overall}%)
                    </span>
                    <span style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                      {bd.disclaimer || 'Ranking relevance score (0–100), not a hiring probability.'}
                    </span>
                  </div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 8 }}>
                    {SCORE_LABELS.map(({ key, label }) => {
                      const val = bd[key];
                      if (typeof val !== 'number') return null;
                      return (
                        <div key={String(key)} style={{ fontSize: 12 }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 3 }}>
                            <span style={{ color: 'var(--color-muted)' }}>{label}</span>
                            <strong>{val}%</strong>
                          </div>
                          <div style={{ height: 5, borderRadius: 3, background: 'var(--color-border)', overflow: 'hidden' }}>
                            <div style={{ width: `${Math.min(100, Math.max(0, val))}%`, height: '100%', background: 'var(--color-primary)' }} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })()}

            {/* AI Resume Match Analysis Section */}
            {selectedJob.match_report && (
              <div
                style={{
                  background: selectedJob.match_report.status === 'no_resume' ? 'var(--color-surface-elevated)' : 'rgba(37, 99, 235, 0.04)',
                  border: '1px solid ' + (selectedJob.match_report.status === 'no_resume' ? 'var(--color-border)' : 'rgba(37, 99, 235, 0.2)'),
                  borderRadius: 'var(--radius-md)',
                  padding: 16,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 10,
                }}
              >
                {selectedJob.match_report.status === 'no_resume' ? (
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: 'var(--color-muted)' }}>
                      <Sparkles size={16} />
                      <span>Upload or select a primary resume to see your verified skill-gap & fit breakdown.</span>
                    </div>
                    <button
                      onClick={() => navigate('/resume')}
                      style={{
                        background: 'var(--color-primary)',
                        color: '#fff',
                        border: 'none',
                        borderRadius: 'var(--radius-sm)',
                        padding: '6px 12px',
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      Go to Resume
                    </button>
                  </div>
                ) : (
                  <>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 700, fontSize: 15, color: 'var(--color-primary)' }}>
                        <Sparkles size={18} />
                        <span>Evidence-Grounded Compatibility: {selectedJob.match_report.match_percentage}%</span>
                      </div>
                      <span
                        style={{
                          padding: '2px 9px',
                          borderRadius: 'var(--radius-full)',
                          fontSize: 11,
                          fontWeight: 700,
                          background: (selectedJob.match_report.match_percentage || 0) >= 80 ? 'rgba(16, 185, 129, 0.15)' : 'rgba(59, 130, 246, 0.15)',
                          color: (selectedJob.match_report.match_percentage || 0) >= 80 ? '#10b981' : '#2563eb',
                        }}
                      >
                        {selectedJob.match_report.match_strength || 'Compatibility Scored'}
                      </span>
                    </div>

                    <p style={{ margin: 0, fontSize: 13, color: 'var(--color-ink)', lineHeight: 1.5 }}>
                      {selectedJob.match_report.explanation}
                    </p>

                    {(selectedJob.match_report.matched_skills || []).length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', marginTop: 4 }}>
                        <span style={{ fontSize: 12, fontWeight: 700, color: '#10b981' }}>Demonstrated Skills:</span>
                        {selectedJob.match_report.matched_skills!.map((s: string) => (
                          <span key={s} style={{ fontSize: 11, background: 'rgba(16, 185, 129, 0.1)', border: '1px solid rgba(16, 185, 129, 0.25)', color: '#10b981', padding: '2px 8px', borderRadius: 'var(--radius-sm)', fontWeight: 600 }}>
                            ✓ {s}
                          </span>
                        ))}
                      </div>
                    )}

                    {(selectedJob.match_report.missing_required_skills || []).length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                        <span style={{ fontSize: 12, fontWeight: 700, color: '#d97706' }}>Missing Required Skills:</span>
                        {selectedJob.match_report.missing_required_skills!.map((s: string) => (
                          <span key={s} style={{ fontSize: 11, background: 'rgba(245, 158, 11, 0.1)', border: '1px solid rgba(245, 158, 11, 0.25)', color: '#d97706', padding: '2px 8px', borderRadius: 'var(--radius-sm)', fontWeight: 600 }}>
                            ⚠ {s}
                          </span>
                        ))}
                      </div>
                    )}

                    {selectedJob.match_report.recommendation && (
                      <div style={{ fontSize: 12, fontStyle: 'italic', color: 'var(--color-muted)', borderTop: '1px dashed var(--color-border)', paddingTop: 6 }}>
                        <strong>Recommendation:</strong> {selectedJob.match_report.recommendation}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            {/* Description Section */}
            <div>
              <h4 style={{ margin: '0 0 8px', fontSize: 15, fontWeight: 700 }}>Job Description</h4>
              <div
                style={{
                  fontSize: 14,
                  color: 'var(--color-ink)',
                  lineHeight: 1.6,
                  whiteSpace: 'pre-line',
                  background: 'var(--color-surface-elevated)',
                  padding: 16,
                  borderRadius: 'var(--radius-md)',
                  maxHeight: 280,
                  overflowY: 'auto',
                }}
              >
                {selectedJob.description}
              </div>
            </div>

            {/* Modal Actions */}
            <div style={{ display: 'flex', justifyContent: 'flex-end', flexWrap: 'wrap', gap: 12, paddingTop: 10, borderTop: '1px solid var(--color-border)' }}>
              <button
                onClick={() => {
                  handleTailorNavigate(selectedJob);
                  setSelectedJob(null);
                }}
                style={{
                  background: '#0e6245',
                  color: '#ffffff',
                  border: 'none',
                  borderRadius: 'var(--radius-md)',
                  padding: '9px 18px',
                  fontSize: 13,
                  fontWeight: 700,
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  boxShadow: '0 2px 6px rgba(14, 98, 69, 0.25)',
                }}
              >
                <Sparkles size={14} />
                <span>Tailor Resume</span>
              </button>

              <a
                href={selectedJob.apply_url}
                target="_blank"
                rel="noopener noreferrer"
                style={{
                  background: 'var(--color-primary)',
                  color: '#fff',
                  borderRadius: 'var(--radius-md)',
                  padding: '9px 18px',
                  fontSize: 13,
                  fontWeight: 600,
                  textDecoration: 'none',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <span>Apply on Official Board</span>
                <ExternalLink size={14} />
              </a>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default JobsFeedPage;
