"""
JSON API сайта админ-панели. Все изменения идут через те же функции database.py,
что и в боте, — правила одинаковые (доля управляющего, «Шабашка» и т.д.).
"""

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal

from aiohttp import web

import database as db
from utils.roles import is_admin, is_owner, role_of
from web import auth, queries

routes = web.RouteTableDef()

PRICE_TYPES = ('unit', 'square')
SIDE_JOB_TYPE = db.SIDE_JOB_TYPE
MAX_AMOUNT = 10_000_000


# ==================== ОБЩЕЕ ====================

class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _default(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, set):
        return list(value)
    raise TypeError(f"не сериализуется: {type(value)}")


def dumps(data) -> str:
    return json.dumps(data, ensure_ascii=False, default=_default)


def ok(data=None, status: int = 200) -> web.Response:
    return web.json_response({'ok': True} if data is None else data, status=status, dumps=dumps)


async def body(request) -> dict:
    try:
        data = await request.json()
    except Exception:
        raise ApiError('Некорректный запрос')
    if not isinstance(data, dict):
        raise ApiError('Некорректный запрос')
    return data


def month_param(request):
    return parse_month(request.query.get('month', ''))


def parse_month(value) -> tuple:
    """«2026-12» → (2026, 12); пусто — текущий месяц"""
    value = str(value or '')
    if not value:
        today = date.today()
        return today.year, today.month
    m = re.fullmatch(r'(\d{4})-(\d{2})', value)
    if not m or not 1 <= int(m.group(2)) <= 12 or not 2020 <= int(m.group(1)) <= 2100:
        raise ApiError('Месяц должен быть в виде ГГГГ-ММ')
    return int(m.group(1)), int(m.group(2))


def number(value, field: str, allow_zero: bool = False) -> float:
    try:
        num = float(str(value).replace(',', '.').replace(' ', ''))
    except (TypeError, ValueError):
        raise ApiError(f'{field}: нужно число')
    if not math.isfinite(num) or num < 0 or (num == 0 and not allow_zero):
        raise ApiError(f'{field}: нужно {"неотрицательное" if allow_zero else "положительное"} число')
    if num > MAX_AMOUNT:
        raise ApiError(f'{field}: слишком большое число')
    return num


def text(value, field: str, max_len: int = 100, required: bool = True) -> str:
    value = (value or '')
    if not isinstance(value, str):
        raise ApiError(f'{field}: нужен текст')
    value = ' '.join(value.split())
    if required and not value:
        raise ApiError(f'{field}: не заполнено')
    if len(value) > max_len:
        raise ApiError(f'{field}: не длиннее {max_len} символов')
    return value


def int_param(value, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(f'{field}: некорректное значение')


_TRANSLIT = dict(zip(
    'абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
    ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p',
     'r', 's', 't', 'u', 'f', 'h', 'ts', 'ch', 'sh', 'sch', '', 'y', '', 'e', 'yu', 'ya']))


def slugify(name: str) -> str:
    out = ''.join(_TRANSLIT.get(ch, ch) for ch in name.lower())
    out = re.sub(r'[^a-z0-9]+', '_', out).strip('_')
    return out[:20].strip('_')


async def unique_code(table: str, name: str, fallback: str) -> str:
    """Код латиницей из названия: «Дверь большая» → dver_bolshaya (_2, _3… если занят)"""
    base = slugify(name) or fallback
    code, n = base, 2
    while await queries.code_taken(table, code):
        code = f"{base}_{n}"
        n += 1
    return code


# ==================== ВХОД ====================

def client_ip(request) -> str:
    forwarded = request.headers.get('X-Forwarded-For', '')
    return forwarded.split(',')[0].strip() if forwarded else (request.remote or '')


def is_https(request) -> bool:
    return request.secure or request.headers.get('X-Forwarded-Proto', '') == 'https'


@routes.post('/api/auth/start')
async def auth_start(request):
    nonce, code, secret = auth.start_login(request.headers.get('User-Agent', ''), client_ip(request))
    username = request.app['bot_username']
    resp = ok({
        'code': code,
        'nonce': nonce,
        'link': f"https://t.me/{username}?start=web_{nonce}",
        'expires_in': auth.LOGIN_TTL,
    })
    resp.set_cookie(auth.LOGIN_COOKIE, secret, max_age=auth.LOGIN_TTL, path='/api/auth',
                    httponly=True, samesite='Lax', secure=is_https(request))
    return resp


@routes.get('/api/auth/poll')
async def auth_poll(request):
    nonce = request.query.get('nonce', '')
    login = auth.take_login(nonce, request.cookies.get(auth.LOGIN_COOKIE, ''))
    if login is None:
        status = 'pending' if auth.get_pending(nonce) else 'expired'
        return ok({'status': status})
    if login.status != 'approved' or not is_admin(login.user_id):
        return ok({'status': 'denied'})
    token = await auth.create_session(
        login.user_id, request.headers.get('User-Agent', ''), client_ip(request))
    resp = ok({'status': 'ok'})
    resp.set_cookie(auth.SESSION_COOKIE, token, max_age=auth.SESSION_DAYS * 86400, path='/',
                    httponly=True, samesite='Lax', secure=is_https(request))
    resp.del_cookie(auth.LOGIN_COOKIE, path='/api/auth')
    return resp


@routes.post('/api/auth/logout')
async def auth_logout(request):
    await auth.delete_session(request.cookies.get(auth.SESSION_COOKIE, ''))
    resp = ok()
    resp.del_cookie(auth.SESSION_COOKIE, path='/')
    return resp


@routes.get('/api/me')
async def me(request):
    uid = request['user_id']
    worker = await queries.worker_row(uid)
    return ok({
        'id': uid,
        'name': worker['name'] if worker else 'Администратор',
        'role': role_of(uid),
        'is_owner': is_owner(uid),
        'today': date.today(),
    })


# ==================== ГЛАВНАЯ ====================

@routes.get('/api/dashboard')
async def dashboard(request):
    year, month = month_param(request)
    stats = await queries.month_worker_stats(year, month)
    earned = sum(s['earned'] for s in stats)
    fixed = sum(s['fixed_salary'] for s in stats)
    bonus = sum(s['bonus'] for s in stats)
    to_pay = sum(s['balance'] for s in stats if s['balance'] > 0)
    expenses = await db.get_expenses_total(year, month)
    inactive = await db.get_inactive_workers(14)
    shares = await db.get_manager_share_totals(year, month)
    top = sorted((s for s in stats if s['earned'] > 0), key=lambda s: -s['earned'])[:6]
    return ok({
        'month': f"{year:04d}-{month:02d}",
        'totals': {
            'earned': earned,
            'fixed_salary': fixed,
            'bonus': bonus,
            'accrued': earned + fixed + bonus,
            'advances': sum(s['advances'] for s in stats),
            'penalties': sum(s['penalties'] for s in stats),
            'to_pay': to_pay,
            'expenses': expenses,
            'cash_need': to_pay + expenses,
            'workers_active': sum(1 for s in stats if s['work_days'] > 0),
            'workers_total': len(stats),
        },
        'days': await queries.daily_totals(year, month),
        'today': await queries.day_summary(date.today()),
        'top': [{'id': s['id'], 'name': s['name'], 'earned': s['earned'],
                 'work_days': s['work_days']} for s in top],
        'inactive': [{'id': i[0], 'name': i[1], 'last_work_date': i[2], 'days': i[3]}
                     for i in inactive],
        'manager_shares': [{'name': n, 'total': t} for n, t in shares],
    })


# ==================== РАБОТНИКИ ====================

@routes.get('/api/workers')
async def workers_list(request):
    year, month = month_param(request)
    return ok({'workers': await queries.month_worker_stats(year, month)})


async def _worker_or_404(worker_id: int) -> dict:
    worker = await queries.worker_row(worker_id)
    if not worker:
        raise ApiError('Работник не найден', 404)
    return worker


@routes.get(r'/api/workers/{id:-?\d+}')
async def worker_detail(request):
    worker_id = int(request.match_info['id'])
    year, month = month_param(request)
    worker = await _worker_or_404(worker_id)
    stats = await queries.month_worker_stats(year, month, worker_id)
    money = await queries.worker_money(worker_id, year, month)
    return ok({
        'worker': worker,
        'stats': stats[0] if stats else None,
        'entries': await queries.entries(year, month, worker_id),
        'advances': money['advances'],
        'penalties': money['penalties'],
        'deletion': await db.get_worker_deletion_info(worker_id),
    })


@routes.post('/api/workers')
async def worker_create(request):
    data = await body(request)
    name = text(data.get('name'), 'Имя', 60)
    new_id = await db.add_ghost_worker(name)
    return ok({'id': new_id}, status=201)


@routes.patch(r'/api/workers/{id:-?\d+}')
async def worker_update(request):
    worker_id = int(request.match_info['id'])
    await _worker_or_404(worker_id)
    data = await body(request)
    if 'name' in data:
        await db.rename_worker(worker_id, text(data['name'], 'Имя', 60))
    if 'categories' in data:
        wanted = data['categories']
        if not isinstance(wanted, list):
            raise ApiError('Категории: нужен список')
        known = {c[0] for c in await db.get_categories()}
        wanted = {str(c) for c in wanted}
        if not wanted <= known:
            raise ApiError('Категории: неизвестная категория')
        current = {c[0] for c in await db.get_worker_categories(worker_id)}
        for code in wanted - current:
            await db.assign_category_to_worker(worker_id, code)
        for code in current - wanted:
            await db.remove_category_from_worker(worker_id, code)
    return ok()


@routes.delete(r'/api/workers/{id:-?\d+}')
async def worker_delete(request):
    worker_id = int(request.match_info['id'])
    worker = await _worker_or_404(worker_id)
    if worker_id == request['user_id']:
        raise ApiError('Нельзя удалить самого себя')
    if is_admin(worker_id) or is_owner(worker_id):
        raise ApiError('Сначала снимите с этого человека роль администратора в боте')
    await db.delete_worker(worker_id)
    return ok({'deleted': worker['name']})


# ==================== ЖУРНАЛ РАБОТ ====================

@routes.get('/api/entries')
async def entries_list(request):
    year, month = month_param(request)
    worker = request.query.get('worker')
    worker_id = int_param(worker, 'Работник') if worker else None
    return ok({'entries': await queries.entries(year, month, worker_id)})


@routes.post('/api/entries')
async def entry_create(request):
    data = await body(request)
    worker_id = int_param(data.get('worker_id'), 'Работник')
    await _worker_or_404(worker_id)
    work_code = str(data.get('work_code') or '')
    works = {w[0]: w for w in await db.get_price_list_for_worker(worker_id)}
    if work_code not in works:
        raise ApiError('Этой работы нет в категориях работника')
    _code, _name, price, _cat, price_type = works[work_code]
    quantity = number(data.get('quantity'), 'Сумма' if price_type == SIDE_JOB_TYPE else 'Количество')
    if price_type == 'unit' and quantity != int(quantity):
        raise ApiError('Количество в штуках должно быть целым')
    try:
        work_date = date.fromisoformat(str(data.get('date') or ''))
    except ValueError:
        raise ApiError('Дата: некорректное значение')
    if work_date > date.today():
        raise ApiError('Нельзя записать работу на будущую дату')
    comment = text(data.get('comment'), 'Комментарий', 200, required=False)
    total = await db.add_work(worker_id, work_code, quantity, float(price), work_date, comment)
    return ok({'total': total}, status=201)


async def _editable_entry(entry_id: int) -> dict:
    entry = await queries.entry(entry_id)
    if not entry:
        raise ApiError('Запись не найдена', 404)
    if entry['parent_id'] is not None:
        raise ApiError('Это доля управляющего — она меняется вместе с записью работника')
    return entry


@routes.patch(r'/api/entries/{id:\d+}')
async def entry_update(request):
    entry = await _editable_entry(int(request.match_info['id']))
    data = await body(request)
    quantity = number(data.get('quantity'), 'Количество')
    if entry['price_type'] == 'unit' and quantity != int(quantity):
        raise ApiError('Количество в штуках должно быть целым')
    await db.update_entry_quantity(entry['id'], quantity)
    return ok()


@routes.delete(r'/api/entries/{id:\d+}')
async def entry_delete(request):
    entry = await _editable_entry(int(request.match_info['id']))
    await db.delete_entry_by_id(entry['id'])
    return ok()


# ==================== ПРАЙС И КАТЕГОРИИ ====================

@routes.get('/api/catalog')
async def catalog(request):
    data = await queries.catalog()
    data['workers'] = [{'id': w[0], 'name': w[1]} for w in await db.get_all_workers()]
    data['staff'] = [{'id': w[0], 'name': w[1], 'role': w[2]}
                     for w in await db.get_workers_with_roles()]
    return ok(data)


def emoji_value(value) -> str:
    value = (value or '').strip() if isinstance(value, str) else ''
    if len(value) > 16:
        raise ApiError('Эмодзи: слишком длинно')
    return value or '📦'


@routes.post('/api/categories')
async def category_create(request):
    data = await body(request)
    name = text(data.get('name'), 'Название', 50)
    code = await unique_code('categories', name, 'cat')
    await db.add_category(code, name, emoji_value(data.get('emoji')))
    return ok({'code': code}, status=201)


async def _category_or_404(code: str):
    if not await queries.code_taken('categories', code):
        raise ApiError('Категория не найдена', 404)


@routes.patch('/api/categories/{code}')
async def category_update(request):
    code = request.match_info['code']
    await _category_or_404(code)
    data = await body(request)
    name = text(data['name'], 'Название', 50) if 'name' in data else None
    emoji = emoji_value(data['emoji']) if 'emoji' in data else None
    if name or emoji:
        await db.update_category(code, new_name=name, new_emoji=emoji)
    labels = {'monthly_salary': 'Оклад', 'bonus_threshold': 'Порог премии',
              'bonus_amount': 'Размер премии', 'bonus_min_earned': 'Минимум для премии'}
    money = {key: number(data[key], label, allow_zero=True)
             for key, label in labels.items() if key in data}
    if money:
        await db.update_category_bonus_settings(code, **money)
    if 'share_manager_id' in data:
        manager = data['share_manager_id']
        if manager is not None:
            manager = int_param(manager, 'Управляющий')
            worker = await _worker_or_404(manager)
            if worker['is_ghost']:
                raise ApiError('Управляющим может быть только человек с Telegram')
        await db.set_category_share_manager(code, manager)
    return ok()


@routes.get('/api/categories/{code}/month')
async def category_month(request):
    """Что происходило в категории за месяц: по работам и по работникам"""
    code = request.match_info['code']
    await _category_or_404(code)
    year, month = month_param(request)
    start, end = queries.month_range(year, month)
    async with db.pool.acquire() as conn:
        works = await conn.fetch("""
            SELECT wl.work_code AS code, COUNT(*) AS entries, SUM(wl.quantity) AS qty, SUM(wl.total) AS total
            FROM work_log wl JOIN price_list pl ON pl.code = wl.work_code
            WHERE pl.category_code = $1 AND wl.parent_id IS NULL
              AND wl.work_date >= $2 AND wl.work_date < $3
            GROUP BY wl.work_code
        """, code, start, end)
        people = await conn.fetch("""
            SELECT wl.worker_id AS id, w.name, COUNT(*) AS entries,
                   COUNT(DISTINCT wl.work_date) AS days, SUM(wl.total) AS earned,
                   MAX(wl.work_date) AS last_date
            FROM work_log wl
            JOIN price_list pl ON pl.code = wl.work_code
            JOIN workers w ON w.telegram_id = wl.worker_id
            WHERE pl.category_code = $1 AND wl.parent_id IS NULL
              AND wl.work_date >= $2 AND wl.work_date < $3
            GROUP BY wl.worker_id, w.name
        """, code, start, end)
        shares = await conn.fetchval("""
            SELECT COALESCE(SUM(wl.total), 0)
            FROM work_log wl JOIN price_list pl ON pl.code = wl.work_code
            WHERE pl.category_code = $1 AND wl.parent_id IS NOT NULL
              AND wl.work_date >= $2 AND wl.work_date < $3
        """, code, start, end)
        days = await conn.fetch("""
            SELECT wl.work_date AS date, SUM(wl.total) AS total
            FROM work_log wl JOIN price_list pl ON pl.code = wl.work_code
            WHERE pl.category_code = $1 AND wl.parent_id IS NULL
              AND wl.work_date >= $2 AND wl.work_date < $3
            GROUP BY wl.work_date ORDER BY wl.work_date
        """, code, start, end)
    to_f = lambda rows, keys: [{**dict(r), **{k: float(r[k] or 0) for k in keys}} for r in rows]
    people_list = sorted(to_f(people, ('earned',)), key=lambda r: -r['earned'])
    return ok({
        'month': f"{year:04d}-{month:02d}",
        'works': to_f(works, ('qty', 'total')),
        'workers': people_list,
        'days': to_f(days, ('total',)),
        'totals': {
            'earned': sum(r['earned'] for r in people_list),
            'entries': sum(r['entries'] for r in people_list),
            'workers': len(people_list),
            'manager_share': float(shares or 0),
        },
    })


@routes.put('/api/categories/{code}/workers')
async def category_workers(request):
    """Кто работает в категории: полный список id"""
    code = request.match_info['code']
    await _category_or_404(code)
    data = await body(request)
    ids = data.get('worker_ids')
    if not isinstance(ids, list):
        raise ApiError('Работники: нужен список')
    wanted = {int_param(i, 'Работник') for i in ids}
    async with db.pool.acquire() as conn:
        known = {r['telegram_id'] for r in await conn.fetch("SELECT telegram_id FROM workers")}
        current = {r['worker_id'] for r in await conn.fetch(
            "SELECT worker_id FROM worker_categories WHERE category_code = $1", code)}
    if not wanted <= known:
        raise ApiError('Работники: неизвестный работник')
    for wid in wanted - current:
        await db.assign_category_to_worker(wid, code)
    for wid in current - wanted:
        await db.remove_category_from_worker(wid, code)
    return ok({'added': len(wanted - current), 'removed': len(current - wanted)})


@routes.post('/api/works')
async def work_create(request):
    data = await body(request)
    name = text(data.get('name'), 'Название', 60)
    price_type = data.get('price_type') or 'unit'
    if price_type not in PRICE_TYPES:
        raise ApiError('Тип оплаты: за штуку или за м²')
    price = number(data.get('price'), 'Расценка')
    category = str(data.get('category_code') or '')
    await _category_or_404(category)
    code = await unique_code('price_list', name, 'work')
    await db.add_price_item(code, name, price, category, price_type)
    return ok({'code': code}, status=201)


async def _work_or_404(code: str):
    work = await db.get_work_by_code(code)
    if not work:
        raise ApiError('Работа не найдена', 404)
    if work[3] == SIDE_JOB_TYPE:
        raise ApiError('«Шабашку» менять нельзя — работник сам вводит сумму')
    return work


@routes.patch('/api/works/{code}')
async def work_update(request):
    code = request.match_info['code']
    await _work_or_404(code)
    data = await body(request)
    name = text(data['name'], 'Название', 60) if 'name' in data else None
    price = number(data['price'], 'Расценка') if 'price' in data else None
    price_type = data.get('price_type')
    if price_type is not None and price_type not in PRICE_TYPES:
        raise ApiError('Тип оплаты: за штуку или за м²')
    await db.update_work_item(code, new_name=name, new_price=price, new_price_type=price_type)
    if 'manager_rate' in data:
        await db.set_work_manager_rate(code, number(data['manager_rate'], 'Доля управляющего',
                                                    allow_zero=True))
    return ok()


@routes.delete('/api/works/{code}')
async def work_delete(request):
    code = request.match_info['code']
    await _work_or_404(code)
    removed = await db.delete_price_item_permanently(code)
    return ok({'removed': removed})
