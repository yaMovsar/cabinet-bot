"""
Запросы для сайта, которых нет в database.py.

Итоги месяца считаются одним запросом на всех работников сразу — по тем же правилам,
что get_worker_full_stats (сдельно + оклад + премия − авансы − штрафы).
"""

import calendar
from datetime import date

import database
from database import WORK_NAME


def month_range(year: int, month: int):
    """[первый день месяца, первый день следующего)"""
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return start, end


def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


async def month_worker_stats(year: int, month: int, worker_id: int = None) -> list:
    """Итоги месяца по каждому работнику (или по одному)."""
    start, end = month_range(year, month)
    async with database.pool.acquire() as conn:
        rows = await conn.fetch("""
            WITH earn AS (
                SELECT worker_id, SUM(total) AS earned, COUNT(DISTINCT work_date) AS work_days
                FROM work_log
                WHERE work_date >= $1 AND work_date < $2
                GROUP BY worker_id
            ),
            adv AS (
                SELECT worker_id, SUM(amount) AS amount FROM advances
                WHERE advance_date >= $1 AND advance_date < $2 GROUP BY worker_id
            ),
            pen AS (
                SELECT worker_id, SUM(amount) AS amount FROM penalties
                WHERE penalty_date >= $1 AND penalty_date < $2 GROUP BY worker_id
            ),
            fixed AS (
                SELECT wc.worker_id, SUM(COALESCE(c.monthly_salary, 0)) AS amount,
                       array_agg(c.code ORDER BY c.name) AS categories
                FROM worker_categories wc JOIN categories c ON c.code = wc.category_code
                GROUP BY wc.worker_id
            ),
            cat_earn AS (
                SELECT wl.worker_id, pl.category_code, SUM(wl.total) AS earned
                FROM work_log wl JOIN price_list pl ON pl.code = wl.work_code
                WHERE wl.parent_id IS NULL AND wl.work_date >= $1 AND wl.work_date < $2
                GROUP BY wl.worker_id, pl.category_code
            ),
            bonus AS (
                SELECT wc.worker_id,
                       SUM(FLOOR(ce.earned / c.bonus_threshold) * COALESCE(c.bonus_amount, 0)) AS amount
                FROM worker_categories wc
                JOIN categories c ON c.code = wc.category_code AND c.bonus_threshold > 0
                JOIN cat_earn ce ON ce.worker_id = wc.worker_id AND ce.category_code = wc.category_code
                WHERE ce.earned > 0 AND ce.earned >= COALESCE(c.bonus_min_earned, 0)
                GROUP BY wc.worker_id
            ),
            last_work AS (
                SELECT worker_id, MAX(work_date) AS last_date FROM work_log GROUP BY worker_id
            ),
            carry AS (
                SELECT worker_id,
                       SUM(amount) FILTER (WHERE to_year = $4 AND to_month = $5) AS carry_in,
                       SUM(amount) FILTER (WHERE from_year = $4 AND from_month = $5) AS carry_out
                FROM salary_carryover
                WHERE (to_year = $4 AND to_month = $5) OR (from_year = $4 AND from_month = $5)
                GROUP BY worker_id
            )
            SELECT w.telegram_id AS id, w.name, w.is_ghost, COALESCE(w.role, 'worker') AS role,
                   w.registered_at,
                   COALESCE(fixed.categories, ARRAY[]::TEXT[]) AS categories,
                   COALESCE(earn.earned, 0) AS earned,
                   COALESCE(earn.work_days, 0) AS work_days,
                   COALESCE(fixed.amount, 0) AS fixed_salary,
                   COALESCE(bonus.amount, 0) AS bonus,
                   COALESCE(adv.amount, 0) AS advances,
                   COALESCE(pen.amount, 0) AS penalties,
                   COALESCE(carry.carry_in, 0) AS carry_in,
                   COALESCE(carry.carry_out, 0) AS carry_out,
                   last_work.last_date AS last_work_date
            FROM workers w
            LEFT JOIN earn ON earn.worker_id = w.telegram_id
            LEFT JOIN adv ON adv.worker_id = w.telegram_id
            LEFT JOIN pen ON pen.worker_id = w.telegram_id
            LEFT JOIN fixed ON fixed.worker_id = w.telegram_id
            LEFT JOIN bonus ON bonus.worker_id = w.telegram_id
            LEFT JOIN last_work ON last_work.worker_id = w.telegram_id
            LEFT JOIN carry ON carry.worker_id = w.telegram_id
            WHERE ($3::BIGINT IS NULL OR w.telegram_id = $3)
            ORDER BY w.name
        """, start, end, worker_id, year, month)

    result = []
    for r in rows:
        item = dict(r)
        for key in ('earned', 'fixed_salary', 'bonus', 'advances', 'penalties', 'carry_in', 'carry_out'):
            item[key] = float(item[key])
        item['categories'] = list(item['categories'])
        item['balance'] = (item['earned'] + item['fixed_salary'] + item['bonus']
                           - item['advances'] - item['penalties']
                           + item['carry_in'] - item['carry_out'])
        result.append(item)
    return result


async def daily_totals(year: int, month: int) -> list:
    """Сколько начислено за каждый день месяца и сколько человек работало"""
    start, end = month_range(year, month)
    async with database.pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT work_date, SUM(total) AS total,
                   COUNT(DISTINCT worker_id) FILTER (WHERE parent_id IS NULL) AS workers
            FROM work_log
            WHERE work_date >= $1 AND work_date < $2
            GROUP BY work_date
        """, start, end)
    by_day = {r['work_date']: r for r in rows}
    result = []
    for day in range(1, days_in_month(year, month) + 1):
        d = date(year, month, day)
        r = by_day.get(d)
        result.append({
            'date': d,
            'total': float(r['total']) if r else 0.0,
            'workers': int(r['workers']) if r else 0,
        })
    return result


async def day_summary(target: date) -> dict:
    """Кто сколько записал за день и кто не записал ничего"""
    async with database.pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.telegram_id AS id, w.name, w.is_ghost,
                   COALESCE(SUM(wl.total), 0) AS total,
                   COUNT(wl.id) FILTER (WHERE wl.parent_id IS NULL) AS entries
            FROM workers w
            LEFT JOIN work_log wl ON wl.worker_id = w.telegram_id AND wl.work_date = $1
            GROUP BY w.telegram_id, w.name, w.is_ghost
            ORDER BY w.name
        """, target)
    worked = [{'id': r['id'], 'name': r['name'], 'total': float(r['total']),
               'entries': r['entries']}
              for r in rows if r['total'] > 0 or r['entries'] > 0]
    worked.sort(key=lambda x: -x['total'])
    missing = [{'id': r['id'], 'name': r['name']}
               for r in rows if not r['is_ghost'] and r['total'] == 0 and r['entries'] == 0]
    return {
        'date': target,
        'total': sum(w['total'] for w in worked),
        'worked': worked,
        'missing': missing,
    }


async def entries(year: int, month: int, worker_id: int = None) -> list:
    """Все записи месяца (или одного работника) — новые сверху"""
    start, end = month_range(year, month)
    async with database.pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.id, wl.work_date, wl.created_at,
                   wl.worker_id, w.name AS worker_name, w.is_ghost,
                   wl.work_code, {WORK_NAME} AS work_name, pl.price_type,
                   pl.category_code, c.name AS category_name, c.emoji AS category_emoji,
                   wl.quantity, wl.price_per_unit AS price, wl.total,
                   COALESCE(wl.comment, '') AS comment, wl.parent_id
            FROM work_log wl
            JOIN price_list pl ON pl.code = wl.work_code
            JOIN categories c ON c.code = pl.category_code
            JOIN workers w ON w.telegram_id = wl.worker_id
            WHERE wl.work_date >= $1 AND wl.work_date < $2
              AND ($3::BIGINT IS NULL OR wl.worker_id = $3)
            ORDER BY wl.work_date DESC, wl.created_at DESC, wl.id DESC
        """, start, end, worker_id)
    result = []
    for r in rows:
        item = dict(r)
        for key in ('quantity', 'price', 'total'):
            item[key] = float(item[key])
        result.append(item)
    return result


async def entry(entry_id: int):
    async with database.pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT wl.id, wl.worker_id, wl.work_date, wl.parent_id, pl.price_type
            FROM work_log wl JOIN price_list pl ON pl.code = wl.work_code
            WHERE wl.id = $1
        """, entry_id)
    return dict(row) if row else None


async def catalog() -> dict:
    """Категории с настройками, виды работ и кто к какой категории привязан"""
    async with database.pool.acquire() as conn:
        cats = await conn.fetch("""
            SELECT c.code, c.name, c.emoji,
                   COALESCE(c.monthly_salary, 0) AS monthly_salary,
                   COALESCE(c.bonus_threshold, 0) AS bonus_threshold,
                   COALESCE(c.bonus_amount, 0) AS bonus_amount,
                   COALESCE(c.bonus_min_earned, 0) AS bonus_min_earned,
                   c.share_manager_id, w.name AS share_manager_name
            FROM categories c
            LEFT JOIN workers w ON w.telegram_id = c.share_manager_id
            ORDER BY c.name
        """)
        works = await conn.fetch("""
            SELECT pl.code, pl.name, pl.price, pl.price_type, pl.category_code,
                   COALESCE(pl.manager_rate, 0) AS manager_rate,
                   (SELECT COUNT(*) FROM work_log wl WHERE wl.work_code = pl.code) AS uses
            FROM price_list pl
            WHERE pl.is_active = TRUE
            ORDER BY pl.category_code, (pl.price_type = 'custom'), pl.name
        """)
        links = await conn.fetch(
            "SELECT worker_id, category_code FROM worker_categories")

    members = {}
    for link in links:
        members.setdefault(link['category_code'], []).append(link['worker_id'])
    categories = []
    for c in cats:
        item = dict(c)
        for key in ('monthly_salary', 'bonus_threshold', 'bonus_amount', 'bonus_min_earned'):
            item[key] = float(item[key])
        item['workers'] = members.get(c['code'], [])
        categories.append(item)
    works_list = []
    for w in works:
        item = dict(w)
        item['price'] = float(item['price'])
        item['manager_rate'] = float(item['manager_rate'])
        works_list.append(item)
    return {'categories': categories, 'works': works_list}


async def code_taken(table: str, code: str) -> bool:
    """Код занят (в т.ч. неактивной позицией прайса)"""
    assert table in ('categories', 'price_list')
    async with database.pool.acquire() as conn:
        return await conn.fetchval(
            f"SELECT 1 FROM {table} WHERE code = $1", code) is not None


async def worker_row(worker_id: int):
    async with database.pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT telegram_id AS id, name, is_ghost, COALESCE(role, 'worker') AS role,
                   registered_at
            FROM workers WHERE telegram_id = $1
        """, worker_id)
    return dict(row) if row else None


async def worker_money(worker_id: int, year: int, month: int) -> dict:
    """Авансы и штрафы работника за месяц"""
    start, end = month_range(year, month)
    async with database.pool.acquire() as conn:
        adv = await conn.fetch("""
            SELECT id, amount, comment, advance_date AS date FROM advances
            WHERE worker_id = $1 AND advance_date >= $2 AND advance_date < $3
            ORDER BY advance_date, id
        """, worker_id, start, end)
        pen = await conn.fetch("""
            SELECT id, amount, reason AS comment, penalty_date AS date FROM penalties
            WHERE worker_id = $1 AND penalty_date >= $2 AND penalty_date < $3
            ORDER BY penalty_date, id
        """, worker_id, start, end)

    def rows(items):
        return [{**dict(r), 'amount': float(r['amount'])} for r in items]
    return {'advances': rows(adv), 'penalties': rows(pen)}
