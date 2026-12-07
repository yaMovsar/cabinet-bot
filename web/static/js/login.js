// Вход через бота: сайт показывает код, бот просит подтвердить вход.
import { h, clear, api } from './core.js';

export function renderLogin(onSuccess) {
  const body = h('div', { class: 'login-body' });
  const card = h('div', { class: 'login-card' },
    h('div', { class: 'brand brand-login' }, h('span', { class: 'brand-mark' }, 'Ц'), h('span', null, 'Цех', h('small', null, 'панель управления'))),
    body);
  let timer = null;
  let deadline = 0;
  let current = null;   // вход, который ждём; после «Отмена» старые ответы игнорируются

  const stop = () => { if (timer) clearTimeout(timer); timer = null; current = null; };

  function showStart(note = null) {
    stop();
    clear(body).append(...[
      h('h1', null, 'Вход'),
      h('p', { class: 'muted' }, 'Вход подтверждается в Telegram-боте цеха. Открыть панель могут только администраторы.'),
      note ? h('p', { class: 'login-note' }, note) : null,
      h('button', { class: 'btn btn-primary btn-wide', type: 'button', onClick: start }, 'Войти через Telegram'),
    ].filter(Boolean));
  }

  async function start() {
    clear(body).append(h('p', { class: 'muted' }, 'Готовлю вход…'));
    let data;
    try {
      data = await api('POST', '/api/auth/start');
    } catch (err) {
      return showStart(err.message);
    }
    deadline = Date.now() + data.expires_in * 1000;
    const status = h('p', { class: 'login-status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Ждём подтверждения в боте…');
    clear(body).append(
      h('h1', null, 'Подтвердите вход'),
      h('ol', { class: 'login-steps' },
        h('li', null, 'Откройте бота по кнопке ниже и нажмите «Старт».'),
        h('li', null, 'Проверьте, что бот показывает этот же код, и нажмите «Войти».')),
      h('div', { class: 'login-code', 'aria-label': 'Код для сверки' }, data.code.split('').map((d) => h('span', null, d))),
      h('a', { class: 'btn btn-primary btn-wide', href: data.link, target: '_blank', rel: 'noopener' }, 'Открыть бота'),
      status,
      h('button', { class: 'btn btn-ghost btn-wide', type: 'button', onClick: () => showStart(null) }, 'Отмена'));
    current = data.nonce;
    poll(data.nonce);
  }

  async function poll(nonce) {
    if (nonce !== current) return;
    if (Date.now() > deadline) return showStart('Время на вход вышло. Попробуйте ещё раз.');
    try {
      const res = await api('GET', `/api/auth/poll?nonce=${encodeURIComponent(nonce)}`);
      if (nonce !== current) return;
      if (res.status === 'ok') return onSuccess();
      if (res.status === 'denied') return showStart('Вход отклонён в боте.');
      if (res.status === 'expired') return showStart('Ссылка устарела. Попробуйте ещё раз.');
    } catch { /* сеть моргнула — пробуем ещё */ }
    if (nonce !== current) return;
    timer = setTimeout(() => poll(nonce), 2000);
  }

  showStart();
  return h('div', { class: 'login' }, card);
}
