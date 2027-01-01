// Single fetch wrapper: same-origin cookies, in-memory CSRF token, typed errors, no POST retries.

const csrfByScope = {
  customer: null,
  approver: null,
};

const unauthorizedHandlers = {
  customer: null,
  approver: null,
};

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'request_failed', detail = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export function setCsrfToken(scope, token) {
  if (scope !== 'customer' && scope !== 'approver') return;
  csrfByScope[scope] = token || null;
}

export function getCsrfToken(scope) {
  return csrfByScope[scope] || null;
}

export function clearCsrfToken(scope) {
  if (scope === 'customer' || scope === 'approver') {
    csrfByScope[scope] = null;
  }
}

export function registerUnauthorizedHandler(scope, handler) {
  if (scope !== 'customer' && scope !== 'approver') return;
  unauthorizedHandlers[scope] = handler;
}

function defaultLoginPath(scope) {
  return scope === 'approver' ? '/app/approver/login' : '/app/login';
}

function inferScope(path, explicitScope) {
  if (explicitScope === 'customer' || explicitScope === 'approver') {
    return explicitScope;
  }
  return path.startsWith('/api/approver') ? 'approver' : 'customer';
}

function safeErrorMessage(status, rawDetail) {
  if (typeof rawDetail === 'string' && rawDetail.trim()) {
    // Guard against leaking internal codes if the backend ever passes one unexpectedly.
    if (/ESC-|Traceback|Exception/i.test(rawDetail)) {
      return 'Something went wrong. Please try again.';
    }
    return rawDetail;
  }
  if (status === 401) return 'Please sign in to continue.';
  if (status === 403) return 'You do not have permission to perform this action.';
  if (status === 404) return 'The requested item was not found.';
  if (status === 409) return 'This action conflicts with the current state. Please refresh.';
  return 'Unable to complete the request right now. Please try again.';
}

export async function apiRequest(
  path,
  { method = 'GET', body = undefined, scope = undefined, skipAuthRedirect = false } = {},
) {
  const resolvedScope = inferScope(path, scope);
  const upperMethod = method.toUpperCase();
  const headers = { Accept: 'application/json' };

  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (upperMethod === 'POST' || upperMethod === 'PUT' || upperMethod === 'PATCH' || upperMethod === 'DELETE') {
    const token = csrfByScope[resolvedScope];
    if (token) {
      headers['X-CSRF-Token'] = token;
    }
  }

  let response;
  try {
    response = await fetch(path, {
      method: upperMethod,
      credentials: 'same-origin',
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError('Network error. Please check your connection and try again.', {
      status: 0,
      code: 'network_error',
    });
  }

  const isJson = (response.headers.get('content-type') || '').includes('application/json');
  const data = isJson ? await response.json().catch(() => null) : null;

  if (!response.ok) {
    const detail = data && typeof data === 'object' ? data.detail : null;
    if (response.status === 401 && !skipAuthRedirect) {
      clearCsrfToken(resolvedScope);
      const handler = unauthorizedHandlers[resolvedScope];
      if (typeof handler === 'function') {
        handler();
      } else if (typeof window !== 'undefined') {
        const target = defaultLoginPath(resolvedScope);
        if (window.location.pathname !== target) {
          window.location.assign(target);
        }
      }
    }
    throw new ApiError(safeErrorMessage(response.status, detail), {
      status: response.status,
      code: response.status === 401 ? 'unauthorized' : 'http_error',
      detail,
    });
  }

  if (data && typeof data === 'object' && typeof data.csrf_token === 'string') {
    setCsrfToken(resolvedScope, data.csrf_token);
  }
  return data;
}
