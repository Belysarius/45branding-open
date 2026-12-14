'use strict';

const nextPage = new URLSearchParams(location.search).get('next');
const button = get('login-button');
const buttonLabel = get('login-button-label');
const passwordInput = get('password');
const visibilityButton = get('password-visibility');

function showPassword(visible) {
  passwordInput.type = visible ? 'text' : 'password';
  visibilityButton.textContent = visible ? 'Hide' : 'Show';
  visibilityButton.setAttribute('aria-label', visible ? 'Hide password' : 'Show password');
}

if (nextPage === '/branding') {
  const theme = document.createElement('link');
  theme.rel = 'stylesheet';
  theme.href = '/branding.css';
  document.head.append(theme);
  document.body.classList.add('branding-auth');
  try {
    document.documentElement.classList.toggle('motion-paused', localStorage.getItem('branding-motion-paused') === 'true');
  } catch { /* Browser storage is optional. */ }
  document.title = 'Sign in · .45branding';
  document.querySelector('.brand').textContent = '.45branding';
  document.querySelector('.login .hint').textContent = 'Use the owner account for this studio.';
  get('login-art').hidden = false;
  get('login-arrow').hidden = false;
  visibilityButton.hidden = false;
  visibilityButton.addEventListener('click', () => showPassword(passwordInput.type === 'password'));
  button.classList.replace('primary', 'button');
  button.classList.add('dark');
}

get('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (button.disabled) return;
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  buttonLabel.textContent = 'Signing in…';
  feedback('');
  const password = passwordInput.value;
  passwordInput.value = '';
  showPassword(false);
  try {
    await request('/api/login', {username: get('username').value, password});
    location.replace('/branding');
  } catch (error) {
    feedback(error.message, true);
    button.disabled = false;
    button.removeAttribute('aria-busy');
    buttonLabel.textContent = 'Sign in';
    passwordInput.focus();
  }
});
