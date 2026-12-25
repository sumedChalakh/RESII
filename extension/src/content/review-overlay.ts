import { ClassifiedField, JobContext, ResumeOption, SidebarStep, TailorEditItem, ExtensionState } from '../shared/types';
import { RESII_API_DEFAULT, RESII_APP_DEFAULT } from '../shared/constants';
import { formFiller } from './form-filler';
import { inPageAnimator } from './in-page-animator';
import { safeHighlightSubmitTarget } from './submit-guard';

export interface SaidForYouItem {
  id: string;
  label: string;
  value: string;
  isAiAnswered: boolean;
  reportedWrong?: boolean;
}

export class ReviewOverlay {
  private container: HTMLDivElement | null = null;
  private shadow: ShadowRoot | null = null;
  private floatingTab: HTMLDivElement | null = null;
  private floatingAutofillBtn: HTMLButtonElement | null = null;
  private isOpen: boolean = false;
  private isInactiveSession: boolean = false;
  private currentUrl: string = '';

  private currentStep: SidebarStep = 'fill';
  private currentFields: ClassifiedField[] = [];
  private jobContext: JobContext | null = null;
  private resumes: ResumeOption[] = [];
  private selectedResumeId: string | null = null;
  private scanId: string = '';
  private onTrackCallback?: (stage: 'draft' | 'applied') => void;
  private cachedState: ExtensionState | null = null;

  // Autofill states
  private fillState: 'idle' | 'filling' | 'completed' = 'idle';
  private fillCurrentIndex: number = 0;
  private fillTotalCount: number = 0;
  private currentFillingLabel: string = '';
  private filledCount: number = 0;
  private saidForYouList: SaidForYouItem[] = [];
  private selectedCountry: string = '';
  private aiDrafting: boolean = false;
  private aiDraftNote: string = '';

  private tailorEdits: TailorEditItem[] = [];
  private showOriginalSummary: boolean = false;
  private isTailoringLoading: boolean = false;
  private tailorErrorMessage: string = '';
  private tailoringReviewId: string = '';
  private realMatchScore: number | null = null;
  private fillSuccessMessage: string = '';
  private hasTracked: boolean = false;
  private trackedApplicationId: string = '';

  isMountedAndOpen(): boolean {
    return !!this.container && this.isOpen;
  }

  open() {
    this.isOpen = true;
    if (this.container) {
      this.container.style.transform = 'translateX(0)';
    }
    this.updateAutofillButtonPosition();
  }

  close() {
    this.isOpen = false;
    if (this.container) {
      this.container.style.transform = 'translateX(100%)';
    }
    this.updateAutofillButtonPosition();
  }

  updateAccountState(state: ExtensionState | null) {
    this.cachedState = state;
    if (state?.profile?.location && !this.selectedCountry) {
      this.selectedCountry = state.profile.location;
    }
    if (state?.resumes && state.resumes.length > 0) {
      this.resumes = state.resumes;
      if (!this.selectedResumeId) {
        this.selectedResumeId = state.resumes.find((r) => r.is_primary)?.id || state.resumes[0]?.id || null;
      }
    }
    if (this.container && document) {
      this.updateContent(document);
    }
  }

  render(
    doc: Document,
    context: JobContext,
    fields: ClassifiedField[],
    resumes: ResumeOption[] = [],
    scanId: string = '',
    state: ExtensionState | null = null,
    onTrack?: (stage: 'draft' | 'applied') => void,
    forceOpen: boolean = false
  ) {
    this.isInactiveSession = false;
    this.jobContext = context;
    this.currentFields = fields;
    this.resumes = resumes;
    this.selectedResumeId = resumes.find((r) => r.is_primary)?.id || resumes[0]?.id || null;
    this.scanId = scanId;
    this.cachedState = state;
    if (state?.profile?.location && !this.selectedCountry) {
      this.selectedCountry = state.profile.location;
    }
    this.onTrackCallback = onTrack;
    this.isOpen = forceOpen;

    // Reset fill state
    this.fillState = 'idle';
    this.fillCurrentIndex = 0;
    this.fillTotalCount = fields.filter((f) => f.approved && !f.requiresUserInput && f.proposedValue).length;

    // Detect if direct apply form (Google Forms, SmartRecruiters apply, Workday apply, etc.)
    const isDirect = !context.hasJobDescription || context.isDirectApplyForm ||
      context.adapterName.includes('Google') ||
      context.adapterName.includes('Microsoft') ||
      context.adapterName.includes('SmartRecruiters') ||
      context.adapterName.includes('Cornerstone');

    if (isDirect) {
      this.currentStep = 'fill';
    } else {
      this.currentStep = 'tailor';
      this.fetchRealTailoringPlan(doc);
    }

    this.remove(doc);

    // 1. Create Floating Right-Edge Tab Launcher
    this.createFloatingTab(doc);

    // 2. Create Floating Bottom-Right Autofill Button if on fill step
    if (this.currentStep === 'fill') {
      this.createFloatingAutofillButton(doc);
    }

    // 3. Create Docked Full-Height Right Sidebar
    this.container = doc.createElement('div');
    this.container.id = 'resii-review-overlay';
    this.shadow = this.container.attachShadow({ mode: 'open' });

    this.updateContent(doc);
    const root = doc.documentElement || doc.body;
    root.appendChild(this.container);
  }

  renderInactive(doc: Document, url: string, state: ExtensionState | null = null) {
    this.isInactiveSession = true;
    this.currentUrl = url;
    this.cachedState = state;
    if (state?.profile?.location && !this.selectedCountry) {
      this.selectedCountry = state.profile.location;
    }
    this.isOpen = true;

    this.remove(doc);

    this.container = doc.createElement('div');
    this.container.id = 'resii-review-overlay';
    this.shadow = this.container.attachShadow({ mode: 'open' });

    this.updateContent(doc);
    const root = doc.documentElement || doc.body;
    root.appendChild(this.container);
  }

  private fetchRealTailoringPlan(doc: Document) {
    if (!this.jobContext?.hasJobDescription || !this.jobContext?.jobDescription) {
      return;
    }
    this.isTailoringLoading = true;
    this.tailorErrorMessage = '';

    if (typeof chrome !== 'undefined' && chrome.runtime?.sendMessage) {
      chrome.runtime.sendMessage({
        type: 'TAILOR_RESUME',
        payload: {
          resumeId: this.selectedResumeId || undefined,
          jobDescription: this.jobContext.jobDescription,
          jobTitle: this.jobContext.title,
          companyName: this.jobContext.company
        }
      }, (res) => {
        this.isTailoringLoading = false;
        if (res?.success && res.data?.suggestions && res.data.suggestions.length > 0) {
          this.tailoringReviewId = res.data.review_id || '';
          this.realMatchScore = res.data.analysis?.match_score || 88;
          this.tailorEdits = res.data.suggestions.map((s: any, idx: number) => ({
            id: s.line_id || `sug_${idx}`,
            section: s.section || (idx === 0 ? 'summary' : 'experience'),
            title: s.title || this.jobContext?.title,
            subtitle: s.subtitle || this.jobContext?.company,
            originalText: s.original_text || '',
            tailoredText: s.new_text || s.original_text || '',
            rationale: s.reason || 'Keyword alignment and impact sharpening',
            selected: true
          }));
        } else {
          this.tailorErrorMessage = res?.error || 'Using verified candidate profile and selected resume directly.';
          this.tailorEdits = [];
          this.realMatchScore = null;
        }
        this.updateContent(doc);
      });
    } else {
      this.isTailoringLoading = false;
      this.tailorErrorMessage = 'Using verified candidate profile and selected resume directly.';
      this.tailorEdits = [];
      this.realMatchScore = null;
      this.updateContent(doc);
    }
  }

  private createFloatingTab(doc: Document) {
    this.floatingTab = doc.createElement('div');
    this.floatingTab.id = 'resii-floating-tab';
    this.floatingTab.innerHTML = `
      <div style="
        position: fixed;
        right: 0;
        top: 48%;
        transform: translateY(-50%);
        width: 36px;
        height: 50px;
        background: #16a34a;
        color: white;
        border-radius: 8px 0 0 8px;
        box-shadow: -2px 4px 14px rgba(0, 0, 0, 0.2);
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        cursor: pointer;
        z-index: 2147483646;
        user-select: none;
        transition: transform 0.15s ease, background 0.15s ease;
      " title="Toggle RESII Assistant">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 2L2 7l10 5 10-5-10-5z"></path>
          <path d="M2 17l10 5 10-5"></path>
          <path d="M2 12l10 5 10-5"></path>
        </svg>
      </div>
    `;

    this.floatingTab.addEventListener('click', () => {
      this.toggleSidebar(doc);
    });

    const root = doc.documentElement || doc.body;
    root.appendChild(this.floatingTab);
  }

  private createFloatingAutofillButton(doc: Document) {
    if (this.isInactiveSession) return;
    this.floatingAutofillBtn = doc.createElement('button');
    this.floatingAutofillBtn.id = 'resii-floating-autofill';
    this.updateAutofillButtonPosition();
    this.floatingAutofillBtn.innerHTML = `
      <span style="font-size: 14px;">⚡</span>
      <span>Autofill Application</span>
    `;

    this.floatingAutofillBtn.addEventListener('click', () => {
      this.open();
      if (this.currentStep !== 'fill') {
        this.currentStep = 'fill';
      }
      this.updateContent(doc);
      this.executeAutofill(doc, true);
    });

    const root = doc.documentElement || doc.body;
    root.appendChild(this.floatingAutofillBtn);
  }

  private updateAutofillButtonPosition() {
    if (!this.floatingAutofillBtn) return;
    const rightOffset = this.isOpen ? '440px' : '24px';
    this.floatingAutofillBtn.style.cssText = `
      position: fixed;
      bottom: 24px;
      right: ${rightOffset};
      background: #18181b;
      color: #ffffff;
      border: 1px solid #3f3f46;
      border-radius: 9999px;
      padding: 10px 18px;
      font-size: 13px;
      font-weight: 600;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25);
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 8px;
      z-index: 2147483645;
      transition: right 0.25s ease, background 0.15s ease;
    `;
  }

  private toggleSidebar(doc: Document) {
    this.isOpen = !this.isOpen;
    if (this.container) {
      this.container.style.transform = this.isOpen ? 'translateX(0)' : 'translateX(100%)';
    }
    this.updateAutofillButtonPosition();
  }

  private updateContent(doc: Document) {
    if (!this.shadow) return;

    if (this.isInactiveSession) {
      this.renderInactiveContent(doc);
      return;
    }

    if (!this.jobContext) return;

    const candidateName = this.cachedState?.profile?.name || this.cachedState?.user?.name || 'Candidate';
    const candidateInitial = candidateName.charAt(0).toUpperCase();

    // Top Header (RESII, Home, Avatar)
    const headerHtml = `
      <div style="padding: 12px 18px; border-bottom: 1px solid #f1f5f9; display: flex; align-items: center; justify-content: space-between; background: #ffffff;">
        <div style="display: flex; align-items: center; gap: 8px;">
          <div style="display: flex; align-items: center; gap: 6px;">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path d="M12 2L2 7L12 12L22 7L12 2Z" fill="#16a34a"/>
              <path d="M2 17L12 22L22 17" stroke="#16a34a" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
              <path d="M2 12L12 17L22 12" stroke="#16a34a" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
            <span style="font-size: 18px; font-weight: 800; color: #0f172a; letter-spacing: -0.4px;">RESII</span>
          </div>
        </div>
        <div style="display: flex; align-items: center; gap: 14px;">
          <a href="${RESII_APP_DEFAULT}" target="_blank" style="text-decoration: none; color: #475569; font-size: 13px; font-weight: 500; display: flex; align-items: center; gap: 4px; transition: color 0.15s ease;">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"></path>
              <polyline points="9 22 9 12 15 12 15 22"></polyline>
            </svg>
            Home
          </a>
          <div style="width: 28px; height: 28px; border-radius: 50%; background: #0ea5e9; color: white; display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 13px;" title="${this.escapeHtml(candidateName)}">
            ${candidateInitial}
          </div>
          <button id="sidebar-close-btn" style="background: transparent; border: none; color: #94a3b8; font-size: 18px; cursor: pointer; padding: 2px 4px; line-height: 1;" title="Close Sidebar">&times;</button>
        </div>
      </div>
    `;

    // Subheader: [■ Application form] and [ 🇮🇳 India ⌵ ]
    const subheaderHtml = `
      <div style="display: flex; align-items: center; justify-content: space-between; padding: 9px 18px; border-bottom: 1px solid #e2e8f0; background: #ffffff;">
        <div style="display: flex; align-items: center; gap: 6px; font-weight: 600; font-size: 13px; color: #1e293b;">
          <span style="display: flex; align-items: center; justify-content: center; width: 16px; height: 16px; background: #16a34a; color: #ffffff; border-radius: 4px; font-size: 10px;">✓</span>
          <span>Application form</span>
        </div>
        <div id="country-pill-toggle" style="display: flex; align-items: center; gap: 5px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 9999px; padding: 3px 10px; font-size: 12px; font-weight: 500; color: #334155; cursor: pointer; user-select: none;">
          <span>🇮🇳</span>
          <span>${this.selectedCountry}</span>
          <span style="font-size: 8px; color: #64748b;">▼</span>
        </div>
      </div>
    `;

    // Step-Specific Content
    let stepContentHtml = '';
    switch (this.currentStep) {
      case 'tailor':
        stepContentHtml = this.renderTailorStep();
        break;
      case 'review':
        stepContentHtml = this.renderReviewStep();
        break;
      case 'fill':
        stepContentHtml = this.renderRezifiFillStep();
        break;
      case 'submit':
        stepContentHtml = this.renderSubmitStep();
        break;
    }

    this.shadow.innerHTML = `
      <style>
        :host {
          all: initial;
          position: fixed;
          top: 0;
          right: 0;
          bottom: 0;
          width: 420px;
          height: 100vh;
          background: #f8fafc;
          color: #0f172a;
          box-shadow: -4px 0 24px rgba(0, 0, 0, 0.12);
          border-left: 1px solid #e2e8f0;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
          font-size: 13px;
          z-index: 2147483647;
          display: flex;
          flex-direction: column;
          overflow: hidden;
          transition: transform 0.25s cubic-bezier(0.16, 1, 0.3, 1);
          transform: ${this.isOpen ? 'translateX(0)' : 'translateX(100%)'};
        }
        * { box-sizing: border-box; }
        button { font-family: inherit; }
        ::-webkit-scrollbar { width: 5px; }
        ::-webkit-scrollbar-track { background: transparent; }
        ::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 4px; }
        @keyframes resiiTrackerPulse {
          0%, 100% { transform: scale(1); opacity: 1; }
          50% { transform: scale(1.08); opacity: 0.8; }
        }
      </style>

      ${headerHtml}
      ${subheaderHtml}

      <div style="flex: 1; display: flex; flex-direction: column; overflow-y: auto;">
        ${stepContentHtml}
      </div>
    `;

    this.attachEventListeners(doc);
  }

  /**
   * Rezifi-Identical Fill Step Rendering:
   * 1. Idle: Application form found card with thumbnail, resume name, Change, Download, and green Fill button.
   * 2. Filling: Filling X of Y with 6-box segmented tracker and Stop button.
   * 3. Completed: 1 left, Next: Your resume, Add a file, Google forms helper note, Download PDF button, Said for you list with Wrong? buttons.
   */
  private renderRezifiFillStep(): string {
    const activeResume = this.resumes.find((r) => r.id === this.selectedResumeId) || this.resumes[0];
    const resumeFileName = activeResume?.title ? `${activeResume.title}.pdf` : 'Candidate_Resume.pdf';
    const eligibleFields = this.currentFields.filter((f) => f.approved && !f.requiresUserInput && f.proposedValue);
    const aiDraftableFields = this.currentFields.filter(
      (f) => !f.proposedValue && f.category !== 'sensitive_demographic' && f.category !== 'resume_file' && f.category !== 'cover_letter'
    );

    // MODE 2: ACTIVELY FILLING
    if (this.fillState === 'filling') {
      return `
        <div style="padding: 24px 18px; flex: 1; display: flex; flex-direction: column;">
          <div style="font-size: 19px; font-weight: 800; color: #0f172a; margin-bottom: 4px; letter-spacing: -0.3px;">
            Filling ${this.fillCurrentIndex} of ${this.fillTotalCount}...
          </div>
          <div style="font-size: 12px; color: #64748b; margin-bottom: 20px;">
            Typing verified values directly into the application form
          </div>

          <!-- Segmented Discrete Tracker Boxes -->
          <div style="display: flex; gap: 6px; margin-bottom: 24px;">
            ${this.renderSegmentedTracker()}
          </div>

          <!-- Current Active Field Info Card -->
          <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; display: flex; align-items: center; gap: 12px; margin-bottom: 24px; box-shadow: 0 1px 3px rgba(0,0,0,0.04);">
            <div style="width: 32px; height: 32px; border-radius: 50%; background: #ecfdf5; display: flex; align-items: center; justify-content: center; color: #16a34a; font-size: 16px; flex-shrink: 0;">
              ⚡
            </div>
            <div style="overflow: hidden;">
              <div style="font-weight: 700; font-size: 13px; color: #0f172a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
                ${this.escapeHtml(this.currentFillingLabel || 'Processing field...')}
              </div>
              <div style="font-size: 11px; color: #64748b;">
                Simulating typing &amp; verifying DOM state
              </div>
            </div>
          </div>

          <button id="btn-cancel-fill" style="
            margin-top: auto;
            background: #ffffff;
            color: #ef4444;
            border: 1px solid #fecaca;
            border-radius: 8px;
            padding: 10px;
            font-size: 13px;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.15s ease;
          ">
            ■ Stop here
          </button>
        </div>
      `;
    }

    // MODE 3: COMPLETED
    if (this.fillState === 'completed') {
      return `
        <div style="padding: 18px; flex: 1; display: flex; flex-direction: column; overflow-y: auto;">
          <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 16px;">
            <div style="font-size: 18px; font-weight: 800; color: #0f172a; letter-spacing: -0.3px;">
              1 left
            </div>
            <div style="background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; border-radius: 9999px; padding: 3px 10px; font-size: 11px; font-weight: 700; display: flex; align-items: center; gap: 4px;">
              <span>✓</span>
              <span>${this.filledCount} filled</span>
            </div>
          </div>

          <!-- Next: Your résumé Callout Card -->
          <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; margin-bottom: 20px; box-shadow: 0 2px 8px rgba(0,0,0,0.04);">
            <div style="font-weight: 800; font-size: 14px; color: #0f172a; margin-bottom: 4px;">
              Next: Your résumé
            </div>
            <div style="display: flex; align-items: center; gap: 6px; color: #16a34a; font-size: 12px; font-weight: 600; margin-bottom: 10px;">
              <span style="font-size: 14px;">+</span>
              <span>Add a file</span>
            </div>
            <div style="font-size: 12px; color: #475569; line-height: 1.45; margin-bottom: 14px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px;">
              ${typeof window !== 'undefined' && window.location.hostname.includes('docs.google.com')
                ? 'Google Forms uses a sandboxed Drive picker for file uploads. Download your résumé and add it to the form:'
                : 'If this portal did not accept automatic attachment, download your résumé PDF and drop it into the upload box:'}
            </div>
            <button id="btn-download-resume-pdf" style="
              width: 100%;
              background: #16a34a;
              color: #ffffff;
              border: none;
              border-radius: 8px;
              padding: 11px 16px;
              font-size: 13px;
              font-weight: 700;
              cursor: pointer;
              display: flex;
              align-items: center;
              justify-content: center;
              gap: 8px;
              box-shadow: 0 2px 6px rgba(22, 163, 74, 0.25);
            ">
              <span>📥</span>
              <span>Download PDF</span>
            </button>
          </div>

          <!-- Said for you Section -->
          ${this.aiDraftNote ? `
            <div style="margin-bottom: 12px; font-size: 11px; color: #6b21a8; background: #faf5ff; border: 1px solid #e9d5ff; border-radius: 6px; padding: 8px 10px;">
              ${this.escapeHtml(this.aiDraftNote)}
            </div>
          ` : ''}
          ${this.cachedState?.isConnected && aiDraftableFields.length > 0 ? `
            <div style="margin-bottom: 14px;">
              <button id="btn-ai-draft-answers" ${this.aiDrafting ? 'disabled' : ''} style="width: 100%; background: #f3e8ff; color: #6b21a8; border: 1px solid #d8b4fe; border-radius: 8px; padding: 8px 10px; font-size: 11px; font-weight: 700; cursor: ${this.aiDrafting ? 'wait' : 'pointer'};">
                ${this.aiDrafting ? 'Asking AI & checking saved facts...' : `✨ Ask AI to draft ${aiDraftableFields.length} remaining field(s)`}
              </button>
            </div>
          ` : ''}
          <div style="margin-bottom: 20px;">
            <div style="font-weight: 800; font-size: 13px; color: #0f172a; margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between;">
              <span>Said for you</span>
              <span style="font-size: 11px; font-weight: 500; color: #64748b;">${this.saidForYouList.length} fields</span>
            </div>
            <div style="display: flex; flex-direction: column; gap: 8px;">
              ${this.saidForYouList.map((item, idx) => `
                <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;">
                  <div style="overflow: hidden; flex: 1;">
                    <div style="font-size: 11px; color: #64748b; font-weight: 600; margin-bottom: 2px;">
                      ${this.escapeHtml(item.label)}
                    </div>
                    <div style="font-size: 12px; color: #0f172a; font-weight: 600; word-break: break-word;">
                      ${this.escapeHtml(item.value)}
                    </div>
                  </div>
                  <button data-wrong-idx="${idx}" class="btn-wrong-feedback" style="
                    background: ${item.reportedWrong ? '#fef2f2' : '#f8fafc'};
                    color: ${item.reportedWrong ? '#ef4444' : '#64748b'};
                    border: 1px solid ${item.reportedWrong ? '#fecaca' : '#e2e8f0'};
                    border-radius: 9999px;
                    padding: 3px 8px;
                    font-size: 10px;
                    font-weight: 600;
                    cursor: pointer;
                    flex-shrink: 0;
                  ">
                    ${item.reportedWrong ? '✓ Flagged' : 'Wrong?'}
                  </button>
                </div>
              `).join('')}
            </div>
          </div>

          <!-- Footer button -->
          <div style="margin-top: auto; padding-top: 14px; border-top: 1px solid #e2e8f0; display: flex; gap: 8px;">
            <button id="btn-finish-done" style="flex: 1; background: #ffffff; color: #475569; border: 1px solid #cbd5e1; border-radius: 8px; padding: 10px; font-size: 12px; font-weight: 600; cursor: pointer;">
              Stop here
            </button>
            <button id="btn-finish-submit-step" style="flex: 1; background: #0f4c3a; color: #ffffff; border: none; border-radius: 8px; padding: 10px; font-size: 12px; font-weight: 700; cursor: pointer;">
              Continue &rarr;
            </button>
          </div>
        </div>
      `;
    }

    // MODE 1: IDLE / INITIAL STATE (Matching Rezifi Frame 01-05)
    const isConnected = !!this.cachedState?.isConnected;
    return `
      <div style="padding: 18px; flex: 1; display: flex; flex-direction: column;">
        <div style="font-size: 19px; font-weight: 800; color: #0f172a; margin-bottom: 4px; letter-spacing: -0.3px;">
          Application form found
        </div>
        <div style="font-size: 13px; color: #64748b; margin-bottom: 16px;">
          We fill it from your résumé
        </div>

        ${!isConnected ? `
          <div style="background: #fffbeb; border: 1px solid #fde68a; border-radius: 10px; padding: 12px; margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between; gap: 10px;">
            <div style="font-size: 11px; color: #92400e; line-height: 1.4;">
              <strong>Not paired yet.</strong> Connect your RESII account to load your profile &amp; resume.
            </div>
            <button id="btn-quick-connect-resii" style="background: #0f4c3a; color: #ffffff; border: none; border-radius: 6px; padding: 6px 10px; font-size: 11px; font-weight: 700; cursor: pointer; flex-shrink: 0;">
              Connect
            </button>
          </div>
        ` : ''}

        <!-- Resume Thumbnail Card -->
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); display: flex; align-items: center; justify-content: space-between; margin-bottom: 20px;">
          <div style="display: flex; align-items: center; gap: 12px; overflow: hidden;">
            <div style="width: 38px; height: 50px; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px; display: flex; flex-direction: column; padding: 4px 3px; gap: 2px; flex-shrink: 0; box-shadow: 0 1px 3px rgba(0,0,0,0.06);">
              <div style="height: 4px; width: 60%; background: #16a34a; border-radius: 1px; margin: 0 auto;"></div>
              <div style="height: 2px; width: 85%; background: #94a3b8; border-radius: 1px;"></div>
              <div style="height: 2px; width: 100%; background: #cbd5e1; border-radius: 1px;"></div>
              <div style="height: 2px; width: 90%; background: #cbd5e1; border-radius: 1px;"></div>
              <div style="height: 2px; width: 95%; background: #cbd5e1; border-radius: 1px;"></div>
              <div style="height: 2px; width: 70%; background: #cbd5e1; border-radius: 1px;"></div>
            </div>
            <div style="overflow: hidden;">
              <div style="font-weight: 700; font-size: 13px; color: #0f172a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
                ${this.escapeHtml(resumeFileName)}
              </div>
              <div style="display: flex; gap: 10px; margin-top: 4px;">
                <span id="btn-change-resume" style="color: #2563eb; font-size: 11px; font-weight: 600; cursor: pointer; text-decoration: underline;">Change</span>
                <span id="btn-dl-active-resume" style="color: #475569; font-size: 11px; font-weight: 600; cursor: pointer; display: flex; align-items: center; gap: 3px;">
                  Download
                </span>
              </div>
            </div>
          </div>
          <div style="background: #f0fdf4; color: #16a34a; font-size: 11px; font-weight: 700; padding: 4px 8px; border-radius: 6px; border: 1px solid #bbf7d0; flex-shrink: 0;">
            Selected
          </div>
        </div>

        <!-- Primary Green CTA Button -->
        <button id="btn-rezifi-fill-now" style="
          width: 100%;
          background: #16a34a;
          color: #ffffff;
          border: none;
          border-radius: 10px;
          padding: 14px 18px;
          font-size: 15px;
          font-weight: 700;
          cursor: pointer;
          display: flex;
          align-items: center;
          justify-content: center;
          gap: 8px;
          box-shadow: 0 4px 14px rgba(22, 163, 74, 0.35);
          transition: all 0.2s ease;
          margin-bottom: 20px;
        ">
          <span>Fill application</span>
          <span style="font-size: 16px;">&rarr;</span>
        </button>

        <!-- Detected Form Fields Overview -->
        <div style="border-top: 1px solid #e2e8f0; padding-top: 14px;">
          <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px;">
            <div style="font-weight: 700; font-size: 12px; color: #334155;">
              Detected Form Fields (${eligibleFields.length > 0 ? eligibleFields.length : this.currentFields.length})
            </div>
            <div style="color: ${eligibleFields.length > 0 ? '#16a34a' : this.currentFields.length > 0 ? '#d97706' : '#64748b'}; font-weight: 600; font-size: 11px;">
              ${eligibleFields.length > 0 ? 'Ready to autofill' : this.currentFields.length > 0 ? 'Needs profile / pairing' : 'No input fields found yet'}
            </div>
          </div>

          ${isConnected && aiDraftableFields.length > 0 ? `
            <div style="margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; gap: 8px;">
              <button id="btn-ai-draft-answers" ${this.aiDrafting ? 'disabled' : ''} style="width: 100%; background: #f3e8ff; color: #6b21a8; border: 1px solid #d8b4fe; border-radius: 8px; padding: 7px 10px; font-size: 11px; font-weight: 700; cursor: ${this.aiDrafting ? 'wait' : 'pointer'};">
                ${this.aiDrafting ? 'Asking AI & checking saved facts...' : `✨ Ask AI to draft ${aiDraftableFields.length} unanswered field(s)`}
              </button>
            </div>
          ` : ''}
          ${this.aiDraftNote ? `
            <div style="margin-bottom: 8px; font-size: 11px; color: #6b21a8; background: #faf5ff; border: 1px solid #e9d5ff; border-radius: 6px; padding: 6px 8px;">
              ${this.escapeHtml(this.aiDraftNote)}
            </div>
          ` : ''}

          <div style="max-height: 220px; overflow-y: auto; padding-right: 4px;">
            ${(eligibleFields.length > 0 ? eligibleFields : this.currentFields).map((field) => `
              <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px; margin-bottom: 6px; font-size: 11px;">
                <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px;">
                  <span style="font-weight: 600; color: #334155;">${this.escapeHtml(field.label)}</span>
                  <span style="background: ${field.proposedValue ? (field.answeredByAi ? '#f3e8ff' : '#f0fdf4') : '#fef3c7'}; color: ${field.proposedValue ? (field.answeredByAi ? '#7e22ce' : '#15803d') : '#92400e'}; padding: 1px 5px; border-radius: 4px; font-size: 9px; font-weight: 600;">
                    ${field.proposedValue ? (field.answeredByAi ? 'AI Smart Answer' : 'Verified Profile') : 'Missing in profile'}
                  </span>
                </div>
                <div style="color: ${field.proposedValue ? '#0f172a' : '#64748b'}; font-size: 11px; font-weight: 500; background: #f8fafc; padding: 4px 6px; border-radius: 4px; border: 1px solid #f1f5f9; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
                  ${this.escapeHtml(field.proposedValue || 'Pair extension or complete profile to autofill')}
                </div>
              </div>
            `).join('')}
          </div>
        </div>
      </div>
    `;
  }

  private renderSegmentedTracker(): string {
    const total = Math.max(1, this.fillTotalCount || 6);
    const boxes: string[] = [];

    for (let i = 0; i < total; i++) {
      let bg = '#e2e8f0'; // pending
      let border = 'transparent';
      let anim = '';

      if (i < this.fillCurrentIndex) {
        bg = '#22c55e'; // filled
      } else if (i === this.fillCurrentIndex) {
        bg = '#16a34a';
        border = '#86efac';
        anim = 'animation: resiiTrackerPulse 1s infinite ease-in-out;';
      }

      boxes.push(`
        <div style="
          flex: 1;
          height: 8px;
          background: ${bg};
          border: 1px solid ${border};
          border-radius: 4px;
          transition: all 0.3s ease;
          ${anim}
        "></div>
      `);
    }

    return boxes.join('');
  }

  private renderInactiveContent(doc: Document) {
    if (!this.shadow) return;

    let hostname = 'this page';
    try {
      hostname = new URL(this.currentUrl || window.location.href).hostname;
    } catch (_) {}

    const candidateName = this.cachedState?.profile?.name || this.cachedState?.user?.name || 'Candidate';
    const candidateEmail = this.cachedState?.profile?.email || this.cachedState?.user?.email || '';
    const isConnected = !!this.cachedState?.isConnected;
    const candidateInitial = candidateName.charAt(0).toUpperCase();

    this.shadow.innerHTML = `
      <style>
        :host {
          all: initial;
          position: fixed;
          top: 0;
          right: 0;
          bottom: 0;
          width: 420px;
          height: 100vh;
          background: #f8fafc;
          color: #0f172a;
          box-shadow: -4px 0 24px rgba(0, 0, 0, 0.12);
          border-left: 1px solid #e2e8f0;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
          font-size: 13px;
          z-index: 2147483647;
          display: flex;
          flex-direction: column;
          overflow: hidden;
          transition: transform 0.25s cubic-bezier(0.16, 1, 0.3, 1);
          transform: ${this.isOpen ? 'translateX(0)' : 'translateX(100%)'};
        }
        * { box-sizing: border-box; }
        button { font-family: inherit; }
      </style>

      <!-- Header -->
      <div style="padding: 14px 18px 10px 18px; border-bottom: 1px solid #f1f5f9; display: flex; align-items: center; justify-content: space-between; background: #ffffff;">
        <div style="display: flex; align-items: center; gap: 8px;">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 2L2 7L12 12L22 7L12 2Z" fill="#16a34a"/>
            <path d="M2 17L12 22L22 17" stroke="#16a34a" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
            <path d="M2 12L12 17L22 12" stroke="#16a34a" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <span style="font-size: 18px; font-weight: 800; color: #0f172a; letter-spacing: -0.3px;">RESII</span>
          <span style="background: #ecfdf5; color: #059669; font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 4px;">PRO</span>
        </div>
        <div style="display: flex; align-items: center; gap: 12px;">
          <div style="width: 28px; height: 28px; border-radius: 50%; background: #0ea5e9; color: white; display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 13px;">
            ${candidateInitial}
          </div>
          <button id="sidebar-close-btn" style="background: transparent; border: none; color: #94a3b8; font-size: 18px; cursor: pointer; padding: 2px 4px; line-height: 1;" title="Close Sidebar">&times;</button>
        </div>
      </div>

      <!-- Inactive Session Body -->
      <div style="padding: 16px; flex: 1; display: flex; flex-direction: column; gap: 14px; overflow-y: auto;">
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.04);">
          <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 8px;">
            <span style="display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: #94a3b8;"></span>
            <span style="font-weight: 700; font-size: 14px; color: #475569;">Inactive Session</span>
          </div>
          <div style="font-size: 12px; color: #64748b; line-height: 1.5; margin-bottom: 12px;">
            No job posting or application form was detected on <strong>${this.escapeHtml(hostname)}</strong>.
          </div>
          <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px; font-size: 12px; color: #334155;">
            <div style="font-weight: 700; color: #0f172a; margin-bottom: 6px;">How to use RESII:</div>
            <div style="margin-bottom: 4px;">1. Navigate to any supported career site (Google Forms, SmartRecruiters, Workday, Greenhouse, Lever, Google Careers).</div>
            <div>2. Click the RESII icon or floating handle on the job page to <strong>Autofill</strong> the application form.</div>
          </div>
          <button id="btn-recheck-page" style="width: 100%; margin-top: 12px; background: #16a34a; color: white; border: none; padding: 10px 14px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px;">
            <span>🔄</span>
            <span>Check This Page Again</span>
          </button>
        </div>

        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.04);">
          <div style="font-weight: 700; font-size: 13px; color: #0f172a; margin-bottom: 8px;">
            RESII Account Status
          </div>
          ${isConnected ? `
            <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 6px; padding: 10px 12px; margin-bottom: 10px;">
              <div style="color: #16a34a; font-weight: 700; font-size: 12px; margin-bottom: 2px;">
                ✓ Connected to RESII
              </div>
              <div style="font-size: 12px; color: #0f172a; font-weight: 600;">
                ${this.escapeHtml(candidateName)}
              </div>
              <div style="font-size: 11px; color: #64748b;">
                ${this.escapeHtml(candidateEmail)}
              </div>
            </div>
          ` : `
            <button id="btn-quick-connect" style="width: 100%; background: #16a34a; color: white; border: none; padding: 10px 14px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer;">
              ⚡ Connect Account
            </button>
          `}
        </div>
      </div>
    `;

    this.shadow.querySelector('#sidebar-close-btn')?.addEventListener('click', () => {
      this.close();
    });
    this.shadow.querySelector('#btn-recheck-page')?.addEventListener('click', () => {
      window.location.reload();
    });
    this.shadow.querySelector('#btn-quick-connect')?.addEventListener('click', () => {
      chrome.runtime?.sendMessage?.({ type: 'PAIR_EXTENSION', payload: { quickPair: true } }, (res) => {
        if (res?.success) {
          this.cachedState = res.data;
          this.updateContent(doc);
        }
      });
    });
  }

  // STEP 1: TAILOR (For Job Posting / Description Pages)
  private renderTailorStep(): string {
    const activeResume = this.resumes.find((r) => r.id === this.selectedResumeId) || this.resumes[0];
    const resumeTitle = activeResume?.title || 'Primary Resume';
    const atsScore = activeResume?.ats_score || 88;

    return `
      <div style="padding: 16px; flex: 1; display: flex; flex-direction: column; justify-content: space-between;">
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; box-shadow: 0 4px 12px rgba(0, 0, 0, 0.05);">
          <div style="font-size: 11px; font-weight: 600; color: #64748b; margin-bottom: 8px;">
            Target Resume: <span style="color: #0f172a; font-weight: 700;">${this.escapeHtml(resumeTitle)}</span> &bull; ATS: <span style="color: #16a34a; font-weight: 700;">${atsScore}%</span>
          </div>
          <div style="font-size: 14px; font-weight: 700; color: #0f172a; margin-bottom: 6px;">
            ${this.escapeHtml(this.jobContext?.title || 'Job Application')}
          </div>
          <div style="font-size: 12px; color: #64748b; margin-bottom: 16px;">
            ${this.escapeHtml(this.jobContext?.company || 'Company')}
          </div>
          <button id="btn-tailor-next" style="width: 100%; background: #16a34a; color: white; border: none; border-radius: 8px; padding: 12px; font-size: 13px; font-weight: 700; cursor: pointer;">
            Proceed to Fill Application &rarr;
          </button>
        </div>
      </div>
    `;
  }

  private renderReviewStep(): string {
    return this.renderRezifiFillStep();
  }

  // STEP 4: SUBMIT
  private renderSubmitStep(): string {
    return `
      <div style="padding: 18px; flex: 1; display: flex; flex-direction: column; justify-content: space-between;">
        <div style="text-align: center; padding: 24px 0;">
          <div style="width: 52px; height: 52px; background: #ecfdf5; color: #16a34a; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 26px; margin: 0 auto 12px auto;">
            ✓
          </div>
          <div style="font-weight: 800; font-size: 18px; color: #0f172a; margin-bottom: 4px;">
            Application Populated!
          </div>
          <div style="color: #64748b; font-size: 12px; max-width: 300px; margin: 0 auto 20px auto;">
            All eligible fields have been entered with verified evidence. Review on the page and click Submit manually — the extension never submits applications.
          </div>
          <button id="btn-page-submit-trigger" style="width: 100%; background: #0f4c3a; color: #ffffff; border: none; border-radius: 8px; padding: 12px 16px; font-size: 13px; font-weight: 700; cursor: pointer; box-shadow: 0 2px 6px rgba(15, 76, 58, 0.25);">
            Highlight Submit Button &amp; Track Draft
          </button>
        </div>

        <div style="padding-top: 16px; border-top: 1px solid #e2e8f0;">
          <button id="btn-submit-done" style="width: 100%; background: #ffffff; color: #475569; border: 1px solid #cbd5e1; border-radius: 8px; padding: 10px; font-size: 12px; font-weight: 600; cursor: pointer;">
            Done
          </button>
        </div>
      </div>
    `;
  }

  private attachEventListeners(doc: Document) {
    if (!this.shadow) return;

    this.shadow.querySelector('#sidebar-close-btn')?.addEventListener('click', () => {
      this.close();
    });

    // Country pill click toggler
    this.shadow.querySelector('#country-pill-toggle')?.addEventListener('click', () => {
      const countries = ['India', 'United States', 'United Kingdom', 'Canada', 'Germany'];
      const nextIdx = (countries.indexOf(this.selectedCountry) + 1) % countries.length;
      this.selectedCountry = countries[nextIdx];
      this.updateContent(doc);
    });

    // Rezifi Fill Now button
    this.shadow.querySelector('#btn-rezifi-fill-now')?.addEventListener('click', () => {
      this.executeAutofill(doc, true);
    });

    // Stop during fill
    this.shadow.querySelector('#btn-cancel-fill')?.addEventListener('click', () => {
      this.fillState = 'completed';
      this.updateContent(doc);
    });

    // Change resume button
    this.shadow.querySelector('#btn-change-resume')?.addEventListener('click', () => {
      if (this.resumes.length > 1) {
        const currIdx = this.resumes.findIndex((r) => r.id === this.selectedResumeId);
        const nextResume = this.resumes[(currIdx + 1) % this.resumes.length];
        if (nextResume) {
          this.selectedResumeId = nextResume.id;
          this.updateContent(doc);
        }
      } else {
        alert('Active resume: ' + (this.resumes[0]?.title || 'Candidate_Resume.pdf'));
      }
    });

    // Download active resume button (top card or finished step)
    const dlHandler = () => {
      this.downloadResumeDirectly();
    };
    this.shadow.querySelector('#btn-dl-active-resume')?.addEventListener('click', dlHandler);
    this.shadow.querySelector('#btn-download-resume-pdf')?.addEventListener('click', dlHandler);

    // Wrong? feedback pill buttons
    this.shadow.querySelectorAll('.btn-wrong-feedback').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        const idx = parseInt((btn as HTMLElement).getAttribute('data-wrong-idx') || '0', 10);
        if (this.saidForYouList[idx]) {
          this.saidForYouList[idx].reportedWrong = !this.saidForYouList[idx].reportedWrong;
          this.updateContent(doc);
        }
      });
    });

    // Ask AI to draft unanswered custom/open questions
    this.shadow.querySelector('#btn-ai-draft-answers')?.addEventListener('click', async () => {
      const drafted = await this.draftMissingAnswersWithAi(doc);
      if (drafted > 0 && this.fillState === 'completed') {
        await this.executeAutofill(doc, false);
      } else {
        this.updateContent(doc);
      }
    });

    // Quick Connect button when unpaired -> open Account Settings to generate a 1-time pairing code
    this.shadow.querySelector('#btn-quick-connect-resii')?.addEventListener('click', () => {
      if (RESII_APP_DEFAULT) {
        window.open(`${RESII_APP_DEFAULT}/account`, '_blank');
      }
      const btn = this.shadow?.querySelector('#btn-quick-connect-resii') as HTMLButtonElement | null;
      if (btn) {
        btn.textContent = 'Paste code in popup';
      }
    });

    // Completed state footer buttons
    this.shadow.querySelector('#btn-finish-done')?.addEventListener('click', () => {
      this.close();
    });
    this.shadow.querySelector('#btn-finish-submit-step')?.addEventListener('click', () => {
      this.currentStep = 'submit';
      this.updateContent(doc);
    });

    // Submit step triggers
    this.shadow.querySelector('#btn-page-submit-trigger')?.addEventListener('click', () => {
      this.triggerPageSubmitAndTrack(doc);
    });
    this.shadow.querySelector('#btn-submit-done')?.addEventListener('click', () => {
      this.close();
    });

    // Tailor next button
    this.shadow.querySelector('#btn-tailor-next')?.addEventListener('click', () => {
      this.currentStep = 'fill';
      this.updateContent(doc);
    });
  }

  /**
   * Downloads resume artifact PDF directly into candidate's browser download folder.
   */
  private downloadResumeDirectly() {
    const resumeId = this.selectedResumeId || this.resumes[0]?.id;
    if (typeof chrome !== 'undefined' && chrome.runtime?.sendMessage && resumeId) {
      chrome.runtime.sendMessage({
        type: 'DOWNLOAD_RESUME',
        payload: { resumeId }
      }, (res) => {
        if (res?.success && res.data?.dataBase64) {
          const blob = this.base64ToBlob(res.data.dataBase64, 'application/pdf');
          const blobUrl = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = blobUrl;
          a.download = res.data.filename || 'Candidate_Resume.pdf';
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(blobUrl), 3000);
        } else {
          // Direct fallback to server export URL
          window.open(`${RESII_API_DEFAULT}/api/v3/resumes/${resumeId}/export/pdf`, '_blank');
        }
      });
    } else if (resumeId) {
      window.open(`${RESII_API_DEFAULT}/api/v3/resumes/${resumeId}/export/pdf`, '_blank');
    }
  }

  private base64ToBlob(base64: string, mimeType: string): Blob {
    const byteCharacters = atob(base64);
    const byteNumbers = new Array(byteCharacters.length);
    for (let i = 0; i < byteCharacters.length; i++) {
      byteNumbers[i] = byteCharacters.charCodeAt(i);
    }
    const byteArray = new Uint8Array(byteNumbers);
    return new Blob([byteArray], { type: mimeType });
  }

  private triggerPageSubmitAndTrack(doc: Document) {
    // Hard no-auto-submit guarantee: only highlight & scroll to the submit control for human review.
    safeHighlightSubmitTarget(doc);

    if (typeof chrome !== 'undefined' && chrome.runtime?.sendMessage) {
      chrome.runtime.sendMessage({
        type: 'TRACK_APPLICATION',
        payload: {
          title: this.jobContext?.title || 'Target Role',
          company: this.jobContext?.company || 'Target Employer',
          job_url: this.jobContext?.url || window.location.href,
          form_provider: this.jobContext?.adapterName || 'Generic',
          stage: 'draft',
          resume_id: this.selectedResumeId || undefined,
          notes: 'Autofilled & highlighted for human submission via RESII Extension.'
        }
      }, (res) => {
        this.hasTracked = true;
        this.trackedApplicationId = res?.data?.application_id || '';
        this.updateContent(doc);
      });
    } else if (this.onTrackCallback) {
      this.onTrackCallback('draft');
      this.hasTracked = true;
      this.updateContent(doc);
    }
  }

  private draftMissingAnswersWithAi(doc: Document): Promise<number> {
    const missingFields = this.currentFields.filter((f) => {
      if (f.proposedValue) return false;
      if (f.category === 'sensitive_demographic' || f.category === 'resume_file' || f.category === 'cover_letter') return false;
      const t = (f.type || '').toLowerCase();
      const lbl = (f.label || '').toLowerCase();
      // Never ask open-ended AI to fill currency dropdowns, native selects, or country/dial code boxes
      if (t === 'select' || t === 'select-one' || t === 'select-multiple') return false;
      if (/\b(salary|ctc|stipend|compensation|currency|inr|usd|country\s*code|dial\s*code|available\s*to\s*join|notice)\b/.test(lbl)) {
        return false;
      }
      return true;
    });
    if (missingFields.length === 0 || typeof chrome === 'undefined' || !chrome.runtime?.sendMessage) {
      return Promise.resolve(0);
    }

    const uniqueQuestions = Array.from(new Set(missingFields.map((f) => f.label)));

    this.aiDrafting = true;
    this.aiDraftNote = '';
    this.updateContent(doc);

    return new Promise((resolve) => {
      chrome.runtime.sendMessage(
        {
          type: 'GENERATE_ANSWERS',
          payload: {
            questions: uniqueQuestions,
            jobTitle: this.jobContext?.title || 'Role',
            company: this.jobContext?.company || 'Employer',
          },
        },
        (res) => {
          this.aiDrafting = false;
          const answers = res?.data?.answers || [];
          let filledByAi = 0;
          let needsConsent = false;
          for (const item of answers) {
            if (item?.provenance === 'ai_consent_required') needsConsent = true;
            if (!item?.requires_user_input && item?.answer) {
              const matches = this.currentFields.filter(
                (f) => !f.proposedValue && f.label === item.question
              );
              for (const match of matches) {
                match.proposedValue = item.answer;
                match.requiresUserInput = false;
                match.approved = true;
                match.confidence = item.confidence || 0.85;
                match.answeredByAi = String(item.provenance || '').startsWith('ai_grounded');
                match.provenance = item.provenance === 'learned_fact' ? 'candidate_fact' : 'ai_grounded';
                match.pillLabel = item.provenance === 'learned_fact' ? 'Saved Fact' : 'AI Smart Answer';
                filledByAi++;
              }
            }
          }
          if (needsConsent) {
            this.aiDraftNote = 'Enable AI Consent in Account Settings to generate AI answers for open-ended questions.';
          } else if (filledByAi > 0) {
            this.aiDraftNote = `Drafted ${filledByAi} answer(s) from your resume & saved facts.`;
          } else if (res?.error) {
            this.aiDraftNote = String(res.error);
          } else {
            this.aiDraftNote = 'No grounded answers available; type your answer on the form and RESII will save it as a Fact.';
          }
          resolve(filledByAi);
        }
      );
    });
  }

  /**
   * Executes animated form autofill with mascot, in-page progress pill,
   * live segmented tracker updates, and transition to "Said for you" completed summary.
   */
  private async executeAutofill(doc: Document, userTriggered: boolean) {
    if (userTriggered && this.cachedState?.isConnected) {
      const missingCount = this.currentFields.filter(
        (f) => !f.proposedValue && f.category !== 'sensitive_demographic' && f.category !== 'resume_file' && f.category !== 'cover_letter'
      ).length;
      if (missingCount > 0) {
        this.fillState = 'filling';
        this.fillCurrentIndex = 0;
        this.fillTotalCount = Math.max(1, this.currentFields.length);
        this.currentFillingLabel = 'Drafting AI answers from your resume & saved facts...';
        await this.draftMissingAnswersWithAi(doc);
      }
    }

    const eligibleFields = this.currentFields.filter(
      (f) => f.approved && !f.requiresUserInput && f.proposedValue
    );

    if (eligibleFields.length === 0) {
      this.fillState = 'idle';
      this.updateContent(doc);
      alert('No eligible form fields to autofill on this page.');
      return;
    }

    // Set sidepanel state to "filling"
    this.fillState = 'filling';
    this.fillCurrentIndex = 0;
    this.fillTotalCount = eligibleFields.length;
    this.currentFillingLabel = eligibleFields[0]?.label || 'Initializing...';
    this.saidForYouList = [];
    this.updateContent(doc);

    // Call animated sequential filler
    const result = await formFiller.fillApprovedFieldsAnimated(
      doc,
      eligibleFields,
      (current, total, field) => {
        this.fillCurrentIndex = current;
        this.fillTotalCount = total;
        if (field) {
          this.currentFillingLabel = field.label;
          this.saidForYouList.push({
            id: field.id,
            label: field.label,
            value: field.proposedValue,
            isAiAnswered: !!field.answeredByAi
          });
        }
        this.updateContent(doc);
      }
    );

    // Automatically attach candidate resume PDF to any detected file upload input (including hidden/outside-form ATS inputs like Keka)
    let uploadedResumeCount = 0;
    const directFileInputs = Array.from(doc.querySelectorAll<HTMLInputElement>('input[type="file"]')).filter((inp) => {
      const meta = `${inp.id || ''} ${inp.name || ''} ${inp.getAttribute('aria-label') || ''} ${inp.closest('label,div')?.textContent?.slice(0, 120) || ''}`.toLowerCase();
      return !/cover\s*letter/.test(meta);
    });
    const resumeFields = this.currentFields.filter(
      (f) => f.category === 'resume_file' || (f.type === 'file' && !/cover/i.test(f.label || ''))
    );
    const activeResumeId = this.selectedResumeId || this.resumes[0]?.id;
    if ((directFileInputs.length > 0 || resumeFields.length > 0) && activeResumeId && this.cachedState?.isConnected && typeof chrome !== 'undefined' && chrome.runtime?.sendMessage) {
      this.currentFillingLabel = 'Attaching your resume PDF...';
      this.updateContent(doc);
      try {
        const artifactRes = await new Promise<any>((resolve) => {
          chrome.runtime.sendMessage(
            { type: 'DOWNLOAD_RESUME', payload: { resumeId: activeResumeId } },
            (resp) => resolve(resp)
          );
        });
        if (artifactRes?.success && artifactRes.data?.dataBase64) {
          const fname = artifactRes.data.filename || 'Candidate_Resume.pdf';
          const mime = artifactRes.data.contentType || artifactRes.data.mimeType || 'application/pdf';
          if (directFileInputs.length > 0) {
            directFileInputs.forEach((inp, idx) => {
              const attached = formFiller.attachFileToElement(inp, artifactRes.data.dataBase64, fname, mime);
              if (attached.success) {
                uploadedResumeCount++;
                this.saidForYouList.push({
                  id: inp.id || `resume_file_${idx}`,
                  label: 'Resume',
                  value: attached.filename,
                  isAiAnswered: false,
                });
              }
            });
          } else {
            for (const rf of resumeFields) {
              const attached = formFiller.attachFileToInput(doc, rf.selector, artifactRes.data.dataBase64, fname, mime);
              if (attached.success) {
                uploadedResumeCount++;
                this.saidForYouList.push({
                  id: rf.id,
                  label: rf.label || 'Resume',
                  value: attached.filename,
                  isAiAnswered: false,
                });
              }
            }
          }
        } else {
          console.warn('[RESII] Resume artifact download returned empty:', artifactRes?.error);
        }
      } catch (err) {
        console.warn('[RESII] Automatic resume attach skipped:', err);
      }
    }

    // Completed state
    this.filledCount = result.filled + uploadedResumeCount;
    this.fillState = 'completed';
    this.updateContent(doc);
  }

  refreshContext(doc: Document, context: JobContext, fields: ClassifiedField[]) {
    this.jobContext = context;
    this.currentFields = fields;
    this.fillTotalCount = fields.filter((f) => f.approved && !f.requiresUserInput && f.proposedValue).length;
    if (this.container) {
      this.updateContent(doc);
    }
  }

  remove(doc: Document) {
    const existing = doc.getElementById('resii-review-overlay');
    if (existing) existing.remove();

    const existingTab = doc.getElementById('resii-floating-tab');
    if (existingTab) existingTab.remove();

    const existingAutofill = doc.getElementById('resii-floating-autofill');
    if (existingAutofill) existingAutofill.remove();

    this.container = null;
    this.shadow = null;
    this.floatingTab = null;
    this.floatingAutofillBtn = null;
  }

  private escapeHtml(str: string): string {
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
}

export const reviewOverlay = new ReviewOverlay();
