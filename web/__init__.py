"""
Сайт админ-панели. Работает в том же процессе, что и бот (aiohttp уже есть в aiogram),
и использует тот же пул соединений с базой.

Переменные окружения:
  WEB_PORT  — порт сайта (по умолчанию 8080; 0 — сайт выключен)
  WEB_HOST  — адрес (по умолчанию 0.0.0.0, чтобы nginx достучался до контейнера)
"""

import logging
import os
from pathlib import Path

from aiohttp import web

from utils.roles import is_admin
from web import auth
from web.api import ApiError, routes, dumps
from web import payroll

STATIC_DIR = Path(__file__).parent / 'static'

# защита от CSRF: браузер не пошлёт этот заголовок с чужого сайта без CORS
CSRF_HEADER = 'X-Requested-With'
CSRF_VALUE = 'cabinet'

SECURITY_HEADERS = {
    'Content-Security-Policy': (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"),
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'same-origin',
}


def _json_error(message: str, status: int) -> web.Response:
    return web.json_response({'error': message}, status=status, dumps=dumps)


@web.middleware
async def api_middleware(request, handler):
    path = request.path
    if path.startswith('/api/'):
        if request.method not in ('GET', 'HEAD') and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
            return _json_error('Запрос отклонён', 403)
        if not path.startswith('/api/auth/'):
            user_id = await auth.session_user(request.cookies.get(auth.SESSION_COOKIE, ''))
            if user_id is None:
                return _json_error('Нужно войти', 401)
            if not is_admin(user_id):
                return _json_error('Доступ только для администраторов', 403)
            request['user_id'] = user_id
    try:
        response = await handler(request)
    except ApiError as e:
        response = _json_error(e.message, e.status)
    except web.HTTPException as e:
        if not path.startswith('/api/'):
            raise
        response = _json_error(e.reason or 'Ошибка', e.status)
    except Exception:
        logging.exception(f"Ошибка сайта: {request.method} {path}")
        response = _json_error('Ошибка на сервере', 500)
    if path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


async def _security_headers(request, response):
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    if request.path.startswith('/static/'):
        # после деплоя браузер сразу берёт новые файлы (проверка дешёвая — 304)
        response.headers['Cache-Control'] = 'no-cache'


async def index(request):
    return web.FileResponse(STATIC_DIR / 'index.html', headers={'Cache-Control': 'no-cache'})


async def healthz(request):
    return web.Response(text='ok')


def create_app(bot_username: str, bot=None) -> web.Application:
    app = web.Application(middlewares=[api_middleware], client_max_size=256 * 1024)
    app['bot_username'] = bot_username
    app['bot'] = bot   # для уведомлений о зарплате и рассылки
    app.on_response_prepare.append(_security_headers)
    app.add_routes(routes)
    app.add_routes(payroll.routes)
    app.router.add_get('/', index)
    app.router.add_get('/healthz', healthz)
    app.router.add_static('/static/', STATIC_DIR)
    return app


async def start_web(bot):
    """Запускает сайт рядом с ботом. Возвращает runner (для остановки) или None."""
    port = int(os.getenv('WEB_PORT', '8080') or 0)
    if not port:
        logging.info("Сайт админ-панели выключен (WEB_PORT=0)")
        return None
    host = os.getenv('WEB_HOST', '0.0.0.0')
    await auth.init_sessions_table()
    await payroll.init_payroll_table()
    me = await bot.get_me()
    runner = web.AppRunner(create_app(me.username, bot), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    logging.info(f"Сайт админ-панели: http://{host}:{port}")
    return runner
