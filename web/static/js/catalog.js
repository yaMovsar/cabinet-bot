// Прайс и категории: расценки, оклады, премии, доля управляющего.
import {
  h, api, money, badge, empty, openModal, confirmDialog, field, input, select, editableCell, toast, UNITS, plural,
} from './core.js';

export const title = 'Прайс и категории';
export const monthly = false;

let query = '';

export async function render(ctx) {
  const catalog = await api('GET', '/api/catalog');
  const workersById = Object.fromEntries(catalog.workers.map((w) => [w.id, w.name]));
  const priced = catalog.works.filter((w) => w.price_type !== 'custom').length;
  ctx.setTitle('Прайс и категории', `${catalog.categories.length} ${plural(catalog.categories.length, 'категория', 'категории', 'категорий')} · ${priced} ${plural(priced, 'вид работы', 'вида работ', 'видов работ')}`);
  ctx.setActions(h('button', { class: 'btn btn-primary', type: 'button', onClick: () => categoryDialog(null, catalog, ctx) }, '+ Категория'));

  const list = h('div', { class: 'stack' });
  const draw = () => {
    const q = query.trim().toLowerCase();
    const cards = catalog.categories.map((c) => {
      let works = catalog.works.filter((w) => w.category_code === c.code);
      if (q) {
        const catMatch = c.name.toLowerCase().includes(q);
        if (!catMatch) works = works.filter((w) => w.name.toLowerCase().includes(q));
        if (!catMatch && !works.length) return null;
      }
      return categoryCard(c, works, catalog, workersById, ctx);
    }).filter(Boolean);
    list.replaceChildren(...(cards.length ? cards : [empty(q ? 'Ничего не нашлось.' : 'Категорий пока нет. Создайте первую.')]));
  };
  const search = input({ type: 'search', placeholder: 'Найти работу или категорию', value: query, 'aria-label': 'Поиск' });
  search.addEventListener('input', () => { query = search.value; draw(); });
  draw();

  return h('div', null,
    h('div', { class: 'toolbar' }, search,
      h('span', { class: 'muted small' }, 'Новая расценка действует для новых записей, старые не пересчитываются.')),
    list);
}

function categoryCard(c, works, catalog, workersById, ctx) {
  const facts = [];
  facts.push(fact('Оклад', c.monthly_salary ? money(c.monthly_salary) + ' в месяц' : 'нет'));
  facts.push(fact('Премия', c.bonus_threshold
    ? `+${money(c.bonus_amount)} за каждые ${money(c.bonus_threshold)}${c.bonus_min_earned ? `, от ${money(c.bonus_min_earned)}` : ''}`
    : 'нет'));
  facts.push(fact('Управляющий', c.share_manager_name || 'нет'));
  const members = c.workers.map((id) => workersById[id]).filter(Boolean);
  facts.push(fact('Работники', members.length ? members.join(', ') : 'никого', members.length > 4 ? 'fact-wide' : ''));

  const rows = works.map((w) => workRow(w, c, ctx));
  return h('section', { class: 'card card-flush category' },
    h('div', { class: 'category-head' },
      h('div', { class: 'category-title' },
        h('span', { class: 'category-emoji' }, c.emoji),
        h('h2', null, c.name),
        h('span', { class: 'muted small code' }, c.code)),
      h('div', { class: 'category-tools' },
        h('button', { class: 'btn btn-sm', type: 'button', onClick: () => workDialog(c, ctx) }, '+ Вид работы'),
        h('button', { class: 'btn btn-sm', type: 'button', onClick: () => categoryDialog(c, catalog, ctx) }, 'Настройки'))),
    h('div', { class: 'facts' }, facts),
    rows.length
      ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
        h('thead', null, h('tr', null,
          h('th', null, 'Работа'), h('th', null, 'Оплата'), h('th', { class: 'num' }, 'Расценка'),
          h('th', { class: 'num', title: 'Сколько получает управляющий категории с каждой единицы' }, 'Доля упр.'),
          h('th', { class: 'num' }, 'Записей'), h('th', { class: 'col-actions' }))),
        h('tbody', null, rows)))
      : empty('В категории нет работ.'));
}

function fact(label, value, cls = '') {
  return h('div', { class: `fact ${cls}` }, h('span', { class: 'fact-label' }, label), h('span', { class: 'fact-value' }, value));
}

function workRow(w, c, ctx) {
  if (w.price_type === 'custom') {
    return h('tr', { class: 'row-dim' },
      h('td', null, w.name), h('td', { colspan: 3, class: 'muted' }, 'работник сам вводит сумму'),
      h('td', { class: 'num' }, w.uses || '—'), h('td'));
  }
  const patch = async (data, message) => {
    await api('PATCH', `/api/works/${encodeURIComponent(w.code)}`, data);
    toast(message);
    ctx.refresh();
  };
  const typeSel = select([['unit', 'за штуку'], ['square', 'за м²']], w.price_type, { class: 'input input-inline input-select', 'aria-label': 'Тип оплаты' });
  typeSel.addEventListener('change', async () => {
    try {
      await patch({ price_type: typeSel.value }, 'Тип оплаты изменён');
    } catch (err) {
      typeSel.value = w.price_type;
      toast(err.message, 'error');
    }
  });
  return h('tr', null,
    h('td', null, editableCell({ value: w.name, display: w.name, inputProps: { inputmode: 'text', maxlength: 60 }, onSave: (v) => patch({ name: v }, 'Название изменено') })),
    h('td', null, typeSel),
    h('td', { class: 'num' }, editableCell({ value: w.price, display: `${money(w.price)}/${UNITS[w.price_type]}`, onSave: (v) => patch({ price: v }, 'Расценка изменена') })),
    h('td', { class: 'num' }, editableCell({
      value: w.manager_rate,
      display: w.manager_rate ? money(w.manager_rate) : h('span', { class: 'muted' }, '—'),
      onSave: (v) => patch({ manager_rate: v || 0 }, 'Доля управляющего изменена'),
    })),
    h('td', { class: 'num' }, w.uses || h('span', { class: 'muted' }, '—')),
    h('td', { class: 'col-actions' }, h('button', {
      class: 'icon-btn icon-btn-danger', type: 'button', 'aria-label': `Удалить ${w.name}`, title: 'Удалить',
      onClick: () => confirmDialog({
        title: `Удалить «${w.name}»?`,
        message: w.uses
          ? `По этой работе есть ${w.uses} ${plural(w.uses, 'запись', 'записи', 'записей')} — они останутся, а работа пропадёт из прайса и из списка в боте.`
          : 'Работа пропадёт из прайса и из списка в боте.',
        onConfirm: async () => {
          await api('DELETE', `/api/works/${encodeURIComponent(w.code)}`);
          toast('Работа удалена');
          ctx.refresh();
        },
      }),
    }, '×')));
}

function workDialog(category, ctx) {
  const name = input({ maxlength: 60, placeholder: 'Например: Упаковка большой двери' });
  const type = select([['unit', 'За штуку'], ['square', 'За м²']], 'unit');
  const price = input({ inputmode: 'decimal', placeholder: '0' });
  openModal({
    title: `Новая работа: ${category.emoji} ${category.name}`,
    content: h('div', { class: 'form' },
      field('Название', name),
      h('div', { class: 'form-row' }, field('Оплата', type), field('Расценка, ₽', price))),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Добавить', kind: 'primary', submit: true,
        onClick: async () => {
          await api('POST', '/api/works', { name: name.value, price_type: type.value, price: price.value, category_code: category.code });
          toast('Работа добавлена — она уже видна работникам в боте');
          ctx.refresh();
        },
      },
    ],
  });
}

function categoryDialog(c, catalog, ctx) {
  const isNew = !c;
  const name = input({ value: c ? c.name : '', maxlength: 50, placeholder: 'Например: Шкафы' });
  const emoji = input({ value: c ? c.emoji : '📦', maxlength: 16, class: 'input input-emoji' });
  const content = h('div', { class: 'form' }, h('div', { class: 'form-row form-row-emoji' }, field('Эмодзи', emoji), field('Название', name)));
  let extra = null;

  if (!isNew) {
    const salary = input({ value: c.monthly_salary || '', inputmode: 'decimal', placeholder: '0' });
    const threshold = input({ value: c.bonus_threshold || '', inputmode: 'decimal', placeholder: '0' });
    const amount = input({ value: c.bonus_amount || '', inputmode: 'decimal', placeholder: '0' });
    const minEarned = input({ value: c.bonus_min_earned || '', inputmode: 'decimal', placeholder: '0' });
    const manager = select([['', 'Нет'], ...catalog.staff.map((w) => [w.id, w.role === 'worker' ? w.name : `${w.name} (${w.role === 'admin' ? 'админ' : 'управляющий'})`])],
      c.share_manager_id ?? '');
    const example = h('div', { class: 'preview' });
    const updateExample = () => {
      const t = parseFloat(threshold.value.replace(',', '.')) || 0;
      const a = parseFloat(amount.value.replace(',', '.')) || 0;
      example.textContent = t > 0 && a > 0
        ? `Пример: заработал ${money(t * 2.5)} → премия ${money(Math.floor(2.5) * a)}`
        : 'Премия выключена (порог 0).';
    };
    [threshold, amount].forEach((el) => el.addEventListener('input', updateExample));
    updateExample();
    content.append(
      h('h3', { class: 'form-section' }, 'Оклад'),
      field('Оклад в месяц, ₽', salary, 'Добавляется к сдельной оплате каждого работника категории. 0 — без оклада.'),
      h('h3', { class: 'form-section' }, 'Премия'),
      h('div', { class: 'form-row' }, field('Каждые, ₽', threshold), field('Премия, ₽', amount)),
      field('Минимальный заработок для премии, ₽', minEarned, 'Если в категории заработано меньше — премии нет.'),
      example,
      h('h3', { class: 'form-section' }, 'Доля управляющего'),
      field('Управляющий категории', manager, 'Получает долю с каждой работы бригады в этой категории. Ставки — в колонке «Доля упр.» прайса.'));
    extra = () => ({
      monthly_salary: salary.value || 0,
      bonus_threshold: threshold.value || 0,
      bonus_amount: amount.value || 0,
      bonus_min_earned: minEarned.value || 0,
      share_manager_id: manager.value ? Number(manager.value) : null,
    });
  }

  openModal({
    title: isNew ? 'Новая категория' : `Настройки: ${c.name}`,
    wide: !isNew,
    content,
    actions: [
      { label: 'Отмена' },
      {
        label: isNew ? 'Создать' : 'Сохранить', kind: 'primary', submit: true,
        onClick: async () => {
          if (isNew) {
            await api('POST', '/api/categories', { name: name.value, emoji: emoji.value });
            toast('Категория создана. Добавьте в неё работы и работников.');
          } else {
            await api('PATCH', `/api/categories/${encodeURIComponent(c.code)}`, { name: name.value, emoji: emoji.value, ...extra() });
            toast('Категория сохранена');
          }
          ctx.refresh();
        },
      },
    ],
  });
}
