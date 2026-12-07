"""
Вход на сайт админ-панели через бота — без паролей.

1. Браузер: POST /api/auth/start → ссылка t.me/<бот>?start=web_<nonce> и 4-значный код.
   Браузеру ставится cookie cab_login — секрет этого браузера. По одной ссылке
   (если она утечёт) войти нельзя: забрать вход может только браузер с этим секретом.
2. Админ открывает ссылку, бот показывает код и браузер, админ жмёт «Войти».
3. Браузер опрашивает /api/auth/poll и после подтверждения получает сессию (cookie cab_session).

Сессии лежат в БД (web_sessions) — переживают перезапуск бота. В БД хранится только
sha256 токена. Права проверяются на каждом запросе по текущей роли: сняли роль
администратора в боте — сайт для этого человека сразу закрыт.
"""

import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Optional

import database

LOGIN_TTL = 300            # сколько секунд живёт ссылка для входа
SESSION_DAYS = 30
SESSION_COOKIE = 'cab_session'
LOGIN_COOKIE = 'cab_login'
MAX_PENDING = 100          # защита от засорения памяти запросами на вход


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ==================== ОЖИДАЮЩИЕ ВХОДЫ (в памяти) ====================

@dataclass
class PendingLogin:
    code: str
    browser_hash: str
    created: float
    user_agent: str
    ip: str
    user_id: Optional[int] = None
    status: str = 'pending'    # pending | approved | denied


_pending: dict = {}


def _cleanup():
    now = time.time()
    for key in [k for k, v in _pending.items() if now - v.created > LOGIN_TTL]:
        del _pending[key]


def start_login(user_agent: str, ip: str):
    """Новый запрос на вход: (nonce, код для сверки, секрет браузера)"""
    _cleanup()
    while len(_pending) >= MAX_PENDING:
        oldest = min(_pending, key=lambda k: _pending[k].created)
        del _pending[oldest]
    nonce = secrets.token_urlsafe(16)
    browser_secret = secrets.token_urlsafe(24)
    code = f"{secrets.randbelow(10000):04d}"
    _pending[nonce] = PendingLogin(
        code=code, browser_hash=_hash(browser_secret), created=time.time(),
        user_agent=(user_agent or '')[:300], ip=(ip or '')[:64])
    return nonce, code, browser_secret


def get_pending(nonce: str) -> Optional[PendingLogin]:
    _cleanup()
    return _pending.get(nonce)


def resolve_login(nonce: str, user_id: int, approve: bool) -> Optional[PendingLogin]:
    """Ответ админа в боте. None — запрос устарел или уже обработан."""
    login = get_pending(nonce)
    if not login or login.status != 'pending':
        return None
    login.status = 'approved' if approve else 'denied'
    login.user_id = user_id
    return login


def take_login(nonce: str, browser_secret: str) -> Optional[PendingLogin]:
    """
    Браузер забирает результат. Возвращает запрос, если он подтверждён или отклонён
    (и удаляет его), None — если ещё ждём или секрет не тот.
    """
    login = get_pending(nonce)
    if not login or not browser_secret:
        return None
    if not secrets.compare_digest(login.browser_hash, _hash(browser_secret)):
        return None
    if login.status == 'pending':
        return None
    del _pending[nonce]
    return login


def describe_browser(user_agent: str) -> str:
    """«Chrome, Windows» — чтобы админ узнал свой браузер в сообщении бота"""
    ua = user_agent or ''
    browser = 'браузер'
    for marker, name in (('YaBrowser', 'Яндекс Браузер'), ('Edg/', 'Edge'), ('OPR/', 'Opera'),
                         ('Firefox/', 'Firefox'), ('Chrome/', 'Chrome'), ('Safari/', 'Safari')):
        if marker in ua:
            browser = name
            break
    system = ''
    for marker, name in (('Windows', 'Windows'), ('Android', 'Android'), ('iPhone', 'iPhone'),
                         ('iPad', 'iPad'), ('Mac OS', 'macOS'), ('Linux', 'Linux')):
        if marker in ua:
            system = name
            break
    return f"{browser}, {system}" if system else browser


# ==================== СЕССИИ (в БД) ====================

async def init_sessions_table():
    async with database.pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS web_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL,
                user_agent TEXT DEFAULT '',
                ip TEXT DEFAULT ''
            )
        """)
        await conn.execute("DELETE FROM web_sessions WHERE expires_at < CURRENT_TIMESTAMP")


async def create_session(user_id: int, user_agent: str, ip: str) -> str:
    token = secrets.token_urlsafe(32)
    async with database.pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO web_sessions (token_hash, user_id, expires_at, user_agent, ip)
            VALUES ($1, $2, CURRENT_TIMESTAMP + make_interval(days => $3), $4, $5)
        """, _hash(token), user_id, SESSION_DAYS, (user_agent or '')[:300], (ip or '')[:64])
    return token


async def session_user(token: str) -> Optional[int]:
    """ID пользователя по токену сессии; продлевает сессию не чаще раза в час"""
    if not token:
        return None
    token_hash = _hash(token)
    async with database.pool.acquire() as conn:
        user_id = await conn.fetchval("""
            SELECT user_id FROM web_sessions
            WHERE token_hash = $1 AND expires_at > CURRENT_TIMESTAMP
        """, token_hash)
        if user_id is not None:
            await conn.execute("""
                UPDATE web_sessions
                SET last_seen = CURRENT_TIMESTAMP,
                    expires_at = CURRENT_TIMESTAMP + make_interval(days => $2)
                WHERE token_hash = $1 AND last_seen < CURRENT_TIMESTAMP - INTERVAL '1 hour'
            """, token_hash, SESSION_DAYS)
    return user_id


async def delete_user_sessions(user_id: int) -> int:
    """Выйти со всех устройств. Возвращает число закрытых сессий."""
    async with database.pool.acquire() as conn:
        result = await conn.execute("DELETE FROM web_sessions WHERE user_id = $1", user_id)
    return int(result.split()[-1])


async def delete_session(token: str):
    if not token:
        return
    async with database.pool.acquire() as conn:
        await conn.execute("DELETE FROM web_sessions WHERE token_hash = $1", _hash(token))
