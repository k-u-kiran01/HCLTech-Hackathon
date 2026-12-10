import { useState, type FormEvent } from 'react';
import {
  AlertCircle,
  Code2,
  Eye,
  EyeOff,
  FileSearch,
  KeyRound,
  Lock,
  Mail,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  User,
} from 'lucide-react';
import { ApiError, IS_MOCK_MODE, apiClient } from '../api/client';
import type { UserPublic } from '../types/api';

/**
 * Prefilled sample credentials for evaluator demo runs.
 * Communicate these exact credentials to the backend seed script.
 */
export const DEMO_CREDENTIALS = {
  username: 'evaluator',
  email: 'evaluator@codesense.dev',
  password: 'CodeSenseEval2026!',
} as const;

const USERNAME_PATTERN = /^[a-zA-Z0-9_.-]{3,64}$/;
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

interface AuthPageProps {
  onAuthenticated: (user: UserPublic) => void;
  sessionNotice?: string | null;
}

export function AuthPage({ onAuthenticated, sessionNotice }: AuthPageProps) {
  const [mode, setMode] = useState<'login' | 'register'>('login');

  // Login state — prefilled with evaluator credentials for sample run
  const [identifier, setIdentifier] = useState<string>(DEMO_CREDENTIALS.username);
  const [loginPassword, setLoginPassword] = useState<string>(DEMO_CREDENTIALS.password);

  // Register state — prefilled with evaluator credentials for one-click creation if needed
  const [username, setUsername] = useState<string>(DEMO_CREDENTIALS.username);
  const [email, setEmail] = useState<string>(DEMO_CREDENTIALS.email);
  const [registerPassword, setRegisterPassword] = useState<string>(DEMO_CREDENTIALS.password);

  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function fillDemoCredentials() {
    setError(null);
    if (mode === 'login') {
      setIdentifier(DEMO_CREDENTIALS.username);
      setLoginPassword(DEMO_CREDENTIALS.password);
    } else {
      setUsername(DEMO_CREDENTIALS.username);
      setEmail(DEMO_CREDENTIALS.email);
      setRegisterPassword(DEMO_CREDENTIALS.password);
    }
  }

  function validateRegister(): string | null {
    const trimmedUser = username.trim();
    const trimmedEmail = email.trim();
    if (!USERNAME_PATTERN.test(trimmedUser)) {
      return 'Username must be 3–64 characters using only letters, digits, underscores (_), dots (.), or hyphens (-).';
    }
    if (!EMAIL_PATTERN.test(trimmedEmail)) {
      return 'Please enter a valid email address.';
    }
    if (registerPassword.length < 8 || registerPassword.length > 72) {
      return 'Password must be between 8 and 72 characters.';
    }
    return null;
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);

    if (mode === 'login') {
      if (identifier.trim().length < 3) {
        setError('Please enter your username or email (at least 3 characters).');
        return;
      }
      if (!loginPassword) {
        setError('Please enter your password.');
        return;
      }
    } else {
      const validationError = validateRegister();
      if (validationError) {
        setError(validationError);
        return;
      }
    }

    setSubmitting(true);
    try {
      const tokenRes =
        mode === 'login'
          ? await apiClient.login({
              identifier: identifier.trim(),
              password: loginPassword,
            })
          : await apiClient.register({
              username: username.trim(),
              email: email.trim(),
              password: registerPassword,
            });
      onAuthenticated(tokenRes.user);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError('Authentication failed. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-surface text-on-surface flex flex-col">
      {/* Top Minimal Header */}
      <header className="bg-surface-container-lowest border-b border-outline-variant px-page-margin py-gutter-sm">
        <div className="max-w-5xl mx-auto flex items-center justify-between gap-gutter-md">
          <div className="flex items-center gap-gutter-sm">
            <span className="inline-flex items-center justify-center w-8 h-8 rounded bg-primary text-on-primary">
              <Code2 className="w-[18px] h-[18px]" aria-hidden="true" />
            </span>
            <span className="font-headline text-headline-md text-on-surface tracking-tight">
              codeSense
            </span>
            <span className="hidden sm:inline-block h-4 w-px bg-outline-variant mx-1" />
            <span className="hidden sm:inline font-mono text-mono-sm text-on-surface-muted">
              Multimodal Agentic RAG
            </span>
          </div>

          <div className="flex items-center gap-gutter-sm">
            {IS_MOCK_MODE && (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-primary-tint text-on-primary-tint border border-primary/20 font-label text-label-sm">
                Mock API Active
              </span>
            )}
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-secondary-tint text-on-secondary-tint border border-secondary/20 font-label text-label-sm">
              <span className="w-2 h-2 rounded-full bg-secondary" />
              Evidence-Grounded
            </span>
          </div>
        </div>
      </header>

      {/* Main Two-Column Auth Layout */}
      <main className="flex-1 flex items-center justify-center px-page-margin py-section">
        <div className="w-full max-w-4xl grid grid-cols-1 lg:grid-cols-12 gap-gutter-xl items-start">
          {/* Left Context & Evaluator Demo Info */}
          <section className="lg:col-span-6 flex flex-col gap-gutter-lg pt-2">
            <div className="flex flex-col gap-gutter-sm">
              <span className="inline-flex items-center gap-1.5 w-fit px-2.5 py-0.5 rounded-full bg-primary-tint text-on-primary-tint border border-primary/20 font-label text-label-sm">
                <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />
                Repository Intelligence Workspace
              </span>
              <h1 className="font-display text-display-lg text-on-surface tracking-tight">
                Inspect code, diagrams, and evidence in one workspace.
              </h1>
              <p className="font-body text-body-lg text-on-surface-muted">
                Ingest any GitHub repository or ZIP archive, run grounded cross-modal
                investigations, and verify every citation directly against source lines and visual
                artifacts.
              </p>
            </div>

            {/* Capability Highlights */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
              <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-md flex flex-col gap-1">
                <div className="flex items-center gap-2 text-secondary font-title text-title-md">
                  <FileSearch className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>Clickable Citations</span>
                </div>
                <p className="font-body text-body-sm text-on-surface-muted">
                  Every [E#] tag opens exact source lines or rendered diagrams with full tool trace.
                </p>
              </div>
              <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-md flex flex-col gap-1">
                <div className="flex items-center gap-2 text-primary font-title text-title-md">
                  <ShieldCheck className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>Verified &amp; Scoped</span>
                </div>
                <p className="font-body text-body-sm text-on-surface-muted">
                  Per-user isolated repositories, read-only tools, and claim-verified responses.
                </p>
              </div>
            </div>

            {/* Evaluator Demo Credentials Card */}
            <div className="bg-secondary-tint/60 border border-secondary/25 rounded-md p-gutter-lg flex flex-col gap-gutter-sm">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <KeyRound className="w-4 h-4 text-secondary shrink-0" aria-hidden="true" />
                  <h2 className="font-title text-title-md text-on-secondary-tint">
                    Evaluator Sample Credentials
                  </h2>
                </div>
                <button
                  type="button"
                  onClick={fillDemoCredentials}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-surface-container-lowest border border-secondary/30 text-secondary font-label text-label-sm hover:bg-secondary-container/40 transition-colors"
                >
                  <RotateCcw className="w-3 h-3" aria-hidden="true" />
                  Refill
                </button>
              </div>
              <p className="font-body text-body-sm text-on-secondary-tint/90">
                Pre-filled below for immediate demo sign-in during evaluation:
              </p>
              <dl className="grid grid-cols-1 sm:grid-cols-3 gap-gutter-sm bg-surface-container-lowest border border-outline-variant rounded p-gutter-sm font-mono text-mono-sm">
                <div>
                  <dt className="font-label text-label-sm text-on-surface-muted uppercase">
                    Username
                  </dt>
                  <dd className="text-on-surface select-all">{DEMO_CREDENTIALS.username}</dd>
                </div>
                <div>
                  <dt className="font-label text-label-sm text-on-surface-muted uppercase">Email</dt>
                  <dd className="text-on-surface select-all truncate" title={DEMO_CREDENTIALS.email}>
                    {DEMO_CREDENTIALS.email}
                  </dd>
                </div>
                <div>
                  <dt className="font-label text-label-sm text-on-surface-muted uppercase">
                    Password
                  </dt>
                  <dd className="text-on-surface select-all">{DEMO_CREDENTIALS.password}</dd>
                </div>
              </dl>
            </div>
          </section>

          {/* Right Auth Card */}
          <section className="lg:col-span-6 bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl flex flex-col gap-gutter-lg">
            {/* Segmented Mode Switcher */}
            <div className="flex items-center justify-between gap-gutter-md">
              <div>
                <h2 className="font-headline text-headline-md text-on-surface">
                  {mode === 'login' ? 'Sign in to codeSense' : 'Create evaluator account'}
                </h2>
                <p className="font-body text-body-sm text-on-surface-muted mt-0.5">
                  {mode === 'login'
                    ? 'Use the prefilled credentials or enter your account.'
                    : 'Register a new workspace account (8–72 char password).'}
                </p>
              </div>
            </div>

            <div
              role="tablist"
              aria-label="Authentication mode"
              className="grid grid-cols-2 p-1 rounded bg-surface-container border border-outline-variant gap-1"
            >
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'login'}
                onClick={() => {
                  setMode('login');
                  setError(null);
                }}
                className={`px-3 py-1.5 rounded-xs font-label text-label-lg transition-colors ${
                  mode === 'login'
                    ? 'bg-surface-container-lowest text-primary border border-outline-variant'
                    : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'register'}
                onClick={() => {
                  setMode('register');
                  setError(null);
                }}
                className={`px-3 py-1.5 rounded-xs font-label text-label-lg transition-colors ${
                  mode === 'register'
                    ? 'bg-surface-container-lowest text-primary border border-outline-variant'
                    : 'text-on-surface-muted hover:text-on-surface'
                }`}
              >
                Register
              </button>
            </div>

            {sessionNotice && (
              <div
                role="status"
                className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-primary-tint text-on-primary-tint border border-primary/25 font-body text-body-sm"
              >
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-primary" aria-hidden="true" />
                <span>{sessionNotice}</span>
              </div>
            )}

            {error && (
              <div
                role="alert"
                className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-error-container text-on-error-container border border-error/30 font-body text-body-sm"
              >
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-error" aria-hidden="true" />
                <span>{error}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="flex flex-col gap-gutter-md" noValidate>
              {mode === 'login' ? (
                <>
                  <div className="flex flex-col gap-1.5">
                    <label
                      htmlFor="login-identifier"
                      className="font-label text-label-lg text-on-surface"
                    >
                      Username or Email
                    </label>
                    <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                      <User className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                      <input
                        id="login-identifier"
                        type="text"
                        autoComplete="username"
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value)}
                        placeholder="evaluator or evaluator@codesense.dev"
                        className="w-full bg-transparent border-0 p-0 font-mono text-mono-md text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                        required
                      />
                    </div>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label
                      htmlFor="login-password"
                      className="font-label text-label-lg text-on-surface"
                    >
                      Password
                    </label>
                    <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                      <Lock className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                      <input
                        id="login-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="current-password"
                        value={loginPassword}
                        onChange={(e) => setLoginPassword(e.target.value)}
                        placeholder="Enter password"
                        className="w-full bg-transparent border-0 p-0 font-mono text-mono-md text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                        required
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                        className="text-on-surface-muted hover:text-on-surface p-0.5"
                      >
                        {showPassword ? (
                          <EyeOff className="w-4 h-4" />
                        ) : (
                          <Eye className="w-4 h-4" />
                        )}
                      </button>
                    </div>
                  </div>
                </>
              ) : (
                <>
                  <div className="flex flex-col gap-1.5">
                    <label
                      htmlFor="reg-username"
                      className="font-label text-label-lg text-on-surface"
                    >
                      Username
                    </label>
                    <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                      <User className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                      <input
                        id="reg-username"
                        type="text"
                        autoComplete="username"
                        value={username}
                        onChange={(e) => setUsername(e.target.value)}
                        placeholder="evaluator"
                        className="w-full bg-transparent border-0 p-0 font-mono text-mono-md text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                        required
                      />
                    </div>
                    <span className="font-body text-body-sm text-on-surface-muted">
                      3–64 characters: letters, numbers, <code>_</code>, <code>.</code>, or{' '}
                      <code>-</code>.
                    </span>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label htmlFor="reg-email" className="font-label text-label-lg text-on-surface">
                      Email
                    </label>
                    <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                      <Mail className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                      <input
                        id="reg-email"
                        type="email"
                        autoComplete="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="evaluator@codesense.dev"
                        className="w-full bg-transparent border-0 p-0 font-mono text-mono-md text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                        required
                      />
                    </div>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label
                      htmlFor="reg-password"
                      className="font-label text-label-lg text-on-surface"
                    >
                      Password
                    </label>
                    <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                      <Lock className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                      <input
                        id="reg-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="new-password"
                        value={registerPassword}
                        onChange={(e) => setRegisterPassword(e.target.value)}
                        placeholder="8–72 characters"
                        className="w-full bg-transparent border-0 p-0 font-mono text-mono-md text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                        required
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                        className="text-on-surface-muted hover:text-on-surface p-0.5"
                      >
                        {showPassword ? (
                          <EyeOff className="w-4 h-4" />
                        ) : (
                          <Eye className="w-4 h-4" />
                        )}
                      </button>
                    </div>
                    <span className="font-body text-body-sm text-on-surface-muted">
                      8–72 characters (bcrypt compatible).
                    </span>
                  </div>
                </>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="mt-gutter-xs inline-flex items-center justify-center gap-2 px-gutter-lg py-2.5 rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container disabled:opacity-60 transition-colors"
              >
                {submitting
                  ? mode === 'login'
                    ? 'Signing in...'
                    : 'Creating account...'
                  : mode === 'login'
                    ? 'Sign In to Workspace'
                    : 'Create Account & Continue'}
              </button>
            </form>
          </section>
        </div>
      </main>
    </div>
  );
}
