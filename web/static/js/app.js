// Каркас: боковое меню, заголовок страницы с выбором месяца, переходы по #адресам.
import { h, clear, api, AuthError, monthTitle, shiftMonth, toastError, loading, ROLE_TITLES, icon, avatar } from './core.js';
import { renderLogin } from './login.js';
import * as dashboard from './dashboard.js';
import * as workers from './workers.js';
import * as workerPage from './worker.js';
import * as entries from './entries.js';
import * as catalog from './catalog.js';
import * as payroll from './payroll.js';
import * as broadcast from './broadcast.js';

export { icon };

const NAV = [
  { path: '', title: 'Главная', icon: 'home' },
  { path: 'workers', title: 'Работники', icon: 'people' },
  { path: 'payroll', title: 'Зарплата', icon: 'wallet' },
  { path: 'entries', title: 'Журнал работ', icon: 'list' },
  { path: 'catalog', title: 'Категории и прайс', icon: 'tag' },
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
  if (parts[0] === 'catalog') return { page: catalog, params: { code: parts[1] ? decodeURIComponent(parts[1]) : null }, nav: 'catalog' };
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
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Предыдущий месяц', onClick: () => setMonth(shiftMonth(state.month, -1)) }, icon('chevronLeft')),
    monthLabel,
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Следующий месяц', onClick: () => setMonth(shiftMonth(state.month, 1)) }, icon('chevronRight')));
  const thisMonthBtn = h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onClick: () => setMonth(currentMonth()) }, 'Текущий');

  const title = h('h1', { class: 'page-title' });
  const subtitle = h('div', { class: 'page-subtitle' });
  const actions = h('div', { class: 'page-actions' });
  const content = h('div', { class: 'page-content', id: 'content', tabindex: '-1' });

  const logout = h('button', { class: 'icon-btn nav-logout', type: 'button', title: 'Выйти', 'aria-label': 'Выйти', onClick: doLogout }, icon('logout'));

  const root = h('div', { class: 'layout' },
    h('a', { class: 'skip-link', href: '#content', onClick: (e) => { e.preventDefault(); content.focus(); } }, 'К содержимому'),
    h('aside', { class: 'sidebar' },
      h('div', { class: 'brand' }, h('span', { class: 'brand-mark' }, 'Ц'), h('span', { class: 'brand-text' }, 'Цех', h('small', null, 'панель управления'))),
      h('nav', { class: 'nav', 'aria-label': 'Разделы' }, h('div', { class: 'nav-caption' }, 'Меню'), navLinks),
      h('div', { class: 'sidebar-foot' },
        h('div', { class: 'me' },
          avatar(state.me.name),
          h('div', { class: 'me-text' },
            h('div', { class: 'me-name' }, state.me.name),
            h('div', { class: 'me-role' }, ROLE_TITLES[state.me.role] || ''))),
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

  shell.navLinks.forEach((a) => {
    const on = a.dataset.nav === route.nav;
    a.classList.toggle('active', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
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
