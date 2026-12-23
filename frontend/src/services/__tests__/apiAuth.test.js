import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import axios from 'axios';
import api, {
  API_URL,
  getMe,
  login,
  logout,
  setAccessToken,
  clearAccessToken,
  getAccessToken,
  streamKnowledgeChat,
} from '../api';

const ok = (config, data) => ({ data, status: 200, statusText: 'OK', headers: {}, config });

const unauthorized = (config) => ({
  config,
  response: { status: 401, data: { detail: 'expired' }, headers: {}, config },
});

const csrfCookie = () => {
  const match = document.cookie.match(/(?:^|; )querya_csrf=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : null;
};

describe('auth cookie transport', () => {
  beforeEach(() => {
    document.cookie = 'querya_csrf=csrf-token; path=/';
    clearAccessToken();
  });

  afterEach(() => {
    delete api.defaults.adapter;
    vi.restoreAllMocks();
  });

  it('sends credentials and the CSRF header on unsafe requests', async () => {
    let captured;
    api.defaults.adapter = async (config) => {
      captured = config;
      return ok(config, { ok: true });
    };

    await api.post('/auth/logout');

    expect(captured.withCredentials).toBe(true);
    expect(captured.headers['X-CSRF-Token']).toBe('csrf-token');
  });

  it('does not attach the CSRF header to safe requests', async () => {
    let captured;
    api.defaults.adapter = async (config) => {
      captured = config;
      return ok(config, {});
    };

    await api.get('/auth/me');

    expect(captured.withCredentials).toBe(true);
    expect(captured.headers['X-CSRF-Token']).toBeUndefined();
  });

  it('attaches the current CSRF cookie to the actual Axios refresh request', async () => {
    // Rotate the cookie after module load to prove the header is read at
    // request time rather than captured once when the module was imported.
    document.cookie = 'querya_csrf=rotated-csrf-token; path=/';

    const calls = [];
    api.defaults.adapter = async (config) => {
      calls.push(config);
      if (calls.length === 1) throw unauthorized(config);
      if (calls.length === 2) return ok(config, { access_token: 'refreshed-access' });
      return ok(config, { email: 'user@example.com' });
    };

    const me = await getMe();

    expect(me.email).toBe('user@example.com');
    expect(calls).toHaveLength(3);

    const refresh = calls[1];
    expect(refresh.url).toBe('/auth/refresh');
    expect(refresh.baseURL).toBe(API_URL);
    expect((refresh.method || '').toLowerCase()).toBe('post');
    expect(refresh.data).toBeUndefined();
    expect(refresh.withCredentials).toBe(true);
    expect(refresh.headers['X-CSRF-Token']).toBe('rotated-csrf-token');
    expect(refresh.headers['X-CSRF-Token']).toBe(csrfCookie());
  });

  it('does not recursively refresh when the refresh request itself returns 401', async () => {
    const calls = [];
    api.defaults.adapter = async (config) => {
      calls.push(config);
      throw unauthorized(config);
    };

    await expect(getMe()).rejects.toThrow();

    expect(calls).toHaveLength(2);
    expect(calls[0].url).toBe('/auth/me');
    expect(calls[1].url).toBe('/auth/refresh');
    expect(calls[1]._skipAuthRefresh).toBe(true);
    expect(calls[1].headers['X-CSRF-Token']).toBe('csrf-token');
  });

  it('does not store access or refresh tokens in localStorage', async () => {
    api.defaults.adapter = async (config) => {
      if (config.url === '/auth/refresh') return ok(config, { access_token: 'refreshed-access' });
      if (config.url === '/auth/me' && config._retried) return ok(config, { email: 'user@example.com' });
      throw unauthorized(config);
    };

    localStorage.clear();
    sessionStorage.clear();
    await getMe();

    expect(localStorage.getItem('querya.access_token')).toBeNull();
    expect(localStorage.getItem('querya.refresh_token')).toBeNull();
    expect(sessionStorage.getItem('querya.access_token')).toBeNull();
    expect(sessionStorage.getItem('querya.refresh_token')).toBeNull();
  });
});

describe('in-memory bearer token', () => {
  beforeEach(() => {
    document.cookie = 'querya_csrf=csrf-token; path=/';
    clearAccessToken();
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => {
    delete api.defaults.adapter;
    vi.restoreAllMocks();
  });

  it('keeps the login token in memory and attaches it as Bearer', async () => {
    vi.spyOn(axios, 'post').mockResolvedValue({
      data: { access_token: 'login-token', user: { id: 'u-1' } },
    });

    await login('user@example.com', 'secret-password');
    expect(getAccessToken()).toBe('login-token');

    let captured;
    api.defaults.adapter = async (config) => {
      captured = config;
      return ok(config, { email: 'user@example.com' });
    };
    await api.get('/auth/me');

    expect(captured.headers.Authorization).toBe('Bearer login-token');
    expect(localStorage.getItem('querya.access_token')).toBeNull();
    expect(sessionStorage.getItem('querya.access_token')).toBeNull();
    expect(document.cookie).not.toContain('login-token');
  });

  it('does not attach an Authorization header without a token', async () => {
    let captured;
    api.defaults.adapter = async (config) => {
      captured = config;
      return ok(config, {});
    };

    await api.get('/auth/me');

    expect(captured.headers.Authorization).toBeUndefined();
  });

  it('replaces the in-memory token after a refresh', async () => {
    setAccessToken('stale-token');
    const calls = [];
    api.defaults.adapter = async (config) => {
      calls.push(config);
      if (config.url === '/auth/refresh') return ok(config, { access_token: 'fresh-token' });
      if (config._retried) return ok(config, { email: 'user@example.com' });
      throw unauthorized(config);
    };

    await getMe();

    expect(getAccessToken()).toBe('fresh-token');
    expect(calls[0].headers.Authorization).toBe('Bearer stale-token');
    expect(calls[1].url).toBe('/auth/refresh');
    expect(calls[1].headers.Authorization).toBeUndefined();
    expect(calls[2].headers.Authorization).toBe('Bearer fresh-token');
  });

  it('clears the token and notifies listeners when refresh fails', async () => {
    setAccessToken('stale-token');
    const onUnauthorized = vi.fn();
    window.addEventListener('querya:unauthorized', onUnauthorized);
    api.defaults.adapter = async (config) => {
      throw unauthorized(config);
    };

    await expect(getMe()).rejects.toThrow();

    expect(getAccessToken()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    window.removeEventListener('querya:unauthorized', onUnauthorized);
  });

  it('clears the token on logout', async () => {
    setAccessToken('login-token');
    api.defaults.adapter = async (config) => ok(config, { message: 'Logged out' });

    await logout();

    expect(getAccessToken()).toBeNull();
  });

  it('clears the token even when the logout request fails', async () => {
    setAccessToken('login-token');
    api.defaults.adapter = async (config) => {
      throw { config, response: { status: 500, data: { detail: 'boom' } } };
    };

    await expect(logout()).rejects.toThrow();
    expect(getAccessToken()).toBeNull();
  });

  it('sends the Bearer header on native fetch SSE requests', async () => {
    setAccessToken('sse-token');
    const payload = new TextEncoder().encode(`${JSON.stringify({ type: 'done' })}\n`);
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(payload);
        controller.close();
      },
    });
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue({ ok: true, body: stream });

    const onDone = vi.fn();
    await streamKnowledgeChat('hello', null, null, null, onDone);

    const [, options] = fetchSpy.mock.calls[0];
    expect(options.credentials).toBe('include');
    expect(options.headers.Authorization).toBe('Bearer sse-token');
    expect(options.headers['X-CSRF-Token']).toBe('csrf-token');
    expect(onDone).toHaveBeenCalled();
  });
});
