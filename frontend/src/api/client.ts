import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';

export const TOKEN_KEY = 'civicshield_token';
export const REFRESH_TOKEN_KEY = 'civicshield_refresh_token';
export const USER_KEY = 'civicshield_user';

interface RetryableRequestConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

/** Subscribe to terminal authentication failures (refresh failed / credentials cleared). */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

function emitUnauthorized(): void {
  unauthorizedListeners.forEach((listener) => {
    try {
      listener();
    } catch (error) {
      console.error('Unauthorized listener failed:', error);
    }
  });
}

export function getAccessToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_TOKEN_KEY);
}

export function setSession(accessToken: string, refreshToken?: string | null): void {
  localStorage.setItem(TOKEN_KEY, accessToken);
  if (refreshToken) {
    localStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
  }
}

export function setStoredUser(raw: unknown): void {
  localStorage.setItem(USER_KEY, JSON.stringify(raw));
}

/** Clear all client-side session state and notify React context. */
export function clearSession(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  emitUnauthorized();
}

const api = axios.create({
  baseURL: '/api/v1',
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use(
  (config) => {
    const token = getAccessToken();
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error),
);

const AUTH_ENDPOINTS = ['/auth/login', '/auth/register', '/auth/refresh'];

// A single in-flight refresh prevents concurrent 401s from rotating the token
// multiple times and creating inconsistent sessions across tabs/requests.
let refreshPromise: Promise<boolean> | null = null;

async function refreshSession(): Promise<boolean> {
  const refreshToken = getRefreshToken();
  if (!refreshToken) return false;

  try {
    // Use fetch directly so the refresh call does not re-enter our interceptors.
    const response = await fetch('/api/v1/auth/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (!response.ok) return false;

    const envelope = await response.json();
    const data = envelope?.data;
    if (!data?.access_token) return false;

    setSession(data.access_token, data.refresh_token ?? refreshToken);
    if (data.user) setStoredUser(data.user);
    return true;
  } catch (error) {
    console.error('Session refresh failed:', error);
    return false;
  }
}

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError<{ detail?: string; message?: string }>) => {
    const original = error.config as RetryableRequestConfig | undefined;
    const url = original?.url ?? '';
    const isAuthEndpoint = AUTH_ENDPOINTS.some((endpoint) => url.includes(endpoint));

    if (
      error.response?.status === 401 &&
      original &&
      !original._retry &&
      !isAuthEndpoint
    ) {
      original._retry = true;
      if (!refreshPromise) {
        refreshPromise = refreshSession().finally(() => {
          refreshPromise = null;
        });
      }
      if (await refreshPromise) {
        original.headers.Authorization = `Bearer ${getAccessToken()}`;
        return api(original);
      }
      clearSession();
    }

    return Promise.reject(error);
  },
);

export default api;
