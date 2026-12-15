import React, { useEffect, useRef, Suspense, lazy } from 'react';
import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { useSelector, useDispatch } from 'react-redux';
import { RootState, AppDispatch } from './store';
import { fetchSession } from './store/authSlice';
import { AppLayout } from './components/AppLayout';
import { getCsrfToken } from './utils/csrf';

// Route-level code splitting: one lazy chunk per page
const DashboardPage = lazy(() => import('./pages/DashboardPage'));
const LoginPage = lazy(() => import('./pages/LoginPage'));
const PublicCheckPage = lazy(() => import('./pages/PublicCheckPage'));
const KeepCheckPage = lazy(() => import('./pages/KeepCheckPage'));
const ForgotPasswordPage = lazy(() => import('./pages/ForgotPasswordPage'));
const ResetPasswordPage = lazy(() => import('./pages/ResetPasswordPage'));
const VerifyEmailPage = lazy(() => import('./pages/VerifyEmailPage'));
const EditTreePage = lazy(() => import('./pages/EditTreePage'));
const TailorPage = lazy(() => import('./pages/TailorPage'));
const TemplateGalleryPage = lazy(() => import('./pages/TemplateGalleryPage'));
const JobsFeedPage = lazy(() => import('./pages/JobsFeedPage'));
const JobTrackerPage = lazy(() => import('./pages/JobTrackerPage'));
const AutoApplyPage = lazy(() => import('./pages/AutoApplyPage'));
const SeasonPage = lazy(() => import('./pages/SeasonPage'));
const AccountPage = lazy(() => import('./pages/AccountPage'));
const BillingPage = lazy(() => import('./pages/BillingPage'));
const GoogleDocsPage = lazy(() => import('./pages/GoogleDocsPage'));
const NotFoundPage = lazy(() => import('./pages/NotFoundPage'));

// Public routes allowed without an authenticated session
const PUBLIC_PREFIXES = ['/login', '/check', '/public', '/forgot-password', '/reset-password', '/verify-email'];

export const App: React.FC = () => {
  const dispatch = useDispatch<AppDispatch>();
  const location = useLocation();
  const { status, user } = useSelector((state: RootState) => state.auth);
  const pairInFlightRef = useRef(false);

  useEffect(() => {
    if (!user) return;
    window.dispatchEvent(new CustomEvent('resii-auth-ready'));

    const onMessage = async (event: MessageEvent) => {
      if (event.source !== window || event.origin !== window.location.origin) return;
      if (event.data?.type !== 'RESII_EXT_NEEDS_PAIRING' || pairInFlightRef.current) return;
      pairInFlightRef.current = true;
      try {
        const csrfToken = getCsrfToken();
        const headers: Record<string, string> = {};
        if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
        const res = await fetch('/api/v3/extension/pairing-code', {
          method: 'POST',
          headers,
          credentials: 'include',
        });
        if (!res.ok) return;
        const data = await res.json().catch(() => ({}));
        if (data?.pairing_code) {
          window.postMessage(
            { type: 'RESII_EXT_PAIR_CODE', pairingCode: data.pairing_code },
            window.location.origin
          );
        }
      } catch {
        // Ignore silent bridge errors
      } finally {
        setTimeout(() => {
          pairInFlightRef.current = false;
        }, 5000);
      }
    };

    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [user]);

  useEffect(() => {
    // Fire session check on boot
    dispatch(fetchSession())
      .unwrap()
      .finally(() => {
        // Fade out inline SVG splash smoothly once session check settles
        const splash = document.getElementById('splash');
        if (splash) {
          splash.setAttribute('data-leaving', 'true');
          setTimeout(() => {
            splash.style.display = 'none';
          }, 300);
        }
      });
  }, [dispatch]);

  // Check if current route is public
  const isPublicRoute = PUBLIC_PREFIXES.some(prefix => location.pathname.startsWith(prefix));

  // If session check has completed and user is null on a protected route:
  // Redirect to marketing site (or /login in development fallback)
  if (status === 'unauthenticated' && !isPublicRoute) {
    // In production, redirects to https://resii.com/
    // For local dev, redirect to /login
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  return (
    <Suspense fallback={<div style={{ padding: 40, textAlign: 'center', color: 'var(--color-muted)' }}>Loading view…</div>}>
      <Routes>
        {/* Public Routes */}
        <Route path="/login" element={<LoginPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route path="/verify-email" element={<VerifyEmailPage />} />
        <Route path="/check/:checkId" element={<PublicCheckPage />} />
        <Route path="/check/:checkId/keep" element={<KeepCheckPage />} />
        
        {/* Authenticated Routes wrapped in AppLayout */}
        <Route element={<AppLayout />}>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/edit/:resumeId" element={<EditTreePage />} />
          <Route path="/tailor" element={<TailorPage />} />
          <Route path="/tailor/:resumeId" element={<TailorPage />} />
          <Route path="/templates/new/*" element={<TemplateGalleryPage />} />
          <Route path="/jobs/*" element={<JobsFeedPage />} />
          <Route path="/jobs/applications" element={<JobTrackerPage />} />
          <Route path="/auto-apply" element={<AutoApplyPage />} />
          <Route path="/auto-apply/preferences" element={<AutoApplyPage />} />
          <Route path="/season" element={<SeasonPage />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="/account/preferences" element={<AccountPage />} />
          <Route path="/billing" element={<BillingPage />} />
          <Route path="/subscribe" element={<BillingPage />} />
          <Route path="/v3/resumes/:id/google-docs" element={<GoogleDocsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </Suspense>
  );
};
export default App;
