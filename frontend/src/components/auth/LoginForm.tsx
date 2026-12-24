"use client";

import { IdCard } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { BrandLogo } from "@/components/brand/LogoMark";
import { Button } from "@/components/ui/Button";
import { Input, PasswordInput } from "@/components/ui/Input";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { ApiError } from "@/lib/api";

/** Only same-site paths are allowed after sign-in; `/\evil.com` or `//evil.com` fall back to the dashboard. */
function safeRedirectPath(nextPath?: string): string {
  const fallback = "/dashboard";
  if (!nextPath || !nextPath.startsWith("/") || nextPath.startsWith("//") || nextPath.includes("\\")) {
    return fallback;
  }
  if (typeof window === "undefined") return fallback;
  try {
    const target = new URL(nextPath, window.location.origin);
    if (target.origin !== window.location.origin) return fallback;
    return `${target.pathname}${target.search}${target.hash}`;
  } catch {
    return fallback;
  }
}

export function LoginForm({ nextPath }: { nextPath?: string }) {
  const { login } = useAuth();
  const router = useRouter();
  const [jobId, setJobId] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const safeNext = safeRedirectPath(nextPath);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setFieldErrors({});

    if (!jobId.trim()) {
      setFieldErrors({ job_id: "Please enter your Job ID." });
      return;
    }
    if (!password) {
      setFieldErrors({ password: "Please enter your password." });
      return;
    }

    setLoading(true);
    try {
      await login(jobId.trim(), password);
      router.replace(safeNext);
      router.refresh();
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError(caught.message);
        setFieldErrors(caught.fieldErrors);
      } else {
        setError("Could not sign in. Please try again.");
      }
    } finally {
      setLoading(false);
    }
  }

  const year = new Date().getFullYear();

  return (
    <div className="flex min-h-screen flex-col bg-background lg:flex-row">
      {/* Brand panel: a header band on phones, the left half on large screens. */}
      <section className="relative overflow-hidden bg-sidebar px-6 pb-16 pt-10 text-white lg:flex lg:w-[52%] lg:flex-col lg:justify-between lg:px-14 lg:py-12">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0">
          <div className="absolute -bottom-40 -left-32 h-[28rem] w-[28rem] rounded-full bg-accent/25 blur-3xl" />
          <div className="absolute -right-24 -top-24 h-80 w-80 rounded-full bg-white/10 blur-3xl" />
          <svg
            className="absolute inset-x-0 bottom-0 hidden h-40 w-full text-white/[0.06] lg:block"
            viewBox="0 0 800 160"
            preserveAspectRatio="none"
          >
            <path d="M0 90c90-40 180-40 270 0s180 40 270 0 170-40 260-10v80H0z" fill="currentColor" />
            <path d="M0 120c90-30 180-30 270 0s180 30 270 0 170-30 260-6v46H0z" fill="currentColor" />
          </svg>
        </div>

        <p className="relative hidden text-sm font-semibold tracking-wide text-white/70 lg:block">SUNSET GROUP</p>

        <div className="relative flex flex-col items-center text-center lg:items-start lg:text-left">
          <div className="rounded-3xl bg-white p-4 shadow-2xl shadow-black/25 ring-1 ring-white/40 lg:p-6">
            <BrandLogo priority className="w-28 sm:w-32 lg:w-44" />
          </div>
          <h2 className="mt-6 text-3xl font-bold tracking-tight lg:mt-10 lg:text-5xl">Sunset CRM</h2>
          <p className="mt-2 max-w-md text-sm text-white/75 lg:mt-4 lg:text-lg">
            Leads, follow-ups, site visits and sales in one place.
          </p>
        </div>

        <p className="relative hidden text-sm text-white/55 lg:block">&copy; {year} Sunset Group</p>
      </section>

      {/* Sign-in form */}
      <main className="relative -mt-8 flex flex-1 items-start justify-center px-4 pb-10 lg:mt-0 lg:items-center lg:px-10">
        <div className="w-full max-w-md rounded-3xl bg-surface p-6 shadow-card ring-1 ring-black/5 sm:p-8 lg:rounded-none lg:bg-transparent lg:p-0 lg:shadow-none lg:ring-0">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h1 className="text-2xl font-bold tracking-tight text-ink sm:text-3xl">Welcome back</h1>
              <p className="mt-1.5 text-sm text-muted">Sign in to continue.</p>
            </div>
            <ThemeToggle className="-mr-2 -mt-2" />
          </div>

          {error && (
            <div
              role="alert"
              className="mt-5 rounded-xl border border-danger/30 bg-danger-soft px-3 py-2.5 text-sm font-medium text-danger"
            >
              {error}
            </div>
          )}

          <form onSubmit={onSubmit} noValidate className="mt-6 space-y-4">
            <Input
              label="Job ID"
              type="text"
              autoComplete="username"
              autoCapitalize="characters"
              spellCheck={false}
              placeholder="e.g. 20260001"
              autoFocus
              value={jobId}
              error={fieldErrors.job_id}
              leftIcon={<IdCard className="h-4 w-4" aria-hidden="true" />}
              onChange={(event) => {
                setJobId(event.target.value);
                setFieldErrors((current) => ({ ...current, job_id: "" }));
              }}
            />

            <PasswordInput
              label="Password"
              autoComplete="current-password"
              value={password}
              error={fieldErrors.password}
              onChange={(event) => {
                setPassword(event.target.value);
                setFieldErrors((current) => ({ ...current, password: "" }));
              }}
            />

            <Button type="submit" className="mt-2 h-12 w-full text-base" loading={loading}>
              {loading ? "Signing in…" : "Sign in"}
            </Button>
          </form>

          <p className="mt-8 text-center text-xs text-muted lg:hidden">&copy; {year} Sunset Group</p>
        </div>
      </main>
    </div>
  );
}
