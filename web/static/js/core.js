// Общие помощники: DOM, API, форматирование, окна и уведомления.
// Весь текст из базы попадает на страницу только как текст (textContent) — не как HTML.

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  setProps(el, props);
  appendAll(el, children);
  return el;
}

const SVG_NS = 'http://www.w3.org/2000/svg';
export function s(tag, props, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else el.setAttribute(k, v);
  }
  appendAll(el, children);
  return el;
}

function setProps(el, props) {
  if (!props) return;
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value' || k === 'checked' || k === 'selected' || k === 'disabled') el[k] = v;
    else el.setAttribute(k, v === true ? '' : String(v));
  }
}

function appendAll(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

// ---------- API ----------

export class AuthError extends Error {}

export async function api(method, url, data) {
  const opts = { method, headers: { 'X-Requested-With': 'cabinet' }, credentials: 'same-origin' };
  if (data !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(data);
  }
  let res;
  try {
    res = await fetch(url, opts);
  } catch {
    throw new Error('Нет связи с сервером');
  }
  let json = null;
  try { json = await res.json(); } catch { /* пустой ответ */ }
  if (res.status === 401) {
    window.dispatchEvent(new Event('cabinet:auth'));
    throw new AuthError('Нужно войти');
  }
  if (!res.ok) throw new Error((json && json.error) || `Ошибка ${res.status}`);
  return json;
}

// ---------- форматирование ----------

const moneyFmt = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
const numFmt = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });

export const money = (v) => `${moneyFmt.format(Math.round(v || 0))} ₽`;
export const num = (v) => numFmt.format(v || 0);

export const MONTHS = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август',
  'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
  'сентября', 'октября', 'ноября', 'декабря'];
const WEEKDAYS = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];

export function monthTitle(key) {
  const [y, m] = key.split('-').map(Number);
  return `${MONTHS[m - 1]} ${y}`;
}

export function shiftMonth(key, delta) {
  const [y, m] = key.split('-').map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export function parseISODate(iso) {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  return new Date(y, m - 1, d);
}

export function dateShort(iso) {
  const d = parseISODate(iso);
  return `${d.getDate()} ${MONTHS_GEN[d.getMonth()]}`;
}

export function dateWithDay(iso) {
  const d = parseISODate(iso);
  return `${d.getDate()} ${MONTHS_GEN[d.getMonth()]}, ${WEEKDAYS[d.getDay()]}`;
}

export function dateNumeric(iso) {
  const d = parseISODate(iso);
  return `${String(d.getDate()).padStart(2, '0')}.${String(d.getMonth() + 1).padStart(2, '0')}.${d.getFullYear()}`;
}

export function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function plural(n, one, few, many) {
  const a = Math.abs(n) % 100, b = a % 10;
  if (a > 10 && a < 20) return many;
  if (b > 1 && b < 5) return few;
  if (b === 1) return one;
  return many;
}

export const UNITS = { unit: 'шт', square: 'м²', custom: '₽' };
export const PRICE_TYPE_TITLES = { unit: 'за штуку', square: 'за м²', custom: 'сумма' };

export function qty(value, priceType) {
  if (priceType === 'custom') return money(value);
  return `${num(value)} ${UNITS[priceType] || 'шт'}`;
}

export const ROLE_TITLES = { admin: 'Админ', manager: 'Управляющий', worker: 'Работник' };

// ---------- уведомления ----------

export function toast(message, kind = 'ok') {
  let box = document.querySelector('.toasts');
  if (!box) {
    box = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' });
    document.body.append(box);
  }
  const item = h('div', { class: `toast toast-${kind}` }, message);
  box.append(item);
  setTimeout(() => item.classList.add('toast-hide'), 3200);
  setTimeout(() => item.remove(), 3600);
}

export function toastError(err) {
  if (err instanceof AuthError) return;
  toast(err.message || String(err), 'error');
}

// ---------- окна ----------

// openModal({title, content, actions: [{label, kind, onClick}]}) → {close}
// onClick может вернуть промис; окно закроется, если он не упал и не вернул false.
export function openModal({ title, content, actions = [], wide = false }) {
  const previous = document.activeElement;
  const close = () => {
    overlay.remove();
    document.removeEventListener('keydown', onKey);
    if (previous && previous.focus) previous.focus();
  };
  const onKey = (e) => { if (e.key === 'Escape') close(); };

  const buttons = actions.map((a) => {
    const btn = h('button', { class: `btn ${a.kind ? 'btn-' + a.kind : ''}`, type: a.submit ? 'submit' : 'button' }, a.label);
    if (!a.submit) btn.addEventListener('click', () => run(a, btn));
    return btn;
  });
  const submitAction = actions.find((a) => a.submit);

  async function run(action, btn) {
    if (!action.onClick) return close();
    btn.disabled = true;
    try {
      const result = await action.onClick();
      if (result !== false) close();
    } catch (err) {
      toastError(err);
    } finally {
      btn.disabled = false;
    }
  }

  const form = h('form', {
    class: `modal ${wide ? 'modal-wide' : ''}`, role: 'dialog', 'aria-modal': 'true', 'aria-label': title, novalidate: true,
    onSubmit: (e) => {
      e.preventDefault();
      if (submitAction) run(submitAction, buttons[actions.indexOf(submitAction)]);
    },
  },
    h('div', { class: 'modal-head' },
      h('h2', null, title),
      h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Закрыть', onClick: close }, '×')),
    h('div', { class: 'modal-body' }, content),
    buttons.length ? h('div', { class: 'modal-foot' }, buttons) : null);

  const overlay = h('div', { class: 'overlay', onMousedown: (e) => { if (e.target === overlay) close(); } }, form);
  document.body.append(overlay);
  document.addEventListener('keydown', onKey);
  const first = form.querySelector('input, select, textarea');
  (first || form.querySelector('.modal-foot .btn') || form).focus();
  return { close };
}

export function confirmDialog({ title, message, confirmLabel = 'Удалить', kind = 'danger', onConfirm }) {
  return openModal({
    title,
    content: h('p', { class: 'modal-text' }, message),
    actions: [
      { label: 'Отмена' },
      { label: confirmLabel, kind, onClick: onConfirm },
    ],
  });
}

// ---------- формы ----------

export function field(label, control, hint) {
  return h('label', { class: 'field' },
    h('span', { class: 'field-label' }, label),
    control,
    hint ? h('span', { class: 'field-hint' }, hint) : null);
}

export function input(props) {
  return h('input', { class: 'input', autocomplete: 'off', ...props });
}

export function select(options, value, props) {
  return h('select', { class: 'input', ...props },
    options.map(([v, label]) => h('option', { value: v, selected: String(v) === String(value) }, label)));
}

// Ячейка с правкой по клику: показывает display, по клику — поле ввода.
// onSave(value) → промис; Enter — сохранить, Esc — отмена.
export function editableCell({ value, display, onSave, inputProps = {}, title = 'Нажмите, чтобы изменить' }) {
  const cell = h('button', { class: 'editable', type: 'button', title }, display);
  cell.addEventListener('click', () => {
    const field = h('input', { class: 'input input-inline', value: String(value), inputmode: 'decimal', ...inputProps });
    const wrap = h('span', { class: 'editing' }, field);
    cell.replaceWith(wrap);
    field.focus();
    field.select();
    let done = false;
    const restore = () => { if (wrap.isConnected) wrap.replaceWith(cell); };
    const save = async () => {
      if (done) return;
      done = true;
      const v = field.value.trim();
      if (v === String(value)) return restore();
      field.disabled = true;
      try {
        await onSave(v);
      } catch (err) {
        toastError(err);
        restore();
      }
    };
    field.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); save(); }
      if (e.key === 'Escape') { done = true; restore(); }
    });
    field.addEventListener('blur', save);
  });
  return cell;
}

export function badge(text, kind = '') {
  return h('span', { class: `badge ${kind ? 'badge-' + kind : ''}` }, text);
}

export function empty(text) {
  return h('div', { class: 'empty' }, text);
}

export function loading() {
  return h('div', { class: 'loading' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Загружаю…');
}

// Таблица с сортировкой по клику на заголовок.
// columns: [{key, title, render(row), sort(row) → значение, align: 'right', class}]
export function sortableTable({ columns, rows, initialSort, onRowClick, footer, rowClass }) {
  let sortKey = initialSort ? initialSort.key : null;
  let sortDir = initialSort ? initialSort.dir : 1;
  const tbody = h('tbody');
  const head = h('tr');

  const renderBody = () => {
    clear(tbody);
    const col = columns.find((c) => c.key === sortKey);
    const sorted = col && col.sort ? [...rows].sort((a, b) => {
      const x = col.sort(a), y = col.sort(b);
      return (x > y ? 1 : x < y ? -1 : 0) * sortDir;
    }) : rows;
    for (const row of sorted) {
      const tr = h('tr', { class: [onRowClick ? 'clickable' : '', rowClass ? rowClass(row) : ''].join(' ').trim() || null },
        columns.map((c) => h('td', { class: [c.align === 'right' ? 'num' : '', c.class || ''].join(' ').trim() || null }, c.render(row))));
      if (onRowClick) {
        tr.addEventListener('click', (e) => {
          if (e.target.closest('button, a, input, select')) return;
          onRowClick(row);
        });
      }
      tbody.append(tr);
    }
  };

  for (const c of columns) {
    const th = h('th', { class: [c.align === 'right' ? 'num' : '', c.class || ''].join(' ').trim() || null, scope: 'col' });
    if (c.sort) {
      const btn = h('button', { class: 'th-sort', type: 'button' }, c.title);
      btn.addEventListener('click', () => {
        sortDir = sortKey === c.key ? -sortDir : (c.defaultDir || 1);
        sortKey = c.key;
        head.querySelectorAll('.th-sort').forEach((b) => b.removeAttribute('data-dir'));
        btn.setAttribute('data-dir', sortDir > 0 ? 'asc' : 'desc');
        renderBody();
      });
      if (c.key === sortKey) btn.setAttribute('data-dir', sortDir > 0 ? 'asc' : 'desc');
      th.append(btn);
    } else {
      th.append(c.title);
    }
    head.append(th);
  }
  renderBody();
  return h('div', { class: 'table-wrap' },
    h('table', { class: 'table' }, h('thead', null, head), tbody, footer || null));
}
