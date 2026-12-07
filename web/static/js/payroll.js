// Зарплата: ведомость месяца, выдача каждому или всем сразу, история выплат.
import {
  h, api, money, monthTitle, shiftMonth, dateNumeric, badge, empty, openModal, confirmDialog,
  field, input, toast, plural,
} from './core.js';

export const title = 'Зарплата';

const METHODS = { cash: 'Наличными', transfer: 'Переводом' };
let view = 'all';
const expanded = new Set();

function currentMonth() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export async function render(ctx) {
  const data = await api('GET', `/api/payroll?month=${ctx.month}`);
  const t = data.totals;
  const rows = data.workers;
  ctx.setTitle('Зарплата', `Ведомость за ${monthTitle(ctx.month).toLowerCase()} · ${rows.length} ${plural(rows.length, 'человек', 'человека', 'человек')}`);

  const payable = rows.filter((r) => r.remaining > 0.5);
  ctx.setActions(
    h('a', { class: 'btn', href: `/api/payroll/excel?month=${ctx.month}`, download: '' }, 'Скачать ведомость'),
    payable.length
      ? h('button', { class: 'btn btn-primary', type: 'button', onClick: () => payAllDialog(ctx, payable, t) }, `Выдать всем — ${money(t.remaining)}`)
      : null);

  const page = h('div', { class: 'payroll' });

  // за текущий месяц обычно ещё рано — подсказка перейти на прошлый
  const today = new Date();
  if (ctx.month === currentMonth() && today.getDate() <= 20) {
    const prev = shiftMonth(ctx.month, -1);
    page.append(h('div', { class: 'notice' },
      h('span', null, `Месяц ещё идёт. Зарплату за ${monthTitle(prev).toLowerCase()} выдают сейчас?`),
      h('button', { class: 'btn btn-sm', type: 'button', onClick: () => ctx.setMonth(prev) }, `Открыть ${monthTitle(prev).toLowerCase()}`)));
  }

  const progress = t.to_pay > 0 ? Math.min(100, (t.paid / t.to_pay) * 100) : 0;
  page.append(h('section', { class: 'kpis kpis-4' },
    h('div', { class: 'kpi' }, h('div', { class: 'kpi-label' }, 'К выплате'), h('div', { class: 'kpi-value' }, money(t.to_pay)),
      h('div', { class: 'kpi-note' }, `+ расходы цеха ${money(t.expenses)}`)),
    h('div', { class: 'kpi' }, h('div', { class: 'kpi-label' }, 'Выдано'), h('div', { class: 'kpi-value' }, money(t.paid)),
      h('div', { class: 'kpi-note' }, `наличными ${money(t.paid_cash)} · переводом ${money(t.paid_transfer)}`)),
    h('div', { class: `kpi ${t.remaining > 0.5 ? 'kpi-accent' : ''}` }, h('div', { class: 'kpi-label' }, 'Осталось выдать'), h('div', { class: 'kpi-value' }, money(t.remaining)),
      h('div', { class: 'kpi-note' }, t.left_count ? `${t.left_count} ${plural(t.left_count, 'человеку', 'людям', 'людям')}` : 'выдано всем')),
    h('div', { class: 'kpi' }, h('div', { class: 'kpi-label' }, 'Готово'), h('div', { class: 'kpi-value' }, `${Math.round(progress)}%`),
      h('div', { class: 'meter meter-lg' }, h('span', { style: { width: `${progress}%` } })))));

  if (!rows.length) {
    page.append(h('section', { class: 'card' }, empty('В этом месяце выплачивать некому.')));
    return page;
  }

  const tableBox = h('div');
  const counts = {
    all: rows.length,
    left: payable.length,
    done: rows.filter((r) => r.remaining <= 0.5).length,
  };
  const tabs = [['all', 'Все'], ['left', 'Не выдано'], ['done', 'Выдано']];
  const segmented = h('div', { class: 'segmented', role: 'group', 'aria-label': 'Фильтр' }, tabs.map(([k, label]) => {
    const b = h('button', { type: 'button', class: view === k ? 'active' : '', 'aria-pressed': String(view === k) }, `${label} · ${counts[k]}`);
    b.addEventListener('click', () => {
      view = k;
      segmented.querySelectorAll('button').forEach((x) => { x.classList.remove('active'); x.setAttribute('aria-pressed', 'false'); });
      b.classList.add('active');
      b.setAttribute('aria-pressed', 'true');
      draw();
    });
    return b;
  }));

  const draw = () => {
    const list = rows.filter((r) => view === 'all' || (view === 'left' ? r.remaining > 0.5 : r.remaining <= 0.5));
    tableBox.replaceChildren(list.length ? payrollTable(list, ctx) : empty(view === 'left' ? 'Всем выдано.' : 'Пока никому не выдано.'));
  };
  draw();

  page.append(h('div', { class: 'toolbar' }, segmented), h('section', { class: 'card card-flush' }, tableBox));
  return page;
}

function payrollTable(rows, ctx) {
  const tbody = h('tbody');
  for (const r of rows) {
    const done = r.remaining <= 0.5;
    const isOpen = expanded.has(r.id);
    const accrued = r.earned + r.fixed_salary + r.bonus;
    const minus = r.advances + r.penalties;
    const toggle = h('button', { class: 'expand', type: 'button', 'aria-expanded': String(isOpen), 'aria-label': 'Подробнее' }, isOpen ? '▾' : '▸');

    const action = r.balance <= 0
      ? h('span', { class: 'muted small' }, r.balance < 0 ? 'должен цеху' : '—')
      : done
        ? badge('Выдано', 'done')
        : h('button', { class: 'btn btn-primary btn-sm', type: 'button', onClick: () => payDialog(r, ctx) }, 'Выдать');

    const tr = h('tr', { class: `clickable ${done ? 'row-done' : ''}` },
      h('td', { class: 'col-expand' }, toggle),
      h('td', null, h('div', { class: 'cell-name' }, h('a', { href: `#/workers/${r.id}` }, r.name), r.is_ghost ? badge('без Telegram', 'ghost') : null),
        h('div', { class: 'cell-sub ellipsis' }, r.summary ? r.summary.split('\n').join(' · ') : 'нет записей')),
      h('td', { class: 'num' }, money(accrued)),
      h('td', { class: 'num' }, minus ? `−${money(minus)}` : h('span', { class: 'muted' }, '—')),
      h('td', { class: 'num' }, h('b', { class: r.balance < 0 ? 'neg' : '' }, money(r.balance))),
      h('td', { class: 'num' }, r.paid ? money(r.paid) : h('span', { class: 'muted' }, '—')),
      h('td', { class: 'num' }, done ? h('span', { class: 'muted' }, '0 ₽') : h('b', null, money(r.remaining))),
      h('td', { class: 'col-pay' }, action));

    tr.addEventListener('click', (e) => {
      if (e.target.closest('a, .btn')) return;
      if (expanded.has(r.id)) expanded.delete(r.id); else expanded.add(r.id);
      ctx.refresh();
    });
    tbody.append(tr);
    if (isOpen) tbody.append(detailsRow(r, ctx));
  }

  const sum = (k) => rows.reduce((a, r) => a + r[k], 0);
  return h('div', { class: 'table-wrap' }, h('table', { class: 'table payroll-table' },
    h('thead', null, h('tr', null,
      h('th', { class: 'col-expand' }), h('th', null, 'Работник'), h('th', { class: 'num' }, 'Начислено'),
      h('th', { class: 'num' }, 'Авансы и штрафы'), h('th', { class: 'num' }, 'К выплате'),
      h('th', { class: 'num' }, 'Выдано'), h('th', { class: 'num' }, 'Осталось'), h('th', { class: 'col-pay' }))),
    tbody,
    h('tfoot', null, h('tr', null,
      h('td'), h('td', null, `${rows.length} ${plural(rows.length, 'человек', 'человека', 'человек')}`),
      h('td', { class: 'num' }, money(sum('earned') + sum('fixed_salary') + sum('bonus'))),
      h('td', { class: 'num' }, (sum('advances') + sum('penalties')) ? `−${money(sum('advances') + sum('penalties'))}` : '—'),
      h('td', { class: 'num' }, h('b', null, money(rows.reduce((a, r) => a + Math.max(0, r.balance), 0)))),
      h('td', { class: 'num' }, money(sum('paid'))),
      h('td', { class: 'num' }, h('b', null, money(rows.reduce((a, r) => a + Math.max(0, r.remaining), 0)))),
      h('td')))));
}

function detailsRow(r, ctx) {
  const calc = [['Сдельно', r.earned]];
  if (r.fixed_salary) calc.push(['Оклад', r.fixed_salary]);
  if (r.bonus) calc.push(['Премия', r.bonus]);
  if (r.advances) calc.push(['Авансы', -r.advances]);
  if (r.penalties) calc.push(['Штрафы', -r.penalties]);

  const payments = r.payments.length
    ? h('ul', { class: 'rows' }, r.payments.map((p) => h('li', null,
      h('div', null,
        h('div', null, h('b', null, money(p.amount)), ' ', METHODS[p.method].toLowerCase()),
        h('div', { class: 'row-sub' }, [dateNumeric(p.created_at), p.paid_by_name ? `выдал ${p.paid_by_name}` : null, p.comment || null].filter(Boolean).join(' · '))),
      h('button', {
        class: 'btn btn-sm btn-danger-ghost', type: 'button',
        onClick: () => confirmDialog({
          title: 'Отменить выплату?',
          message: `${r.name}: ${money(p.amount)} ${METHODS[p.method].toLowerCase()}. Сумма снова станет «к выдаче». Сообщение работнику, если оно уходило, останется в боте.`,
          confirmLabel: 'Отменить выплату',
          onConfirm: async () => {
            await api('DELETE', `/api/payroll/payments/${p.id}`);
            toast('Выплата отменена');
            ctx.refresh();
          },
        }),
      }, 'Отменить'))))
    : h('p', { class: 'muted' }, 'Выплат ещё не было.');

  return h('tr', { class: 'details-row' }, h('td', { colspan: 8 },
    h('div', { class: 'details' },
      h('div', null,
        h('h3', { class: 'details-title' }, 'Что сделал'),
        r.summary ? h('ul', { class: 'plain-list' }, r.summary.split('\n').map((line) => h('li', null, line))) : h('p', { class: 'muted' }, 'Нет записей работы.')),
      h('div', null,
        h('h3', { class: 'details-title' }, 'Расчёт'),
        h('ul', { class: 'rows' }, calc.map(([label, v]) => h('li', null, h('span', null, label), h('span', { class: `num ${v < 0 ? 'neg' : ''}` }, v < 0 ? `−${money(-v)}` : money(v)))),
          h('li', { class: 'row-total' }, h('b', null, 'К выплате'), h('b', { class: 'num' }, money(r.balance))))),
      h('div', null, h('h3', { class: 'details-title' }, 'Выплаты'), payments))));
}

function methodPicker(value = 'cash') {
  let current = value;
  const group = h('div', { class: 'segmented segmented-wide', role: 'radiogroup', 'aria-label': 'Способ выдачи' });
  for (const [k, label] of Object.entries(METHODS)) {
    const b = h('button', { type: 'button', role: 'radio', class: k === current ? 'active' : '', 'aria-checked': String(k === current) }, label);
    b.addEventListener('click', () => {
      current = k;
      group.querySelectorAll('button').forEach((x) => { x.classList.remove('active'); x.setAttribute('aria-checked', 'false'); });
      b.classList.add('active');
      b.setAttribute('aria-checked', 'true');
    });
    group.append(b);
  }
  return { el: group, get: () => current };
}

function payDialog(r, ctx) {
  const remaining = Math.round(r.remaining * 100) / 100;
  const amount = input({ inputmode: 'decimal', value: String(remaining) });
  const method = methodPicker();
  const comment = input({ maxlength: 200, placeholder: 'Необязательно' });
  const canNotify = !r.is_ghost;
  const notify = h('input', { type: 'checkbox', checked: canNotify, disabled: !canNotify });
  const note = h('div', { class: 'preview' });

  const update = () => {
    const v = parseFloat(amount.value.replace(',', '.').replace(/\s/g, '')) || 0;
    note.textContent = v > 0 && v < remaining - 0.5 ? `Частичная выдача — останется ${money(remaining - v)}` : '';
  };
  amount.addEventListener('input', update);

  openModal({
    title: `Выдать зарплату: ${r.name}`,
    content: h('div', { class: 'form' },
      h('div', { class: 'pay-summary' },
        h('div', null, h('div', { class: 'field-label' }, 'Осталось выдать'), h('div', { class: 'pay-big' }, money(remaining))),
        r.paid ? h('div', { class: 'muted small' }, `Уже выдано ${money(r.paid)} из ${money(r.balance)}`) : null),
      field('Сумма, ₽', amount, 'Можно выдать частями — остаток останется в ведомости.'),
      field('Как выдаёте', method.el),
      field('Комментарий', comment),
      h('label', { class: 'check' }, notify, canNotify ? 'Сообщить работнику в бот' : 'Без Telegram — сообщить нельзя'),
      note),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Выдать', kind: 'primary', submit: true,
        onClick: async () => {
          const res = await api('POST', '/api/payroll/payments', {
            month: ctx.month, worker_id: r.id, amount: amount.value, method: method.get(),
            comment: comment.value, notify: notify.checked,
          });
          toast(notify.checked && !res.notified && canNotify ? 'Выдано. Сообщение в бот не доставлено.' : `Выдано: ${r.name}`);
          ctx.refresh();
        },
      },
    ],
  });
}

function payAllDialog(ctx, payable, t) {
  const method = methodPicker();
  const notify = h('input', { type: 'checkbox', checked: true });
  openModal({
    title: 'Выдать всем',
    content: h('div', { class: 'form' },
      h('div', { class: 'pay-summary' },
        h('div', null, h('div', { class: 'field-label' }, `${payable.length} ${plural(payable.length, 'человеку', 'людям', 'людям')}`), h('div', { class: 'pay-big' }, money(t.remaining)))),
      h('ul', { class: 'rows rows-scroll' }, payable.map((r) => h('li', null, h('span', null, r.name), h('span', { class: 'num' }, money(r.remaining))))),
      field('Как выдаёте', method.el, 'Если кому-то выдаёте иначе — сначала выдайте ему отдельно.'),
      h('label', { class: 'check' }, notify, 'Сообщить каждому в бот')),
    actions: [
      { label: 'Отмена' },
      {
        label: `Выдать ${money(t.remaining)}`, kind: 'primary',
        onClick: async () => {
          const res = await api('POST', '/api/payroll/pay-all', { month: ctx.month, method: method.get(), notify: notify.checked });
          toast(`Выдано ${res.count} ${plural(res.count, 'человеку', 'людям', 'людям')} на ${money(res.total)}`);
          ctx.refresh();
        },
      },
    ],
  });
}
