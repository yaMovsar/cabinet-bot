// Работники: кто сколько заработал за месяц и сколько ему выдать.
import { h, api, money, monthTitle, dateShort, badge, empty, sortableTable, openModal, field, input, toast, ROLE_TITLES, avatar } from './core.js';

export const title = 'Работники';

const filters = { q: '', kind: 'all' };

export async function render(ctx) {
  const [{ workers }, catalog] = await Promise.all([
    api('GET', `/api/workers?month=${ctx.month}`),
    api('GET', '/api/catalog'),
  ]);
  const cats = Object.fromEntries(catalog.categories.map((c) => [c.code, c]));
  ctx.setTitle('Работники', `${monthTitle(ctx.month)} · ${workers.length} человек`);
  ctx.setActions(h('button', { class: 'btn btn-primary', type: 'button', onClick: () => addGhost(ctx) }, '+ Работник без Telegram'));

  const tableBox = h('div');
  const totalsBox = h('div', { class: 'summary-line' });

  const draw = () => {
    const q = filters.q.trim().toLowerCase();
    const rows = workers.filter((w) => {
      if (q && !w.name.toLowerCase().includes(q)) return false;
      if (filters.kind === 'active') return w.work_days > 0;
      if (filters.kind === 'pay') return w.balance > 0;
      if (filters.kind === 'ghost') return w.is_ghost;
      if (filters.kind === 'staff') return w.role !== 'worker';
      return true;
    });
    const sum = (key) => rows.reduce((a, w) => a + w[key], 0);
    totalsBox.replaceChildren(
      h('span', null, `Показано: ${rows.length}`),
      h('span', null, 'Начислено ', h('b', null, money(sum('earned') + sum('fixed_salary') + sum('bonus')))),
      h('span', null, 'Авансы ', h('b', null, money(sum('advances')))),
      h('span', null, 'К выплате ', h('b', null, money(rows.reduce((a, w) => a + Math.max(0, w.balance), 0)))));
    tableBox.replaceChildren(rows.length ? sortableTable({
      rows,
      initialSort: { key: 'name', dir: 1 },
      onRowClick: (w) => ctx.navigate(`workers/${w.id}`),
      rowClass: (w) => (w.work_days === 0 ? 'row-dim' : ''),
      columns: [
        {
          key: 'name', title: 'Работник', sort: (w) => w.name.toLowerCase(),
          render: (w) => h('div', { class: 'person-cell' }, avatar(w.name),
            h('div', { class: 'cell-name' },
              h('a', { href: `#/workers/${w.id}` }, w.name),
              w.role !== 'worker' ? badge(ROLE_TITLES[w.role], w.role) : null,
              w.is_ghost ? badge('без Telegram', 'ghost') : null)),
        },
        {
          key: 'cats', title: 'Категории', class: 'col-cats',
          render: (w) => w.categories.length
            ? h('span', { class: 'cats' }, w.categories.map((c) => cats[c] ? `${cats[c].emoji} ${cats[c].name}` : c).join(', '))
            : h('span', { class: 'muted' }, 'не назначены'),
        },
        { key: 'days', title: 'Дней', align: 'right', sort: (w) => w.work_days, defaultDir: -1, render: (w) => w.work_days || '—' },
        { key: 'earned', title: 'Сдельно', align: 'right', sort: (w) => w.earned, defaultDir: -1, render: (w) => money(w.earned) },
        {
          key: 'extra', title: 'Оклад и премия', align: 'right', sort: (w) => w.fixed_salary + w.bonus, defaultDir: -1,
          render: (w) => (w.fixed_salary + w.bonus) ? money(w.fixed_salary + w.bonus) : h('span', { class: 'muted' }, '—'),
        },
        {
          key: 'minus', title: 'Авансы и штрафы', align: 'right', sort: (w) => w.advances + w.penalties, defaultDir: -1,
          render: (w) => (w.advances + w.penalties) ? `−${money(w.advances + w.penalties)}` : h('span', { class: 'muted' }, '—'),
        },
        {
          key: 'balance', title: 'К выплате', align: 'right', sort: (w) => w.balance, defaultDir: -1,
          render: (w) => h('b', { class: w.balance < 0 ? 'neg' : '' }, money(w.balance)),
        },
        {
          key: 'last', title: 'Последняя запись', align: 'right', sort: (w) => w.last_work_date || '', defaultDir: -1,
          render: (w) => w.last_work_date ? dateShort(w.last_work_date) : h('span', { class: 'muted' }, 'нет'),
        },
      ],
    }) : empty('Никого не нашлось.'));
  };

  const search = input({ type: 'search', placeholder: 'Поиск по имени', value: filters.q, 'aria-label': 'Поиск по имени' });
  search.addEventListener('input', () => { filters.q = search.value; draw(); });

  const kinds = [['all', 'Все'], ['active', 'Работали'], ['pay', 'Есть к выплате'], ['staff', 'Управляющие и админы'], ['ghost', 'Без Telegram']];
  const segmented = h('div', { class: 'segmented', role: 'group', 'aria-label': 'Фильтр' }, kinds.map(([k, label]) => {
    const b = h('button', { type: 'button', class: filters.kind === k ? 'active' : '', 'aria-pressed': String(filters.kind === k) }, label);
    b.addEventListener('click', () => {
      filters.kind = k;
      segmented.querySelectorAll('button').forEach((x) => { x.classList.remove('active'); x.setAttribute('aria-pressed', 'false'); });
      b.classList.add('active');
      b.setAttribute('aria-pressed', 'true');
      draw();
    });
    return b;
  }));

  draw();
  return h('div', null,
    h('div', { class: 'toolbar' }, search, segmented),
    h('section', { class: 'card card-flush' }, tableBox, totalsBox));
}

function addGhost(ctx) {
  const name = input({ placeholder: 'Например: Дедушка Иван', maxlength: 60 });
  openModal({
    title: 'Работник без Telegram',
    content: h('div', { class: 'form' },
      h('p', { class: 'modal-text' }, 'Для тех, кто не пользуется Telegram: записи за него вносит админ. Работники с Telegram добавляются сами — нажимают «Старт» в боте.'),
      field('Имя', name)),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Добавить', kind: 'primary', submit: true,
        onClick: async () => {
          const res = await api('POST', '/api/workers', { name: name.value });
          toast('Работник добавлен. Назначьте ему категории.');
          ctx.navigate(`workers/${res.id}`);
        },
      },
    ],
  });
}
