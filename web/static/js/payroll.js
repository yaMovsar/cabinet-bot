// Зарплата: ведомость месяца, выдача каждому или всем сразу, история выплат.
import {
  h, api, money, monthTitle, shiftMonth, dateNumeric, badge, empty, openModal, confirmDialog,
  field, input, toast, plural, kpi, avatar, icon,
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
    h('a', { class: 'btn', href: `/api/payroll/excel?month=${ctx.month}`, download: '' }, icon('download'), 'Скачать ведомость'),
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
  page.append(h('section', { class: 'kpis' },
    kpi('К выплате', money(t.to_pay), `+ расходы цеха ${money(t.expenses)}`, { icon: 'banknote' }),
    kpi('Выдано', money(t.paid), `наличными ${money(t.paid_cash)} · переводом ${money(t.paid_transfer)}`, { icon: 'check' }),
    kpi('Осталось выдать', money(t.remaining),
      t.left_count ? `${t.left_count} ${plural(t.left_count, 'человеку', 'людям', 'людям')}` : 'выдано всем',
      { kind: t.remaining > 0.5 ? 'accent' : '', icon: 'wallet' }),
    cashKpi(ctx, t),
    kpi('Готово', `${Math.round(progress)}%`, null, {
      icon: 'trend',
      extra: h('div', { class: 'meter meter-lg', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(Math.round(progress)) },
        h('span', { style: { width: `${progress}%` } })),
    })));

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
    tableBox.replaceChildren(list.length ? payrollTable(list, ctx, t.cash_left) : empty(view === 'left' ? 'Всем выдано.' : 'Пока никому не выдано.'));
  };
  draw();

  page.append(h('div', { class: 'toolbar' }, segmented), h('section', { class: 'card card-flush' }, tableBox));
  return page;
}

function cashKpi(ctx, t) {
  const edit = h('button', { class: 'btn btn-sm kpi-btn', type: 'button', onClick: () => cashDialog(ctx, t) },
    t.cash_on_hand == null ? 'Указать' : 'Изменить');
  if (t.cash_on_hand == null) {
    return kpi('Наличные на руках', 'не указано', 'сколько наличных дали на зарплату', { icon: 'safe', kind: 'muted', extra: edit });
  }
  const left = t.cash_left;
  const needTransfer = Math.max(0, t.remaining - Math.max(0, left));
  const note = left < -0.5
    ? `выдано наличными на ${money(-left)} больше, чем было`
    : `из ${money(t.cash_on_hand)}${needTransfer > 0.5 ? ` · переводом ещё ${money(needTransfer)}` : ''}`;
  return kpi('Наличные на руках', money(Math.max(0, left)), note, { icon: 'safe', kind: left < -0.5 ? 'danger' : 'strong', extra: edit });
}

function payrollTable(rows, ctx, cashLeft) {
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
        : h('button', { class: 'btn btn-primary btn-sm', type: 'button', onClick: () => payDialog(r, ctx, cashLeft) }, 'Выдать');

    const tr = h('tr', { class: `clickable ${done ? 'row-done' : ''}` },
      h('td', { class: 'col-expand' }, toggle),
      h('td', null, h('div', { class: 'person-cell' }, avatar(r.name),
        h('div', { class: 'person-text' },
          h('div', { class: 'cell-name' }, h('a', { href: `#/workers/${r.id}` }, r.name), r.is_ghost ? badge('без Telegram', 'ghost') : null,
            r.carry_in ? badge(`${r.carry_in > 0 ? '+' : '−'}${money(Math.abs(r.carry_in))} с прошлого`, 'carry') : null,
            r.carry_out ? badge(r.carry_out > 0 ? `${money(r.carry_out)} → дальше` : `${money(-r.carry_out)} вперёд`, 'carry') : null),
          h('div', { class: 'cell-sub ellipsis' }, r.summary ? r.summary.split('\n').join(' · ') : 'нет записей')))),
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

const NEXT_MONTH_IN = ['январе', 'феврале', 'марте', 'апреле', 'мае', 'июне', 'июле', 'августе',
  'сентябре', 'октябре', 'ноябре', 'декабре'];
const MONTH_TO = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август',
  'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];

function nextMonthIndex(month) {
  return Number(month.split('-')[1]) % 12;   // 0..11 — индекс следующего месяца
}

function signed(v) {
  return v < 0 ? `−${money(-v)}` : `+${money(v)}`;
}

// Выплаты одной выдачи (наличные + перевод) показываются одной строкой
function groupPayments(payments) {
  const groups = new Map();
  for (const p of payments) {
    const key = p.batch || `id${p.id}`;
    if (!groups.has(key)) groups.set(key, { id: p.id, items: [], total: 0, created_at: p.created_at, paid_by_name: p.paid_by_name, comment: p.comment });
    const g = groups.get(key);
    g.items.push(p);
    g.total += p.amount;
  }
  return [...groups.values()];
}

function detailsRow(r, ctx) {
  const calc = [['Сдельно', r.earned]];
  if (r.fixed_salary) calc.push(['Оклад', r.fixed_salary]);
  if (r.bonus) calc.push(['Премия', r.bonus]);
  if (r.advances) calc.push(['Авансы', -r.advances]);
  if (r.penalties) calc.push(['Штрафы', -r.penalties]);
  if (r.carry_in) calc.push([r.carry_in > 0 ? 'Остаток с прошлого месяца' : 'Переплата в прошлом месяце', r.carry_in]);
  if (r.carry_out) calc.push([r.carry_out > 0 ? 'Перенесено на следующий месяц' : 'Выдано вперёд', -r.carry_out]);

  const groups = groupPayments(r.payments);
  const payments = groups.length
    ? h('ul', { class: 'rows' }, groups.map((g) => h('li', null,
      h('div', null,
        h('div', null, h('b', null, money(g.total)), ' ',
          g.items.length > 1
            ? h('span', { class: 'muted' }, g.items.map((p) => `${METHODS[p.method].toLowerCase()} ${money(p.amount)}`).join(' + '))
            : METHODS[g.items[0].method].toLowerCase()),
        h('div', { class: 'row-sub' }, [dateNumeric(g.created_at), g.paid_by_name ? `выдал ${g.paid_by_name}` : null, g.comment || null].filter(Boolean).join(' · '))),
      h('button', {
        class: 'btn btn-sm btn-danger-ghost', type: 'button',
        onClick: () => confirmDialog({
          title: 'Отменить выдачу?',
          message: `${r.name}: ${money(g.total)}. Отменится вся выдача: обе части, перенос остатка, а также аванс, штраф и доплата, записанные при ней. Сообщение работнику, если оно уходило, останется в боте.`,
          confirmLabel: 'Отменить выдачу',
          onConfirm: async () => {
            await api('DELETE', `/api/payroll/payments/${g.id}`);
            toast('Выдача отменена');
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

const parseSum = (v) => {
  const n = parseFloat(String(v).replace(',', '.').replace(/\s/g, ''));
  return Number.isFinite(n) && n > 0 ? n : 0;
};
const round2 = (v) => Math.round(v * 100) / 100;

// Поправка, о которой вспомнили при выдаче: аванс, штраф или доплата
function adjustment(kind, label, hint, onChange) {
  const amount = input({ inputmode: 'decimal', placeholder: '0', 'aria-label': `${label}, ₽` });
  const note = input({ maxlength: 200, placeholder: hint, 'aria-label': `${label}: комментарий` });
  const row = h('div', { class: `adj adj-${kind}`, hidden: true },
    h('div', { class: 'adj-head' },
      h('span', { class: 'adj-title' }, label),
      h('button', { class: 'icon-btn', type: 'button', 'aria-label': `Убрать: ${label}`, onClick: () => { amount.value = ''; note.value = ''; row.hidden = true; addBtn.hidden = false; onChange(); } }, '×')),
    h('div', { class: 'adj-fields' }, amount, note));
  const addBtn = h('button', { class: 'btn btn-sm', type: 'button', onClick: () => { row.hidden = false; addBtn.hidden = true; amount.focus(); onChange(); } },
    icon('plus'), label);
  amount.addEventListener('input', onChange);
  return { row, addBtn, value: () => (row.hidden ? 0 : parseSum(amount.value)), note: () => note.value };
}

function payDialog(r, ctx, cashLeft) {
  const nextIdx = nextMonthIndex(ctx.month);
  const adv = adjustment('advance', 'Аванс', 'Например: брал 20-го, забыл записать', () => update());
  const pen = adjustment('penalty', 'Штраф', 'Причина', () => update());
  const extra = adjustment('extra', 'Доплата', 'Например: забыл дописать заказ', () => update());

  const cash = input({ inputmode: 'decimal', 'aria-label': 'Наличными, ₽' });
  const transfer = input({ inputmode: 'decimal', placeholder: '0', 'aria-label': 'Переводом, ₽' });
  const comment = input({ maxlength: 200, placeholder: 'Необязательно' });
  const canNotify = !r.is_ghost;
  const notify = h('input', { type: 'checkbox', checked: canNotify, disabled: !canNotify });

  const calcList = h('ul', { class: 'rows calc' });
  const remainingBig = h('div', { class: 'pay-big' });
  const roundChips = h('div', { class: 'chips round-chips' });
  const totalLine = h('div', { class: 'pay-total' });
  const tail = h('div', { class: 'tail' });
  let carry = true;
  let carryTouched = false;

  const base = r.remaining;
  const remainingNow = () => round2(base + extra.value() - adv.value() - pen.value());
  const given = () => round2(parseSum(cash.value) + parseSum(transfer.value));

  // разбивка по умолчанию: наличными сколько есть «на руках», остальное переводом.
  // Пока сумму не трогали руками, она следует за «осталось выдать».
  let amountsTouched = false;
  const autoSplit = (R) => {
    const total = Math.max(0, round2(R));
    if (cashLeft != null && cashLeft < total) {
      const c = Math.max(0, Math.floor(cashLeft / 100) * 100);
      cash.value = c ? String(c) : '';
      transfer.value = String(round2(total - c));
    } else {
      cash.value = total ? String(total) : '';
      transfer.value = '';
    }
  };

  const setTotal = (target) => {
    // меняем ту часть, которая больше, вторую не трогаем
    const c = parseSum(cash.value), t = parseSum(transfer.value);
    if (t > c) transfer.value = String(round2(Math.max(0, target - c)));
    else cash.value = String(round2(Math.max(0, target - t)));
    amountsTouched = true;
    update();
  };

  function update() {
    const R = remainingNow();
    if (!amountsTouched) autoSplit(R);
    const items = [['Начислено', r.earned + r.fixed_salary + r.bonus]];
    if (r.advances) items.push(['Авансы', -r.advances]);
    if (r.penalties) items.push(['Штрафы', -r.penalties]);
    if (r.carry_in) items.push([r.carry_in > 0 ? 'С прошлого месяца' : 'Переплата прошлого месяца', r.carry_in]);
    if (r.carry_out) items.push(['Перенесено дальше', -r.carry_out]);
    if (r.paid) items.push(['Уже выдано', -r.paid]);
    if (extra.value()) items.push(['Доплата (новая)', extra.value(), 'new']);
    if (adv.value()) items.push(['Аванс (новый)', -adv.value(), 'new']);
    if (pen.value()) items.push(['Штраф (новый)', -pen.value(), 'new']);
    calcList.replaceChildren(...items.map(([label, v, cls], i) => h('li', { class: cls || null },
      h('span', null, label), h('span', { class: `num ${v < 0 ? 'neg' : ''}` }, i === 0 ? money(v) : signed(v)))));
    remainingBig.textContent = money(R);
    remainingBig.classList.toggle('neg', R <= 0);

    // круглые суммы рядом с остатком
    const options = new Set();
    if (R > 0) {
      for (const step of [100, 1000]) {
        const down = Math.floor(R / step) * step;
        const up = Math.ceil(R / step) * step;
        if (down > 0 && Math.abs(down - R) >= 0.5) options.add(down);
        if (Math.abs(up - R) >= 0.5 && up - R <= 5000) options.add(up);
      }
      options.add(round2(R));
    }
    roundChips.replaceChildren(...[...options].sort((a, b) => a - b).map((v) => {
      const active = Math.abs(v - given()) < 0.5;
      return h('button', { type: 'button', class: `chip ${active ? 'chip-active' : ''}`, onClick: () => setTotal(v) },
        Math.abs(v - R) < 0.5 ? `ровно ${money(v)}` : money(v));
    }));

    const S = given();
    const diff = round2(R - S);
    totalLine.replaceChildren(h('span', null, 'Выдаёте'), h('b', null, money(S)));
    if (!carryTouched) carry = diff > 0 ? diff < 1000 : true;
    const next = MONTH_TO[nextIdx];
    if (S <= 0 || R <= 0) {
      tail.replaceChildren();
    } else if (diff >= 0.5) {
      const radio = (value, label, sub) => {
        const el = h('input', { type: 'radio', name: 'tail', checked: carry === value });
        el.addEventListener('change', () => { carry = value; carryTouched = true; });
        return h('label', { class: 'tail-option' }, el, h('span', null, h('b', null, label), h('span', { class: 'field-hint' }, sub)));
      };
      tail.replaceChildren(
        h('div', { class: 'tail-title' }, `Остаётся ${money(diff)}`),
        radio(true, `Перенести на ${next}`, `прибавится к зарплате за ${next}, а этот месяц закроется`),
        radio(false, 'Довыдать позже', 'останется в ведомости этого месяца как «не выдано»'));
    } else if (diff < -5000) {
      tail.replaceChildren(h('div', { class: 'notice notice-danger tail-over', role: 'alert' },
        `Это на ${money(-diff)} больше, чем положено. Переплату больше 5 000 ₽ оформите авансом следующего месяца.`));
    } else if (diff <= -0.5) {
      tail.replaceChildren(h('div', { class: 'notice notice-warn tail-over' },
        `Выдаёте на ${money(-diff)} больше — эта сумма вычтется из зарплаты в ${NEXT_MONTH_IN[nextIdx]}.`));
    } else {
      tail.replaceChildren(h('div', { class: 'tail-ok' }, icon('check'), 'Выдаёте всё, что положено'));
    }
    if (submitBtn) {
      submitBtn.textContent = S > 0 ? `Выдать ${money(S)}` : 'Выдать';
      submitBtn.disabled = S <= 0 || R <= 0 || diff < -5000;
    }
  }
  const touched = () => { amountsTouched = true; update(); };
  cash.addEventListener('input', touched);
  transfer.addEventListener('input', touched);

  let submitBtn = null;
  const modal = openModal({
    title: 'Выдать зарплату',
    wide: true,
    content: h('div', { class: 'form pay-form' },
      h('div', { class: 'pay-person' }, avatar(r.name), h('div', null, h('b', null, r.name), h('div', { class: 'muted small' }, `за ${monthTitle(ctx.month).toLowerCase()}`))),
      h('div', { class: 'pay-calc' },
        calcList,
        h('div', { class: 'pay-summary' }, h('div', null, h('div', { class: 'field-label' }, 'Осталось выдать'), remainingBig))),
      h('div', { class: 'adj-block' },
        h('div', { class: 'adj-caption' }, 'Забыли что-то записать?'),
        h('div', { class: 'adj-buttons' }, adv.addBtn, pen.addBtn, extra.addBtn),
        adv.row, pen.row, extra.row),
      h('div', { class: 'form-section' }, 'Сколько выдаёте'),
      h('div', { class: 'form-row' },
        field('Наличными, ₽', cash, cashLeft != null ? `на руках осталось ${money(Math.max(0, cashLeft))}` : null),
        field('Переводом, ₽', transfer)),
      roundChips,
      totalLine,
      tail,
      field('Комментарий', comment),
      h('label', { class: 'check' }, notify, canNotify ? 'Сообщить работнику в бот' : 'Без Telegram — сообщить нельзя')),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Выдать', kind: 'primary', submit: true,
        onClick: async () => {
          const S = given();
          const diff = remainingNow() - S;
          const res = await api('POST', '/api/payroll/payments', {
            month: ctx.month, worker_id: r.id,
            cash: cash.value, transfer: transfer.value,
            carry: diff <= -0.5 ? true : carry,
            advance: adv.value() || '', advance_comment: adv.note(),
            penalty: pen.value() || '', penalty_comment: pen.note(),
            extra: extra.value() || '', extra_comment: extra.note(),
            comment: comment.value, notify: notify.checked,
          });
          let msg = `Выдано: ${r.name}, ${money(S)}`;
          if (res.carried > 0) msg += ` · ${money(res.carried)} перенесено на ${MONTH_TO[nextIdx]}`;
          if (res.carried < 0) msg += ` · ${money(-res.carried)} вычтется в ${NEXT_MONTH_IN[nextIdx]}`;
          if (notify.checked && canNotify && !res.notified) msg += ' · сообщение не доставлено';
          toast(msg);
          ctx.refresh();
        },
      },
    ],
  });
  submitBtn = modal.form.querySelector('.modal-foot .btn-primary');
  update();
  return modal;
}

function cashDialog(ctx, t) {
  const amount = input({ inputmode: 'decimal', value: t.cash_on_hand != null ? String(Math.round(t.cash_on_hand)) : '', placeholder: 'Например: 1500000' });
  openModal({
    title: 'Наличные на зарплату',
    content: h('div', { class: 'form' },
      h('p', { class: 'modal-text' }, 'Сколько наличных выдали на зарплату за этот месяц. Сайт покажет, сколько из них ещё на руках и сколько придётся переводить.'),
      field('Наличными, ₽', amount, 'Оставьте пустым, чтобы не учитывать.')),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Сохранить', kind: 'primary', submit: true,
        onClick: async () => {
          await api('PUT', '/api/payroll/cash', { month: ctx.month, amount: amount.value.replace(/\s/g, '') });
          toast('Сохранено');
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
