'use strict';

const get = id => document.getElementById(id);
let csrf = '';
const workspacePath = () => ['/mobile', '/branding'].includes(location.pathname) ? location.pathname : '/';

function item(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function feedback(message, error = false, target = 'feedback') {
  const line = get(target);
  line.hidden = !message;
  line.textContent = message;
  line.classList.toggle('error', error);
}

async function request(path, data) {
  const options = data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Builder-Token': csrf},
    body: JSON.stringify(data),
  };
  const result = await fetch(path, options);
  if (result.status === 401 && path !== '/api/login') {
    const next = workspacePath();
    location.replace(`/sign-in?next=${encodeURIComponent(next)}`);
    throw new Error('Sign in to open the workspace.');
  }
  const payload = await result.json();
  if (!result.ok) throw new Error(payload.error || 'The workspace could not finish this request.');
  return payload;
}

function setSession(state, feedbackId) {
  csrf = state.csrf;
  const signOut = get('sign-out');
  signOut.disabled = false;
  signOut.addEventListener('click', async () => {
    signOut.disabled = true;
    try {
      await request('/api/logout', {});
      const next = workspacePath();
      location.replace(`/sign-in?next=${encodeURIComponent(next)}`);
    } catch (error) {
      signOut.disabled = false;
      feedback(error.message, true, feedbackId);
    }
  });
}
