// Журнал работ: все записи месяца с фильтрами, правкой количества и удалением.
import {
  h, api, money, qty, monthTitle, dateWithDay, todayISO, badge, empty, sortableTable,
  openModal, confirmDialog, field, input, select, editableCell, toast, UNITS, plural,
} from './core.js';

export const title = 'Журнал работ';

const filters = { worker: '', category: '', q: '', hideShares: false };

export async function render(ctx) {
  if (ctx.query.get('worker')) filters.worker = ctx.query.get('worker');
  const [{ entries }, catalog] = await Promise.all([
    api('GET', `/api/entries?month=${ctx.month}`),
    api('GET', '/api/catalog'),
  ]);
  ctx.setTitle('Журнал работ', `${monthTitle(ctx.month)} · ${entries.length} ${plural(entries.length, 'запись', 'записи', 'записей')}`);
  ctx.setActions(h('button', {
    class: 'btn btn-primary', type: 'button',
    onClick: () => addEntryDialog({ month: ctx.month, catalog, workerId: filters.worker, onDone: ctx.refresh }),
  }, '+ Добавить запись'));

  const box = h('div');
  const draw = () => {
    const q = filters.q.trim().toLowerCase();
    const rows = entries.filter((e) =>
      (!filters.worker || String(e.worker_id) === filters.worker)
      && (!filters.category || e.category_code === filters.category)
      && (!filters.hideShares || e.parent_id === null)
      && (!q || e.work_name.toLowerCase().includes(q) || e.comment.toLowerCase().includes(q) || e.worker_name.toLowerCase().includes(q)));
    box.replaceChildren(entriesTable(rows, { showWorker: true, onChange: ctx.refresh }));
  };

  const workerSel = select([['', 'Все работники'], ...catalog.workers.map((w) => [w.id, w.name])], filters.worker, { 'aria-label': 'Работник' });
  workerSel.addEventListener('change', () => { filters.worker = workerSel.value; draw(); });
  const catSel = select([['', 'Все категории'], ...catalog.categories.map((c) => [c.code, `${c.emoji} ${c.name}`])], filters.category, { 'aria-label': 'Категория' });
  catSel.addEventListener('change', () => { filters.category = catSel.value; draw(); });
  const search = input({ type: 'search', placeholder: 'Работа, комментарий, имя', value: filters.q, 'aria-label': 'Поиск' });
  search.addEventListener('input', () => { filters.q = search.value; draw(); });
  const sharesToggle = h('input', { type: 'checkbox', checked: filters.hideShares });
  sharesToggle.addEventListener('change', () => { filters.hideShares = sharesToggle.checked; draw(); });

  draw();
  return h('div', null,
    h('div', { class: 'toolbar' }, workerSel, catSel, search,
      h('label', { class: 'check' }, sharesToggle, 'Скрыть автоматические начисления')),
    h('section', { class: 'card card-flush' }, box));
}

// Таблица записей — используется и в журнале, и в карточке работника.
export function entriesTable(rows, { showWorker = false, onChange }) {
  if (!rows.length) return empty('Записей нет.');
  const total = rows.reduce((a, e) => a + e.total, 0);
  const days = new Set(rows.map((e) => e.work_date)).size;

  const columns = [
    { key: 'date', title: 'Дата', sort: (e) => `${e.work_date}${e.created_at}`, defaultDir: -1, class: 'nowrap', render: (e) => dateWithDay(e.work_date) },
  ];
  if (showWorker) {
    columns.push({
      key: 'worker', title: 'Работник', sort: (e) => e.worker_name.toLowerCase(),
      render: (e) => h('a', { href: `#/workers/${e.worker_id}` }, e.worker_name),
    });
  }
  columns.push(
    {
      key: 'work', title: 'Работа', sort: (e) => e.work_name.toLowerCase(),
      render: (e) => h('div', { class: 'cell-work' },
        h('div', null, h('span', { class: 'cat-emoji', title: e.category_name }, e.category_emoji), ' ', e.work_name,
          e.parent_id !== null ? badge('авто', 'share') : null),
        e.comment ? h('div', { class: 'cell-sub' }, e.comment) : null),
    },
    {
      key: 'qty', title: 'Кол-во', align: 'right', sort: (e) => e.quantity,
      render: (e) => e.parent_id !== null
        ? qty(e.quantity, e.price_type)
        : editableCell({
          value: e.price_type === 'unit' ? Math.round(e.quantity) : e.quantity,
          display: qty(e.quantity, e.price_type),
          title: 'Изменить количество',
          onSave: async (v) => {
            await api('PATCH', `/api/entries/${e.id}`, { quantity: v });
            toast('Количество изменено');
            onChange();
          },
        }),
    },
    {
      key: 'price', title: 'Расценка', align: 'right', sort: (e) => e.price,
      render: (e) => e.price_type === 'custom' ? h('span', { class: 'muted' }, '—') : `${money(e.price)}/${UNITS[e.price_type]}`,
    },
    { key: 'total', title: 'Сумма', align: 'right', sort: (e) => e.total, defaultDir: -1, render: (e) => h('b', null, money(e.total)) },
    {
      key: 'actions', title: '', class: 'col-actions',
      render: (e) => e.parent_id !== null
        ? h('span', { class: 'muted small', title: 'Меняется вместе с записью работника' }, 'авто')
        : h('button', {
          class: 'icon-btn icon-btn-danger', type: 'button', 'aria-label': 'Удалить запись', title: 'Удалить запись',
          onClick: () => confirmDialog({
            title: 'Удалить запись?',
            message: `${e.worker_name}: ${e.work_name}, ${qty(e.quantity, e.price_type)} на ${money(e.total)} (${dateWithDay(e.work_date)}). Связанные начисления тоже удалятся.`,
            onConfirm: async () => {
              await api('DELETE', `/api/entries/${e.id}`);
              toast('Запись удалена');
              onChange();
            },
          }),
        }, '×'),
    });

  const colspan = columns.length - 2;
  return sortableTable({
    rows, columns,
    initialSort: { key: 'date', dir: -1 },
    footer: h('tfoot', null, h('tr', null,
      h('td', { colspan }, `${rows.length} ${plural(rows.length, 'запись', 'записи', 'записей')} · ${days} ${plural(days, 'день', 'дня', 'дней')}`),
      h('td', { class: 'num' }, h('b', null, money(total))),
      h('td'))),
  });
}

function lastDayOfMonth(month) {
  const [y, m] = month.split('-').map(Number);
  return `${month}-${String(new Date(y, m, 0).getDate()).padStart(2, '0')}`;
}

// Окно «Добавить запись» за работника. Расценка берётся текущая из прайса.
export function addEntryDialog({ month, catalog, workerId, onDone }) {
  const today = todayISO();
  const defaultDate = today.startsWith(month) ? today : (lastDayOfMonth(month) < today ? lastDayOfMonth(month) : today);
  const workers = catalog.workers;

  const workerSel = select([['', 'Выберите работника'], ...workers.map((w) => [w.id, w.name])], workerId || '');
  const workSel = h('select', { class: 'input' });
  const date = input({ type: 'date', value: defaultDate, max: today });
  const amount = input({ inputmode: 'decimal', placeholder: '0' });
  const amountField = field('Количество', amount);
  const comment = input({ maxlength: 200, placeholder: 'Необязательно' });
  const preview = h('div', { class: 'preview' });

  const worksById = Object.fromEntries(catalog.works.map((w) => [w.code, w]));

  const fillWorks = () => {
    const wid = Number(workerSel.value);
    const cats = catalog.categories.filter((c) => c.workers.includes(wid));
    workSel.replaceChildren();
    if (!wid) {
      workSel.append(h('option', { value: '' }, 'Сначала выберите работника'));
    } else if (!cats.length) {
      workSel.append(h('option', { value: '' }, 'У работника нет категорий — назначьте их в карточке'));
    } else {
      for (const c of cats) {
        workSel.append(h('optgroup', { label: `${c.emoji} ${c.name}` },
          catalog.works.filter((w) => w.category_code === c.code && !['drill_cabinet', 'drill_mezz'].includes(w.code)).map((w) =>
            h('option', { value: w.code }, w.price_type === 'custom' ? `${w.name} (сумма)` : `${w.name} — ${money(w.price)}/${UNITS[w.price_type]}`))));
      }
    }
    update();
  };

  const update = () => {
    const work = worksById[workSel.value];
    const label = amountField.querySelector('.field-label');
    if (!work) {
      label.textContent = 'Количество';
      preview.textContent = '';
      return;
    }
    label.textContent = work.price_type === 'custom' ? 'Сумма, ₽' : work.price_type === 'square' ? 'Площадь, м²' : 'Количество, шт';
    const value = parseFloat(amount.value.replace(',', '.'));
    preview.textContent = value > 0 ? `Будет начислено: ${money(value * work.price)}` : '';
  };

  workerSel.addEventListener('change', fillWorks);
  workSel.addEventListener('change', update);
  amount.addEventListener('input', update);
  fillWorks();

  openModal({
    title: 'Добавить запись',
    content: h('div', { class: 'form' },
      field('Работник', workerSel),
      field('Работа', workSel),
      h('div', { class: 'form-row' }, field('Дата', date), amountField),
      field('Комментарий', comment),
      preview),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Записать', kind: 'primary', submit: true,
        onClick: async () => {
          if (!workerSel.value) throw new Error('Выберите работника');
          if (!workSel.value) throw new Error('Выберите работу');
          const res = await api('POST', '/api/entries', {
            worker_id: Number(workerSel.value),
            work_code: workSel.value,
            quantity: amount.value,
            date: date.value,
            comment: comment.value,
          });
          toast(`Записано на ${money(res.total)}`);
          onDone();
        },
      },
    ],
  });
}

