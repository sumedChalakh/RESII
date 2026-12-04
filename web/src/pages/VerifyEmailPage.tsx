import React, { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { copy } from '../i18n/en';

export const VerifyEmailPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';
  const [statusMsg, setStatusMsg] = useState<string>(token ? copy.auth.verifyingEmail : copy.auth.verifyEmailPending);
  const [verified, setVerified] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resending, setResending] = useState(false);

  useEffect(() => {
    if (!token) return;
    let active = true;
    fetch('/api/auth/email-verification/confirm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ token }),
    })
      .then(async (res) => {
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || 'Verification failed');
        }
        if (active) {
          setVerified(true);
          setStatusMsg(copy.auth.verifyEmailSuccess);
        }
      })
      .catch((err) => {
        if (active) setError(err.message || 'Verification failed');
      });
    return () => {
      active = false;
    };
  }, [token]);

  const handleResend = async () => {
    setResending(true);
    setError(null);
    try {
      const res = await fetch('/api/auth/email-verification/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({}),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Could not resend verification email');
      setStatusMsg(data.message || copy.auth.verificationResent);
    } catch (err: any) {
      setError(err.message || 'Could not resend verification email');
    } finally {
      setResending(false);
    }
  };

  return (
    <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--color-bg)', padding: 24 }}>
      <div style={{ width: '100%', maxWidth: 440, background: 'var(--color-surface)', borderRadius: 'var(--radius-lg)', border: '1px solid var(--color-border)', padding: 32, boxShadow: 'var(--shadow-md)' }}>
        <h1 style={{ fontSize: 22, fontWeight: 700, margin: '0 0 12px' }}>{copy.auth.verifyEmailTitle}</h1>
        {error && <div style={{ background: 'var(--color-danger-bg)', color: 'var(--color-danger)', padding: '10px 14px', borderRadius: 'var(--radius-md)', fontSize: 13, marginBottom: 16 }}>{error}</div>}
        <p style={{ fontSize: 14, color: verified ? 'var(--color-success)' : 'var(--color-muted)', marginBottom: 20 }}>{statusMsg}</p>

        {!verified && (
          <button
            type="button"
            onClick={handleResend}
            disabled={resending}
            style={{ width: '100%', background: 'var(--color-primary)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '10px 16px', fontSize: 14, fontWeight: 600, cursor: 'pointer', marginBottom: 14 }}
          >
            {resending ? copy.auth.resendingVerification : copy.auth.resendVerification}
          </button>
        )}

        <div style={{ textAlign: 'center', fontSize: 13 }}>
          <Link to="/login" style={{ color: 'var(--color-primary)', fontWeight: 600 }}>{copy.auth.backToSignIn}</Link>
        </div>
      </div>
    </div>
  );
};

export default VerifyEmailPage;
