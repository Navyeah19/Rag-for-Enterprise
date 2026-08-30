import { createContext, useContext, useState, useCallback, useEffect } from 'react';
import {
  login as loginApi,
  logout as logoutApi,
  getMe,
  getAccessToken,
  clearAuthTokens,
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
  const [authLoading, setAuthLoading] = useState(Boolean(getAccessToken()));
  const [theme, setTheme] = useState(() => localStorage.getItem(THEME_KEY) || 'dark');

  const applyTheme = useCallback((nextTheme) => {
    document.documentElement.setAttribute('data-theme', nextTheme);
  }, []);

  useEffect(() => {
    applyTheme(theme);
    localStorage.setItem(THEME_KEY, theme);
  }, [theme, applyTheme]);

  const restoreUser = useCallback(async () => {
    if (!getAccessToken()) return null;
    try {
      const current = await getMe();
      setUser(current);
      localStorage.setItem('querya.user', JSON.stringify(current));
      return current;
    } catch {
      clearAuthTokens();
      setUser(null);
      localStorage.removeItem('querya.user');
      return null;
    }
  }, []);

  useEffect(() => {
    if (getAccessToken()) {
      restoreUser().finally(() => setAuthLoading(false));
    } else {
      setAuthLoading(false);
    }
  }, [restoreUser]);

  useEffect(() => {
    const onUnauthorized = () => {
      setUser(null);
      localStorage.removeItem('querya.user');
    };
    window.addEventListener('querya:unauthorized', onUnauthorized);
    return () => window.removeEventListener('querya:unauthorized', onUnauthorized);
  }, []);

  const login = useCallback(async (email, password) => {
    const data = await loginApi(email, password);
    setUser(data.user);
    localStorage.setItem('querya.user', JSON.stringify(data.user));
    return data.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await logoutApi();
    } finally {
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
