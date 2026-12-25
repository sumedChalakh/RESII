import { pageDetector } from './page-detector';
import { fieldClassifier } from './field-classifier';
import { evidenceMapper } from './evidence-mapper';
import { reviewOverlay } from './review-overlay';
import { formFiller } from './form-filler';
import { ExtensionMessage } from '../shared/messages';
import { ExtensionState, JobContext } from '../shared/types';

console.log('[RESII Assistant] Content Script Loaded on:', window.location.href);

let cachedState: ExtensionState | null = null;
let currentJobContext: JobContext | null = null;
let lastRawFieldCount: number = 0;
let latestMappedFields: ReturnType<typeof evidenceMapper.mapCandidateEvidence> = [];
const observedFactForms = new WeakSet<HTMLElement>();
const pendingLearnedFacts = new Map<string, { question: string; answer: string }>();
const pendingStructuredFacts: Record<string, string> = {};
let learnFlushTimer: any = null;

function flushLearnedFacts() {
  if (learnFlushTimer) {
    clearTimeout(learnFlushTimer);
    learnFlushTimer = null;
  }
  const hasStructured = Object.keys(pendingStructuredFacts).length > 0;
  if ((pendingLearnedFacts.size === 0 && !hasStructured) || !cachedState?.isConnected) return;
  if (typeof chrome === 'undefined' || !chrome.runtime?.sendMessage) return;

  const qa_pairs = Array.from(pendingLearnedFacts.values());
  const facts = { ...pendingStructuredFacts };
  pendingLearnedFacts.clear();
  for (const k of Object.keys(pendingStructuredFacts)) {
    delete pendingStructuredFacts[k];
  }
  chrome.runtime.sendMessage({ type: 'SAVE_FACTS', payload: { qa_pairs, facts } }).catch?.(() => {});
}

function attachLearnedFactsListener(form: HTMLElement) {
  if (observedFactForms.has(form)) return;
  observedFactForms.add(form);

  const captureFieldFact = (evt: Event) => {
    if (!evt.isTrusted) return;
    const target = evt.target as HTMLElement | null;
    if (!target || !cachedState?.isConnected) return;
    const tag = (target.tagName || '').toLowerCase();
    if (!['input', 'textarea', 'select'].includes(tag)) return;
    const typeAttr = (target.getAttribute('type') || (target as any).type || '').toLowerCase();
    if (['password', 'hidden', 'file', 'submit', 'button', 'reset', 'image'].includes(typeAttr)) return;

    const val = ((target as HTMLInputElement).value || '').trim();
    if (!val || val.length > 2000) return;

    const elId = target.id || '';
    const elName = target.getAttribute('name') || '';
    const resiiId = target.getAttribute('data-resii-id') || '';
    const matched = latestMappedFields.find(
      (f) =>
        (resiiId && f.selector === `[data-resii-id="${resiiId}"]`) ||
        (elId && f.elementId === elId) ||
        (elName && f.name === elName)
    );
    if (matched?.category === 'sensitive_demographic') return;

    const rawLabel = (
      matched?.label ||
      fieldClassifier.extractLabel(target) ||
      target.getAttribute('placeholder') ||
      elName ||
      elId
    ).trim();
    const lowerLabel = rawLabel.toLowerCase();
    if (!rawLabel || rawLabel.startsWith('Field ') || lowerLabel === 'your answer' || lowerLabel === 'answer') {
      return;
    }

    pendingLearnedFacts.set(lowerLabel, { question: rawLabel, answer: val });
    // Promote reusable link facts immediately so ALL future forms match regardless of label wording
    if (matched?.category === 'linkedin_url' || lowerLabel.includes('linkedin')) {
      pendingStructuredFacts.linkedin_url = val;
      if (cachedState?.facts) cachedState.facts.linkedin_url = val;
    } else if (matched?.category === 'github_url' || lowerLabel.includes('github')) {
      pendingStructuredFacts.github_url = val;
      if (cachedState?.facts) cachedState.facts.github_url = val;
    } else if (
      matched?.category === 'portfolio_url' ||
      matched?.category === 'website_url' ||
      lowerLabel.includes('portfolio')
    ) {
      pendingStructuredFacts.portfolio_url = val;
      if (cachedState?.facts) cachedState.facts.portfolio_url = val;
    }
    if (learnFlushTimer) clearTimeout(learnFlushTimer);
    learnFlushTimer = setTimeout(flushLearnedFacts, 500);
  };

  form.addEventListener('change', captureFieldFact, true);
  form.addEventListener('blur', captureFieldFact, true);
  form.addEventListener('submit', () => flushLearnedFacts(), true);
  window.addEventListener('pagehide', () => flushLearnedFacts());
}

function extractRawFields(adapter: ReturnType<typeof pageDetector.detectAdapter>) {
  if (!adapter) return [];
  const form = adapter.findForm(document) || document.body;
  let rawFields = fieldClassifier.classifyForm(form, adapter);
  if (rawFields.length === 0 && form !== document.body && document.body) {
    rawFields = fieldClassifier.classifyForm(document.body, adapter);
  }
  return rawFields;
}

function initializePageAssistant(forceOpen: boolean = false) {
  try {
    const { adapter, context, isActiveSession } = pageDetector.detectJobContext(window.location.href, document);
    currentJobContext = context;

    if (!isActiveSession && !forceOpen) {
      // Inactive session on non-job page: do not clutter or mount unprompted
      reviewOverlay.remove(document);
      return;
    }

    if (isActiveSession && adapter && context) {
      // Register tab-specific job context with background service worker
      if (typeof chrome !== 'undefined' && chrome.runtime?.sendMessage) {
        chrome.runtime.sendMessage({
          type: 'REGISTER_TAB_CONTEXT',
          payload: { context }
        }).catch(() => {});
      }

      const rawFields = extractRawFields(adapter);
      lastRawFieldCount = rawFields.length;

      const candidateProfile = cachedState?.profile || {
        name: cachedState?.user?.name || '',
        email: cachedState?.user?.email || '',
        phone: '',
        title: '',
        location: '',
        bio: '',
        website: ''
      };

      const candidateFacts = cachedState?.facts || {};

      const mappedFields = evidenceMapper.mapCandidateEvidence(
        rawFields,
        candidateProfile,
        candidateFacts,
        cachedState?.resumes || []
      );
      latestMappedFields = mappedFields;
      const targetForm = adapter.findForm(document) || document.body;
      if (targetForm) {
        attachLearnedFactsListener(targetForm);
      }

      const scanId = `resii_${Date.now()}`;

      reviewOverlay.render(
        document,
        context,
        mappedFields,
        cachedState?.resumes || [],
        scanId,
        cachedState,
        (stage: 'draft' | 'applied') => {
          chrome.runtime?.sendMessage?.({
            type: 'TRACK_APPLICATION',
            payload: {
              title: context.title,
              company: context.company,
              job_url: context.url,
              form_provider: context.adapterName,
              stage,
              notes: stage === 'applied'
                ? 'Manually submitted by candidate via RESII Extension.'
                : 'Autofilled and saved as draft in RESII.'
            }
          });
        },
        forceOpen // If forceOpen is false, remains collapsed as subtle cyan tab
      );
    } else if (forceOpen) {
      // User explicitly clicked RESII extension icon on an inactive page (e.g. ChatGPT)
      reviewOverlay.renderInactive(
        document,
        window.location.href,
        cachedState
      );
    }
  } catch (err) {
    console.warn('[RESII Assistant] Initialization note:', err);
  }
}

// 1. Initial State Fetch
if (typeof chrome !== 'undefined' && chrome.runtime?.sendMessage) {
  chrome.runtime.sendMessage({ type: 'GET_STATE' }, (response) => {
    if (response?.success && response.data) {
      cachedState = response.data;
    }
    // Check if on a legitimate job page; mounts subtle launcher tab only if active job detected
    initializePageAssistant(false);
  });
}

// 2. Message Listener (Single Unified Interface)
if (typeof chrome !== 'undefined' && chrome.runtime?.onMessage) {
  chrome.runtime.onMessage.addListener((message: ExtensionMessage, sender, sendResponse) => {
    (async () => {
      try {
        switch (message.type) {
          case 'TOGGLE_SIDEBAR': {
            if (reviewOverlay.isMountedAndOpen()) {
              reviewOverlay.close();
            } else {
              if (!cachedState || !cachedState.isConnected) {
                await new Promise<void>((resolve) => {
                  chrome.runtime.sendMessage({ type: 'GET_STATE' }, (response) => {
                    if (response?.success && response.data) {
                      cachedState = response.data;
                    }
                    resolve();
                  });
                });
              }
              // Open sidebar; handles both active job pages and inactive general pages gracefully
              initializePageAssistant(true);
            }
            sendResponse({ success: true });
            break;
          }

          case 'STATE_UPDATED': {
            const wasConnected = Boolean(cachedState?.isConnected);
            cachedState = message.payload;
            reviewOverlay.updateAccountState(cachedState);
            if (currentJobContext && wasConnected !== Boolean(cachedState?.isConnected)) {
              initializePageAssistant(reviewOverlay.isMountedAndOpen());
            }
            sendResponse({ success: true });
            break;
          }

          case 'DETECT_PAGE': {
            const { context, isActiveSession } = pageDetector.detectJobContext(window.location.href, document);
            sendResponse({ success: true, data: context, isActiveSession });
            break;
          }

          case 'SCAN_AND_CLASSIFY': {
            if (!cachedState || !cachedState.isConnected) {
              await new Promise<void>((resolve) => {
                chrome.runtime.sendMessage({ type: 'GET_STATE' }, (response) => {
                  if (response?.success && response.data) {
                    cachedState = response.data;
                  }
                  resolve();
                });
              });
            }
            const { adapter, context } = pageDetector.detectJobContext(window.location.href, document);
            if (!adapter || !context) {
              sendResponse({ success: false, error: 'No job application form detected on this page.' });
              return;
            }
            const rawFields = extractRawFields(adapter);
            lastRawFieldCount = rawFields.length;

            const mappedFields = evidenceMapper.mapCandidateEvidence(
              rawFields,
              cachedState?.profile,
              cachedState?.facts,
              cachedState?.resumes
            );

            // Open sidebar on review/fill
            initializePageAssistant(true);
            sendResponse({ success: true, data: { context, fields: mappedFields } });
            break;
          }

          case 'APPLY_AUTOFILL': {
            const result = formFiller.fillApprovedFields(document, message.payload.fields);
            sendResponse({ success: true, data: result });
            break;
          }

          case 'TAB_ACTIVATED': {
            // When returning to this tab, check if it's a supported job page and restore overlay if needed
            const { isActiveSession } = pageDetector.detectJobContext(window.location.href, document);
            if (isActiveSession && !reviewOverlay.isMountedAndOpen()) {
              initializePageAssistant(false);
            }
            sendResponse({ success: true });
            break;
          }

          case 'NAVIGATED_AWAY': {
            // Navigated away to an unrelated site
            reviewOverlay.remove(document);
            currentJobContext = null;
            sendResponse({ success: true });
            break;
          }

          case 'PAGE_TRANSITION': {
            // Re-detect on navigation to another supported job URL
            initializePageAssistant(reviewOverlay.isMountedAndOpen());
            sendResponse({ success: true });
            break;
          }

          default:
            sendResponse({ success: false, error: 'Unknown message type' });
        }
      } catch (err: any) {
        sendResponse({ success: false, error: err?.message || 'Error processing content message' });
      }
    })();
    return true; // Keep channel open for async response
  });
}

// 3. Client-Side SPA Navigation & DOM Mutation Observation
let lastObservedUrl = typeof window !== 'undefined' ? window.location.href : '';
let mutationTimeout: any = null;

function setupSpaNavigationObserver() {
  if (typeof window === 'undefined') return;

  // Intercept history.pushState & replaceState
  try {
    const originalPushState = window.history.pushState;
    const originalReplaceState = window.history.replaceState;

    window.history.pushState = function (...args) {
      originalPushState.apply(this, args);
      handleUrlOrDomTransition();
    };

    window.history.replaceState = function (...args) {
      originalReplaceState.apply(this, args);
      handleUrlOrDomTransition();
    };

    window.addEventListener('popstate', handleUrlOrDomTransition);
    window.addEventListener('hashchange', handleUrlOrDomTransition);
  } catch (_) {}

  // Debounced DOM mutation observer for dynamic application forms
  try {
    if (typeof MutationObserver !== 'undefined' && document.body) {
      const observer = new MutationObserver(() => {
        if (mutationTimeout) clearTimeout(mutationTimeout);
        mutationTimeout = setTimeout(() => {
          const currentUrl = window.location.href;
          if (currentUrl !== lastObservedUrl) {
            handleUrlOrDomTransition();
          } else if (currentJobContext && (!currentJobContext.formDetected || lastRawFieldCount === 0)) {
            // Check if an application form or its fields have dynamically appeared (e.g. Angular/React SPA render)
            const { adapter, context } = pageDetector.detectJobContext(currentUrl, document);
            if (context && context.formDetected) {
              const fieldsNow = extractRawFields(adapter);
              if (!currentJobContext.formDetected || fieldsNow.length > 0) {
                handleUrlOrDomTransition();
              }
            }
          }
        }, 700);
      });

      observer.observe(document.body, {
        childList: true,
        subtree: true
      });
    }
  } catch (_) {}

  // Page visibility change
  try {
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') {
        const { isActiveSession } = pageDetector.detectJobContext(window.location.href, document);
        if (isActiveSession) {
          if (typeof chrome !== 'undefined' && chrome.runtime?.sendMessage) {
            chrome.runtime.sendMessage({ type: 'GET_STATE' }, (response) => {
              if (response?.success && response.data) {
                cachedState = response.data;
              }
            });
          }
        } else {
          reviewOverlay.remove(document);
        }
      }
    });
  } catch (_) {}
}

function handleUrlOrDomTransition() {
  const currentUrl = window.location.href;
  lastObservedUrl = currentUrl;
  const isCurrentlyOpen = reviewOverlay.isMountedAndOpen();
  initializePageAssistant(isCurrentlyOpen);
}

setupSpaNavigationObserver();
