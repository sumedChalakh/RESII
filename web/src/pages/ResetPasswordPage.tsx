import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { copy } from '../i18n/en';

export const ResetPasswordPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (newPassword !== confirmPassword) {
      setError(copy.auth.passwordsDoNotMatch);
      return;
    }
    setLoading(true);
    try {
      const res = await fetch('/api/auth/password-reset/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ token, new_password: newPassword }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || 'Password reset failed');
      }
      setDone(true);
    } catch (err: any) {
      setError(err.message || 'Password reset failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--color-bg)', padding: 24 }}>
      <div style={{ width: '100%', maxWidth: 420, background: 'var(--color-surface)', borderRadius: 'var(--radius-lg)', border: '1px solid var(--color-border)', padding: 32, boxShadow: 'var(--shadow-md)' }}>
        <h1 style={{ fontSize: 22, fontWeight: 700, margin: '0 0 8px' }}>{copy.auth.resetPasswordTitle}</h1>
        <p style={{ fontSize: 13, color: 'var(--color-muted)', margin: '0 0 20px' }}>{copy.auth.resetPasswordSubtitle}</p>

        {error && <div style={{ background: 'var(--color-danger-bg)', color: 'var(--color-danger)', padding: '10px 14px', borderRadius: 'var(--radius-md)', fontSize: 13, marginBottom: 16 }}>{error}</div>}
        {done ? (
          <div style={{ background: 'var(--color-success-bg)', color: 'var(--color-success)', padding: '12px 14px', borderRadius: 'var(--radius-md)', fontSize: 13, marginBottom: 16 }}>
            {copy.auth.resetSuccess}
          </div>
        ) : (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 6 }}>{copy.auth.newPasswordLabel}</label>
              <input
                type="password"
                required
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                style={{ width: '100%', padding: '10px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', boxSizing: 'border-box' }}
              />
            </div>
            <div>
              <label style={{ display: 'block', fontSize: 13, fontWeight: 600, marginBottom: 6 }}>{copy.auth.confirmPasswordLabel}</label>
              <input
                type="password"
                required
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                style={{ width: '100%', padding: '10px 12px', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border)', background: 'var(--color-surface-elevated)', boxSizing: 'border-box' }}
              />
            </div>
            <button
              type="submit"
              disabled={loading || !token}
              style={{ width: '100%', background: 'var(--color-primary)', color: '#fff', border: 'none', borderRadius: 'var(--radius-md)', padding: '10px 16px', fontSize: 14, fontWeight: 600, cursor: 'pointer' }}
            >
              {loading ? copy.auth.resetting : copy.auth.confirmResetButton}
            </button>
          </form>
        )}

        <div style={{ marginTop: 18, textAlign: 'center', fontSize: 13 }}>
          <Link to="/login" style={{ color: 'var(--color-primary)', fontWeight: 600 }}>{copy.auth.backToSignIn}</Link>
        </div>
      </div>
    </div>
  );
};

export default ResetPasswordPage;
