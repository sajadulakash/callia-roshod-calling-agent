// Small fetch wrapper for the Callia API.
// - Sends the session cookie (credentials: 'include').
// - Sends X-CSRF-Token (copied from the readable `callia_csrf` cookie) on writes.
// - Throws ApiError with {status, code, message} so screens can show the server's reason.
// - On 401 (not logged in) sends the user to the login page.

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message || 'Something went wrong.');
    this.status = status;
    this.code = code || 'ERROR';
  }
}

function readCookie(name) {
  const match = document.cookie.split('; ').find((c) => c.startsWith(name + '='));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : '';
}

function buildQuery(params) {
  if (!params) return '';
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') qs.set(k, String(v));
  });
  const s = qs.toString();
  return s ? `?${s}` : '';
}

export async function request(method, path, { body, params, skipAuthRedirect, form } = {}) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined && !form) headers['Content-Type'] = 'application/json';
  if (method !== 'GET') headers['X-CSRF-Token'] = readCookie('callia_csrf');

  let res;
  try {
    res = await fetch(`/api${path}${buildQuery(params)}`, {
      method,
      headers,
      credentials: 'include',
      body: form || (body !== undefined ? JSON.stringify(body) : undefined),
    });
  } catch {
    throw new ApiError(0, 'NETWORK', 'Cannot reach the Callia server. Check your connection.');
  }

  let data = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (res.status === 401 && !skipAuthRedirect) {
    if (window.location.pathname !== '/login') {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.assign(`/login?next=${next}`);
    }
    throw new ApiError(401, 'NOT_LOGGED_IN', 'Please log in again.');
  }

  if (!res.ok) {
    // Accept both {code, message} and FastAPI's {detail: {code, message}} / {detail: "..."}.
    let code = data?.code;
    let message = data?.message;
    if (!code && data?.detail) {
      if (typeof data.detail === 'object' && !Array.isArray(data.detail)) {
        code = data.detail.code;
        message = data.detail.message;
      } else if (typeof data.detail === 'string') {
        message = data.detail;
      } else if (Array.isArray(data.detail)) {
        code = 'INVALID_INPUT';
        message = data.detail.map((d) => d.msg).join('; ');
      }
    }
    throw new ApiError(res.status, code || `HTTP_${res.status}`, message || `Request failed (${res.status}).`);
  }
  return data;
}

export const api = {
  get: (path, params, opts) => request('GET', path, { params, ...opts }),
  post: (path, body, opts) => request('POST', path, { body: body ?? {}, ...opts }),
  upload: (path, form) => request('POST', path, { form }),
  patch: (path, body, opts) => request('PATCH', path, { body, ...opts }),
  put: (path, body, opts) => request('PUT', path, { body, ...opts }),
  del: (path, body, opts) => request('DELETE', path, { body, ...opts }),
};
