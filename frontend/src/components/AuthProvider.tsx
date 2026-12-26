"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import type { AuthUser } from "@/lib/types";

interface AuthContextValue {
  user: AuthUser | null;
  wsToken: string | null;
  loading: boolean;
  refresh: () => Promise<void>;
  login: (email: string, password: string) => Promise<AuthUser>;
  register: (email: string, password: string, fullName: string) => Promise<AuthUser>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [wsToken, setWsToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const data = await apiFetch<{ user: AuthUser | null; ws_token?: string }>("/api/auth/me/");
      setUser(data.user);
      setWsToken(data.ws_token ?? null);
    } catch {
      setUser(null);
      setWsToken(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const login = useCallback(async (email: string, password: string) => {
    const data = await apiFetch<{ user: AuthUser; ws_token: string }>("/api/auth/login/", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    setUser(data.user);
    setWsToken(data.ws_token);
    return data.user;
  }, []);

  const register = useCallback(async (email: string, password: string, fullName: string) => {
    const data = await apiFetch<{ user: AuthUser; ws_token: string }>("/api/auth/register/", {
      method: "POST",
      body: JSON.stringify({ email, password, full_name: fullName }),
    });
    setUser(data.user);
    setWsToken(data.ws_token);
    return data.user;
  }, []);

  const logout = useCallback(async () => {
    await apiFetch("/api/auth/logout/", { method: "POST" });
    setUser(null);
    setWsToken(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, wsToken, loading, refresh, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
