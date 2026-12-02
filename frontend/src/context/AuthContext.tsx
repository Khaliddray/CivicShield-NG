import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import api, {
  clearSession,
  getAccessToken,
  onUnauthorized,
  setSession,
  setStoredUser,
  USER_KEY,
} from '../api/client';
import { isInstitutionalUser as checkInstitutional, normalizeUser } from '../auth/contract';
import type { User, UserRole } from '../types';

interface AuthContextType {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  isInstitutionalUser: boolean;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: {
    email: string;
    password: string;
    full_name: string;
    phone_number?: string;
    state_of_residence?: string;
  }) => Promise<void>;
  logout: () => Promise<void>;
  hasRole: (role: UserRole) => boolean;
  hasPermission: (permission: string) => boolean;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

function storedUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? normalizeUser(JSON.parse(raw)) : null;
  } catch {
    localStorage.removeItem(USER_KEY);
    return null;
  }
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(() => storedUser());
  const [token, setToken] = useState<string | null>(() => getAccessToken());
  const [isLoading, setIsLoading] = useState<boolean>(Boolean(getAccessToken()));

  /** Apply the backend TokenResponse / UserOut envelope through one normalizer. */
  const applySession = useCallback((envelopeData: unknown) => {
    const payload = envelopeData as {
      access_token?: string;
      refresh_token?: string;
      user?: unknown;
    };
    const normalized = normalizeUser(payload?.user ?? payload);
    if (!normalized || !payload?.access_token) {
      throw new Error('Authentication response did not contain a valid session.');
    }
    setSession(payload.access_token, payload.refresh_token);
    setStoredUser(payload.user ?? normalized);
    setToken(payload.access_token);
    setUser(normalized);
    setIsLoading(false);
  }, []);

  const refreshUser = useCallback(async () => {
    try {
      const res = await api.get('/auth/me');
      const normalized = normalizeUser(res.data?.data);
      if (!normalized) {
        clearSession();
        return;
      }
      setStoredUser(res.data.data);
      setUser(normalized);
      setToken(getAccessToken());
    } catch {
      clearSession();
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (token) {
      void refreshUser();
    } else {
      setIsLoading(false);
    }
  }, [token, refreshUser]);

  // Keep React state in lockstep when the HTTP layer clears an invalid session.
  useEffect(
    () =>
      onUnauthorized(() => {
        setToken(null);
        setUser(null);
        setIsLoading(false);
      }),
    [],
  );

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await api.post('/auth/login', { email, password });
      applySession(res.data?.data);
    },
    [applySession],
  );

  const register = useCallback(
    async (payload: {
      email: string;
      password: string;
      full_name: string;
      phone_number?: string;
      state_of_residence?: string;
    }) => {
      await api.post('/auth/register', payload);
      await login(payload.email, payload.password);
    },
    [login],
  );

  const logout = useCallback(async () => {
    // Best-effort server-side revocation/ledger entry; local state is always cleared.
    try {
      await api.post('/auth/logout');
    } catch {
      // Session may already be invalid; clearing locally remains authoritative.
    }
    clearSession();
    setToken(null);
    setUser(null);
  }, []);

  const hasRole = useCallback(
    (role: UserRole) => user?.roles?.includes(role) ?? false,
    [user],
  );

  const hasPermission = useCallback(
    (permission: string) => user?.permissions?.includes(permission) ?? false,
    [user],
  );

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        isAuthenticated: Boolean(token && user),
        isInstitutionalUser: checkInstitutional(user),
        isLoading,
        login,
        register,
        logout,
        hasRole,
        hasPermission,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
