"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  ApiError,
  api,
  apiDownload,
  setAccessToken,
  setUnauthorizedHandler,
} from "@/lib/api";
import type { PermissionAction, UserMe } from "@/lib/types";

interface AuthContextValue {
  user: UserMe | null;
  loading: boolean;
  avatarUrl: string | null;
  login: (jobId: string, password: string) => Promise<UserMe>;
  logout: () => Promise<void>;
  can: (group: string, action: PermissionAction) => boolean;
  refreshUser: () => Promise<void>;
  refreshAvatar: () => Promise<void>;
  uploadAvatar: (file: File) => Promise<void>;
  removeAvatar: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

interface AuthResponse {
  access_token?: string;
  user?: UserMe;
  detail?: string;
  code?: string;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserMe | null>(null);
  const [loading, setLoading] = useState(true);
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null);
  const avatarObjectUrl = useRef<string | null>(null);

  const replaceAvatarUrl = useCallback((next: string | null) => {
    if (avatarObjectUrl.current) {
      URL.revokeObjectURL(avatarObjectUrl.current);
      avatarObjectUrl.current = null;
    }
    if (next) avatarObjectUrl.current = next;
    setAvatarUrl(next);
  }, []);

  const refreshAvatar = useCallback(async () => {
    try {
      const blob = await apiDownload("/auth/me/avatar");
      replaceAvatarUrl(URL.createObjectURL(blob));
    } catch {
      replaceAvatarUrl(null);
    }
  }, [replaceAvatarUrl]);

  useEffect(() => () => {
    if (avatarObjectUrl.current) URL.revokeObjectURL(avatarObjectUrl.current);
  }, []);

  const bootstrap = useCallback(async () => {
    try {
      const response = await fetch("/api/auth/refresh", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!response.ok) {
        setUser(null);
        return;
      }
      const data = (await response.json()) as AuthResponse;
      if (data.access_token && data.user) {
        setAccessToken(data.access_token);
        setUser(data.user);
      } else {
        setUser(null);
      }
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    void bootstrap();
    return () => setUnauthorizedHandler(null);
  }, [bootstrap]);

  useEffect(() => {
    if (user?.has_avatar) {
      void refreshAvatar();
    } else {
      replaceAvatarUrl(null);
    }
  }, [user?.id, user?.has_avatar, refreshAvatar, replaceAvatarUrl]);

  const login = useCallback(async (jobId: string, password: string) => {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      cache: "no-store",
      body: JSON.stringify({ job_id: jobId, password }),
    });
    const data = (await response.json()) as AuthResponse & {
      errors?: { field: string; message: string }[];
    };
    if (!response.ok) {
      const fieldErrors = Object.fromEntries(
        (data.errors ?? []).map((item) => [item.field, item.message]),
      );
      throw new ApiError(
        response.status,
        data.detail ?? "Could not sign in. Please try again.",
        data.code ?? "login_failed",
        fieldErrors,
      );
    }
    if (data.access_token && data.user) {
      setAccessToken(data.access_token);
      setUser(data.user);
      return data.user;
    }
    throw new ApiError(500, "The server returned an unexpected response.");
  }, []);

  const logout = useCallback(async () => {
    try {
      const token = (await import("@/lib/api")).getAccessToken();
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      });
    } finally {
      setAccessToken(null);
      setUser(null);
      window.location.href = "/login";
    }
  }, []);

  const refreshUser = useCallback(async () => {
    await bootstrap();
  }, [bootstrap]);

  const uploadAvatar = useCallback(
    async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const updated = await api.upload<UserMe>("/auth/me/avatar", form);
      setUser(updated);
      await refreshAvatar();
    },
    [refreshAvatar],
  );

  const removeAvatar = useCallback(async () => {
    const updated = await api.delete<UserMe>("/auth/me/avatar");
    setUser(updated);
    replaceAvatarUrl(null);
  }, [replaceAvatarUrl]);

  const can = useCallback(
    (group: string, action: PermissionAction) => {
      const flags = user?.permissions?.[group];
      if (!flags) return false;
      if (action === "view") return flags.view || flags.view_all;
      if (action === "view_all") return flags.view_all;
      return flags[action];
    },
    [user],
  );

  const value = useMemo(
    () => ({
      user,
      loading,
      avatarUrl,
      login,
      logout,
      can,
      refreshUser,
      refreshAvatar,
      uploadAvatar,
      removeAvatar,
    }),
    [user, loading, avatarUrl, login, logout, can, refreshUser, refreshAvatar, uploadAvatar, removeAvatar],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return context;
}

export function canViewSettings(user: UserMe | null): boolean {
  if (!user) return false;
  return ["settings", "user_management", "roles_permissions", "approvals", "audit_logs", "integrations"].some(
    (group) => Boolean(user.permissions[group]?.view || user.permissions[group]?.view_all),
  );
}
