// Прайс и категории: расценки, оклады, премии, доля управляющего.
import {
  h, api, money, num, badge, empty, openModal, confirmDialog, field, input, select, editableCell, toast, UNITS, plural,
  kpi, icon, avatar, monthTitle, dateShort, qty,
} from './core.js';

export const title = 'Категории';

let query = '';
let tab = 'works';

export async function render(ctx) {
  const catalog = await api('GET', '/api/catalog');
  const workersById = Object.fromEntries(catalog.workers.map((w) => [w.id, w.name]));
  const cats = catalog.categories;
  const priced = catalog.works.filter((w) => w.price_type !== 'custom').length;
  ctx.setTitle('Категории и прайс', `${cats.length} ${plural(cats.length, 'категория', 'категории', 'категорий')} · ${priced} ${plural(priced, 'вид работы', 'вида работ', 'видов работ')}`);
  ctx.setActions(h('button', { class: 'btn btn-primary', type: 'button', onClick: () => categoryDialog(null, catalog, ctx) }, icon('plus'), 'Категория'));

  if (!cats.length) return h('section', { class: 'card' }, empty('Категорий пока нет. Создайте первую.'));

  const selected = cats.find((c) => c.code === ctx.params.code) || cats[0];
  const month = await api('GET', `/api/categories/${encodeURIComponent(selected.code)}/month?month=${ctx.month}`);
  if (!ctx.isCurrent()) return h('div');

  // ---------- список категорий ----------
  const listBox = h('nav', { class: 'cat-list', 'aria-label': 'Категории' });
  const drawList = () => {
    const q = query.trim().toLowerCase();
    const items = cats.filter((c) => !q || c.name.toLowerCase().includes(q)
      || catalog.works.some((w) => w.category_code === c.code && w.name.toLowerCase().includes(q)));
    listBox.replaceChildren(...(items.length ? items.map((c) => {
      const works = catalog.works.filter((w) => w.category_code === c.code && w.price_type !== 'custom').length;
      const active = c.code === selected.code;
      return h('a', { class: `cat-item ${active ? 'active' : ''}`, href: `#/catalog/${encodeURIComponent(c.code)}`, 'aria-current': active ? 'page' : null },
        h('span', { class: 'cat-item-emoji' }, c.emoji),
        h('span', { class: 'cat-item-text' },
          h('span', { class: 'cat-item-name' }, c.name),
          h('span', { class: 'cat-item-meta' }, `${works} ${plural(works, 'работа', 'работы', 'работ')} · ${c.workers.length} чел.`)));
    }) : [empty('Ничего не нашлось.')]));
  };
  const search = input({ type: 'search', placeholder: 'Найти категорию или работу', value: query, 'aria-label': 'Поиск категории' });
  search.addEventListener('input', () => { query = search.value; drawList(); });
  drawList();

  // ---------- выбранная категория ----------
  const t = month.totals;
  const works = catalog.works.filter((w) => w.category_code === selected.code);
  const monthByWork = Object.fromEntries(month.works.map((w) => [w.code, w]));
  const pricedHere = works.filter((w) => w.price_type !== 'custom').length;
  const members = selected.workers.map((id) => ({ id, name: workersById[id] })).filter((m) => m.name);

  const head = h('div', { class: 'cat-head' },
    h('div', { class: 'category-title' },
      h('span', { class: 'category-emoji category-emoji-lg' }, selected.emoji),
      h('div', null,
        h('h2', null, selected.name),
        h('div', { class: 'muted small' }, `${members.length} ${plural(members.length, 'работник', 'работника', 'работников')} · ${pricedHere} ${plural(pricedHere, 'вид работы', 'вида работ', 'видов работ')}`))),
    h('div', { class: 'category-tools' },
      h('button', { class: 'btn btn-sm', type: 'button', onClick: () => categoryDialog(selected, catalog, ctx) }, 'Настройки')));

  const kpis = h('div', { class: 'kpis kpis-4 cat-kpis' },
    kpi(`Заработано · ${monthTitle(ctx.month).toLowerCase()}`, money(t.earned), t.entries ? `${t.entries} ${plural(t.entries, 'запись', 'записи', 'записей')}` : 'записей нет', { icon: 'trend' }),
    kpi('Работали', `${t.workers} из ${members.length}`, t.workers ? 'человек в этом месяце' : 'в этом месяце никто', { icon: 'people' }),
    kpi('Доля управляющего', money(t.manager_share), selected.share_manager_name || 'управляющий не назначен', { icon: 'wallet' }),
    kpi('Оклад и премия', selected.monthly_salary ? money(selected.monthly_salary) : 'нет оклада',
      selected.bonus_threshold ? `премия +${money(selected.bonus_amount)} за каждые ${money(selected.bonus_threshold)}` : 'премии нет', { icon: 'banknote' }));

  const tabs = [['works', 'Работы и расценки'], ['people', `Работники · ${members.length}`], ['terms', 'Условия']];
  const tabBar = h('div', { class: 'tabs', role: 'tablist' });
  const panel = h('div', { class: 'tab-panel', role: 'tabpanel' });
  const drawTab = () => {
    tabBar.replaceChildren(...tabs.map(([k, label]) => h('button', {
      type: 'button', role: 'tab', class: `tab ${tab === k ? 'active' : ''}`, 'aria-selected': String(tab === k),
      onClick: () => { tab = k; drawTab(); },
    }, label)));
    if (tab === 'works') panel.replaceChildren(worksPanel(selected, works, monthByWork, ctx));
    else if (tab === 'people') panel.replaceChildren(peoplePanel(selected, members, month, catalog, ctx));
    else panel.replaceChildren(termsPanel(selected, catalog, ctx));
  };
  drawTab();

  return h('div', { class: 'cat-layout' },
    h('aside', { class: 'cat-aside' }, search, listBox),
    h('div', { class: 'cat-main' },
      h('section', { class: 'card cat-card' }, head, kpis),
      h('section', { class: 'card card-flush' }, h('div', { class: 'tabs-wrap' }, tabBar), panel)));
}

function worksPanel(c, works, monthByWork, ctx) {
  const rows = works.map((w) => workRow(w, c, ctx, monthByWork[w.code]));
  return h('div', null,
    h('div', { class: 'panel-tools' },
      h('span', { class: 'muted small' }, 'Нажмите на название или цену, чтобы изменить. Новая цена действует для новых записей.'),
      h('button', { class: 'btn btn-sm btn-primary', type: 'button', onClick: () => workDialog(c, ctx) }, icon('plus'), 'Вид работы')),
    rows.length
      ? h('div', { class: 'table-wrap category' }, h('table', { class: 'table' },
        h('thead', null, h('tr', null,
          h('th', null, 'Работа'), h('th', null, 'Оплата'), h('th', { class: 'num' }, 'Расценка'),
          h('th', { class: 'num', title: 'Сколько получает управляющий категории с каждой единицы' }, 'Доля упр.'),
          h('th', { class: 'num' }, 'За месяц'), h('th', { class: 'col-actions' }))),
        h('tbody', null, rows)))
      : empty('В категории нет работ. Добавьте первую.'));
}

function peoplePanel(c, members, month, catalog, ctx) {
  const stats = Object.fromEntries(month.workers.map((w) => [w.id, w]));
  const outsiders = month.workers.filter((w) => !c.workers.includes(w.id));
  const list = [...members.map((m) => ({ ...m, member: true, ...(stats[m.id] || {}) })), ...outsiders.map((w) => ({ ...w, member: false }))]
    .sort((a, b) => (b.earned || 0) - (a.earned || 0) || a.name.localeCompare(b.name));
  const max = Math.max(1, ...list.map((p) => p.earned || 0));
  return h('div', null,
    h('div', { class: 'panel-tools' },
      h('span', { class: 'muted small' }, 'Работник видит в боте только работы своих категорий.'),
      h('button', { class: 'btn btn-sm btn-primary', type: 'button', onClick: () => membersDialog(c, catalog, ctx) }, 'Изменить состав')),
    list.length
      ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
        h('thead', null, h('tr', null,
          h('th', null, 'Работник'), h('th', null, `Заработано в категории · ${monthTitle(ctx.month).toLowerCase()}`),
          h('th', { class: 'num' }, 'Дней'), h('th', { class: 'num' }, 'Последняя запись'))),
        h('tbody', null, list.map((p) => h('tr', { class: `clickable ${p.earned ? '' : 'row-dim'}`, onClick: () => ctx.navigate(`workers/${p.id}`) },
          h('td', null, h('div', { class: 'cell-name' }, avatar(p.name), h('a', { href: `#/workers/${p.id}` }, p.name),
            p.member ? null : badge('не в категории', 'ghost'))),
          h('td', { class: 'cell-meter' }, p.earned
            ? h('div', { class: 'inline-meter' }, h('div', { class: 'meter' }, h('span', { style: { width: `${(p.earned / max) * 100}%` } })), h('b', { class: 'num' }, money(p.earned)))
            : h('span', { class: 'muted' }, 'не работал')),
          h('td', { class: 'num' }, p.days || h('span', { class: 'muted' }, '—')),
          h('td', { class: 'num' }, p.last_date ? dateShort(p.last_date) : h('span', { class: 'muted' }, '—')))))))
      : empty('В категории пока никого. Нажмите «Изменить состав».'));
}

function termsPanel(c, catalog, ctx) {
  const item = (title, value, hint) => h('div', { class: 'term' },
    h('div', { class: 'term-title' }, title), h('div', { class: 'term-value' }, value), h('div', { class: 'term-hint' }, hint));
  return h('div', { class: 'terms' },
    item('Оклад', c.monthly_salary ? `${money(c.monthly_salary)} в месяц` : 'Нет',
      'Добавляется к сдельной оплате каждого работника категории.'),
    item('Премия', c.bonus_threshold ? `+${money(c.bonus_amount)} за каждые ${money(c.bonus_threshold)}` : 'Нет',
      c.bonus_min_earned ? `Если заработано не меньше ${money(c.bonus_min_earned)}.` : 'Считается от заработка в этой категории.'),
    item('Управляющий', c.share_manager_name || 'Не назначен',
      'Получает долю с каждой работы бригады — ставки в колонке «Доля упр.».'),
    h('div', { class: 'terms-foot' },
      h('button', { class: 'btn', type: 'button', onClick: () => categoryDialog(c, catalog, ctx) }, 'Изменить условия')));
}

function membersDialog(c, catalog, ctx) {
  const chosen = new Set(c.workers);
  const search = input({ type: 'search', placeholder: 'Найти по имени', 'aria-label': 'Найти по имени' });
  const list = h('div', { class: 'check-list check-list-tall' });
  const counter = h('span', { class: 'muted small' });
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    counter.textContent = `выбрано ${chosen.size}`;
    list.replaceChildren(...catalog.workers.filter((w) => !q || w.name.toLowerCase().includes(q)).map((w) => {
      const box = h('input', { type: 'checkbox', checked: chosen.has(w.id) });
      box.addEventListener('change', () => { if (box.checked) chosen.add(w.id); else chosen.delete(w.id); counter.textContent = `выбрано ${chosen.size}`; });
      const others = catalog.categories.filter((x) => x.code !== c.code && x.workers.includes(w.id)).map((x) => x.emoji).join(' ');
      return h('label', { class: 'check-row' }, box, avatar(w.name, 'sm'), h('span', null, w.name), h('span', { class: 'muted small' }, others));
    }));
  };
  search.addEventListener('input', draw);
  draw();
  openModal({
    title: `Кто работает: ${c.emoji} ${c.name}`,
    content: h('div', { class: 'form' },
      h('div', { class: 'toolbar toolbar-tight' }, search, counter),
      list,
      h('p', { class: 'field-hint' }, 'Справа — другие категории работника. Записи работы не удаляются, если убрать человека из категории.')),
    actions: [
      { label: 'Отмена' },
      {
        label: 'Сохранить', kind: 'primary',
        onClick: async () => {
          const res = await api('PUT', `/api/categories/${encodeURIComponent(c.code)}/workers`, { worker_ids: [...chosen] });
          toast(res.added || res.removed ? `Состав обновлён: +${res.added} / −${res.removed}` : 'Без изменений');
          ctx.refresh();
        },
      },
    ],
  });
}

function workRow(w, c, ctx, m) {
  if (w.price_type === 'custom') {
    return h('tr', { class: 'row-dim' },
      h('td', null, w.name), h('td', { colspan: 3, class: 'muted' }, 'работник сам вводит сумму'),
      monthCell(m, w), h('td'));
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
    monthCell(m, w),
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

function monthCell(m, w) {
  if (!m) return h('td', { class: 'num' }, h('span', { class: 'muted' }, '—'));
  return h('td', { class: 'num' },
    h('div', null, h('b', null, money(m.total))),
    h('div', { class: 'cell-sub' }, w.price_type === 'custom' ? `${m.entries} ${plural(m.entries, 'запись', 'записи', 'записей')}` : qty(m.qty, w.price_type)));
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
