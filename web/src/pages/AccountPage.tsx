import React, { useState, useEffect } from 'react';
import { useSelector, useDispatch } from 'react-redux';
import { RootState, AppDispatch } from '../store';
import { fetchSession, setUser } from '../store/authSlice';
import { addXp } from '../store/seasonSlice';
import { copy } from '../i18n/en';
import { User, Chrome, HardDrive, Download, Trash2, CheckCircle2, Save, Mail, Bell, Cpu, AlertCircle, RefreshCw, Sliders, ShieldCheck, KeyRound, Laptop } from 'lucide-react';

export const AccountPage: React.FC = () => {
  const dispatch = useDispatch<AppDispatch>();
  const { user } = useSelector((state: RootState) => state.auth);

  const [name, setName] = useState(user?.name || 'Alex Rivera');
  const [title, setTitle] = useState('Senior Full-Stack Engineer');
  const [location, setLocation] = useState('San Francisco, CA');
  const [bio, setBio] = useState('Specializing in high-throughput distributed architectures, React 18, and Vite.');
  const [driveConnected, setDriveConnected] = useState(true);
  const [googleEmail, setGoogleEmail] = useState<string | null>('alex.rivera.work@gmail.com');
  const [emailAlerts, setEmailAlerts] = useState(true);
  const [weeklyDigest, setWeeklyDigest] = useState(true);

  // AI Provider State
  const [aiProvider, setAiProvider] = useState('mock');
  const [aiModel, setAiModel] = useState('mock-grounded-v1');
  const [aiBaseUrl, setAiBaseUrl] = useState('');
  const [aiApiKey, setAiApiKey] = useState('');
  const [aiTesting, setAiTesting] = useState(false);
  const [aiTestResult, setAiTestResult] = useState<{ status: string; message: string; latency_ms?: number } | null>(null);
  const [aiSaving, setAiSaving] = useState(false);
  const [aiSavedSuccess, setAiSavedSuccess] = useState(false);

  const [saving, setSaving] = useState(false);
  const [savedSuccess, setSavedSuccess] = useState(false);

  // Lifecycle & Privacy States
  const [verifyMsg, setVerifyMsg] = useState<string | null>(null);
  const [verifySending, setVerifySending] = useState(false);
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmNewPassword, setConfirmNewPassword] = useState('');
  const [pwMessage, setPwMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [pwSaving, setPwSaving] = useState(false);

  const [sessions, setSessions] = useState<Array<{ id: string; device_label: string; masked_ip: string; created_at: number; last_active: number; is_current: boolean }>>([]);
  const [sessionsMsg, setSessionsMsg] = useState<string | null>(null);

  const [aiConsent, setAiConsent] = useState<{ consented: boolean; ai_consent_at?: string | null; required_version?: string; disclosure?: any; recent_usage_logs?: any[] } | null>(null);
  const [consentSaving, setConsentSaving] = useState(false);

  const [deletePhraseExpected, setDeletePhraseExpected] = useState('');
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deletePhraseInput, setDeletePhraseInput] = useState('');
  const [deletePasswordInput, setDeletePasswordInput] = useState('');
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [extDevices, setExtDevices] = useState<any[]>([]);
  const [pairingCode, setPairingCode] = useState<string | null>(null);
  const [pairingLoading, setPairingLoading] = useState(false);
  const [pairingError, setPairingError] = useState<string | null>(null);

  const loadExtDevices = () => {
    fetch('/api/v3/extension/devices', { credentials: 'include' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.devices)) setExtDevices(data.devices);
      })
      .catch(() => {});
  };

  const loadSessions = () => {
    fetch('/api/auth/sessions', { credentials: 'include' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.sessions)) setSessions(data.sessions);
      })
      .catch(() => {});
  };

  const loadAiConsent = () => {
    fetch('/api/account/ai-consent', { credentials: 'include' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data) setAiConsent(data);
      })
      .catch(() => {});
  };

  useEffect(() => {
    fetch('/api/account/profile')
      .then((res) => res.json())
      .then((data) => {
        if (data.name) setName(data.name);
        if (data.title) setTitle(data.title);
        if (data.location) setLocation(data.location);
        if (data.bio) setBio(data.bio);
      })
      .catch(console.error);

    fetch('/api/account/preferences')
      .then((res) => res.json())
      .then((data) => {
        if (data.email_job_alerts !== undefined) setEmailAlerts(data.email_job_alerts);
        if (data.email_weekly_digest !== undefined) setWeeklyDigest(data.email_weekly_digest);
      })
      .catch(console.error);

    fetch('/api/account/google-drive/status')
      .then((res) => res.json())
      .then((data) => {
        setDriveConnected(data.connected);
        setGoogleEmail(data.email);
      })
      .catch(console.error);

    // Fetch AI Provider Configuration
    fetch('/api/v3/tailor/providers/config')
      .then((res) => res.json())
      .then((data) => {
        if (data.provider) setAiProvider(data.provider);
        if (data.model) setAiModel(data.model);
        if (data.base_url) setAiBaseUrl(data.base_url);
      })
      .catch(console.error);

    loadSessions();
    loadAiConsent();
    loadExtDevices();
    fetch('/api/config/public')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data?.privacy?.delete_confirmation_phrase) {
          setDeletePhraseExpected(data.privacy.delete_confirmation_phrase);
        }
      })
      .catch(() => {});
  }, []);

  const handleResendVerification = async () => {
    setVerifySending(true);
    setVerifyMsg(null);
    try {
      const res = await fetch('/api/auth/email-verification/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({}),
      });
      const data = await res.json().catch(() => ({}));
      setVerifyMsg(data.message || copy.auth.verificationResent);
    } finally {
      setVerifySending(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwMessage(null);
    if (newPassword !== confirmNewPassword) {
      setPwMessage({ ok: false, text: copy.auth.passwordsDoNotMatch });
      return;
    }
    setPwSaving(true);
    try {
      const res = await fetch('/api/auth/change-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Password change failed');
      setCurrentPassword('');
      setNewPassword('');
      setConfirmNewPassword('');
      setPwMessage({ ok: true, text: data.message || 'Password updated.' });
      loadSessions();
    } catch (err: any) {
      setPwMessage({ ok: false, text: err.message || 'Password change failed' });
    } finally {
      setPwSaving(false);
    }
  };

  const handleRevokeSession = async (sessionId: string) => {
    const res = await fetch(`/api/auth/sessions/${sessionId}`, { method: 'DELETE', credentials: 'include' });
    if (res.ok) {
      const data = await res.json().catch(() => ({}));
      if (data.was_current) {
        dispatch(setUser(null));
      } else {
        loadSessions();
      }
    }
  };

  const handleRevokeExtDevice = async (deviceId: string) => {
    const res = await fetch(`/api/v3/extension/devices/${deviceId}`, { method: 'DELETE', credentials: 'include' });
    if (res.ok) {
      loadExtDevices();
    }
  };

  const handleConfirmPairExtension = async () => {
    setPairingLoading(true);
    setPairingError(null);
    try {
      const res = await fetch('/api/v3/extension/pairing-code', {
        method: 'POST',
        credentials: 'include',
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setPairingError(data?.detail || 'Could not generate pairing code.');
        return;
      }
      setPairingCode(data.pairing_code || null);
    } catch {
      setPairingError('Network error generating pairing code.');
    } finally {
      setPairingLoading(false);
    }
  };

  const handleRevokeOtherSessions = async () => {
    const res = await fetch('/api/auth/sessions/revoke-others', { method: 'POST', credentials: 'include' });
    if (res.ok) {
      const data = await res.json().catch(() => ({}));
      setSessionsMsg(`Revoked ${data.revoked_count ?? 0} other session(s).`);
      loadSessions();
    }
  };

  const handleToggleAiConsent = async (consented: boolean) => {
    setConsentSaving(true);
    try {
      const res = await fetch('/api/account/ai-consent', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ consented }),
      });
      if (res.ok) {
        loadAiConsent();
        dispatch(fetchSession());
      }
    } finally {
      setConsentSaving(false);
    }
  };

  const handleExportData = async () => {
    setExporting(true);
    try {
      const res = await fetch('/api/account/export', { credentials: 'include' });
      if (!res.ok) return;
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'rezifi-data-export.zip';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      setExporting(false);
    }
  };

  const handleDeleteAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    setDeleting(true);
    setDeleteError(null);
    try {
      const res = await fetch('/api/account/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          confirmation_phrase: deletePhraseInput,
          password: deletePasswordInput || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Deletion failed');
      dispatch(setUser(null));
      window.location.href = '/login';
    } catch (err: any) {
      setDeleteError(err.message || 'Account deletion failed');
    } finally {
      setDeleting(false);
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await fetch('/api/account/profile', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, title, location, bio })
      });

      await fetch('/api/account/preferences', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email_job_alerts: emailAlerts, email_weekly_digest: weeklyDigest })
      });

      setSavedSuccess(true);
      dispatch(addXp({ amount: 15, reason: 'Updated Profile Information' }));
      setTimeout(() => setSavedSuccess(false), 2500);
    } catch (e) {
      console.error(e);
    } finally {
      setSaving(false);
    }
  };

  const handleToggleDrive = async () => {
    try {
      if (driveConnected) {
        await fetch('/api/account/google-drive/disconnect', { method: 'POST' });
        setDriveConnected(false);
        setGoogleEmail(null);
      } else {
        const res = await fetch('/api/account/google-drive/connect', { method: 'POST' });
        const data = await res.json();
        setDriveConnected(true);
        setGoogleEmail(data.email);
        dispatch(addXp({ amount: 30, reason: 'Connected Google Drive Sync' }));
      }
    } catch (e) {
      console.error(e);
    }
  };

  const handleSaveAiConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    setAiSaving(true);
    try {
      await fetch('/api/v3/tailor/providers/config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider: aiProvider,
          model: aiModel,
          base_url: aiBaseUrl || undefined,
          api_key: aiApiKey || undefined
        })
      });
      setAiSavedSuccess(true);
      setTimeout(() => setAiSavedSuccess(false), 2500);
    } catch (e) {
      console.error(e);
    } finally {
      setAiSaving(false);
    }
  };

  const handleTestAiProvider = async () => {
    setAiTesting(true);
    setAiTestResult(null);
    try {
      const res = await fetch('/api/v3/tailor/providers/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider: aiProvider,
          model: aiModel,
          base_url: aiBaseUrl || undefined,
          api_key: aiApiKey || undefined
        })
      });
      const data = await res.json();
      setAiTestResult({
        status: data.status,
        message: data.message || `Connected to ${data.provider} (${data.model})`,
        latency_ms: data.latency_ms
      });
    } catch (e: any) {
      setAiTestResult({
        status: 'error',
        message: e?.message || 'Connection test failed'
      });
    } finally {
      setAiTesting(false);
    }
  };

  return (
    <div style={{ maxWidth: 840, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 28 }}>
      <div>
        <h1 style={{ fontSize: 26, fontWeight: 700, margin: '0 0 6px' }}>Account & Integrations</h1>
        <p style={{ margin: 0, fontSize: 14, color: 'var(--color-muted)' }}>
          Manage your career profile, Google Cloud storage connections, and job notification channels.
        </p>
      </div>

      {/* Profile Form */}
      <div style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        padding: 24,
        display: 'flex',
        flexDirection: 'column',
        gap: 18,
        boxShadow: 'var(--shadow-sm)'
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <User size={18} color="var(--color-primary)" />
          <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>Candidate Profile Details</h2>
        </div>

        <form onSubmit={handleSaveProfile} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
            <div>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Full Name</label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                style={{ width: '100%', padding: '8px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', color: 'var(--color-text)', boxSizing: 'border-box' }}
              />
            </div>
            <div>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Sign-in Email (Read-only)</label>
              <input
                type="email"
                disabled
                value={user?.email || ''}
                style={{ width: '100%', padding: '8px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', color: 'var(--color-muted)', boxSizing: 'border-box' }}
              />
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
            <div>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Target Professional Title</label>
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                style={{ width: '100%', padding: '8px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', color: 'var(--color-text)', boxSizing: 'border-box' }}
              />
            </div>
            <div>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Location</label>
              <input
                type="text"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
                style={{ width: '100%', padding: '8px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', color: 'var(--color-text)', boxSizing: 'border-box' }}
              />
            </div>
          </div>

          <div>
            <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Executive Bio / Summary</label>
            <textarea
              rows={3}
              value={bio}
              onChange={(e) => setBio(e.target.value)}
              style={{ width: '100%', padding: '8px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', color: 'var(--color-text)', boxSizing: 'border-box', fontFamily: 'inherit', fontSize: 13 }}
            />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <button
              type="submit"
              disabled={saving}
              style={{
                alignSelf: 'flex-start',
                background: 'var(--color-primary)',
                color: '#fff',
                border: 'none',
                borderRadius: 'var(--radius-md)',
                padding: '9px 18px',
                fontSize: 13,
                fontWeight: 600,
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: 6
              }}
            >
              <Save size={14} />
              <span>{saving ? 'Saving…' : 'Save Profile'}</span>
            </button>

            {savedSuccess && (
              <span style={{ fontSize: 13, color: 'var(--color-success)', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4 }}>
                <CheckCircle2 size={16} /> Saved!
              </span>
            )}
          </div>
        </form>
      </div>

      {/* Connected Cloud Integrations */}
      <div style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        padding: 24,
        display: 'flex',
        flexDirection: 'column',
        gap: 16,
        boxShadow: 'var(--shadow-sm)'
      }}>
        <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>Connected Integrations & Cloud Sync</h2>

        {/* Google Drive */}
        <div style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: 16,
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-md)',
          background: 'var(--color-surface-elevated)'
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <HardDrive size={22} color="var(--color-primary)" />
            <div>
              <div style={{ fontWeight: 600, fontSize: 14 }}>Google Drive Sync</div>
              <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                {driveConnected ? `Connected as ${googleEmail}` : 'Import resumes directly from Drive and sync two-way edits'}
              </div>
            </div>
          </div>
          <button
            onClick={handleToggleDrive}
            style={{
              background: driveConnected ? 'var(--color-surface)' : 'var(--color-primary)',
              color: driveConnected ? 'var(--color-text)' : '#fff',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
              padding: '8px 14px',
              fontSize: 12,
              fontWeight: 600,
              cursor: 'pointer'
            }}
          >
            {driveConnected ? 'Disconnect' : 'Connect Google Drive'}
          </button>
        </div>

        {/* Chrome Extension */}
        <div style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: 16,
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-md)',
          background: 'var(--color-surface-elevated)'
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <Chrome size={22} color="var(--color-accent)" />
            <div>
              <div style={{ fontWeight: 600, fontSize: 14 }}>RESII Autofill Chrome Extension</div>
              <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                1-click instant autofill on LinkedIn, Greenhouse, Lever, and Workday forms
              </div>
            </div>
          </div>
          <button
            onClick={() => alert('Opening Chrome Web Store listing for RESII Extension')}
            style={{
              background: 'var(--color-surface)',
              color: 'var(--color-text)',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
              padding: '8px 14px',
              fontSize: 12,
              fontWeight: 600,
              cursor: 'pointer'
            }}
          >
            Installed (v1.2.0)
          </button>
        </div>
      </div>

      {/* AI Tailoring Provider & Inference Configuration */}
      <div style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-lg)',
        padding: 24,
        display: 'flex',
        flexDirection: 'column',
        gap: 18,
        boxShadow: 'var(--shadow-sm)'
      }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Cpu size={22} color="var(--color-primary)" />
            <div>
              <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>AI Inference Engine & Provider Settings</h2>
              <p style={{ margin: 0, fontSize: 13, color: 'var(--color-muted)' }}>
                Configure local or cloud LLM inference for evidence-grounded resume tailoring and match evaluation.
              </p>
            </div>
          </div>
          <span style={{
            fontSize: 12,
            fontWeight: 700,
            padding: '3px 10px',
            borderRadius: 'var(--radius-full)',
            background: 'var(--color-surface-elevated)',
            color: 'var(--color-primary)',
            border: '1px solid var(--color-border)'
          }}>
            Zero Fabrication Invariant
          </span>
        </div>

        <form onSubmit={handleSaveAiConfig} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 6 }}>Provider Adapter</label>
              <select
                value={aiProvider}
                onChange={(e) => {
                  const val = e.target.value;
                  setAiProvider(val);
                  if (val === 'mock') setAiModel('mock-grounded-v1');
                  else if (val === 'openrouter') { setAiModel('deepseek/deepseek-r1:free'); setAiBaseUrl('https://openrouter.ai/api/v1'); }
                  else if (val === 'huggingface') { setAiModel('meta-llama/Llama-3.2-3B-Instruct'); setAiBaseUrl('https://api-inference.huggingface.co/models'); }
                  else if (val === 'ollama') setAiModel('llama3.2');
                  else if (val === 'freeflow') setAiModel('deepseek-r1-distill-qwen-14b');
                  else if (val === 'gemini') setAiModel('gemini-2.5-flash');
                  else if (val === 'openai') setAiModel('gpt-4o-mini');
                }}
                style={{
                  width: '100%',
                  padding: '9px 12px',
                  borderRadius: 'var(--radius-md)',
                  border: '1px solid var(--color-border)',
                  background: 'var(--color-surface-elevated)',
                  color: 'var(--color-text)',
                  fontSize: 13,
                  boxSizing: 'border-box'
                }}
              >
                <option value="openrouter">OpenRouter (Cloud Router / Free Tier)</option>
                <option value="huggingface">Hugging Face Inference API</option>
                <option value="mock">Deterministic Mock AI (Grounded Offline)</option>
                <option value="ollama">Local Ollama</option>
                <option value="freeflow">FreeFlow AI Gateway</option>
                <option value="gemini">Google Gemini API (Official SDK)</option>
                <option value="openai">Hosted OpenAI-Compatible Endpoint</option>
              </select>
            </div>

            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 6 }}>Target Model Identifier</label>
              <input
                type="text"
                value={aiModel}
                onChange={(e) => setAiModel(e.target.value)}
                placeholder="e.g. openrouter/free, llama3.2, gemini-2.5-flash"
                style={{
                  width: '100%',
                  padding: '9px 12px',
                  borderRadius: 'var(--radius-md)',
                  border: '1px solid var(--color-border)',
                  background: 'var(--color-surface-elevated)',
                  color: 'var(--color-text)',
                  fontSize: 13,
                  boxSizing: 'border-box'
                }}
              />
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 6 }}>Custom Base URL (Optional)</label>
              <input
                type="text"
                value={aiBaseUrl}
                onChange={(e) => setAiBaseUrl(e.target.value)}
                placeholder={aiProvider === 'ollama' ? 'http://127.0.0.1:11434' : aiProvider === 'freeflow' ? 'http://127.0.0.1:8000/v1' : 'https://api.openai.com/v1'}
                style={{
                  width: '100%',
                  padding: '9px 12px',
                  borderRadius: 'var(--radius-md)',
                  border: '1px solid var(--color-border)',
                  background: 'var(--color-surface-elevated)',
                  color: 'var(--color-text)',
                  fontSize: 13,
                  boxSizing: 'border-box'
                }}
              />
            </div>

            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 6 }}>API Key (Masked & Encrypted)</label>
              <input
                type="password"
                value={aiApiKey}
                onChange={(e) => setAiApiKey(e.target.value)}
                placeholder="Leave blank to preserve existing or for local providers"
                style={{
                  width: '100%',
                  padding: '9px 12px',
                  borderRadius: 'var(--radius-md)',
                  border: '1px solid var(--color-border)',
                  background: 'var(--color-surface-elevated)',
                  color: 'var(--color-text)',
                  fontSize: 13,
                  boxSizing: 'border-box'
                }}
              />
            </div>
          </div>

          {aiTestResult && (
            <div style={{
              padding: '10px 14px',
              borderRadius: 'var(--radius-md)',
              border: `1px solid ${aiTestResult.status === 'success' || aiTestResult.status === 'online' ? 'var(--color-success)' : 'var(--color-danger)'}`,
              background: aiTestResult.status === 'success' || aiTestResult.status === 'online' ? 'var(--color-success-bg)' : 'var(--color-danger-bg)',
              fontSize: 13,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between'
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {aiTestResult.status === 'success' || aiTestResult.status === 'online' ? (
                  <CheckCircle2 size={16} color="var(--color-success)" />
                ) : (
                  <AlertCircle size={16} color="var(--color-danger)" />
                )}
                <span>{aiTestResult.message}</span>
              </div>
              {aiTestResult.latency_ms && (
                <span style={{ fontWeight: 600, fontSize: 12 }}>{aiTestResult.latency_ms} ms</span>
              )}
            </div>
          )}

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 4 }}>
            <button
              type="button"
              onClick={handleTestAiProvider}
              disabled={aiTesting}
              style={{
                background: 'var(--color-surface-elevated)',
                color: 'var(--color-text)',
                border: '1px solid var(--color-border)',
                borderRadius: 'var(--radius-md)',
                padding: '9px 16px',
                fontSize: 13,
                fontWeight: 600,
                cursor: aiTesting ? 'not-allowed' : 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: 6
              }}
            >
              <RefreshCw size={15} className={aiTesting ? 'animate-spin' : ''} />
              <span>{aiTesting ? 'Testing Health…' : 'Test Provider Connection'}</span>
            </button>

            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              {aiSavedSuccess && (
                <span style={{ color: 'var(--color-success)', fontSize: 13, display: 'flex', alignItems: 'center', gap: 4, fontWeight: 600 }}>
                  <CheckCircle2 size={16} /> Saved!
                </span>
              )}
              <button
                type="submit"
                disabled={aiSaving}
                style={{
                  background: 'var(--color-primary)',
                  color: '#fff',
                  border: 'none',
                  borderRadius: 'var(--radius-md)',
                  padding: '9px 18px',
                  fontSize: 13,
                  fontWeight: 600,
                  cursor: aiSaving ? 'not-allowed' : 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6
                }}
              >
                <Save size={15} />
                <span>{aiSaving ? 'Saving…' : 'Save AI Settings'}</span>
              </button>
            </div>
          </div>
        </form>
      </div>

      {/* Email Verification & Password Security */}
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-lg)', padding: 24, display: 'flex', flexDirection: 'column', gap: 18, boxShadow: 'var(--shadow-sm)' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={18} color="var(--color-primary)" />
            <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>{copy.account.verificationHeading}</h2>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ fontSize: 12, fontWeight: 600, padding: '3px 10px', borderRadius: 999, background: user?.email_verified_at ? 'var(--color-success-bg)' : 'var(--color-danger-bg)', color: user?.email_verified_at ? 'var(--color-success)' : 'var(--color-danger)' }}>
              {user?.email_verified_at ? copy.account.verifiedBadge : copy.account.unverifiedBadge}
            </span>
            {!user?.email_verified_at && (
              <button type="button" onClick={handleResendVerification} disabled={verifySending} style={{ background: 'var(--color-surface-elevated)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '6px 12px', fontSize: 12, fontWeight: 600, cursor: 'pointer' }}>
                {verifySending ? copy.auth.resendingVerification : copy.auth.resendVerification}
              </button>
            )}
          </div>
        </div>
        {verifyMsg && <div style={{ fontSize: 13, color: 'var(--color-success)' }}>{verifyMsg}</div>}

        <form onSubmit={handleChangePassword} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, alignItems: 'end' }}>
          <div>
            <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>{copy.account.currentPasswordLabel}</label>
            <input type="password" required value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} style={{ width: '100%', padding: '8px 10px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', boxSizing: 'border-box' }} />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>{copy.account.newPasswordLabel}</label>
            <input type="password" required value={newPassword} onChange={(e) => setNewPassword(e.target.value)} style={{ width: '100%', padding: '8px 10px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', boxSizing: 'border-box' }} />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>{copy.account.confirmNewPasswordLabel}</label>
            <input type="password" required value={confirmNewPassword} onChange={(e) => setConfirmNewPassword(e.target.value)} style={{ width: '100%', padding: '8px 10px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', boxSizing: 'border-box' }} />
          </div>
          <button type="submit" disabled={pwSaving} style={{ background: 'var(--color-primary)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '9px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
            {copy.account.changePasswordButton}
          </button>
        </form>
        <p style={{ fontSize: 12, color: 'var(--color-muted)', margin: 0 }}>{copy.account.changePasswordHint}</p>
        {pwMessage && <div style={{ fontSize: 13, color: pwMessage.ok ? 'var(--color-success)' : 'var(--color-danger)' }}>{pwMessage.text}</div>}
      </div>

      {/* Active Sessions */}
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-lg)', padding: 24, display: 'flex', flexDirection: 'column', gap: 14, boxShadow: 'var(--shadow-sm)' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Laptop size={18} color="var(--color-primary)" />
            <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>{copy.account.sessionsHeading}</h2>
          </div>
          <button type="button" onClick={handleRevokeOtherSessions} style={{ background: 'var(--color-surface-elevated)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '6px 12px', fontSize: 12, fontWeight: 600, cursor: 'pointer' }}>
            {copy.account.revokeOtherSessions}
          </button>
        </div>
        {sessionsMsg && <div style={{ fontSize: 12, color: 'var(--color-success)' }}>{sessionsMsg}</div>}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {sessions.map((s) => (
            <div key={s.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: 12, borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)' }}>
              <div>
                <div style={{ fontSize: 13, fontWeight: 600 }}>
                  {s.device_label}{' '}
                  {s.is_current && <span style={{ fontSize: 11, color: 'var(--color-primary)', marginLeft: 6 }}>({copy.account.currentSessionBadge})</span>}
                </div>
                <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                  IP: {s.masked_ip} • Last active: {new Date(s.last_active * 1000).toLocaleString()}
                </div>
              </div>
              <button type="button" onClick={() => handleRevokeSession(s.id)} style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '6px 10px', fontSize: 12, fontWeight: 600, cursor: 'pointer' }}>
                {copy.account.revokeSessionButton}
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* Connected Browser Extensions */}
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-lg)', padding: 24, display: 'flex', flexDirection: 'column', gap: 12, boxShadow: 'var(--shadow-sm)' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Laptop size={18} color="var(--color-primary)" />
            <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>{copy.account.extDevicesHeading}</h2>
          </div>
          <button
            type="button"
            onClick={handleConfirmPairExtension}
            disabled={pairingLoading}
            style={{ background: 'var(--color-primary)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '6px 12px', fontSize: 12, fontWeight: 600, cursor: pairingLoading ? 'wait' : 'pointer' }}
          >
            {pairingLoading ? 'Generating...' : 'Confirm & Generate Pairing Code'}
          </button>
        </div>
        {pairingError && (
          <div style={{ fontSize: 12, color: 'var(--color-danger)' }}>{pairingError}</div>
        )}
        {pairingCode && (
          <div style={{ padding: 12, borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', fontSize: 13 }}>
            One-time pairing code (paste into extension popup): <strong style={{ fontFamily: 'monospace', letterSpacing: 1 }}>{pairingCode}</strong>
          </div>
        )}
        {extDevices.length === 0 ? (
          <div style={{ fontSize: 13, color: 'var(--color-muted)' }}>{copy.account.extDevicesEmpty}</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {extDevices.map((d) => (
              <div key={d.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: 12, borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)' }}>
                <div>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>
                    {d.device_label || d.name}
                    {d.revoked && <span style={{ fontSize: 11, color: 'var(--color-danger)', marginLeft: 8 }}>({copy.account.extDeviceRevokedBadge})</span>}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                    Last used: {d.last_used_at ? new Date(d.last_used_at * 1000).toLocaleString() : 'Never'} • Expires: {new Date(d.expires_at * 1000).toLocaleDateString()}
                  </div>
                </div>
                {!d.revoked && (
                  <button type="button" onClick={() => handleRevokeExtDevice(d.id)} style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '6px 10px', fontSize: 12, fontWeight: 600, cursor: 'pointer' }}>
                    {copy.account.extDeviceRevokeButton}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* AI Privacy & Consent */}
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-lg)', padding: 24, display: 'flex', flexDirection: 'column', gap: 14, boxShadow: 'var(--shadow-sm)' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <ShieldCheck size={18} color="var(--color-primary)" />
            <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>{copy.account.consentHeading}</h2>
          </div>
          <span style={{ fontSize: 12, fontWeight: 600, padding: '3px 10px', borderRadius: 999, background: aiConsent?.consented ? 'var(--color-success-bg)' : 'var(--color-danger-bg)', color: aiConsent?.consented ? 'var(--color-success)' : 'var(--color-danger)' }}>
            {aiConsent?.consented ? `${copy.account.consentGrantedLabel} (${aiConsent.required_version})` : copy.account.consentPendingLabel}
          </span>
        </div>
        <p style={{ fontSize: 13, color: 'var(--color-muted)', margin: 0 }}>{copy.account.consentDescription}</p>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button type="button" disabled={consentSaving} onClick={() => handleToggleAiConsent(true)} style={{ background: 'var(--color-primary)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '8px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
            {copy.account.consentGrantButton}
          </button>
          {aiConsent?.consented && (
            <button type="button" disabled={consentSaving} onClick={() => handleToggleAiConsent(false)} style={{ background: 'var(--color-surface-elevated)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '8px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
              {copy.account.consentRevokeButton}
            </button>
          )}
        </div>
        {aiConsent?.recent_usage_logs && aiConsent.recent_usage_logs.length > 0 && (
          <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
            <strong>{copy.account.recentAiLogsHeading}:</strong>{' '}
            {aiConsent.recent_usage_logs.slice(0, 5).map((l) => `${l.provider} (${l.endpoint})`).join(', ')}
          </div>
        )}
      </div>

      {/* Data Export & Account Deletion */}
      <div style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-lg)', padding: 24, display: 'flex', flexDirection: 'column', gap: 16, boxShadow: 'var(--shadow-sm)' }}>
        <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>{copy.account.privacyRightsHeading}</h2>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, padding: 14, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-elevated)', border: '1px solid var(--color-border)' }}>
          <div>
            <div style={{ fontWeight: 600, fontSize: 14 }}>{copy.account.exportTitle}</div>
            <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>{copy.account.exportSubtitle}</div>
          </div>
          <button type="button" onClick={handleExportData} disabled={exporting} style={{ display: 'flex', alignItems: 'center', gap: 6, background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '8px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
            <Download size={15} />
            <span>{copy.account.exportButton}</span>
          </button>
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, padding: 14, borderRadius: 'var(--radius-md)', background: 'var(--color-danger-bg)', border: '1px solid rgba(185, 28, 28, 0.25)' }}>
          <div>
            <div style={{ fontWeight: 600, fontSize: 14, color: 'var(--color-danger)' }}>{copy.account.deleteTitle}</div>
            <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>{copy.account.deleteSubtitle}</div>
          </div>
          <button type="button" onClick={() => setShowDeleteModal(true)} style={{ display: 'flex', alignItems: 'center', gap: 6, background: 'var(--color-danger)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '8px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
            <Trash2 size={15} />
            <span>{copy.account.deleteButton}</span>
          </button>
        </div>

        {showDeleteModal && (
          <form onSubmit={handleDeleteAccount} style={{ padding: 16, borderRadius: 'var(--radius-md)', border: '1px solid var(--color-danger)', display: 'flex', flexDirection: 'column', gap: 12 }}>
            {deleteError && <div style={{ fontSize: 13, color: 'var(--color-danger)' }}>{deleteError}</div>}
            <div>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>
                {copy.account.deletePhrasePromptPrefix} <code>{deletePhraseExpected}</code>
              </label>
              <input type="text" required value={deletePhraseInput} onChange={(e) => setDeletePhraseInput(e.target.value)} style={{ width: '100%', padding: '8px 10px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', boxSizing: 'border-box' }} />
            </div>
            <div>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>{copy.account.deletePasswordPrompt}</label>
              <input type="password" value={deletePasswordInput} onChange={(e) => setDeletePasswordInput(e.target.value)} style={{ width: '100%', padding: '8px 10px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', boxSizing: 'border-box' }} />
            </div>
            <div style={{ display: 'flex', gap: 10 }}>
              <button type="submit" disabled={deleting} style={{ background: 'var(--color-danger)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '8px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
                {copy.account.deleteConfirmSubmit}
              </button>
              <button type="button" onClick={() => setShowDeleteModal(false)} style={{ background: 'var(--color-surface-elevated)', border: '1px solid var(--color-border)', borderRadius: 'var(--radius-md)', padding: '8px 14px', fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
                {copy.account.cancelButton}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};
export default AccountPage;
