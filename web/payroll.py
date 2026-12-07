"""
Выдача зарплаты и рассылка с сайта.

Выплаты хранятся в salary_payments: кому, за какой месяц, сколько и как (наличные/перевод).
«К выплате» считается как в боте (сдельно + оклад + премия − авансы − штрафы);
выплаты его не меняют — сайт показывает рядом «выдано» и «осталось».
"""

import asyncio
import logging
import os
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


async def payments_for_month(year: int, month: int) -> dict:
    async with db.pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT p.id, p.worker_id, p.amount, p.method, COALESCE(p.comment, '') AS comment,
                   p.created_at, w.name AS paid_by_name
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
        if round(s['balance'], 2) == 0 and not paid_list:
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
    return ok({
        'month': f"{year:04d}-{month:02d}",
        'workers': rows,
        'totals': {
            'to_pay': to_pay,
            'paid': paid,
            'paid_cash': sum(p['amount'] for r in rows for p in r['payments'] if p['method'] == 'cash'),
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


async def _insert_payment(worker_id, year, month, amount, method, comment, paid_by):
    async with db.pool.acquire() as conn:
        return await conn.fetchval("""
            INSERT INTO salary_payments (worker_id, year, month, amount, method, comment, paid_by)
            VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id
        """, worker_id, year, month, amount, method, comment, paid_by)


@routes.post('/api/payroll/payments')
async def payment_create(request):
    data = await body(request)
    year, month = parse_month(data.get('month'))
    worker_id = int_param(data.get('worker_id'), 'Работник')
    amount = number(data.get('amount'), 'Сумма')
    method, comment, notify = _payment_input(data)
    rows = {r['id']: r for r in await payroll_rows(year, month)}
    row = rows.get(worker_id)
    if not row or row['remaining'] <= 0.5:
        raise ApiError('Этому работнику за этот месяц выдавать нечего')
    if amount > row['remaining'] + 0.5:
        raise ApiError(f"Больше, чем осталось выдать ({int(round(row['remaining']))} ₽)")
    pid = await _insert_payment(worker_id, year, month, amount, method, comment, request['user_id'])
    notified = False
    if notify:
        notified = await _notify_payment(request.app.get('bot'), row, amount, method, year, month,
                                         row['remaining'] - amount)
    return ok({'id': pid, 'notified': notified}, status=201)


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
        await _insert_payment(r['id'], year, month, amount, method, comment, request['user_id'])
        total += amount
        if notify and await _notify_payment(request.app.get('bot'), r, amount, method, year, month, 0):
            notified += 1
            await asyncio.sleep(0.05)
    return ok({'count': len(rows), 'total': total, 'notified': notified})


@routes.delete(r'/api/payroll/payments/{id:\d+}')
async def payment_delete(request):
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            "DELETE FROM salary_payments WHERE id = $1 RETURNING id", int(request.match_info['id']))
    if not row:
        raise ApiError('Выплата не найдена', 404)
    return ok()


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
