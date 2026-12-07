// Рассылка: сообщение от бота выбранным работникам.
import { h, api, money, empty, openModal, input, select, toast, plural, badge } from './core.js';

export const title = 'Рассылка';
export const monthly = false;

const MAX = 4000;
const draft = { text: '', mode: 'all', category: '', selected: new Set() };

export async function render(ctx) {
  const [{ workers }, catalog] = await Promise.all([api('GET', '/api/workers'), api('GET', '/api/catalog')]);
  const people = workers.filter((w) => !w.is_ghost && w.id > 0);
  const ghosts = workers.length - people.length;
  ctx.setTitle('Рассылка', 'Сообщение придёт работникам от бота');

  const pick = () => {
    if (draft.mode === 'all') return people;
    if (draft.mode === 'category') return people.filter((w) => draft.category && w.categories.includes(draft.category));
    if (draft.mode === 'pay') return people.filter((w) => w.balance > 0);
    return people.filter((w) => draft.selected.has(w.id));
  };

  // ---------- получатели ----------
  const modes = [['all', 'Всем'], ['category', 'Категории'], ['pay', 'Есть к выплате'], ['custom', 'Выбрать']];
  const segmented = h('div', { class: 'segmented', role: 'group', 'aria-label': 'Кому' });
  const catSel = select([['', 'Выберите категорию'], ...catalog.categories.map((c) => [c.code, `${c.emoji} ${c.name}`])], draft.category, { 'aria-label': 'Категория' });
  const search = input({ type: 'search', placeholder: 'Найти по имени', 'aria-label': 'Найти по имени' });
  const list = h('div', { class: 'check-list check-list-tall' });
  const counter = h('div', { class: 'recipients-count' });
  const sendBtn = h('button', { class: 'btn btn-primary btn-wide', type: 'button' });

  const drawList = () => {
    const chosen = new Set(pick().map((w) => w.id));
    const q = search.value.trim().toLowerCase();
    const editable = draft.mode === 'custom';
    const shown = people.filter((w) => !q || w.name.toLowerCase().includes(q));
    list.replaceChildren(...(shown.length ? shown.map((w) => {
      const box = h('input', { type: 'checkbox', checked: chosen.has(w.id), disabled: !editable });
      box.addEventListener('change', () => {
        if (box.checked) draft.selected.add(w.id); else draft.selected.delete(w.id);
        update();
      });
      const cats = w.categories.map((c) => catalog.categories.find((x) => x.code === c)).filter(Boolean).map((c) => c.emoji).join(' ');
      return h('label', { class: `check-row ${editable ? '' : 'check-row-static'}` }, box,
        h('span', null, w.name), w.role !== 'worker' ? badge(w.role === 'admin' ? 'Админ' : 'Управляющий', w.role) : null,
        h('span', { class: 'muted small' }, [cats, w.balance > 0 ? money(w.balance) : null].filter(Boolean).join(' · ')));
    }) : [empty('Никого не нашлось.')]));
  };

  const update = () => {
    const n = pick().length;
    counter.replaceChildren(h('b', null, String(n)), ` ${plural(n, 'получатель', 'получателя', 'получателей')}`);
    sendBtn.textContent = n ? `Отправить ${n} ${plural(n, 'человеку', 'людям', 'людям')}` : 'Выберите получателей';
    sendBtn.disabled = !n || !draft.text.trim();
    catSel.hidden = draft.mode !== 'category';
    drawList();
  };

  for (const [k, label] of modes) {
    const b = h('button', { type: 'button', class: draft.mode === k ? 'active' : '', 'aria-pressed': String(draft.mode === k) }, label);
    b.addEventListener('click', () => {
      if (k === 'custom' && draft.mode !== 'custom') {
        // «Выбрать» начинается с текущего набора — удобно убрать пару человек
        draft.selected = new Set(pick().map((w) => w.id));
      }
      draft.mode = k;
      segmented.querySelectorAll('button').forEach((x) => { x.classList.remove('active'); x.setAttribute('aria-pressed', 'false'); });
      b.classList.add('active');
      b.setAttribute('aria-pressed', 'true');
      update();
    });
    segmented.append(b);
  }
  catSel.addEventListener('change', () => { draft.category = catSel.value; update(); });
  search.addEventListener('input', drawList);

  // ---------- текст ----------
  const textarea = h('textarea', { class: 'input textarea', rows: 9, maxlength: MAX, placeholder: 'Например: Завтра цех работает до 15:00. Зарплату выдаём в пятницу.' });
  textarea.value = draft.text;
  const chars = h('span', { class: 'muted small' });
  const bubble = h('div', { class: 'bubble' });
  const syncText = () => {
    draft.text = textarea.value;
    chars.textContent = `${textarea.value.length} / ${MAX}`;
    bubble.textContent = textarea.value.trim() || 'Здесь будет видно, как сообщение выглядит в Telegram.';
    bubble.classList.toggle('bubble-empty', !textarea.value.trim());
    update();
  };
  textarea.addEventListener('input', syncText);

  sendBtn.addEventListener('click', () => {
    const recipients = pick();
    openModal({
      title: 'Отправить рассылку?',
      content: h('div', { class: 'form' },
        h('p', { class: 'modal-text' }, `Сообщение получат ${recipients.length} ${plural(recipients.length, 'человек', 'человека', 'человек')}. Отменить отправку будет нельзя.`),
        h('div', { class: 'bubble' }, draft.text.trim())),
      actions: [
        { label: 'Отмена' },
        {
          label: 'Отправить', kind: 'primary',
          onClick: async () => {
            toast('Отправляю…');
            const res = await api('POST', '/api/broadcast', { text: draft.text, worker_ids: recipients.map((w) => w.id) });
            showResult(res);
            draft.text = '';
            textarea.value = '';
            syncText();
          },
        },
      ],
    });
  });

  const resultBox = h('div');
  function showResult(res) {
    resultBox.replaceChildren(h('div', { class: `notice ${res.failed.length ? 'notice-warn' : 'notice-ok'}` },
      h('div', null,
        h('b', null, `Отправлено: ${res.sent}`),
        res.failed.length ? h('div', null, `Не доставлено (${res.failed.length}): ${res.failed.join(', ')} — заблокировали бота или ни разу его не запускали.`) : null)));
    toast(`Рассылка отправлена: ${res.sent}`);
  }

  syncText();

  return h('div', { class: 'grid grid-broadcast' },
    h('section', { class: 'card' },
      h('div', { class: 'card-head' }, h('h2', null, 'Кому'), counter),
      h('div', { class: 'stack stack-sm' }, segmented, catSel, search, list,
        ghosts ? h('p', { class: 'muted small' }, `${ghosts} ${plural(ghosts, 'работник', 'работника', 'работников')} без Telegram в рассылку не попадают.`) : null)),
    h('section', { class: 'card' },
      h('div', { class: 'card-head' }, h('h2', null, 'Сообщение'), chars),
      h('div', { class: 'stack stack-sm' },
        textarea,
        h('div', { class: 'field-label' }, 'Как увидит работник'),
        h('div', { class: 'chat' }, bubble),
        sendBtn,
        resultBox)));
}
