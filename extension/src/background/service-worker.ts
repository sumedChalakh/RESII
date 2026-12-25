import { apiClient } from './api-client';
import { ExtensionState, TrackApplicationPayload, TabStateRecord } from '../shared/types';
import { ExtensionMessage } from '../shared/messages';
import { RESII_STORAGE_CACHE_TTL_SECONDS } from '../shared/constants';

let currentState: ExtensionState = {
  isConnected: false,
  resumes: []
};

// In-memory TTL cache for drafted answers so repeat questions return instantly (30 min TTL)
const ANSWER_CACHE_TTL_MS = 30 * 60 * 1000;
const generatedAnswerCache = new Map<string, { expiresAt: number; item: any }>();

function normAnswerKey(q: string): string {
  return (q || '').toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 160);
}

function buildMinimalStorageCache(state: ExtensionState) {
  const nowMs = Date.now();
  const ttlMs = Math.max(60, RESII_STORAGE_CACHE_TTL_SECONDS) * 1000;
  return {
    user: state.user || null,
    profile: state.profile ? {
      name: state.profile.name,
      email: state.profile.email,
      phone: state.profile.phone,
      location: state.profile.location,
      website: state.profile.website,
    } : null,
    resumeMeta: (state.resumes || []).map((r) => ({
      id: r.id,
      title: r.title,
      ats_score: r.ats_score,
    })),
    cachedAt: nowMs,
    expiresAt: nowMs + ttlMs,
  };
}

// Initialize state from storage on startup (enforcing TTL and clearing legacy resume/facts keys)
let initPromise: Promise<void> | null = null;

function ensureInitialized(): Promise<void> {
  if (initPromise) return initPromise;
  initPromise = new Promise<void>((resolve) => {
    if (!chrome.storage?.local?.get) {
      resolve();
      return;
    }
    chrome.storage.local.get(['resii_token', 'resii_cache', 'resii_user'], async (data) => {
      try {
        const cacheValid = data?.resii_cache && typeof data.resii_cache.expiresAt === 'number' && data.resii_cache.expiresAt > Date.now();
        if (!cacheValid) {
          chrome.storage?.local?.remove(['resii_cache', 'resii_profile', 'resii_facts', 'resii_resumes', 'resii_user']);
        }
        if (data?.resii_token) {
          apiClient.setToken(data.resii_token);
          currentState = {
            isConnected: true,
            token: data.resii_token,
            user: cacheValid ? (data.resii_cache.user || data.resii_user) : undefined,
            profile: cacheValid ? data.resii_cache.profile : undefined,
            resumes: cacheValid ? (data.resii_cache.resumeMeta || []) : []
          };
          await syncCandidateData();
        } else {
          console.log('[RESII] Standby - awaiting explicit user pairing');
        }
      } finally {
        resolve();
      }
    });
  });
  return initPromise;
}

ensureInitialized();

chrome.runtime?.onStartup?.addListener(() => {
  ensureInitialized().then(() => {
    if (currentState.isConnected) {
      syncCandidateData();
    }
  });
});

// ============================================================================
// TAB-AWARE STATE REGISTRY & NAVIGATION LIFECYCLE
// ============================================================================

export function isSupportedJobUrl(url: string): boolean {
  if (!url) return false;
  try {
    const u = new URL(url);
    const host = u.hostname.toLowerCase();
    const path = u.pathname.toLowerCase();
    if (
      host.includes('greenhouse.io') ||
      host.includes('lever.co') ||
      host.includes('myworkdayjobs.com') ||
      host.includes('workday.com') ||
      host.includes('csod.com') ||
      host.includes('icims.com') ||
      host.includes('smartrecruiters.com') ||
      host.includes('ashbyhq.com') ||
      host.includes('bamboohr.com') ||
      host.includes('workable.com') ||
      host.includes('taleo.net') ||
      host.includes('successfactors') ||
      (host.includes('linkedin.com') && (path.includes('/jobs') || path.includes('/job/'))) ||
      host.includes('careers.google.com') ||
      (host.includes('google.com') && (path.includes('careers') || path.includes('/forms/'))) ||
      host.includes('forms.gle') ||
      host.includes('forms.office.com') ||
      host.includes('forms.microsoft.com') ||
      host === 'localhost' ||
      host === '127.0.0.1' ||
      url.startsWith('file:///') ||
      /(job|career|apply|application|requisition|candidate|recruiting|vacancy|opening)/i.test(url)
    ) {
      return true;
    }
  } catch {
    return false;
  }
  return false;
}

export const tabStateRegistry = new Map<number, TabStateRecord>();

// 1. Tab Activation (Switching between tabs)
chrome.tabs?.onActivated?.addListener(async (activeInfo) => {
  const { tabId } = activeInfo;
  try {
    const tab = await chrome.tabs.get(tabId);
    if (!tab?.url) return;
    const isSupported = isSupportedJobUrl(tab.url);
    const existing = tabStateRegistry.get(tabId);
    if (existing) {
      existing.lastUpdated = Date.now();
    }
    // Notify supported tab to restore its UI state
    if (isSupported && tab.id) {
      chrome.tabs.sendMessage(tab.id, { type: 'TAB_ACTIVATED', payload: { tabId } }).catch(() => {});
    }
  } catch (err) {
    // Tab may be closed or restricted chrome:// URL
  }
});

// 2. Tab Update / Navigation
chrome.tabs?.onUpdated?.addListener((tabId, changeInfo, tab) => {
  // Trigger when URL changes or navigation completes
  if (changeInfo.url || changeInfo.status === 'complete') {
    const currentUrl = changeInfo.url || tab?.url || '';
    if (!currentUrl) return;
    const isSupported = isSupportedJobUrl(currentUrl);
    const existing = tabStateRegistry.get(tabId);

    // If navigated to a new URL
    if (existing && existing.url !== currentUrl) {
      // Invalidate old scan session and tickets so old state cannot be reused
      if (existing.scanId) {
        activeScanLedger.delete(existing.scanId);
      }
      if (!isSupported) {
        // Navigated away from supported job page to unrelated site!
        tabStateRegistry.delete(tabId);
        chrome.tabs.sendMessage(tabId, { type: 'NAVIGATED_AWAY' }).catch(() => {});
      } else {
        // Navigated to another supported job page: update tab record
        tabStateRegistry.set(tabId, {
          tabId,
          url: currentUrl,
          origin: new URL(currentUrl).origin,
          isSupported: true,
          jobContext: null,
          scanId: null,
          lastUpdated: Date.now()
        });
        chrome.tabs.sendMessage(tabId, { type: 'PAGE_TRANSITION', payload: { url: currentUrl } }).catch(() => {});
      }
    } else if (!existing && isSupported) {
      try {
        tabStateRegistry.set(tabId, {
          tabId,
          url: currentUrl,
          origin: new URL(currentUrl).origin,
          isSupported: true,
          jobContext: null,
          scanId: null,
          lastUpdated: Date.now()
        });
      } catch (_) {}
    }
  }
});

// 3. Tab Closure (Clean up tab state and bound scan sessions)
chrome.tabs?.onRemoved?.addListener((tabId) => {
  const state = tabStateRegistry.get(tabId);
  if (state?.scanId) {
    activeScanLedger.delete(state.scanId);
  }
  tabStateRegistry.delete(tabId);

  // Invalidate any scan sessions and tickets associated with this tab
  for (const [scanId, session] of activeScanLedger.entries()) {
    if (session.tabId === tabId) {
      activeScanLedger.delete(scanId);
    }
  }
});

export async function registerOptionalHostContentScripts(origins: string[]): Promise<void> {
  if (!chrome.scripting?.registerContentScripts || !Array.isArray(origins) || origins.length === 0) {
    return;
  }
  const safeMatches = origins.filter((o) => typeof o === 'string' && o.startsWith('https://'));
  if (safeMatches.length === 0) return;

  const scriptId = 'resii-optional-ats-generic';
  try {
    const existing = await chrome.scripting.getRegisteredContentScripts?.({ ids: [scriptId] });
    if (existing && existing.length > 0) {
      const merged = Array.from(new Set([...(existing[0].matches || []), ...safeMatches]));
      await chrome.scripting.updateContentScripts([{
        id: scriptId,
        matches: merged,
        js: ['content/index.js'],
        runAt: 'document_idle',
      }]);
    } else {
      await chrome.scripting.registerContentScripts([{
        id: scriptId,
        matches: safeMatches,
        js: ['content/index.js'],
        runAt: 'document_idle',
      }]);
    }
  } catch (err) {
    console.warn('[RESII] Dynamic content script registration skipped:', err);
  }
}

chrome.permissions?.onAdded?.addListener((permissions: { origins?: string[] }) => {
  if (permissions?.origins?.length) {
    registerOptionalHostContentScripts(permissions.origins);
  }
});

// 4. Action button click with on-demand activeTab injection for custom/unsupported domains
chrome.action?.onClicked?.addListener((tab) => {
  if (!tab?.id) return;
  chrome.tabs.sendMessage(tab.id, { type: 'TOGGLE_SIDEBAR' }, (res) => {
    if (chrome.runtime?.lastError || !res) {
      // Content script may not be injected yet (e.g. custom domain via activeTab permission)
      if (chrome.scripting?.executeScript) {
        chrome.scripting.executeScript({
          target: { tabId: tab.id! },
          files: ['content/index.js']
        }).then(() => {
          setTimeout(() => {
            chrome.tabs.sendMessage(tab.id!, { type: 'TOGGLE_SIDEBAR' }).catch(() => {});
          }, 150);
        }).catch((err) => {
          console.log('[RESII] Action click target not responsive or restricted:', err);
        });
      }
    }
  });
});

async function syncCandidateData() {
  try {
    const data = await apiClient.getCandidateProfile();
    currentState.profile = data.profile;
    currentState.facts = data.facts;
    currentState.resumes = data.resumes;
    currentState.isConnected = true;

    chrome.storage?.local?.set({
      resii_cache: buildMinimalStorageCache(currentState),
    });

    notifyStateUpdate();
  } catch (err: any) {
    console.warn('[RESII ServiceWorker] Sync failed:', err);
    if (err?.status === 401 || err?.status === 403) {
      currentState = { isConnected: false, resumes: [] };
      apiClient.setToken('');
      chrome.storage?.local?.remove(['resii_token', 'resii_cache', 'resii_user']);
      notifyStateUpdate();
    }
  }
}

function notifyStateUpdate() {
  const safeState: ExtensionState = {
    isConnected: currentState.isConnected,
    user: currentState.user,
    profile: currentState.profile,
    facts: currentState.facts,
    resumes: currentState.resumes,
    selectedResumeId: currentState.selectedResumeId
  };
  chrome.runtime?.sendMessage?.({
    type: 'STATE_UPDATED',
    payload: safeState
  }).catch(() => {
    // Popup might be closed, ignore
  });
}

// Authoritative session ledger for content script scans & autofill authorization
interface AuthTicket {
  ticket: string;
  scanId: string;
  tabId?: number;
  frameId?: number;
  origin: string;
  allowedFieldIds: string[];
  approvedFields: Array<{ id: string; category: string; value: string }>;
  resumeId?: string;
  createdAt: number;
  expiresAt: number; // short-lived, 60 seconds TTL
  consumed: boolean;
}

interface ScanSession {
  scanId: string;
  tabId?: number;
  frameId?: number;
  origin: string;
  url: string;
  createdAt: number;
  expiresAt: number;
  tickets: Map<string, AuthTicket>;
}

export const activeScanLedger = new Map<string, ScanSession>();

function purgeStaleScanSessions() {
  const now = Date.now();
  for (const [scanId, session] of activeScanLedger.entries()) {
    if (session.expiresAt < now) {
      activeScanLedger.delete(scanId);
    } else {
      // Purge expired tickets within active session
      for (const [ticketId, ticket] of session.tickets.entries()) {
        if (ticket.expiresAt < now || ticket.consumed) {
          session.tickets.delete(ticketId);
        }
      }
    }
  }
}

export function resolveBrowserOrigin(sender: any): string | null {
  if (!sender) return null;

  // 1. If browser provided sender.origin, inspect it
  if (typeof sender.origin === 'string') {
    const orig = sender.origin.trim();
    if (orig === 'null' || orig === 'opaque' || orig.startsWith('data:') || orig === '') {
      return null; // Opaque origins fail closed
    }
    return orig;
  }

  // 2. If subframe (frameId > 0), sender.url is the subframe URL.
  // DO NOT use sender.tab.url as it represents the top-level frame.
  if (sender.frameId && sender.frameId > 0) {
    if (sender.url) {
      try {
        const u = new URL(sender.url);
        if (u.origin === 'null' || u.origin === 'opaque') return null;
        return u.origin;
      } catch {
        return null;
      }
    }
    return null; // Cannot reliably determine subframe origin
  }

  // 3. For main frame (frameId === 0 or undefined), use sender.url first, then sender.tab.url
  const sourceUrl = sender.url || sender.tab?.url;
  if (sourceUrl) {
    try {
      const u = new URL(sourceUrl);
      if (u.origin === 'null' || u.origin === 'opaque') return null;
      return u.origin;
    } catch {
      return null;
    }
  }

  return null;
}

// Handle messages from content script & popup
chrome.runtime?.onMessage?.addListener((message: ExtensionMessage, sender, sendResponse) => {
  // Validate message sender origin (reject unexpected external contexts)
  if (sender.id && chrome.runtime?.id && sender.id !== chrome.runtime.id) {
    sendResponse({ success: false, error: 'Unauthorized message sender' });
    return false;
  }

  (async () => {
    try {
      switch (message.type) {
        case 'INIT_SCAN_SESSION': {
          purgeStaleScanSessions();
          const origin = resolveBrowserOrigin(sender);
          if (!origin) {
            sendResponse({
              success: false,
              error: 'Security violation: Untrusted, missing, or opaque sender origin.'
            });
            break;
          }

          if (sender.tab?.id === undefined) {
            sendResponse({
              success: false,
              error: 'Security violation: Scan session must be initiated from a browser tab.'
            });
            break;
          }

          const scanId = `scan_${Date.now()}_${crypto.randomUUID()}`;
          const expiresAt = Date.now() + 15 * 60 * 1000; // 15 minutes TTL

          activeScanLedger.set(scanId, {
            scanId,
            tabId: sender.tab.id,
            frameId: sender.frameId ?? 0,
            origin,
            url: sender.url || sender.tab.url || '',
            createdAt: Date.now(),
            expiresAt,
            tickets: new Map<string, AuthTicket>()
          });

          // Link scanId to tab registry
          const tabRec = tabStateRegistry.get(sender.tab.id);
          if (tabRec) {
            tabRec.scanId = scanId;
            tabRec.lastUpdated = Date.now();
          }

          sendResponse({
            success: true,
            data: { scanId, expiresAt, origin }
          });
          break;
        }

        case 'AUTHORIZE_AUTOFILL': {
          purgeStaleScanSessions();
          const { scanId, fields, selectedResumeId } = message.payload;
          const session = activeScanLedger.get(scanId);

          if (!session) {
            sendResponse({
              success: false,
              error: 'Invalid, missing, or expired scan session. Rescan required.'
            });
            break;
          }

          // Validate sender origin strictly against browser metadata
          const senderOrigin = resolveBrowserOrigin(sender);
          if (!senderOrigin) {
            sendResponse({
              success: false,
              error: 'Security violation: Untrusted or opaque sender origin.'
            });
            break;
          }

          // Validate tab / context binding
          if (sender.tab?.id !== undefined && session.tabId !== undefined && sender.tab.id !== session.tabId) {
            sendResponse({
              success: false,
              error: 'Security violation: Scan session belongs to a different browser tab.'
            });
            break;
          }

          // Validate frame binding
          if (sender.frameId !== undefined && session.frameId !== undefined && sender.frameId !== session.frameId) {
            sendResponse({
              success: false,
              error: 'Security violation: Scan session belongs to a different frame.'
            });
            break;
          }

          // Validate origin binding
          if (session.origin !== senderOrigin) {
            sendResponse({
              success: false,
              error: 'Security violation: Origin mismatch between scan session and authorization request.'
            });
            break;
          }

          // Validate session expiration
          if (Date.now() > session.expiresAt) {
            activeScanLedger.delete(scanId);
            sendResponse({
              success: false,
              error: 'Scan session has expired. Please rescan the page.'
            });
            break;
          }

          // Validate resume ownership if specified
          if (selectedResumeId) {
            const hasResume = currentState.resumes.some((r) => r.id === selectedResumeId);
            if (!hasResume) {
              sendResponse({
                success: false,
                error: 'Unauthorized resume selection: Candidate does not own the requested resume.'
              });
              break;
            }
          }

          // Authorization filtering: Block sensitive demographic fields from automated autofill
          const allowedFieldIds: string[] = [];
          for (const f of fields) {
            if (f.category === 'sensitive_demographic') {
              console.warn(`[RESII Background] Blocked sensitive demographic field ${f.id} from automated authorization.`);
              continue;
            }
            allowedFieldIds.push(f.id);
          }

          // Issue cryptographically unpredictable single-use authorization ticket (60s TTL, 122 bits of UUID v4 entropy)
          const ticketId = `ticket_${Date.now()}_${crypto.randomUUID()}`;
          const authTicket: AuthTicket = {
            ticket: ticketId,
            scanId,
            tabId: session.tabId,
            frameId: session.frameId,
            origin: session.origin,
            allowedFieldIds,
            approvedFields: fields,
            resumeId: selectedResumeId,
            createdAt: Date.now(),
            expiresAt: Date.now() + 60 * 1000,
            consumed: false
          };

          session.tickets.set(ticketId, authTicket);

          sendResponse({
            success: true,
            data: {
              authorized: true,
              scanId,
              ticket: ticketId,
              allowedFieldIds,
              expiresAt: authTicket.expiresAt
            }
          });
          break;
        }

        case 'CONSUME_AUTOFILL_TICKET': {
          purgeStaleScanSessions();
          const { scanId, ticket: ticketId, fieldIds } = message.payload;
          const session = activeScanLedger.get(scanId);

          if (!session) {
            sendResponse({
              success: false,
              error: 'Security violation: Unknown or expired scan session.'
            });
            break;
          }

          const senderOrigin = resolveBrowserOrigin(sender);
          if (!senderOrigin || senderOrigin !== session.origin) {
            sendResponse({
              success: false,
              error: 'Security violation: Origin mismatch during ticket consumption.'
            });
            break;
          }

          if (sender.tab?.id !== undefined && session.tabId !== undefined && sender.tab.id !== session.tabId) {
            sendResponse({
              success: false,
              error: 'Security violation: Tab mismatch during ticket consumption.'
            });
            break;
          }

          if (sender.frameId !== undefined && session.frameId !== undefined && sender.frameId !== session.frameId) {
            sendResponse({
              success: false,
              error: 'Security violation: Frame mismatch during ticket consumption.'
            });
            break;
          }

          const ticket = session.tickets.get(ticketId);
          if (!ticket) {
            sendResponse({
              success: false,
              error: 'Security violation: Invalid or missing authorization ticket.'
            });
            break;
          }

          if (ticket.consumed) {
            sendResponse({
              success: false,
              error: 'Security violation: Authorization ticket has already been consumed (replay prevented).'
            });
            break;
          }

          if (Date.now() > ticket.expiresAt) {
            session.tickets.delete(ticketId);
            sendResponse({
              success: false,
              error: 'Security violation: Authorization ticket has expired.'
            });
            break;
          }

          // Validate that requested fields are subset of allowed fields
          const isSubset = fieldIds.every((id: string) => ticket.allowedFieldIds.includes(id));
          if (!isSubset) {
            sendResponse({
              success: false,
              error: 'Security violation: Attempted to fill fields outside the authorized set.'
            });
            break;
          }

          // Mark consumed immediately (single-use guarantee)
          ticket.consumed = true;

          sendResponse({
            success: true,
            data: { consumed: true, allowedFieldIds: ticket.allowedFieldIds }
          });
          break;
        }

        case 'DOWNLOAD_RESUME': {
          if (!currentState.isConnected || !currentState.token) {
            sendResponse({
              success: false,
              error: 'Extension is not connected to RESII. Please pair first.'
            });
            break;
          }

          const { resumeId, scanId, ticket: ticketId } = message.payload;
          if (!resumeId) {
            sendResponse({
              success: false,
              error: 'Security violation: Missing resumeId.'
            });
            break;
          }

          // Strict ticket authorization check
          if (scanId && ticketId) {
            const session = activeScanLedger.get(scanId);
            if (!session) {
              sendResponse({
                success: false,
                error: 'Security violation: Invalid or expired scan session for resume download.'
              });
              break;
            }

            const senderOrigin = resolveBrowserOrigin(sender);
            if (!senderOrigin || senderOrigin !== session.origin) {
              sendResponse({
                success: false,
                error: 'Security violation: Origin mismatch on resume download.'
              });
              break;
            }

            if (sender.tab?.id !== undefined && session.tabId !== undefined && sender.tab.id !== session.tabId) {
              sendResponse({
                success: false,
                error: 'Security violation: Tab mismatch on resume download.'
              });
              break;
            }

            const ticket = session.tickets.get(ticketId);
            if (!ticket) {
              sendResponse({
                success: false,
                error: 'Security violation: Invalid or missing authorization ticket for resume download.'
              });
              break;
            }

            if (Date.now() > ticket.expiresAt) {
              session.tickets.delete(ticketId);
              sendResponse({
                success: false,
                error: 'Security violation: Authorization ticket expired for resume download.'
              });
              break;
            }

            if (ticket.resumeId && ticket.resumeId !== resumeId) {
              sendResponse({
                success: false,
                error: 'Security violation: Ticket is not authorized for the requested resume ID.'
              });
              break;
            }
          }

          // Validate candidate resume ownership
          const isOwned = currentState.resumes.some((r) => r.id === resumeId);
          if (!isOwned) {
            sendResponse({
              success: false,
              error: 'Unauthorized: Requested resume does not belong to the authenticated candidate.'
            });
            break;
          }

          const artifact = await apiClient.downloadResumeArtifact(resumeId);
          sendResponse({
            success: true,
            data: artifact
          });
          break;
        }

        case 'GET_STATE': {
          await ensureInitialized();

chrome.runtime?.onStartup?.addListener(() => {
  ensureInitialized().then(() => {
    if (currentState.isConnected) {
      syncCandidateData();
    }
  });
});
          if (currentState.isConnected && !currentState.profile) {
            await syncCandidateData();
          }
          // SEC-6F-03: Redact sensitive API token before sending to content script/popup
          const safeState: ExtensionState = {
            isConnected: currentState.isConnected,
            user: currentState.user,
            profile: currentState.profile,
            facts: currentState.facts,
            resumes: currentState.resumes,
            selectedResumeId: currentState.selectedResumeId
          };
          sendResponse({ success: true, data: safeState });
          break;
        }

        case 'PAIR_EXTENSION': {
          const { pairingCode, email, password, quickPair } = message.payload || {};
          let result;
          if (pairingCode) {
            result = await apiClient.pairWithCode(pairingCode);
          } else if (email && password) {
            result = await apiClient.pairWithCredentials(email, password);
          } else {
            result = await apiClient.quickPair();
          }

          currentState.isConnected = true;
          currentState.token = result.token;
          currentState.user = result.user;

          chrome.storage?.local?.set({
            resii_token: result.token,
            resii_cache: buildMinimalStorageCache(currentState),
          });

          await syncCandidateData();

          // SEC-6F-03: Redact sensitive bearer token in message response
          const safeState: ExtensionState = {
            isConnected: true,
            user: currentState.user,
            profile: currentState.profile,
            facts: currentState.facts,
            resumes: currentState.resumes,
            selectedResumeId: currentState.selectedResumeId
          };
          sendResponse({ success: true, data: safeState });
          break;
        }

        case 'DISCONNECT_EXTENSION': {
          try {
            await apiClient.disconnect();
          } catch {
            // Ignore network errors
          }
          apiClient.setToken(null);
          currentState = { isConnected: false, resumes: [] };
          activeScanLedger.clear();
          generatedAnswerCache.clear();
          chrome.storage?.local?.clear();
          sendResponse({ success: true, data: currentState });
          notifyStateUpdate();
          break;
        }

        case 'GENERATE_ANSWERS': {
          const { questions, jobTitle, company } = message.payload;
          const jobSig = `${(jobTitle || '').trim().toLowerCase()}|${(company || '').trim().toLowerCase()}`;
          const now = Date.now();
          const cachedByIdx = new Map<number, any>();
          const missingQuestions: string[] = [];
          const missingIndices: number[] = [];

          (questions || []).forEach((q: string, idx: number) => {
            const k = `${jobSig}|${normAnswerKey(q)}`;
            const hit = generatedAnswerCache.get(k);
            if (hit && hit.expiresAt > now) {
              cachedByIdx.set(idx, { ...hit.item, question: q });
            } else {
              missingQuestions.push(q);
              missingIndices.push(idx);
            }
          });

          if (missingQuestions.length === 0) {
            sendResponse({
              success: true,
              data: {
                job_title: jobTitle,
                company,
                answers: (questions || []).map((_: string, i: number) => cachedByIdx.get(i)),
                cache_hit: true,
              },
            });
            break;
          }

          const answers = await apiClient.generateAnswers(jobTitle, company, missingQuestions);
          const freshList = answers?.answers || [];
          const mergedAnswers: any[] = new Array((questions || []).length);
          cachedByIdx.forEach((val, idx) => {
            mergedAnswers[idx] = val;
          });
          freshList.forEach((item: any, j: number) => {
            const origIdx = missingIndices[j];
            mergedAnswers[origIdx] = item;
            if (item && !item.requires_user_input && item.answer) {
              const k = `${jobSig}|${normAnswerKey(item.question || missingQuestions[j])}`;
              generatedAnswerCache.set(k, { expiresAt: Date.now() + ANSWER_CACHE_TTL_MS, item });
            }
          });

          sendResponse({
            success: true,
            data: { ...answers, answers: mergedAnswers },
          });
          break;
        }

        case 'SAVE_FACTS': {
          if (!currentState.isConnected) {
            sendResponse({ success: false, error: 'Extension not connected' });
            break;
          }
          const saved = await apiClient.saveFacts(message.payload);
          if (saved?.facts) {
            currentState.facts = saved.facts;
            generatedAnswerCache.clear();
            chrome.storage?.local?.set({
              resii_cache: buildMinimalStorageCache(currentState),
            });
            notifyStateUpdate();
          }
          sendResponse({ success: true, data: saved });
          break;
        }

        case 'TRACK_APPLICATION': {
          const result = await apiClient.trackApplication(message.payload);
          sendResponse({ success: true, data: result });
          break;
        }

        case 'TAILOR_RESUME': {
          if (!currentState.isConnected || !currentState.token) {
            sendResponse({ success: false, error: 'Extension not paired. Connect your RESII account first.' });
            break;
          }
          const { resumeId, jobDescription, jobTitle, companyName } = message.payload;
          const targetResumeId = resumeId || currentState.selectedResumeId || currentState.resumes[0]?.id || 'primary';
          const plan = await apiClient.tailorResume(
            targetResumeId,
            jobDescription,
            jobTitle || 'Target Role',
            companyName || 'Target Company'
          );
          sendResponse({ success: true, data: plan });
          break;
        }

        case 'MATCH_RESUME': {
          if (!currentState.isConnected || !currentState.token) {
            sendResponse({ success: false, error: 'Extension not paired. Connect your RESII account first.' });
            break;
          }
          const { resumeId, jobDescription } = message.payload;
          const targetResumeId = resumeId || currentState.selectedResumeId || currentState.resumes[0]?.id || 'primary';
          const report = await apiClient.matchResume(targetResumeId, jobDescription);
          sendResponse({ success: true, data: report });
          break;
        }

        case 'APPLY_TAILORING': {
          if (!currentState.isConnected || !currentState.token) {
            sendResponse({ success: false, error: 'Extension not paired. Connect your RESII account first.' });
            break;
          }
          const { reviewId, acceptedChanges } = message.payload;
          const applied = await apiClient.applyTailoring(reviewId, acceptedChanges);
          sendResponse({ success: true, data: applied });
          break;
        }

        case 'TAILOR_AND_ATTACH': {
          if (!currentState.isConnected || !currentState.token) {
            sendResponse({ success: false, error: 'Extension not paired. Connect your RESII account first.' });
            break;
          }
          const { resumeId, jobDescription, jobTitle, companyName, acceptedChanges, targetFormat } = message.payload;
          const targetResumeId = resumeId || currentState.selectedResumeId || currentState.resumes[0]?.id || 'primary';
          try {
            const attached = await apiClient.tailorAndAttachResume(
              targetResumeId,
              jobDescription,
              jobTitle || 'Target Role',
              companyName || 'Target Company',
              acceptedChanges,
              targetFormat || 'docx'
            );
            sendResponse({ success: true, data: attached });
          } catch (err: any) {
            sendResponse({ success: false, error: err.message || 'Tailoring failed' });
          }
          break;
        }

        case 'ROTATE_TOKEN': {
          if (!currentState.isConnected || !currentState.token) {
            sendResponse({ success: false, error: 'Extension not paired.' });
            break;
          }
          const rot = await apiClient.rotateToken();
          currentState.token = rot.token;
          chrome.storage?.local?.set({ resii_token: rot.token });
          sendResponse({ success: true, data: rot });
          break;
        }

        case 'REFRESH_PROFILE': {
          await syncCandidateData();
          sendResponse({
            success: true,
            data: {
              profile: currentState.profile,
              facts: currentState.facts,
              resumes: currentState.resumes
            }
          });
          break;
        }

        case 'REGISTER_TAB_CONTEXT': {
          if (sender.tab?.id !== undefined) {
            const origin = resolveBrowserOrigin(sender) || '';
            const currentUrl = sender.tab.url || sender.url || '';
            tabStateRegistry.set(sender.tab.id, {
              tabId: sender.tab.id,
              url: currentUrl,
              origin,
              isSupported: isSupportedJobUrl(currentUrl),
              jobContext: message.payload.context,
              scanId: null,
              lastUpdated: Date.now()
            });
          }
          sendResponse({ success: true });
          break;
        }

        case 'GET_TAB_STATE': {
          const targetTabId = message.payload?.tabId ?? sender.tab?.id;
          if (targetTabId !== undefined) {
            const tabState = tabStateRegistry.get(targetTabId);
            sendResponse({ success: true, data: tabState || null });
          } else {
            sendResponse({ success: false, error: 'No tabId available' });
          }
          break;
        }

        default:
          sendResponse({ success: false, error: 'Unknown message type' });
      }
    } catch (err: any) {
      sendResponse({ success: false, error: err.message || 'Operation failed' });
    }
  })();

  return true; // Keep message channel open for async response
});
