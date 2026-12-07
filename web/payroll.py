"""
Выдача зарплаты и рассылка с сайта.

Выплаты хранятся в salary_payments: кому, за какой месяц, сколько и как (наличные/перевод).
«К выплате» считается как в боте (сдельно + оклад + премия − авансы − штрафы);
выплаты его не меняют — сайт показывает рядом «выдано» и «осталось».
"""

import asyncio
import logging
import os
import uuid
from datetime import date

from aiohttp import web

import database as db
from reports import generate_salary_report
from utils import MONTHS_RU, format_work_summary
from web import queries
from web.api import ApiError, ok, body, month_param, parse_month, number, text, int_param

routes = web.RouteTableDef()

METHODS = {'cash': 'наличными', 'transfer': 'переводом'}


async def init_payroll_table():
    async with db.pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS salary_payments (
                id SERIAL PRIMARY KEY,
                worker_id BIGINT NOT NULL REFERENCES workers(telegram_id) ON DELETE CASCADE,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                amount REAL NOT NULL,
                method TEXT NOT NULL DEFAULT 'cash',
                comment TEXT DEFAULT '',
                paid_by BIGINT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS salary_payments_month ON salary_payments (year, month)")
        # одна выдача может состоять из двух выплат (наличные + перевод) — их связывает batch
        await conn.execute("ALTER TABLE salary_payments ADD COLUMN IF NOT EXISTS batch TEXT")
        await conn.execute("CREATE INDEX IF NOT EXISTS salary_payments_batch ON salary_payments (batch)")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS payroll_cash (
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                amount REAL NOT NULL,
                updated_by BIGINT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (year, month)
            )
        """)


async def payments_for_month(year: int, month: int) -> dict:
    async with db.pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT p.id, p.worker_id, p.amount, p.method, COALESCE(p.comment, '') AS comment,
                   p.batch, p.created_at, w.name AS paid_by_name
            FROM salary_payments p
            LEFT JOIN workers w ON w.telegram_id = p.paid_by
            WHERE p.year = $1 AND p.month = $2
            ORDER BY p.created_at, p.id
        """, year, month)
    result = {}
    for r in rows:
        result.setdefault(r['worker_id'], []).append({**dict(r), 'amount': float(r['amount'])})
    return result


async def work_summaries(year: int, month: int) -> dict:
    """«Что сделал» по каждому работнику — одним запросом"""
    start, end = queries.month_range(year, month)
    async with db.pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.worker_id, {db.WORK_NAME} AS work_name, c.emoji, c.name AS cat,
                   SUM(wl.quantity) AS qty, wl.price_per_unit AS price, SUM(wl.total) AS total,
                   pl.price_type
            FROM work_log wl
            JOIN price_list pl ON pl.code = wl.work_code
            JOIN categories c ON c.code = pl.category_code
            WHERE wl.work_date >= $1 AND wl.work_date < $2
            GROUP BY wl.worker_id, {db.WORK_NAME}, c.emoji, c.name, wl.price_per_unit, pl.price_type
            ORDER BY c.name, 2
        """, start, end)
    by_worker = {}
    for r in rows:
        by_worker.setdefault(r['worker_id'], []).append(
            (r['work_name'], r['emoji'], r['cat'], r['qty'], r['price'], r['total'], r['price_type']))
    return {wid: format_work_summary(items) for wid, items in by_worker.items()}


async def payroll_rows(year: int, month: int) -> list:
    stats = await queries.month_worker_stats(year, month)
    payments = await payments_for_month(year, month)
    summaries = await work_summaries(year, month)
    rows = []
    for s in stats:
        paid_list = payments.get(s['id'], [])
        if round(s['balance'], 2) == 0 and not paid_list and not s['carry_out']:
            continue
        paid = sum(p['amount'] for p in paid_list)
        rows.append({
            **s,
            'summary': summaries.get(s['id'], ''),
            'payments': paid_list,
            'paid': paid,
            'remaining': s['balance'] - paid,
        })
    rows.sort(key=lambda r: -r['balance'])
    return rows


@routes.get('/api/payroll')
async def payroll(request):
    year, month = month_param(request)
    rows = await payroll_rows(year, month)
    to_pay = sum(r['balance'] for r in rows if r['balance'] > 0)
    paid = sum(r['paid'] for r in rows)
    paid_cash = sum(p['amount'] for r in rows for p in r['payments'] if p['method'] == 'cash')
    async with db.pool.acquire() as conn:
        cash_on_hand = await conn.fetchval(
            "SELECT amount FROM payroll_cash WHERE year = $1 AND month = $2", year, month)
    return ok({
        'month': f"{year:04d}-{month:02d}",
        'workers': rows,
        'totals': {
            'to_pay': to_pay,
            'paid': paid,
            'paid_cash': paid_cash,
            'cash_on_hand': cash_on_hand,
            'cash_left': None if cash_on_hand is None else cash_on_hand - paid_cash,
            'paid_transfer': sum(p['amount'] for r in rows for p in r['payments'] if p['method'] == 'transfer'),
            'remaining': sum(max(r['remaining'], 0) for r in rows),
            'left_count': sum(1 for r in rows if r['remaining'] > 0.5),
            'expenses': await db.get_expenses_total(year, month),
        },
    })


async def _notify_payment(bot, worker: dict, amount: float, method: str, year: int, month: int,
                          remaining: float) -> bool:
    """Сообщение работнику в бот о выдаче. False — не доставлено."""
    if bot is None or worker['is_ghost'] or worker['id'] <= 0:
        return False
    text_msg = (f"💸 Вам выдана зарплата за {MONTHS_RU[month].lower()} {year}: "
                f"{int(round(amount)):,} руб {METHODS[method]}.".replace(',', ' '))
    if remaining > 0.5:
        text_msg += f"\nОсталось получить: {int(round(remaining)):,} руб.".replace(',', ' ')
    try:
        await bot.send_message(worker['id'], text_msg)
        return True
    except Exception as e:
        logging.warning(f"Уведомление о зарплате {worker['name']} не доставлено: {e}")
        return False


def _payment_input(data: dict):
    method = data.get('method') or 'cash'
    if method not in METHODS:
        raise ApiError('Способ выдачи: наличными или переводом')
    comment = text(data.get('comment'), 'Комментарий', 200, required=False)
    return method, comment, bool(data.get('notify', True))


async def _insert_payment(conn, worker_id, year, month, amount, method, comment, paid_by, batch=None):
    return await conn.fetchval("""
        INSERT INTO salary_payments (worker_id, year, month, amount, method, comment, paid_by, batch)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id
    """, worker_id, year, month, amount, method, comment, paid_by, batch)


def next_month(year: int, month: int) -> tuple:
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _adjust_date(year: int, month: int) -> date:
    """Дата для аванса/штрафа/доплаты, записанных при выдаче: сегодня или последний день месяца"""
    today = date.today()
    if (year, month) == (today.year, today.month):
        return today
    if (year, month) > (today.year, today.month):
        raise ApiError('Этот месяц ещё не наступил')
    return date(year, month, queries.days_in_month(year, month))


def _optional(data: dict, key: str, field: str) -> float:
    value = data.get(key)
    if value in (None, '') or str(value).strip() in ('', '0'):
        return 0.0
    return round(number(value, field), 2)


def _rub(v: float) -> str:
    return f"{int(round(v)):,}".replace(',', ' ')


async def worker_row(year: int, month: int, worker_id: int):
    """Строка ведомости одного работника (даже если к выплате 0)"""
    stats = await queries.month_worker_stats(year, month, worker_id)
    if not stats:
        raise ApiError('Работник не найден', 404)
    paid_list = (await payments_for_month(year, month)).get(worker_id, [])
    paid = sum(p['amount'] for p in paid_list)
    return {**stats[0], 'payments': paid_list, 'paid': paid, 'remaining': stats[0]['balance'] - paid}


MAX_OVERPAY = 5000   # больше — это уже аванс, а не округление


@routes.post('/api/payroll/payments')
async def payment_create(request):
    """
    Выдача зарплаты одному работнику.
      cash, transfer — сколько наличными и сколько переводом (можно обе части);
      advance / penalty / extra (+ *_comment) — поправки, о которых вспомнили при выдаче;
      carry — разницу между «осталось выдать» и выданным перенести на следующий месяц.
    Старый формат {amount, method} тоже принимается.
    """
    data = await body(request)
    year, month = parse_month(data.get('month'))
    worker_id = int_param(data.get('worker_id'), 'Работник')
    if 'cash' in data or 'transfer' in data:
        cash = _optional(data, 'cash', 'Наличными')
        transfer = _optional(data, 'transfer', 'Переводом')
        comment = text(data.get('comment'), 'Комментарий', 200, required=False)
        notify = bool(data.get('notify', True))
    else:
        amount = round(number(data.get('amount'), 'Сумма'), 2)
        method, comment, notify = _payment_input(data)
        cash, transfer = (amount, 0.0) if method == 'cash' else (0.0, amount)
    total = cash + transfer
    if total <= 0:
        raise ApiError('Укажите, сколько выдаёте')
    carry = bool(data.get('carry'))

    advance = _optional(data, 'advance', 'Аванс')
    penalty = _optional(data, 'penalty', 'Штраф')
    extra = _optional(data, 'extra', 'Доплата')
    advance_comment = text(data.get('advance_comment'), 'Комментарий к авансу', 200, required=False)
    penalty_reason = text(data.get('penalty_comment'), 'Причина штрафа', 200, required=False)
    extra_comment = text(data.get('extra_comment'), 'Комментарий к доплате', 200, required=False)

    row = await worker_row(year, month, worker_id)
    remaining = row['remaining'] + extra - advance - penalty
    if remaining <= 0.5:
        raise ApiError('Этому работнику за этот месяц выдавать нечего'
                       if not (advance or penalty or extra) else 'После поправок выдавать нечего')
    diff = round(remaining - total, 2)          # > 0 — недодали, < 0 — выдали больше
    if diff < -0.5 and not carry:
        raise ApiError(f"Больше, чем осталось выдать ({_rub(remaining)} ₽). "
                       "Отметьте «перенести разницу», чтобы вычесть её в следующем месяце")
    if carry and diff < -MAX_OVERPAY:
        raise ApiError(f"Переплата больше {_rub(MAX_OVERPAY)} ₽ — оформите её как аванс следующего месяца")
    side_code = None
    if extra:
        if not row['categories']:
            raise ApiError('У работника нет категории — доплату некуда записать')
        side_code = db.side_job_code(row['categories'][0])
    when = _adjust_date(year, month) if (advance or penalty or extra) else None

    batch = uuid.uuid4().hex
    paid_by = request['user_id']
    to_year, to_month = next_month(year, month)
    carried = diff if carry and abs(diff) >= 0.5 else 0.0
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            if advance:
                await conn.execute("""
                    INSERT INTO advances (worker_id, amount, comment, advance_date, payroll_batch)
                    VALUES ($1, $2, $3, $4, $5)
                """, worker_id, advance, advance_comment or 'записан при выдаче зарплаты', when, batch)
            if penalty:
                await conn.execute("""
                    INSERT INTO penalties (worker_id, amount, reason, penalty_date, payroll_batch)
                    VALUES ($1, $2, $3, $4, $5)
                """, worker_id, penalty, penalty_reason or 'записан при выдаче зарплаты', when, batch)
            if extra:
                await conn.execute("""
                    INSERT INTO work_log (worker_id, work_code, quantity, price_per_unit, total,
                                          work_date, comment, payroll_batch)
                    VALUES ($1, $2, $3, 1, $3, $4, $5, $6)
                """, worker_id, side_code, extra, when, extra_comment or 'доплата при выдаче зарплаты', batch)
            ids = []
            for amount, method in ((cash, 'cash'), (transfer, 'transfer')):
                if amount > 0:
                    ids.append(await _insert_payment(conn, worker_id, year, month, amount, method,
                                                     comment, paid_by, batch))
            if carried:
                await conn.execute("""
                    INSERT INTO salary_carryover (worker_id, from_year, from_month, to_year, to_month,
                                                  amount, batch, created_by)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                """, worker_id, year, month, to_year, to_month, carried, batch, paid_by)

    notified = False
    if notify:
        lines = [f"💸 Вам выдана зарплата за {MONTHS_RU[month].lower()} {year}: {_rub(total)} руб"
                 + (f" (наличными {_rub(cash)}, переводом {_rub(transfer)})." if cash and transfer
                    else f" {METHODS['cash' if cash else 'transfer']}.")]
        if extra:
            lines.append(f"➕ Доплата: {_rub(extra)} руб" + (f" — {extra_comment}" if extra_comment else ''))
        if advance:
            lines.append(f"💳 Записан аванс: {_rub(advance)} руб" + (f" — {advance_comment}" if advance_comment else ''))
        if penalty:
            lines.append(f"⚠️ Штраф: {_rub(penalty)} руб" + (f" — {penalty_reason}" if penalty_reason else ''))
        next_name = MONTHS_RU[to_month].lower()
        if carried > 0:
            lines.append(f"↪️ {_rub(carried)} руб переносятся на {next_name} — получите вместе со следующей зарплатой.")
        elif carried < 0:
            lines.append(f"↪️ {_rub(-carried)} руб выдано вперёд — вычтутся в {next_name}.")
        elif diff > 0.5:
            lines.append(f"Осталось получить: {_rub(diff)} руб.")
        notified = await _send(request.app.get('bot'), row, '\n'.join(lines))
    return ok({'id': ids[0], 'ids': ids, 'notified': notified, 'carried': carried}, status=201)


async def _send(bot, worker: dict, message: str) -> bool:
    if bot is None or worker['is_ghost'] or worker['id'] <= 0:
        return False
    try:
        await bot.send_message(worker['id'], message)
        return True
    except Exception as e:
        logging.warning(f"Уведомление о зарплате {worker['name']} не доставлено: {e}")
        return False


@routes.post('/api/payroll/pay-all')
async def payment_all(request):
    data = await body(request)
    year, month = parse_month(data.get('month'))
    method, comment, notify = _payment_input(data)
    rows = [r for r in await payroll_rows(year, month) if r['remaining'] > 0.5]
    if not rows:
        raise ApiError('Всем уже выдано')
    total = 0.0
    notified = 0
    for r in rows:
        amount = round(r['remaining'], 2)
        async with db.pool.acquire() as conn:
            await _insert_payment(conn, r['id'], year, month, amount, method, comment,
                                  request['user_id'], uuid.uuid4().hex)
        total += amount
        if notify and await _notify_payment(request.app.get('bot'), r, amount, method, year, month, 0):
            notified += 1
            await asyncio.sleep(0.05)
    return ok({'count': len(rows), 'total': total, 'notified': notified})


@routes.delete(r'/api/payroll/payments/{id:\d+}')
async def payment_delete(request):
    """Отмена выдачи целиком: обе части (наличные и перевод), перенос и поправки, записанные с ней"""
    pid = int(request.match_info['id'])
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            batch = await conn.fetchval("SELECT batch FROM salary_payments WHERE id = $1", pid)
            if batch is None:
                row = await conn.fetchrow("DELETE FROM salary_payments WHERE id = $1 RETURNING id", pid)
                if not row:
                    raise ApiError('Выплата не найдена', 404)
                return ok({'removed': 1})
            removed = await conn.fetchval(
                "WITH d AS (DELETE FROM salary_payments WHERE batch = $1 RETURNING 1) SELECT COUNT(*) FROM d", batch)
            for table in ('advances', 'penalties', 'work_log'):
                await conn.execute(f"DELETE FROM {table} WHERE payroll_batch = $1", batch)
            await conn.execute("DELETE FROM salary_carryover WHERE batch = $1", batch)
    return ok({'removed': removed})


# ---------- наличные на руках ----------

@routes.put('/api/payroll/cash')
async def payroll_cash_set(request):
    """Сколько наличных выдали на зарплату за месяц (пусто — не учитывать)"""
    data = await body(request)
    year, month = parse_month(data.get('month'))
    value = data.get('amount')
    async with db.pool.acquire() as conn:
        if value in (None, ''):
            await conn.execute("DELETE FROM payroll_cash WHERE year = $1 AND month = $2", year, month)
            return ok({'amount': None})
        amount = number(value, 'Наличные', allow_zero=True)
        await conn.execute("""
            INSERT INTO payroll_cash (year, month, amount, updated_by) VALUES ($1, $2, $3, $4)
            ON CONFLICT (year, month) DO UPDATE SET amount = $3, updated_by = $4, updated_at = NOW()
        """, year, month, amount, request['user_id'])
    return ok({'amount': amount})


@routes.get('/api/payroll/excel')
async def payroll_excel(request):
    """Та же ведомость, что бот присылает по «💸 Выдать зарплату»"""
    year, month = month_param(request)
    rows = [r for r in await payroll_rows(year, month) if round(r['balance'], 2) != 0]
    if not rows:
        raise ApiError('В этом месяце выплачивать некому')
    workers_data = [{
        'name': r['name'], 'work_summary': r['summary'] or 'нет записей',
        'earned': r['earned'], 'fixed_salary': r['fixed_salary'], 'bonus': r['bonus'],
        'advances': r['advances'], 'penalties': r['penalties'], 'balance': r['balance'],
    } for r in rows]
    fn = await generate_salary_report(year, month, workers_data, await db.get_expenses(year, month))
    try:
        with open(fn, 'rb') as f:
            content = f.read()
    finally:
        os.remove(fn)
    filename = f"vedomost_{year}_{month:02d}.xlsx"
    return web.Response(body=content, headers={
        'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'Content-Disposition': f'attachment; filename="{filename}"',
    })


# ==================== РАССЫЛКА ====================

MAX_TEXT = 4000


@routes.post('/api/broadcast')
async def broadcast(request):
    data = await body(request)
    message = data.get('text')
    if not isinstance(message, str) or not message.strip():
        raise ApiError('Текст сообщения пустой')
    message = message.strip()
    if len(message) > MAX_TEXT:
        raise ApiError(f'Текст длиннее {MAX_TEXT} символов')
    ids = data.get('worker_ids')
    if not isinstance(ids, list) or not ids:
        raise ApiError('Не выбраны получатели')
    wanted = {int_param(i, 'Получатель') for i in ids}
    recipients = [(tid, name) for tid, name in await db.get_active_workers() if tid in wanted]
    if not recipients:
        raise ApiError('Среди выбранных нет работников с Telegram')
    bot = request.app.get('bot')
    if bot is None:
        raise ApiError('Бот недоступен', 503)
    sent, failed = 0, []
    for tid, name in recipients:
        try:
            await bot.send_message(tid, message)
            sent += 1
        except Exception as e:
            logging.warning(f"Рассылка: {name} ({tid}) не доставлено: {e}")
            failed.append(name)
        await asyncio.sleep(0.05)   # не упираться в лимиты Telegram
    logging.info(f"Рассылка с сайта от {request['user_id']}: отправлено {sent}, ошибок {len(failed)}")
    return ok({'sent': sent, 'failed': failed, 'skipped': len(wanted) - len(recipients)})
