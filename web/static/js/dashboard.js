// Главная: деньги месяца, выработка по дням, кто работал сегодня, на кого обратить внимание.
import { h, s, api, money, monthTitle, dateWithDay, dateShort, parseISODate, plural, empty, todayISO, kpi, avatar, icon } from './core.js';

export const title = 'Главная';

export async function render(ctx) {
  const data = await api('GET', `/api/dashboard?month=${ctx.month}`);
  const t = data.totals;
  ctx.setTitle('Главная', `${monthTitle(ctx.month)} · работали ${t.workers_active} из ${t.workers_total}`);
  ctx.setActions(h('button', { class: 'btn btn-primary', type: 'button', onClick: () => ctx.navigate('payroll') }, icon('wallet'), 'Выдать зарплату'));

  const accruedParts = [`сдельно ${money(t.earned)}`];
  if (t.fixed_salary) accruedParts.push(`оклады ${money(t.fixed_salary)}`);
  if (t.bonus) accruedParts.push(`премии ${money(t.bonus)}`);

  const kpis = h('section', { class: 'kpis' },
    kpi('К выплате', money(t.to_pay), `начислено − авансы ${money(t.advances)} − штрафы ${money(t.penalties)}`, { kind: 'accent', icon: 'banknote' }),
    kpi('Начислено', money(t.accrued), accruedParts.join(' · '), { icon: 'trend' }),
    kpi('Авансы выданы', money(t.advances), t.penalties ? `штрафы ${money(t.penalties)}` : 'штрафов нет', { icon: 'minus' }),
    kpi('Расходы цеха', money(t.expenses), 'аренда, свет, материалы', { icon: 'receipt' }),
    kpi('Подготовить денег', money(t.cash_need), 'к выплате + расходы', { kind: 'strong', icon: 'safe' }));

  return h('div', { class: 'dashboard' },
    kpis,
    h('div', { class: 'grid grid-main' },
      card('Выработка по дням', dayChart(data.days), daysCaption(data.days)),
      todayCard(data.today, ctx)),
    h('div', { class: 'grid grid-3' },
      card('Больше всех за месяц', topList(data.top, ctx)),
      card('Давно не записывали', inactiveList(data.inactive, ctx), 'больше 14 дней без записей'),
      card('Доля управляющих', sharesList(data.manager_shares), 'начислено с работы бригады')));
}

function card(title, body, caption) {
  return h('section', { class: 'card' },
    h('div', { class: 'card-head' }, h('h2', null, title), caption ? h('span', { class: 'card-caption' }, caption) : null),
    body);
}

function daysCaption(days) {
  const worked = days.filter((d) => d.total > 0);
  if (!worked.length) return null;
  const avg = worked.reduce((a, d) => a + d.total, 0) / worked.length;
  return `в среднем ${money(avg)} за рабочий день`;
}

function niceStep(max) {
  const raw = max / 4;
  const pow = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((v) => v >= raw);
  return step || pow * 10;
}

function shortMoney(v) {
  if (v >= 1e6) return `${(v / 1e6).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} млн`;
  if (v >= 1e3) return `${Math.round(v / 1e3)} тыс`;
  return String(Math.round(v));
}

function dayChart(days) {
  if (!days.some((d) => d.total > 0)) return empty('В этом месяце записей пока нет.');
  const W = 720, H = 220, padL = 52, padR = 8, padT = 10, padB = 26;
  const max = Math.max(...days.map((d) => d.total));
  const step = niceStep(max);
  const top = Math.ceil(max / step) * step;
  const innerW = W - padL - padR, innerH = H - padT - padB;
  const slot = innerW / days.length;
  const barW = Math.max(3, Math.min(18, slot * 0.66));
  const y = (v) => padT + innerH - (v / top) * innerH;
  const todayIso = todayISO();

  const tip = h('div', { class: 'chart-tip', hidden: true });
  const svg = s('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Начислено по дням месяца' });

  for (let v = 0; v <= top; v += step) {
    svg.append(
      s('line', { x1: padL, x2: W - padR, y1: y(v), y2: y(v), class: v === 0 ? 'axis' : 'gridline' }),
      s('text', { x: padL - 8, y: y(v) + 4, class: 'tick', 'text-anchor': 'end' }, v === 0 ? '0' : shortMoney(v)));
  }

  const lastDay = days.length;
  days.forEach((d, i) => {
    const date = parseISODate(d.date);
    const weekend = date.getDay() === 0 || date.getDay() === 6;
    const x = padL + slot * i + (slot - barW) / 2;
    const dayNum = i + 1;
    if (dayNum === 1 || dayNum === lastDay || (dayNum % 5 === 0 && lastDay - dayNum > 2)) {
      svg.append(s('text', { x: x + barW / 2, y: H - 8, class: 'tick', 'text-anchor': 'middle' }, String(dayNum)));
    }
    if (d.total <= 0) return;
    const bar = s('rect', {
      x, y: y(d.total), width: barW, height: Math.max(1, innerH - (y(d.total) - padT)), rx: 2,
      class: `bar ${weekend ? 'bar-weekend' : ''} ${d.date === todayIso ? 'bar-today' : ''}`,
    });
    // широкая невидимая зона, чтобы подсказка ловилась и на низких столбиках
    const hit = s('rect', { x: padL + slot * i, y: padT, width: slot, height: innerH, class: 'hit' });
    const show = () => {
      tip.hidden = false;
      tip.replaceChildren(
        h('strong', null, dateWithDay(d.date)),
        h('span', null, money(d.total)),
        h('span', { class: 'muted' }, `${d.workers} ${plural(d.workers, 'человек', 'человека', 'человек')}`));
      const box = svg.getBoundingClientRect();
      const left = ((x + barW / 2) / W) * box.width;
      tip.style.left = `${Math.min(Math.max(left, 70), box.width - 70)}px`;
      tip.style.top = `${(y(d.total) / H) * box.height}px`;
      bar.classList.add('bar-hover');
    };
    const hide = () => { tip.hidden = true; bar.classList.remove('bar-hover'); };
    hit.addEventListener('mouseenter', show);
    hit.addEventListener('mouseleave', hide);
    svg.append(bar, hit);
  });

  const legend = h('div', { class: 'chart-legend' },
    h('span', null, h('i', { class: 'dot dot-work' }), 'будни'),
    h('span', null, h('i', { class: 'dot dot-weekend' }), 'выходные'),
    days.some((d) => d.date === todayIso) ? h('span', null, h('i', { class: 'dot dot-today' }), 'сегодня') : null);
  return h('div', { class: 'chart-wrap' }, svg, tip, legend);
}

function todayCard(today, ctx) {
  const list = today.worked.length
    ? h('ul', { class: 'rows' }, today.worked.map((w) => h('li', null,
      h('a', { class: 'person', href: `#/workers/${w.id}` }, avatar(w.name, 'sm'), h('span', null, w.name)),
      h('span', { class: 'num' }, money(w.total)))))
    : empty('Сегодня ещё никто не записал работу.');
  const missing = today.missing.length
    ? h('div', { class: 'missing' },
      h('div', { class: 'missing-title' }, `Не записали (${today.missing.length})`),
      h('div', { class: 'chips' }, today.missing.map((w) => h('a', { class: 'chip', href: `#/workers/${w.id}` }, w.name))))
    : h('div', { class: 'missing missing-ok' }, 'Записали все.');
  return h('section', { class: 'card' },
    h('div', { class: 'card-head' },
      h('h2', null, 'Сегодня'),
      h('span', { class: 'card-caption' }, dateWithDay(today.date))),
    h('div', { class: 'today-total' }, money(today.total)),
    list,
    missing);
}

function topList(top, ctx) {
  if (!top.length) return empty('Пока нет записей.');
  const max = top[0].earned || 1;
  return h('ul', { class: 'rows rows-bars' }, top.map((w) => h('li', null,
    h('div', { class: 'row-main' },
      h('a', { class: 'person', href: `#/workers/${w.id}` }, avatar(w.name, 'sm'), h('span', null, w.name)),
      h('span', { class: 'num' }, money(w.earned))),
    h('div', { class: 'meter' }, h('span', { style: { width: `${(w.earned / max) * 100}%` } })),
    h('div', { class: 'row-sub' }, `${w.work_days} ${plural(w.work_days, 'рабочий день', 'рабочих дня', 'рабочих дней')}`))));
}

function inactiveList(items, ctx) {
  if (!items.length) return empty('Все записывают работу.');
  return h('ul', { class: 'rows' }, items.sort((a, b) => b.days - a.days).map((w) => h('li', null,
    h('a', { class: 'person', href: `#/workers/${w.id}` }, avatar(w.name, 'sm'), h('span', null, w.name)),
    h('span', { class: 'muted' }, w.last_work_date ? `с ${dateShort(w.last_work_date)}` : 'ни одной записи'))));
}

function sharesList(items) {
  if (!items.length) return empty('В этом месяце долей нет.');
  return h('ul', { class: 'rows' }, items.map((m) => h('li', null,
    h('span', { class: 'person' }, avatar(m.name, 'sm'), h('span', null, m.name)), h('span', { class: 'num' }, money(m.total)))));
}
