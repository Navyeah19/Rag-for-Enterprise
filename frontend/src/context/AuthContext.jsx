import { createContext, useContext, useState, useCallback, useEffect, useRef } from 'react';
import {
  login as loginApi,
  logout as logoutApi,
  getMe,
  setAccessToken,
  clearAccessToken,
} from '../services/api';

const THEME_KEY = 'querya.theme';

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(() => {
    try {
      const raw = localStorage.getItem('querya.user');
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });
  const [authLoading, setAuthLoading] = useState(true);
  const [theme, setTheme] = useState(() => localStorage.getItem(THEME_KEY) || 'dark');

  const applyTheme = useCallback((nextTheme) => {
    document.documentElement.setAttribute('data-theme', nextTheme);
  }, []);

  useEffect(() => {
    applyTheme(theme);
    localStorage.setItem(THEME_KEY, theme);
  }, [theme, applyTheme]);

  const restoreUser = useCallback(async () => {
    try {
      const current = await getMe();
      setUser(current);
      localStorage.setItem('querya.user', JSON.stringify(current));
      return current;
    } catch {
      setUser(null);
      localStorage.removeItem('querya.user');
      clearAccessToken();
      return null;
    }
  }, []);

  // StrictMode mounts effects twice in development; restoring once keeps the
  // session probe (and any token refresh it triggers) from firing repeatedly.
  const restoreStartedRef = useRef(false);

  useEffect(() => {
    if (restoreStartedRef.current) return;
    restoreStartedRef.current = true;
    restoreUser().finally(() => setAuthLoading(false));
  }, [restoreUser]);

  useEffect(() => {
    const onUnauthorized = () => {
      clearAccessToken();
      setUser(null);
      localStorage.removeItem('querya.user');
    };
    window.addEventListener('querya:unauthorized', onUnauthorized);
    return () => window.removeEventListener('querya:unauthorized', onUnauthorized);
  }, []);

  const login = useCallback(async (email, password) => {
    const data = await loginApi(email, password);
    setAccessToken(data?.access_token);
    setUser(data.user);
    localStorage.setItem('querya.user', JSON.stringify(data.user));
    return data.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await logoutApi();
    } finally {
      clearAccessToken();
      setUser(null);
      localStorage.removeItem('querya.user');
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme((current) => (current === 'dark' ? 'light' : 'dark'));
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        setUser,
        authLoading,
        restoreUser,
        isAuthenticated: Boolean(user),
        login,
        logout,
        theme,
        toggleTheme,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
};
