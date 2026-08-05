/* QuizForge API client.
 *
 * This file is the seam between the frontend and the backend. Every page talks
 * to the server through it and never reads data out of the HTML, so replacing
 * templates/ with a React app means reimplementing this one module.
 */

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

const api = {
  async request(method, path, body, isForm = false) {
    const opts = {
      method,
      credentials: 'include',
      headers: isForm ? {} : { 'Content-Type': 'application/json' },
    };
    if (body !== undefined) {
      opts.body = isForm ? body : JSON.stringify(body);
    }

    const res = await fetch(path, opts);

    if (res.status === 401) {
      window.location.href = '/';
      throw new ApiError('Not signed in', 401);
    }

    const text = await res.text();
    const data = text ? JSON.parse(text) : null;

    if (!res.ok) {
      throw new ApiError((data && data.detail) || `Request failed (${res.status})`, res.status);
    }
    return data;
  },

  get(path) { return this.request('GET', path); },
  post(path, body) { return this.request('POST', path, body); },
  postForm(path, formData) { return this.request('POST', path, formData, true); },
};

/* Show the signed-in student in the header. Does nothing on the start page,
 * where nobody is signed in yet. */
async function showWho() {
  const el = document.getElementById('who');
  if (!el) return;
  try {
    const res = await fetch('/api/me', { credentials: 'include' });
    if (!res.ok) return;
    const me = await res.json();
    el.textContent = `${me.name} · Class ${me.class_level}`;
  } catch (e) {
    /* offline or not signed in — the header just stays empty */
  }
}

function showError(id, message) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = message;
  el.classList.remove('hidden');
}

function hideError(id) {
  const el = document.getElementById(id);
  if (el) el.classList.add('hidden');
}

/* Escape anything that came from a PDF before putting it in innerHTML. */
function esc(text) {
  const div = document.createElement('div');
  div.textContent = text == null ? '' : text;
  return div.innerHTML;
}

document.addEventListener('DOMContentLoaded', showWho);
