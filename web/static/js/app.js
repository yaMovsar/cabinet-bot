// Каркас: боковое меню, заголовок страницы с выбором месяца, переходы по #адресам.
import { h, s, clear, api, AuthError, monthTitle, shiftMonth, toastError, loading, ROLE_TITLES } from './core.js';
import { renderLogin } from './login.js';
import * as dashboard from './dashboard.js';
import * as workers from './workers.js';
import * as workerPage from './worker.js';
import * as entries from './entries.js';
import * as catalog from './catalog.js';
import * as payroll from './payroll.js';
import * as broadcast from './broadcast.js';

const ICONS = {
  home: 'M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z',
  people: 'M16 19v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 17.5V19M10 10.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M20 19v-1.5a3.5 3.5 0 0 0-2.5-3.35M15.5 3.65a3.5 3.5 0 0 1 0 6.7',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
  tag: 'M3 12V4a1 1 0 0 1 1-1h8l9 9-9 9zM7.5 7.5h.01',
  wallet: 'M3 7a2 2 0 0 1 2-2h13v4M3 7v11a2 2 0 0 0 2 2h15V9H5a2 2 0 0 1-2-2M16 14.5h.01',
  send: 'M21 3 10 14M21 3l-7 18-4-7-7-4z',
  logout: 'M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3M10 17l5-5-5-5M15 12H4',
};

export function icon(name) {
  return s('svg', { class: 'icon', viewBox: '0 0 24 24', 'aria-hidden': 'true' },
    s('path', { d: ICONS[name] }));
}

const NAV = [
  { path: '', title: 'Главная', icon: 'home' },
  { path: 'workers', title: 'Работники', icon: 'people' },
  { path: 'payroll', title: 'Зарплата', icon: 'wallet' },
  { path: 'entries', title: 'Журнал работ', icon: 'list' },
  { path: 'catalog', title: 'Прайс и категории', icon: 'tag' },
  { path: 'broadcast', title: 'Рассылка', icon: 'send' },
];

const currentMonth = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
};

const state = {
  me: null,
  month: sessionStorage.getItem('month') || currentMonth(),
};

const app = document.getElementById('app');
let shell = null;
let renderToken = 0;

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  return { parts: path.split('/').filter(Boolean), query: new URLSearchParams(qs || '') };
}

function resolve({ parts }) {
  if (parts[0] === 'workers' && parts[1]) return { page: workerPage, params: { id: parts[1] }, nav: 'workers' };
  if (parts[0] === 'workers') return { page: workers, nav: 'workers' };
  if (parts[0] === 'entries') return { page: entries, nav: 'entries' };
  if (parts[0] === 'catalog') return { page: catalog, nav: 'catalog' };
  if (parts[0] === 'payroll') return { page: payroll, nav: 'payroll' };
  if (parts[0] === 'broadcast') return { page: broadcast, nav: 'broadcast' };
  return { page: dashboard, nav: '' };
}

export function navigate(path) {
  location.hash = `#/${path}`;
}

function buildShell() {
  const navLinks = NAV.map((item) =>
    h('a', { class: 'nav-link', href: `#/${item.path}`, 'data-nav': item.path }, icon(item.icon), h('span', null, item.title)));

  const monthLabel = h('span', { class: 'month-label' });
  const monthSwitch = h('div', { class: 'month-switch' },
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Предыдущий месяц', onClick: () => setMonth(shiftMonth(state.month, -1)) }, '‹'),
    monthLabel,
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Следующий месяц', onClick: () => setMonth(shiftMonth(state.month, 1)) }, '›'));
  const thisMonthBtn = h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onClick: () => setMonth(currentMonth()) }, 'Текущий');

  const title = h('h1', { class: 'page-title' });
  const subtitle = h('div', { class: 'page-subtitle' });
  const actions = h('div', { class: 'page-actions' });
  const content = h('div', { class: 'page-content' });

  const logout = h('button', { class: 'nav-link nav-logout', type: 'button', onClick: doLogout }, icon('logout'), h('span', null, 'Выйти'));

  const root = h('div', { class: 'layout' },
    h('aside', { class: 'sidebar' },
      h('div', { class: 'brand' }, h('span', { class: 'brand-mark' }, 'Ц'), h('span', null, 'Цех', h('small', null, 'панель управления'))),
      h('nav', { class: 'nav' }, navLinks),
      h('div', { class: 'sidebar-foot' },
        h('div', { class: 'me' },
          h('div', { class: 'me-name' }, state.me.name),
          h('div', { class: 'me-role' }, ROLE_TITLES[state.me.role] || '')),
        logout)),
    h('main', { class: 'main' },
      h('header', { class: 'page-head' },
        h('div', { class: 'page-head-text' }, title, subtitle),
        h('div', { class: 'page-head-tools' }, actions, h('div', { class: 'month-tools' }, thisMonthBtn, monthSwitch))),
      content));

  return { root, navLinks, monthLabel, monthTools: monthSwitch.parentElement, thisMonthBtn, title, subtitle, actions, content };
}

function setMonth(month) {
  state.month = month;
  sessionStorage.setItem('month', month);
  render();
}

async function doLogout() {
  try {
    await api('POST', '/api/auth/logout');
  } catch { /* всё равно выходим */ }
  location.hash = '';
  location.reload();
}

async function render({ keepScroll = false } = {}) {
  if (!shell) return;
  const route = resolve(parseHash());
  const token = ++renderToken;
  const scroll = window.scrollY;

  shell.navLinks.forEach((a) => a.classList.toggle('active', a.dataset.nav === route.nav));
  const monthly = route.page.monthly !== false;
  shell.monthTools.hidden = !monthly;
  shell.monthLabel.textContent = monthTitle(state.month);
  shell.thisMonthBtn.hidden = state.month === currentMonth();
  clear(shell.actions);
  shell.title.textContent = route.page.title || '';
  shell.subtitle.textContent = '';
  if (!keepScroll) clear(shell.content).append(loading());

  const ctx = {
    month: state.month,
    params: route.params || {},
    query: parseHash().query,
    me: state.me,
    navigate,
    setMonth,
    refresh: () => render({ keepScroll: true }),
    setTitle: (title, subtitle) => {
      if (token !== renderToken) return;
      shell.title.textContent = title;
      shell.subtitle.textContent = subtitle || '';
      document.title = `${title} — Цех`;
    },
    setActions: (...nodes) => {
      if (token !== renderToken) return;
      clear(shell.actions).append(...nodes.flat().filter(Boolean));
    },
    isCurrent: () => token === renderToken,
  };
  document.title = `${route.page.title || 'Панель'} — Цех`;

  try {
    const node = await route.page.render(ctx);
    if (token !== renderToken) return;
    clear(shell.content).append(node);
    if (keepScroll) window.scrollTo(0, scroll);
    else window.scrollTo(0, 0);
  } catch (err) {
    if (token !== renderToken || err instanceof AuthError) return;
    clear(shell.content).append(h('div', { class: 'error-box' },
      h('strong', null, 'Не удалось загрузить страницу'),
      h('span', null, err.message),
      h('button', { class: 'btn', type: 'button', onClick: () => render() }, 'Повторить')));
  }
}

function showLogin() {
  shell = null;
  clear(app).append(renderLogin(() => boot()));
}

async function boot() {
  clear(app).append(h('div', { class: 'boot' }, loading()));
  try {
    state.me = await api('GET', '/api/me');
  } catch (err) {
    if (err instanceof AuthError) return showLogin();
    clear(app).append(h('div', { class: 'boot' }, h('div', { class: 'error-box' },
      h('strong', null, 'Сервер недоступен'), h('span', null, err.message),
      h('button', { class: 'btn', type: 'button', onClick: boot }, 'Повторить'))));
    return;
  }
  shell = buildShell();
  clear(app).append(shell.root);
  render();
}

window.addEventListener('hashchange', () => render());
window.addEventListener('cabinet:auth', () => { if (shell) showLogin(); });
window.addEventListener('error', (e) => toastError(e.error || e.message));
boot();
