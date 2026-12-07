// Карточка работника: расчёт за месяц, записи, авансы и штрафы, настройки.
import {
  h, api, money, monthTitle, dateShort, dateNumeric, badge, empty, openModal, field, input, toast, ROLE_TITLES, plural,
} from './core.js';
import { entriesTable, addEntryDialog } from './entries.js';

export const title = 'Работник';

export async function render(ctx) {
  const id = ctx.params.id;
  const [data, catalog] = await Promise.all([
    api('GET', `/api/workers/${encodeURIComponent(id)}?month=${ctx.month}`),
    api('GET', '/api/catalog'),
  ]);
  const { worker, stats } = data;
  const myCats = catalog.categories.filter((c) => c.workers.includes(worker.id));

  const sub = [ROLE_TITLES[worker.role]];
  if (worker.is_ghost) sub.push('без Telegram');
  if (worker.registered_at) sub.push(`в боте с ${dateNumeric(worker.registered_at)}`);
  ctx.setTitle(worker.name, sub.join(' · '));
  ctx.setActions(
    h('button', { class: 'btn btn-primary', type: 'button', onClick: () => addEntryDialog({ month: ctx.month, catalog, workerId: String(worker.id), onDone: ctx.refresh }) }, '+ Запись'),
    h('button', { class: 'btn', type: 'button', onClick: () => renameDialog(worker, ctx) }, 'Переименовать'),
    h('button', { class: 'btn', type: 'button', onClick: () => categoriesDialog(worker, myCats, catalog, ctx) }, 'Категории'),
    h('button', { class: 'btn btn-danger-ghost', type: 'button', onClick: () => deleteDialog(worker, data.deletion, ctx) }, 'Удалить'));

  const st = stats;
  const accrued = st.earned + st.fixed_salary + st.bonus;

  return h('div', { class: 'worker-page' },
    h('div', { class: 'crumbs' }, h('a', { href: '#/workers' }, '← Все работники')),
    h('section', { class: 'card salary' },
      h('div', { class: 'card-head' },
        h('h2', null, `Расчёт за ${monthTitle(ctx.month).toLowerCase()}`),
        h('span', { class: 'card-caption' }, `${st.work_days} ${plural(st.work_days, 'рабочий день', 'рабочих дня', 'рабочих дней')}`)),
      h('div', { class: 'salary-flow' },
        money_item('Сдельно', st.earned),
        st.fixed_salary ? money_item('Оклад', st.fixed_salary, '+') : null,
        st.bonus ? money_item('Премия', st.bonus, '+') : null,
        (st.fixed_salary || st.bonus) ? money_item('Начислено', accrued, '=', 'sum') : null,
        money_item('Авансы', st.advances, '−'),
        money_item('Штрафы', st.penalties, '−'),
        st.carry_in ? money_item(st.carry_in > 0 ? 'С прошлого месяца' : 'Переплата прошлого', Math.abs(st.carry_in), st.carry_in > 0 ? '+' : '−') : null,
        st.carry_out ? money_item(st.carry_out > 0 ? 'Перенесено дальше' : 'Выдано вперёд', Math.abs(st.carry_out), st.carry_out > 0 ? '−' : '+') : null,
        money_item('К выплате', st.balance, '=', 'result'))),
    h('div', { class: 'grid grid-worker' },
      h('section', { class: 'card card-flush' },
        h('div', { class: 'card-head card-head-pad' },
          h('h2', null, 'Записи работы'),
          h('div', { class: 'card-caption' }, myCats.length
            ? myCats.map((c) => `${c.emoji} ${c.name}`).join(' · ')
            : h('span', { class: 'warn' }, 'Нет категорий — работник не сможет записывать работу'))),
        entriesTable(data.entries, { showWorker: false, onChange: ctx.refresh })),
      h('div', { class: 'stack' },
        moneyList('Авансы', data.advances, 'Авансов в этом месяце нет.'),
        moneyList('Штрафы', data.penalties, 'Штрафов в этом месяце нет.'),
        h('p', { class: 'muted small' }, 'Авансы и штрафы записываются в боте («💰 Деньги») или прямо при выдаче зарплаты на сайте.'))));
}

function money_item(label, value, sign = '', kind = '') {
  return h('div', { class: `flow-item ${kind ? 'flow-' + kind : ''}` },
    sign ? h('span', { class: 'flow-sign', 'aria-hidden': 'true' }, sign) : null,
    h('div', null,
      h('div', { class: 'flow-label' }, label),
      h('div', { class: `flow-value ${kind === 'result' && value < 0 ? 'neg' : ''}` }, money(value))));
}

function moneyList(title, items, emptyText) {
  const total = items.reduce((a, i) => a + i.amount, 0);
  return h('section', { class: 'card' },
    h('div', { class: 'card-head' }, h('h2', null, title), items.length ? h('span', { class: 'card-caption' }, money(total)) : null),
    items.length
      ? h('ul', { class: 'rows' }, items.map((i) => h('li', null,
        h('div', null, h('div', null, dateShort(i.date)), i.comment ? h('div', { class: 'row-sub' }, i.comment) : null),
        h('span', { class: 'num' }, money(i.amount)))))
      : empty(emptyText));
}

function renameDialog(worker, ctx) {
  const name = input({ value: worker.name, maxlength: 60 });
  openModal({
    title: 'Переименовать',
    content: h('div', { class: 'form' }, field('Имя', name, 'Так имя будет видно в боте, отчётах и ведомости.')),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Сохранить', kind: 'primary', submit: true,
        onClick: async () => {
          await api('PATCH', `/api/workers/${worker.id}`, { name: name.value });
          toast('Имя изменено');
          ctx.refresh();
        },
      },
    ],
  });
}

function categoriesDialog(worker, myCats, catalog, ctx) {
  const mine = new Set(myCats.map((c) => c.code));
  const boxes = catalog.categories.map((c) => {
    const box = h('input', { type: 'checkbox', value: c.code, checked: mine.has(c.code) });
    const extra = [];
    if (c.monthly_salary) extra.push(`оклад ${money(c.monthly_salary)}`);
    if (c.bonus_threshold) extra.push('премия');
    return { box, row: h('label', { class: 'check-row' }, box, h('span', null, `${c.emoji} ${c.name}`), extra.length ? h('span', { class: 'muted small' }, extra.join(', ')) : null) };
  });
  openModal({
    title: `Категории: ${worker.name}`,
    content: h('div', { class: 'form' },
      h('p', { class: 'modal-text' }, 'Работник видит в боте только работы своих категорий. Оклад категории добавляется к его зарплате.'),
      catalog.categories.length ? h('div', { class: 'check-list' }, boxes.map((b) => b.row)) : empty('Категорий пока нет.')),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Сохранить', kind: 'primary', submit: true,
        onClick: async () => {
          const categories = boxes.filter((b) => b.box.checked).map((b) => b.box.value);
          await api('PATCH', `/api/workers/${worker.id}`, { categories });
          toast('Категории сохранены');
          ctx.refresh();
        },
      },
    ],
  });
}

function deleteDialog(worker, info, ctx) {
  const confirmInput = input({ placeholder: worker.name });
  const lines = [];
  if (info.work_count) lines.push(`${info.work_count} ${plural(info.work_count, 'запись', 'записи', 'записей')} работы на ${money(info.total_earned)}`);
  if (info.advances_count) lines.push(`${info.advances_count} ${plural(info.advances_count, 'аванс', 'аванса', 'авансов')} на ${money(info.total_advances)}`);
  if (info.penalties_count) lines.push(`${info.penalties_count} ${plural(info.penalties_count, 'штраф', 'штрафа', 'штрафов')} на ${money(info.total_penalties)}`);
  openModal({
    title: 'Удалить работника навсегда?',
    content: h('div', { class: 'form' },
      h('p', { class: 'modal-text' }, `Вместе с работником «${worker.name}» за всё время удалятся:`),
      lines.length ? h('ul', { class: 'danger-list' }, lines.map((l) => h('li', null, l))) : h('p', { class: 'muted' }, 'записей, авансов и штрафов нет'),
      h('p', { class: 'modal-text' }, h('b', null, 'Восстановить это будет нельзя'), ' — только из бэкапа базы. Из отчётов прошлых месяцев он тоже пропадёт.'),
      field('Чтобы подтвердить, введите имя работника', confirmInput)),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Удалить навсегда', kind: 'danger', submit: true,
        onClick: async () => {
          if (confirmInput.value.trim() !== worker.name.trim()) throw new Error('Имя введено неверно');
          await api('DELETE', `/api/workers/${worker.id}`);
          toast(`${worker.name} удалён`);
          ctx.navigate('workers');
        },
      },
    ],
  });
}
