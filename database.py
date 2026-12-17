import asyncpg
import os
from datetime import date, datetime
from typing import Optional, List, Any

DATABASE_URL = os.getenv("DATABASE_URL", "")

# Пул соединений (глобальный)
pool: Optional[asyncpg.Pool] = None


def parse_date(value):
    """Преобразует строку в date"""
    if value is None:
        return date.today()
    if isinstance(value, date):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return datetime.strptime(value[:10], '%Y-%m-%d').date()
    return date.today()


# Название работы в записях: начисления управляющему помечены «(с бригады)»,
# чтобы не путать их с его собственной работой того же вида.
BRIGADE_SUFFIX = ' (с бригады)'
WORK_NAME = f"(pl.name || CASE WHEN wl.parent_id IS NOT NULL THEN '{BRIGADE_SUFFIX}' ELSE '' END)"


async def init_db():
    """Инициализация пула соединений и создание таблиц"""
    global pool
    pool = await asyncpg.create_pool(
        DATABASE_URL, 
        min_size=5,           # Минимум соединений
        max_size=18,          # Максимум (из 22 доступных на Railway)
        max_inactive_connection_lifetime=300,  # Закрывать неактивные через 5 мин
        command_timeout=60,   # Таймаут команды 60 сек
        timeout=30            # Таймаут получения соединения из пула
    )

    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS workers (
                telegram_id BIGINT PRIMARY KEY,
                name TEXT NOT NULL,
                registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_ghost BOOLEAN NOT NULL DEFAULT FALSE
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                emoji TEXT DEFAULT '📦'
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS price_list (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                price REAL NOT NULL,
                price_type TEXT NOT NULL DEFAULT 'unit',
                category_code TEXT NOT NULL REFERENCES categories(code),
                is_active BOOLEAN DEFAULT TRUE
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS worker_categories (
                worker_id BIGINT NOT NULL REFERENCES workers(telegram_id),
                category_code TEXT NOT NULL REFERENCES categories(code),
                PRIMARY KEY (worker_id, category_code)
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS work_log (
                id SERIAL PRIMARY KEY,
                worker_id BIGINT NOT NULL REFERENCES workers(telegram_id),
                work_code TEXT NOT NULL REFERENCES price_list(code),
                quantity REAL NOT NULL,
                price_per_unit REAL NOT NULL,
                total REAL NOT NULL,
                work_date DATE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS advances (
                id SERIAL PRIMARY KEY,
                worker_id BIGINT NOT NULL REFERENCES workers(telegram_id),
                amount REAL NOT NULL,
                comment TEXT DEFAULT '',
                advance_date DATE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS penalties (
                id SERIAL PRIMARY KEY,
                worker_id BIGINT NOT NULL REFERENCES workers(telegram_id),
                amount REAL NOT NULL,
                reason TEXT DEFAULT '',
                penalty_date DATE NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS expenses (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                amount REAL NOT NULL,
                expense_date DATE NOT NULL,
                comment TEXT DEFAULT '',
                is_recurring BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS reminder_settings (
                id INTEGER PRIMARY KEY DEFAULT 1,
                evening_hour INTEGER DEFAULT 18,
                evening_minute INTEGER DEFAULT 0,
                late_hour INTEGER DEFAULT 20,
                late_minute INTEGER DEFAULT 0,
                report_hour INTEGER DEFAULT 21,
                report_minute INTEGER DEFAULT 0,
                evening_enabled BOOLEAN DEFAULT TRUE,
                late_enabled BOOLEAN DEFAULT TRUE,
                report_enabled BOOLEAN DEFAULT TRUE
            )
        """)

        # Миграции для существующей БД
        await conn.execute("""
            ALTER TABLE price_list
            ADD COLUMN IF NOT EXISTS price_type TEXT NOT NULL DEFAULT 'unit'
        """)
        await conn.execute("""
            ALTER TABLE work_log
            ALTER COLUMN quantity TYPE REAL
        """)
        await conn.execute("""
            ALTER TABLE categories
            ADD COLUMN IF NOT EXISTS monthly_salary REAL DEFAULT 0
        """)
        await conn.execute("""
            ALTER TABLE categories
            ADD COLUMN IF NOT EXISTS bonus_threshold REAL DEFAULT 0
        """)
        await conn.execute("""
            ALTER TABLE categories
            ADD COLUMN IF NOT EXISTS bonus_amount REAL DEFAULT 0
        """)
        await conn.execute("""
            ALTER TABLE categories
            ADD COLUMN IF NOT EXISTS bonus_min_earned REAL DEFAULT 0
        """)
        await conn.execute("""
            ALTER TABLE workers
            ADD COLUMN IF NOT EXISTS is_ghost BOOLEAN NOT NULL DEFAULT FALSE
        """)
        await conn.execute("""
            ALTER TABLE work_log
            ADD COLUMN IF NOT EXISTS comment TEXT DEFAULT ''
        """)
        await conn.execute("""
            ALTER TABLE workers
            ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'worker'
        """)
        # Доля управляющего: ставка за 1 ед. каждого вида работы, сделанной бригадой.
        # Запись управляющего ссылается на запись работника (parent_id) — правится
        # и удаляется вместе с ней.
        await conn.execute("""
            ALTER TABLE price_list
            ADD COLUMN IF NOT EXISTS manager_rate REAL DEFAULT 0
        """)
        await conn.execute("""
            ALTER TABLE work_log
            ADD COLUMN IF NOT EXISTS parent_id INTEGER
                REFERENCES work_log(id) ON DELETE CASCADE
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        # Управляющий, которому идёт доля с работ категории (уволили — обнуляется)
        await conn.execute("""
            ALTER TABLE categories
            ADD COLUMN IF NOT EXISTS share_manager_id BIGINT
                REFERENCES workers(telegram_id) ON DELETE SET NULL
        """)
        await _migrate_legacy_manager(conn)
        for col, default in (
            ('month_end_enabled', 'TRUE'),
            ('month_end_hour', '12'),
            ('month_end_minute', '0'),
        ):
            await conn.execute(
                f"ALTER TABLE reminder_settings ADD COLUMN IF NOT EXISTS {col} "
                f"{'BOOLEAN' if col.endswith('enabled') else 'INTEGER'} DEFAULT {default}")
        count = await conn.fetchval("SELECT COUNT(*) FROM reminder_settings")
        if count == 0:
            await conn.execute("""
                INSERT INTO reminder_settings
                (id, evening_hour, evening_minute, late_hour, late_minute,
                 report_hour, report_minute, evening_enabled, late_enabled, report_enabled)
                VALUES (1, 18, 0, 20, 0, 21, 0, TRUE, TRUE, TRUE)
            """)

        await conn.execute("CREATE INDEX IF NOT EXISTS idx_worklog_worker_date ON work_log(worker_id, work_date)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_worklog_date ON work_log(work_date)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_advances_worker_date ON advances(worker_id, advance_date)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_penalties_worker_date ON penalties(worker_id, penalty_date)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_worker_categories ON worker_categories(worker_id, category_code)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(expense_date)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_worklog_parent ON work_log(parent_id)")
        # Перенос «хвостика» зарплаты на следующий месяц (выдают круглую сумму).
        # amount > 0 — недодали: в месяце from вычитается, в месяце to прибавляется к выплате.
        # amount < 0 — переплатили: в месяце to вычтется.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS salary_carryover (
                id SERIAL PRIMARY KEY,
                worker_id BIGINT NOT NULL REFERENCES workers(telegram_id) ON DELETE CASCADE,
                from_year INTEGER NOT NULL,
                from_month INTEGER NOT NULL,
                to_year INTEGER NOT NULL,
                to_month INTEGER NOT NULL,
                amount REAL NOT NULL,
                batch TEXT,
                created_by BIGINT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_carry_from ON salary_carryover(worker_id, from_year, from_month)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_carry_to ON salary_carryover(worker_id, to_year, to_month)")
        # Аванс/штраф/доплата, записанные сайтом при выдаче зарплаты, помечены выдачей —
        # отмена выдачи убирает и их.
        for table in ('advances', 'penalties', 'work_log'):
            await conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS payroll_batch TEXT")

        # Заполняем прайс только при создании категории, сохраняя правки администратора.
        async with conn.transaction():
            created = await conn.fetchval("""
                INSERT INTO categories (code, name, emoji)
                SELECT 'drilling', 'Дырко дел', '🛠️'
                WHERE NOT EXISTS (
                    SELECT 1 FROM categories WHERE lower(name) IN ('дырко дел', 'дыркодел')
                )
                ON CONFLICT (code) DO NOTHING
                RETURNING code
            """)
            if created:
                await conn.execute("""
                    INSERT INTO price_list (code, name, price, price_type, category_code)
                    VALUES ('drill_cabinet', 'Шкаф', 50, 'unit', 'drilling'),
                           ('drill_mezz', 'Антресоль', 20, 'unit', 'drilling')
                """)

    await ensure_side_job_items()


async def close_db():
    """Закрытие пула соединений"""
    global pool
    if pool:
        await pool.close()


# ==================== КАТЕГОРИИ ====================

async def add_category(code: str, name: str, emoji: str = "📦"):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO categories (code, name, emoji) VALUES ($1, $2, $3)
            ON CONFLICT (code) DO UPDATE SET name = $2, emoji = $3
        """, code, name, emoji)
    await ensure_side_job_items(code)


SIDE_JOB_TYPE = 'custom'
SIDE_JOB_NAME = 'Шабашка'


def side_job_code(category_code: str) -> str:
    return f"side_{category_code}"


async def ensure_side_job_items(category_code: str = None):
    """
    В каждой категории должна быть работа «Шабашка» (подработка):
    работник вводит не количество, а сумму в рублях.
    Хранится как quantity = сумма, price_per_unit = 1 → total = сумма.
    """
    async with pool.acquire() as conn:
        if category_code:
            codes = [category_code]
        else:
            codes = [r['code'] for r in await conn.fetch("SELECT code FROM categories")]
        for code in codes:
            await conn.execute("""
                INSERT INTO price_list (code, name, price, price_type, category_code, is_active)
                VALUES ($1, $2, 1, $3, $4, TRUE)
                ON CONFLICT (code) DO UPDATE SET name = $2, is_active = TRUE, price_type = $3
            """, side_job_code(code), SIDE_JOB_NAME, SIDE_JOB_TYPE, code)


async def get_categories():
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT code, name, emoji FROM categories ORDER BY name")
        return [tuple(row) for row in rows]


async def delete_category(code: str):
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM worker_categories WHERE category_code = $1", code)
        await conn.execute("UPDATE price_list SET is_active = FALSE WHERE category_code = $1", code)
        await conn.execute("DELETE FROM categories WHERE code = $1", code)


async def update_category(code: str, new_name: str = None, new_emoji: str = None):
    async with pool.acquire() as conn:
        if new_name and new_emoji:
            await conn.execute(
                "UPDATE categories SET name = $1, emoji = $2 WHERE code = $3",
                new_name, new_emoji, code)
        elif new_name:
            await conn.execute(
                "UPDATE categories SET name = $1 WHERE code = $2",
                new_name, code)
        elif new_emoji:
            await conn.execute(
                "UPDATE categories SET emoji = $1 WHERE code = $2",
                new_emoji, code)


# ==================== РАБОТНИКИ ====================

async def add_worker(telegram_id: int, name: str):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO workers (telegram_id, name) VALUES ($1, $2)
            ON CONFLICT (telegram_id) DO UPDATE SET name = $2
        """, telegram_id, name)


async def add_ghost_worker(name: str) -> int:
    """
    Добавляет "мёртвую душу" — работника без Telegram (например, дед на окладе).
    ID генерируется автоматически в отрицательном диапазоне, чтобы никогда
    не пересечься с настоящими Telegram ID (они всегда положительные).
    Возвращает присвоенный ID.
    """
    async with pool.acquire() as conn:
        min_id = await conn.fetchval("SELECT COALESCE(MIN(telegram_id), 0) FROM workers")
        new_id = min(int(min_id), 0) - 1
        await conn.execute("""
            INSERT INTO workers (telegram_id, name, is_ghost) VALUES ($1, $2, TRUE)
        """, new_id, name)
        return new_id


async def is_ghost_worker(telegram_id: int) -> bool:
    async with pool.acquire() as conn:
        result = await conn.fetchval(
            "SELECT is_ghost FROM workers WHERE telegram_id = $1", telegram_id)
        return bool(result)


async def get_ghost_worker_ids() -> set:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT telegram_id FROM workers WHERE is_ghost = TRUE")
        return {r['telegram_id'] for r in rows}


async def worker_exists(telegram_id: int) -> bool:
    async with pool.acquire() as conn:
        result = await conn.fetchval(
            "SELECT 1 FROM workers WHERE telegram_id = $1", telegram_id)
        return result is not None


async def get_all_workers():
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT telegram_id,
                   CASE WHEN is_ghost THEN '👻 ' || name ELSE name END AS name
            FROM workers ORDER BY name
        """)
        return [tuple(row) for row in rows]


async def get_active_workers():
    """Реальные работники с Telegram — для рассылок и напоминаний"""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT telegram_id, name FROM workers WHERE is_ghost = FALSE AND telegram_id > 0 ORDER BY name")
        return [tuple(row) for row in rows]


async def set_worker_role(telegram_id: int, role: str) -> bool:
    """Роль: worker | manager | admin"""
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE workers SET role = $1 WHERE telegram_id = $2", role, telegram_id)
        return result.endswith('1')


async def get_worker_role(telegram_id: int) -> str:
    async with pool.acquire() as conn:
        role = await conn.fetchval(
            "SELECT role FROM workers WHERE telegram_id = $1", telegram_id)
        return role or 'worker'


async def get_workers_with_roles():
    """Все реальные (не 👻) работники: (telegram_id, name, role)"""
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT telegram_id, name, COALESCE(role, 'worker')
            FROM workers
            WHERE is_ghost = FALSE AND telegram_id > 0
            ORDER BY
                CASE COALESCE(role, 'worker')
                    WHEN 'admin' THEN 0 WHEN 'manager' THEN 1 ELSE 2 END,
                name
        """)
        return [tuple(row) for row in rows]


async def load_role_sets():
    """(admins, managers) для кеша ролей"""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT telegram_id, COALESCE(role, 'worker') AS role FROM workers "
            "WHERE role IN ('admin', 'manager')")
    admins = {r['telegram_id'] for r in rows if r['role'] == 'admin'}
    managers = {r['telegram_id'] for r in rows if r['role'] == 'manager'}
    return admins, managers


async def get_worker(telegram_id: int):
    """Получает информацию о работнике по telegram_id"""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT telegram_id, name, registered_at FROM workers WHERE telegram_id = $1",
            telegram_id
        )
        if row:
            return {
                'telegram_id': row['telegram_id'],
                'name': row['name'],
                'registered_at': row['registered_at']
            }
        return None


async def delete_worker(telegram_id: int):
    """Удаляет работника и ВСЕ его связанные данные"""
    async with pool.acquire() as conn:
        async with conn.transaction():
            # 1. Удаляем записи о работе
            await conn.execute(
                'DELETE FROM work_log WHERE worker_id = $1',
                telegram_id
            )

            # 2. Удаляем авансы
            await conn.execute(
                'DELETE FROM advances WHERE worker_id = $1',
                telegram_id
            )

            # 3. Удаляем штрафы
            await conn.execute(
                'DELETE FROM penalties WHERE worker_id = $1',
                telegram_id
            )

            # 4. Удаляем привязки к категориям
            await conn.execute(
                'DELETE FROM worker_categories WHERE worker_id = $1',
                telegram_id
            )

            # 5. Удаляем самого работника
            await conn.execute(
                'DELETE FROM workers WHERE telegram_id = $1',
                telegram_id
            )


async def get_worker_deletion_info(telegram_id: int) -> dict:
    """Получает информацию о данных работника перед удалением"""
    async with pool.acquire() as conn:
        work_count = await conn.fetchval(
            'SELECT COUNT(*) FROM work_log WHERE worker_id = $1',
            telegram_id
        )

        advances_count = await conn.fetchval(
            'SELECT COUNT(*) FROM advances WHERE worker_id = $1',
            telegram_id
        )

        penalties_count = await conn.fetchval(
            'SELECT COUNT(*) FROM penalties WHERE worker_id = $1',
            telegram_id
        )

        total_earned = await conn.fetchval(
            'SELECT COALESCE(SUM(total), 0) FROM work_log WHERE worker_id = $1',
            telegram_id
        )

        total_advances = await conn.fetchval(
            'SELECT COALESCE(SUM(amount), 0) FROM advances WHERE worker_id = $1',
            telegram_id
        )

        total_penalties = await conn.fetchval(
            'SELECT COALESCE(SUM(amount), 0) FROM penalties WHERE worker_id = $1',
            telegram_id
        )

        return {
            'work_count': work_count,
            'advances_count': advances_count,
            'penalties_count': penalties_count,
            'total_earned': total_earned,
            'total_advances': total_advances,
            'total_penalties': total_penalties
        }


async def rename_worker(telegram_id: int, new_name: str):
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE workers SET name = $1 WHERE telegram_id = $2", new_name, telegram_id)


# ==================== СВЯЗЬ РАБОТНИК-КАТЕГОРИЯ ====================

async def assign_category_to_worker(worker_id: int, category_code: str):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO worker_categories (worker_id, category_code) VALUES ($1, $2)
            ON CONFLICT DO NOTHING
        """, worker_id, category_code)


async def remove_category_from_worker(worker_id: int, category_code: str):
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM worker_categories WHERE worker_id = $1 AND category_code = $2",
            worker_id, category_code)


async def get_worker_categories(worker_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT c.code, c.name, c.emoji
            FROM worker_categories wc
            JOIN categories c ON wc.category_code = c.code
            WHERE wc.worker_id = $1
            ORDER BY c.name
        """, worker_id)
        return [tuple(row) for row in rows]


async def get_workers_in_category(category_code: str):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.telegram_id, w.name
            FROM worker_categories wc
            JOIN workers w ON wc.worker_id = w.telegram_id
            WHERE wc.category_code = $1
            ORDER BY w.name
        """, category_code)
        return [tuple(row) for row in rows]


# ==================== ПРАЙС-ЛИСТ ====================

async def add_price_item(code: str, name: str, price: float, category_code: str, price_type: str = 'unit'):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO price_list (code, name, price, price_type, category_code, is_active)
            VALUES ($1, $2, $3, $4, $5, TRUE)
            ON CONFLICT (code) DO UPDATE SET name = $2, price = $3, price_type = $4, category_code = $5, is_active = TRUE
        """, code, name, price, price_type, category_code)


async def get_price_list():
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT pl.code, pl.name, pl.price, pl.price_type, pl.category_code, c.name, c.emoji
            FROM price_list pl
            JOIN categories c ON pl.category_code = c.code
            WHERE pl.is_active = TRUE
            ORDER BY c.name, pl.name
        """)
        return [tuple(row) for row in rows]


async def get_price_list_for_worker(worker_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT pl.code, pl.name, pl.price, pl.category_code, pl.price_type
            FROM price_list pl
            JOIN worker_categories wc ON pl.category_code = wc.category_code
            WHERE wc.worker_id = $1 AND pl.is_active = TRUE
              AND pl.code NOT IN ('drill_cabinet', 'drill_mezz')
            ORDER BY pl.category_code, (pl.price_type = 'custom'), pl.name
        """, worker_id)
        return [tuple(row) for row in rows]


async def update_price(code: str, new_price: float):
    async with pool.acquire() as conn:
        await conn.execute("UPDATE price_list SET price = $1 WHERE code = $2", new_price, code)


async def delete_price_item_permanently(code: str) -> bool:
    async with pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT COUNT(*) FROM work_log WHERE work_code = $1", code)
        if count > 0:
            await conn.execute("UPDATE price_list SET is_active = FALSE WHERE code = $1", code)
            return False
        else:
            await conn.execute("DELETE FROM price_list WHERE code = $1", code)
            return True


async def update_work_item(code: str, new_name: str = None, new_price: float = None,
                          new_price_type: str = None):
    async with pool.acquire() as conn:
        if new_name:
            await conn.execute(
                "UPDATE price_list SET name = $1 WHERE code = $2",
                new_name, code)
        if new_price is not None:
            await conn.execute(
                "UPDATE price_list SET price = $1 WHERE code = $2",
                new_price, code)
        if new_price_type:
            await conn.execute(
                "UPDATE price_list SET price_type = $1 WHERE code = $2",
                new_price_type, code)


async def get_work_by_code(code: str):
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT pl.code, pl.name, pl.price, pl.price_type,
                   pl.category_code, c.name, c.emoji
            FROM price_list pl
            JOIN categories c ON pl.category_code = c.code
            WHERE pl.code = $1
        """, code)
        return tuple(row) if row else None


# ==================== ЗАПИСИ О РАБОТЕ ====================

async def add_work(worker_id: int, work_code: str, quantity: float, price: float,
                   work_date=None, comment: str = '') -> float:
    work_date = parse_date(work_date)
    total = quantity * price
    async with pool.acquire() as conn:
        async with conn.transaction():
            entry_id = await conn.fetchval("""
                INSERT INTO work_log (worker_id, work_code, quantity, price_per_unit, total, work_date, comment)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                RETURNING id
            """, worker_id, work_code, quantity, price, total, work_date, comment or '')
            await _add_manager_share(conn, entry_id)
            await conn.execute(_DRILLING_INSERT, entry_id)
    return total


# Отдельные антресоли оплачиваются по 20 ₽. Манчестер с антресолью
# и пеналы считаются одним шкафом. Коды сохраняются при переименовании.
# Связь с исходной записью обеспечивает пересчёт и каскадное удаление.
_DRILLING_INSERT = """
    INSERT INTO work_log (worker_id, work_code, quantity, price_per_unit,
                          total, work_date, comment, parent_id)
    SELECT wc.worker_id, rate.code, wl.quantity, rate.price,
           wl.quantity * rate.price, wl.work_date, 'Упаковка: ' || w.name, wl.id
    FROM work_log wl
    JOIN workers w ON w.telegram_id = wl.worker_id
    JOIN price_list src ON src.code = wl.work_code
    JOIN worker_categories wc ON wc.category_code = 'drilling'
    JOIN price_list rate ON rate.category_code = wc.category_code
        AND rate.code = CASE
            WHEN src.code IN ('antresol2', 'antesol_4', 'antresol_6')
                THEN 'drill_mezz'
            WHEN src.code IN ('premium', 'penal_premium', 'u_prixoj6', 'u_aisha2',
                              'aisha_6', 'aisha_4', 'u_prixoj4', 'sofia3', 'u_dior',
                              'shkaf33', 'tehno 4', 'u_penalaisha', 'manchster8')
                THEN 'drill_cabinet'
        END
    WHERE wl.id = $1 AND wl.parent_id IS NULL
      AND src.category_code = 'uvakovka_shkafi'
      AND src.price_type = 'unit' AND rate.is_active
"""


# ==================== ДОЛЯ УПРАВЛЯЮЩИХ ====================
#
# Управляющие получают фиксированную сумму с каждой единицы работы бригады:
# 100 ₽ с упаковки большой двери, 50 ₽ с антресоли и т.д.
#   • ставка — на каждый вид работы (price_list.manager_rate);
#   • управляющий — на категорию (categories.share_manager_id): кровати → один,
#     шкафы → другой, комоды и тумбы → третий.
# Когда работник записывает работу, управляющему его категории автоматически
# создаётся своя запись, связанная через parent_id.

LEGACY_MANAGER_KEY = 'brigade_manager_id'  # было: один получатель на весь цех

# Записи работников, за которые положена доля (wl — запись работника, c — категория)
_SHARE_SELECT = f"""
    SELECT c.share_manager_id, wl.work_code, wl.quantity, pl.manager_rate,
           wl.quantity * pl.manager_rate, wl.work_date,
           'с бригады: ' || w.name, wl.id
    FROM work_log wl
    JOIN price_list pl ON wl.work_code = pl.code
    JOIN categories c ON pl.category_code = c.code
    JOIN workers w ON wl.worker_id = w.telegram_id
    WHERE wl.parent_id IS NULL
      AND c.share_manager_id IS NOT NULL
      AND wl.worker_id <> c.share_manager_id
      AND pl.manager_rate > 0
      AND pl.price_type <> '{SIDE_JOB_TYPE}'
"""

_SHARE_INSERT = """
    INSERT INTO work_log (worker_id, work_code, quantity, price_per_unit, total,
                          work_date, comment, parent_id)
"""


async def _migrate_legacy_manager(conn):
    """
    Раньше получатель был один на весь цех (bot_settings). Переносим его
    на категории, где есть ставки, чтобы начисления не прервались.
    """
    value = await conn.fetchval(
        "SELECT value FROM bot_settings WHERE key = $1", LEGACY_MANAGER_KEY)
    if value is None:
        return
    await conn.execute("""
        UPDATE categories c SET share_manager_id = $1
        WHERE c.share_manager_id IS NULL
          AND EXISTS (SELECT 1 FROM workers WHERE telegram_id = $1)
          AND EXISTS (SELECT 1 FROM price_list pl
                      WHERE pl.category_code = c.code AND pl.manager_rate > 0)
    """, int(value))
    await conn.execute("DELETE FROM bot_settings WHERE key = $1", LEGACY_MANAGER_KEY)


async def set_category_share_manager(category_code: str, worker_id: Optional[int]):
    """Кто получает долю с работ категории. None — никто."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE categories SET share_manager_id = $1 WHERE code = $2",
            worker_id, category_code)


async def get_share_categories():
    """
    Категории с управляющими и ставками для главного экрана:
    [{code, name, emoji, manager_id, manager_name, works: [(name, rate, price_type)]}]
    Только категории, где назначен управляющий или есть ставки.
    """
    async with pool.acquire() as conn:
        cats = await conn.fetch("""
            SELECT c.code, c.name, c.emoji, c.share_manager_id, w.name AS manager_name
            FROM categories c
            LEFT JOIN workers w ON w.telegram_id = c.share_manager_id
            ORDER BY c.name
        """)
        works = await conn.fetch(f"""
            SELECT category_code, name, manager_rate, price_type
            FROM price_list
            WHERE manager_rate > 0 AND is_active = TRUE
              AND price_type <> '{SIDE_JOB_TYPE}'
            ORDER BY name
        """)
    by_cat = {}
    for r in works:
        by_cat.setdefault(r['category_code'], []).append(
            (r['name'], float(r['manager_rate']), r['price_type']))
    result = []
    for c in cats:
        cat_works = by_cat.get(c['code'], [])
        if c['share_manager_id'] is None and not cat_works:
            continue
        result.append({
            'code': c['code'], 'name': c['name'], 'emoji': c['emoji'],
            'manager_id': c['share_manager_id'], 'manager_name': c['manager_name'],
            'works': cat_works,
        })
    return result


async def get_categories_with_share_manager():
    """Все категории для выбора: [(code, name, emoji, manager_name|None)]"""
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT c.code, c.name, c.emoji, w.name
            FROM categories c
            LEFT JOIN workers w ON w.telegram_id = c.share_manager_id
            ORDER BY c.name
        """)
        return [tuple(r) for r in rows]


async def set_work_manager_rate(code: str, rate: float):
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE price_list SET manager_rate = $1 WHERE code = $2", rate, code)


async def get_works_for_manager_rate(category_code: str):
    """Работы категории для настройки ставки: [(code, name, rate, price_type)]"""
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT code, name, COALESCE(manager_rate, 0), price_type
            FROM price_list
            WHERE category_code = $1 AND is_active = TRUE
              AND price_type <> '{SIDE_JOB_TYPE}'
            ORDER BY name
        """, category_code)
        return [tuple(r) for r in rows]


async def _add_manager_share(conn, entry_id: int):
    """Создаёт управляющему категории запись-долю с записи работника (если положено)."""
    await conn.execute(_SHARE_INSERT + _SHARE_SELECT + " AND wl.id = $1", entry_id)


async def backfill_manager_shares(year: int, month: int) -> dict:
    """
    Доначисляет управляющим долю за записи месяца, у которых её ещё нет
    (напр. ставку или управляющего задали посреди месяца). Уже начисленное не трогает.
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(_SHARE_INSERT + _SHARE_SELECT + """
              AND EXTRACT(YEAR FROM wl.work_date) = $1
              AND EXTRACT(MONTH FROM wl.work_date) = $2
              AND NOT EXISTS (SELECT 1 FROM work_log ch WHERE ch.parent_id = wl.id
                              AND ch.work_code = wl.work_code)
            RETURNING total
        """, year, month)
    return {'count': len(rows), 'total': float(sum(r['total'] for r in rows))}


async def get_manager_share_totals(year: int, month: int):
    """Сколько начислено каждому управляющему с бригады за месяц: [(name, total)]"""
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.name, SUM(wl.total) AS total
            FROM work_log wl JOIN workers w ON wl.worker_id = w.telegram_id
            WHERE wl.parent_id IS NOT NULL
              AND wl.work_code NOT IN ('drill_cabinet', 'drill_mezz')
              AND EXTRACT(YEAR FROM wl.work_date) = $1
              AND EXTRACT(MONTH FROM wl.work_date) = $2
            GROUP BY w.name
            ORDER BY w.name
        """, year, month)
    return [(r['name'], float(r['total'])) for r in rows]


async def delete_last_entry(worker_id: int):
    async with pool.acquire() as conn:
        await conn.execute("""
            DELETE FROM work_log WHERE id = (
                SELECT id FROM work_log WHERE worker_id = $1 AND parent_id IS NULL
                ORDER BY created_at DESC LIMIT 1
            )
        """, worker_id)


async def get_entry_by_id(entry_id: int):
    async with pool.acquire() as conn:
        row = await conn.fetchrow(f"""
            SELECT wl.id, {WORK_NAME}, wl.quantity, wl.price_per_unit, wl.total,
                   wl.work_date::TEXT, wl.worker_id, w.name, pl.price_type,
                   wl.created_at::TEXT, COALESCE(wl.comment, ''), wl.parent_id
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN workers w ON wl.worker_id = w.telegram_id
            WHERE wl.id = $1
        """, entry_id)
        return tuple(row) if row else None


async def delete_entry_by_id(entry_id: int):
    async with pool.acquire() as conn:
        entry = await conn.fetchrow("""
            SELECT wl.id, pl.name, wl.quantity, wl.total, wl.work_date::TEXT, w.name
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN workers w ON wl.worker_id = w.telegram_id
            WHERE wl.id = $1
        """, entry_id)
        if entry:
            await conn.execute("DELETE FROM work_log WHERE id = $1", entry_id)
            return tuple(entry)
        return None


async def update_entry_quantity(entry_id: int, new_quantity: float) -> bool:
    async with pool.acquire() as conn:
        entry = await conn.fetchrow(
            "SELECT price_per_unit FROM work_log WHERE id = $1", entry_id)
        if entry:
            new_total = new_quantity * entry['price_per_unit']
            async with conn.transaction():
                await conn.execute(
                    "UPDATE work_log SET quantity = $1, total = $2 WHERE id = $3",
                    new_quantity, new_total, entry_id)
                # доля управляющего меняется вместе с записью работника
                await conn.execute(
                    "UPDATE work_log SET quantity = $1, total = $1 * price_per_unit "
                    "WHERE parent_id = $2",
                    new_quantity, entry_id)
            return True
        return False


# ==================== ОТЧЁТЫ ====================

async def get_daily_total(worker_id: int, target_date=None):
    target_date = parse_date(target_date)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT {WORK_NAME}, SUM(wl.quantity), wl.price_per_unit, SUM(wl.total), pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            WHERE wl.worker_id = $1 AND wl.work_date = $2
            GROUP BY wl.work_code, {WORK_NAME}, wl.price_per_unit, pl.price_type
        """, worker_id, target_date)
        return [tuple(row) for row in rows]


async def get_monthly_total(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT work_code, SUM(quantity), price_per_unit, SUM(total)
            FROM work_log
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM work_date) = $2
              AND EXTRACT(MONTH FROM work_date) = $3
            GROUP BY work_code, price_per_unit
        """, worker_id, year, month)
        return [tuple(row) for row in rows]


async def get_all_workers_daily_summary(target_date=None):
    target_date = parse_date(target_date)
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.telegram_id, w.name, COALESCE(SUM(wl.total), 0)
            FROM workers w
            LEFT JOIN work_log wl ON w.telegram_id = wl.worker_id AND wl.work_date = $1
            GROUP BY w.telegram_id, w.name
            ORDER BY w.name
        """, target_date)
        return [tuple(row) for row in rows]


async def get_all_workers_monthly_summary(year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.telegram_id, w.name, COALESCE(SUM(wl.total), 0)
            FROM workers w
            LEFT JOIN work_log wl ON w.telegram_id = wl.worker_id
                AND EXTRACT(YEAR FROM wl.work_date) = $2
                AND EXTRACT(MONTH FROM wl.work_date) = $3
            GROUP BY w.telegram_id, w.name
            ORDER BY w.name
        """, year, month)
        return [tuple(row) for row in rows]


async def get_workers_without_records(target_date=None):
    target_date = parse_date(target_date)
    async with pool.acquire() as conn:
        all_workers = await conn.fetch("SELECT telegram_id, name FROM workers WHERE is_ghost = FALSE")
        with_records = await conn.fetch(
            "SELECT DISTINCT worker_id FROM work_log WHERE work_date = $1", target_date)
        with_records_set = {r['worker_id'] for r in with_records}
        return [(r['telegram_id'], r['name']) for r in all_workers
                if r['telegram_id'] not in with_records_set]


async def get_monthly_by_days(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.work_date::TEXT, {WORK_NAME}, SUM(wl.quantity),
                   wl.price_per_unit, SUM(wl.total), pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            WHERE wl.worker_id = $1
              AND EXTRACT(YEAR FROM wl.work_date) = $2
              AND EXTRACT(MONTH FROM wl.work_date) = $3
            GROUP BY wl.work_date, {WORK_NAME}, wl.price_per_unit, pl.price_type
            ORDER BY wl.work_date, 2
        """, worker_id, year, month)
        return [tuple(row) for row in rows]


async def get_today_entries(worker_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.id, {WORK_NAME}, wl.quantity, wl.price_per_unit, wl.total,
                   wl.created_at::TEXT, pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            WHERE wl.worker_id = $1 AND wl.work_date = $2
            ORDER BY wl.created_at
        """, worker_id, date.today())
        return [tuple(row) for row in rows]


async def get_worker_entries_by_date(worker_id: int, target_date):
    target_date = parse_date(target_date)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.id, {WORK_NAME}, wl.quantity, wl.price_per_unit, wl.total,
                   wl.work_date::TEXT, wl.created_at::TEXT, pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            WHERE wl.worker_id = $1 AND wl.work_date = $2
            ORDER BY wl.created_at
        """, worker_id, target_date)
        return [tuple(row) for row in rows]


async def get_worker_recent_entries(worker_id: int, limit: int = 20):
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.id, {WORK_NAME}, wl.quantity, wl.price_per_unit, wl.total,
                   wl.work_date::TEXT, wl.created_at::TEXT, w.name, pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN workers w ON wl.worker_id = w.telegram_id
            WHERE wl.worker_id = $1
            ORDER BY wl.work_date DESC, wl.created_at DESC
            LIMIT $2
        """, worker_id, limit)
        return [tuple(row) for row in rows]


async def get_worker_entries_by_custom_date(worker_id: int, target_date):
    target_date = parse_date(target_date)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.id, {WORK_NAME}, c.name, c.emoji, wl.quantity,
                   wl.price_per_unit, wl.total, wl.created_at::TEXT, pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN categories c ON pl.category_code = c.code
            WHERE wl.worker_id = $1 AND wl.work_date = $2
            ORDER BY wl.created_at
        """, worker_id, target_date)
        return [tuple(row) for row in rows]


async def get_worker_monthly_details(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT {WORK_NAME}, c.emoji, c.name, SUM(wl.quantity),
                   wl.price_per_unit, SUM(wl.total), pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN categories c ON pl.category_code = c.code
            WHERE wl.worker_id = $1
              AND EXTRACT(YEAR FROM wl.work_date) = $2
              AND EXTRACT(MONTH FROM wl.work_date) = $3
            GROUP BY {WORK_NAME}, c.emoji, c.name, wl.price_per_unit, pl.price_type
            ORDER BY c.name, 1
        """, worker_id, year, month)
        return [tuple(row) for row in rows]


async def get_all_workers_monthly_details(year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT w.telegram_id, w.name,
                   {WORK_NAME}, c.emoji, c.name,
                   SUM(wl.quantity), wl.price_per_unit, SUM(wl.total),
                   COUNT(DISTINCT wl.work_date), pl.price_type
            FROM workers w
            LEFT JOIN work_log wl ON w.telegram_id = wl.worker_id
                AND EXTRACT(YEAR FROM wl.work_date) = $1
                AND EXTRACT(MONTH FROM wl.work_date) = $2
            LEFT JOIN price_list pl ON wl.work_code = pl.code
            LEFT JOIN categories c ON pl.category_code = c.code
            GROUP BY w.telegram_id, w.name, {WORK_NAME}, c.emoji, c.name, wl.price_per_unit, pl.price_type
            ORDER BY w.name, c.name, 3
        """, year, month)
        return [tuple(row) for row in rows]


async def get_admin_monthly_detailed_all(year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT
                w.telegram_id,
                w.name AS worker_name,
                c.name AS category_name,
                c.emoji AS category_emoji,
                wl.work_date::TEXT,
                {WORK_NAME} AS work_name,
                wl.quantity,
                wl.price_per_unit,
                wl.total,
                pl.price_type
            FROM work_log wl
            JOIN workers w ON wl.worker_id = w.telegram_id
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN categories c ON pl.category_code = c.code
            WHERE EXTRACT(YEAR FROM wl.work_date) = $1
              AND EXTRACT(MONTH FROM wl.work_date) = $2
            ORDER BY w.name, c.name, wl.work_date, wl.id
        """, year, month)
        return [tuple(row) for row in rows]


# ==================== ОПТИМИЗИРОВАННЫЕ ЗАПРОСЫ ====================

async def get_all_workers_balance(year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT
                w.telegram_id, w.name,
                COALESCE(earn.total_earned, 0) as earned,
                COALESCE(adv.total_advance, 0) as advances,
                COALESCE(pen.total_penalty, 0) as penalties,
                COALESCE(earn.work_days, 0) as work_days
            FROM workers w
            LEFT JOIN (
                SELECT worker_id,
                       SUM(total) as total_earned,
                       COUNT(DISTINCT work_date) as work_days
                FROM work_log
                WHERE EXTRACT(YEAR FROM work_date) = $1 AND EXTRACT(MONTH FROM work_date) = $2
                GROUP BY worker_id
            ) earn ON w.telegram_id = earn.worker_id
            LEFT JOIN (
                SELECT worker_id, SUM(amount) as total_advance
                FROM advances
                WHERE EXTRACT(YEAR FROM advance_date) = $1 AND EXTRACT(MONTH FROM advance_date) = $2
                GROUP BY worker_id
            ) adv ON w.telegram_id = adv.worker_id
            LEFT JOIN (
                SELECT worker_id, SUM(amount) as total_penalty
                FROM penalties
                WHERE EXTRACT(YEAR FROM penalty_date) = $1 AND EXTRACT(MONTH FROM penalty_date) = $2
                GROUP BY worker_id
            ) pen ON w.telegram_id = pen.worker_id
            ORDER BY w.name
        """, year, month)
        return [tuple(row) for row in rows]


async def get_worker_fixed_salary(worker_id: int) -> float:
    """Сумма фиксированных ставок по всем категориям работника"""
    async with pool.acquire() as conn:
        result = await conn.fetchval("""
            SELECT COALESCE(SUM(c.monthly_salary), 0)
            FROM worker_categories wc
            JOIN categories c ON wc.category_code = c.code
            WHERE wc.worker_id = $1
        """, worker_id)
        return float(result or 0)


async def get_worker_bonus(worker_id: int, year: int, month: int) -> float:
    """Расчёт премии: floor(заработок_по_категории / порог) × размер"""
    async with pool.acquire() as conn:
        cat_rows = await conn.fetch("""
            SELECT c.code, c.bonus_threshold, c.bonus_amount, c.bonus_min_earned
            FROM worker_categories wc
            JOIN categories c ON wc.category_code = c.code
            WHERE wc.worker_id = $1 AND c.bonus_threshold > 0
        """, worker_id)

        total_bonus = 0.0
        for cat in cat_rows:
            cat_earned = await conn.fetchval("""
                SELECT COALESCE(SUM(wl.total), 0)
                FROM work_log wl
                JOIN price_list pl ON wl.work_code = pl.code
                WHERE wl.worker_id = $1
                  AND wl.parent_id IS NULL
                  AND pl.category_code = $2
                  AND EXTRACT(YEAR FROM wl.work_date) = $3
                  AND EXTRACT(MONTH FROM wl.work_date) = $4
            """, worker_id, cat['code'], year, month)
            min_earned = cat['bonus_min_earned'] or 0
            if cat_earned > 0 and cat_earned >= min_earned:
                steps = int(cat_earned // cat['bonus_threshold'])
                total_bonus += steps * cat['bonus_amount']
        return total_bonus


async def get_category_settings(code: str) -> dict:
    """Настройки категории: ставка и премия"""
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT code, name, emoji, monthly_salary, bonus_threshold, bonus_amount,
                   bonus_min_earned
            FROM categories WHERE code = $1
        """, code)
        if not row:
            return {}
        return dict(row)


async def update_category_bonus_settings(code: str, monthly_salary: float = None,
                                          bonus_threshold: float = None,
                                          bonus_amount: float = None,
                                          bonus_min_earned: float = None):
    async with pool.acquire() as conn:
        if monthly_salary is not None:
            await conn.execute(
                "UPDATE categories SET monthly_salary = $1 WHERE code = $2",
                monthly_salary, code)
        if bonus_threshold is not None:
            await conn.execute(
                "UPDATE categories SET bonus_threshold = $1 WHERE code = $2",
                bonus_threshold, code)
        if bonus_amount is not None:
            await conn.execute(
                "UPDATE categories SET bonus_amount = $1 WHERE code = $2",
                bonus_amount, code)
        if bonus_min_earned is not None:
            await conn.execute(
                "UPDATE categories SET bonus_min_earned = $1 WHERE code = $2",
                bonus_min_earned, code)


async def get_inactive_workers(days: int = 14) -> list:
    """Работники без записей последние N дней"""
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.telegram_id, w.name,
                   MAX(wl.work_date) as last_work_date,
                   COALESCE(CURRENT_DATE - MAX(wl.work_date), $1) as days_inactive
            FROM workers w
            LEFT JOIN work_log wl ON w.telegram_id = wl.worker_id
            WHERE w.is_ghost = FALSE
            GROUP BY w.telegram_id, w.name
            HAVING MAX(wl.work_date) IS NULL
               OR (CURRENT_DATE - MAX(wl.work_date)) >= $1
        """, days)
        return [(r['telegram_id'], r['name'], r['last_work_date'], int(r['days_inactive']))
                for r in rows]


async def get_worker_full_stats(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        earn_row = await conn.fetchrow("""
            SELECT
                COALESCE(SUM(wl.total), 0) as earned,
                COUNT(DISTINCT wl.work_date) as work_days
            FROM work_log wl
            WHERE wl.worker_id = $1
              AND EXTRACT(YEAR FROM wl.work_date) = $2
              AND EXTRACT(MONTH FROM wl.work_date) = $3
        """, worker_id, year, month)

        adv_row = await conn.fetchrow("""
            SELECT COALESCE(SUM(amount), 0)
            FROM advances
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM advance_date) = $2
              AND EXTRACT(MONTH FROM advance_date) = $3
        """, worker_id, year, month)

        pen_row = await conn.fetchrow("""
            SELECT COALESCE(SUM(amount), 0)
            FROM penalties
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM penalty_date) = $2
              AND EXTRACT(MONTH FROM penalty_date) = $3
        """, worker_id, year, month)

        carry_row = await conn.fetchrow("""
            SELECT
                COALESCE(SUM(amount) FILTER (WHERE to_year = $2 AND to_month = $3), 0) AS carry_in,
                COALESCE(SUM(amount) FILTER (WHERE from_year = $2 AND from_month = $3), 0) AS carry_out
            FROM salary_carryover
            WHERE worker_id = $1
              AND ((to_year = $2 AND to_month = $3) OR (from_year = $2 AND from_month = $3))
        """, worker_id, year, month)

    fixed_salary = await get_worker_fixed_salary(worker_id)
    bonus = await get_worker_bonus(worker_id, year, month)
    earned = float(earn_row['earned'])
    advances = float(adv_row[0])
    penalties = float(pen_row[0])
    carry_in = float(carry_row['carry_in'])
    carry_out = float(carry_row['carry_out'])

    return {
        'earned': earned,
        'work_days': earn_row['work_days'],
        'fixed_salary': fixed_salary,
        'bonus': bonus,
        'advances': advances,
        'penalties': penalties,
        'carry_in': carry_in,     # перенесено с прошлого месяца (+ к выплате, − вычет)
        'carry_out': carry_out,   # перенесено на следующий месяц
        'balance': earned + fixed_salary + bonus - advances - penalties + carry_in - carry_out
    }


# ==================== АВАНСЫ ====================

async def add_advance(worker_id: int, amount: float, comment: str = "", advance_date=None):
    advance_date = parse_date(advance_date)
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO advances (worker_id, amount, comment, advance_date)
            VALUES ($1, $2, $3, $4)
        """, worker_id, amount, comment, advance_date)


async def get_worker_advances(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, amount, comment, advance_date::TEXT, created_at::TEXT
            FROM advances
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM advance_date) = $2
              AND EXTRACT(MONTH FROM advance_date) = $3
            ORDER BY advance_date
        """, worker_id, year, month)
        return [tuple(row) for row in rows]


async def get_worker_advances_total(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        result = await conn.fetchval("""
            SELECT COALESCE(SUM(amount), 0)
            FROM advances
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM advance_date) = $2
              AND EXTRACT(MONTH FROM advance_date) = $3
        """, worker_id, year, month)
        return result


async def delete_advance(advance_id: int):
    async with pool.acquire() as conn:
        advance = await conn.fetchrow(
            "SELECT id, amount, comment, advance_date::TEXT, worker_id FROM advances WHERE id = $1",
            advance_id)
        if advance:
            await conn.execute("DELETE FROM advances WHERE id = $1", advance_id)
            return tuple(advance)
        return None


async def get_all_advances_monthly(year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT w.telegram_id, w.name,
                   COALESCE(SUM(a.amount), 0) as total_advance
            FROM workers w
            LEFT JOIN advances a ON w.telegram_id = a.worker_id
                AND EXTRACT(YEAR FROM a.advance_date) = $1
                AND EXTRACT(MONTH FROM a.advance_date) = $2
            GROUP BY w.telegram_id, w.name
            ORDER BY w.name
        """, year, month)
        return [tuple(row) for row in rows]


# ==================== ШТРАФЫ ====================

async def add_penalty(worker_id: int, amount: float, reason: str = "", penalty_date=None):
    penalty_date = parse_date(penalty_date)
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO penalties (worker_id, amount, reason, penalty_date)
            VALUES ($1, $2, $3, $4)
        """, worker_id, amount, reason, penalty_date)


async def get_worker_penalties(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, amount, reason, penalty_date::TEXT, created_at::TEXT
            FROM penalties
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM penalty_date) = $2
              AND EXTRACT(MONTH FROM penalty_date) = $3
            ORDER BY penalty_date
        """, worker_id, year, month)
        return [tuple(row) for row in rows]


async def get_worker_penalties_total(worker_id: int, year: int = None, month: int = None):
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        result = await conn.fetchval("""
            SELECT COALESCE(SUM(amount), 0)
            FROM penalties
            WHERE worker_id = $1
              AND EXTRACT(YEAR FROM penalty_date) = $2
              AND EXTRACT(MONTH FROM penalty_date) = $3
        """, worker_id, year, month)
        return result


async def delete_penalty(penalty_id: int):
    async with pool.acquire() as conn:
        penalty = await conn.fetchrow(
            "SELECT id, amount, reason, penalty_date::TEXT, worker_id FROM penalties WHERE id = $1",
            penalty_id)
        if penalty:
            await conn.execute("DELETE FROM penalties WHERE id = $1", penalty_id)
            return tuple(penalty)
        return None


# ==================== НАСТРОЙКИ НАПОМИНАНИЙ ====================

# ==================== РАСХОДЫ ЦЕХА ====================

async def add_expense(name: str, amount: float, expense_date=None,
                      comment: str = '', is_recurring: bool = False) -> int:
    """Расход цеха: аренда, свет, материалы и т.д."""
    expense_date = parse_date(expense_date)
    async with pool.acquire() as conn:
        return await conn.fetchval("""
            INSERT INTO expenses (name, amount, expense_date, comment, is_recurring)
            VALUES ($1, $2, $3, $4, $5) RETURNING id
        """, name, amount, expense_date, comment or '', bool(is_recurring))


async def get_expenses(year: int = None, month: int = None):
    """Расходы за месяц: (id, name, amount, date, comment, is_recurring)"""
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, name, amount, expense_date::TEXT, COALESCE(comment, ''), is_recurring
            FROM expenses
            WHERE EXTRACT(YEAR FROM expense_date) = $1
              AND EXTRACT(MONTH FROM expense_date) = $2
            ORDER BY is_recurring DESC, expense_date, id
        """, year, month)
        return [tuple(row) for row in rows]


async def get_expenses_total(year: int = None, month: int = None) -> float:
    if year is None:
        year = date.today().year
    if month is None:
        month = date.today().month
    async with pool.acquire() as conn:
        total = await conn.fetchval("""
            SELECT COALESCE(SUM(amount), 0) FROM expenses
            WHERE EXTRACT(YEAR FROM expense_date) = $1
              AND EXTRACT(MONTH FROM expense_date) = $2
        """, year, month)
        return float(total or 0)


async def get_expense_by_id(expense_id: int):
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT id, name, amount, expense_date::TEXT, COALESCE(comment, ''), is_recurring
            FROM expenses WHERE id = $1
        """, expense_id)
        return tuple(row) if row else None


async def update_expense_amount(expense_id: int, new_amount: float) -> bool:
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE expenses SET amount = $1 WHERE id = $2", new_amount, expense_id)
        return result.endswith('1')


async def set_expense_recurring(expense_id: int, is_recurring: bool) -> bool:
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE expenses SET is_recurring = $1 WHERE id = $2",
            bool(is_recurring), expense_id)
        return result.endswith('1')


async def delete_expense(expense_id: int):
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "DELETE FROM expenses WHERE id = $1 RETURNING name, amount", expense_id)
        return tuple(row) if row else None


async def rollover_recurring_expenses(year: int = None, month: int = None) -> int:
    """
    Переносит постоянные расходы (аренда, свет...) в указанный месяц
    с суммами прошлого месяца. Идемпотентно: расход с таким же названием
    в целевом месяце повторно не создаётся. Возвращает число созданных.
    """
    today = date.today()
    year = year or today.year
    month = month or today.month
    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)

    async with pool.acquire() as conn:
        template = await conn.fetch("""
            SELECT DISTINCT ON (lower(name)) name, amount, comment
            FROM expenses
            WHERE is_recurring = TRUE
              AND EXTRACT(YEAR FROM expense_date) = $1
              AND EXTRACT(MONTH FROM expense_date) = $2
            ORDER BY lower(name), expense_date DESC, id DESC
        """, prev_year, prev_month)
        if not template:
            return 0

        existing = await conn.fetch("""
            SELECT lower(name) AS name FROM expenses
            WHERE EXTRACT(YEAR FROM expense_date) = $1
              AND EXTRACT(MONTH FROM expense_date) = $2
        """, year, month)
        existing_names = {r['name'] for r in existing}

        created = 0
        for row in template:
            if row['name'].lower() in existing_names:
                continue
            await conn.execute("""
                INSERT INTO expenses (name, amount, expense_date, comment, is_recurring)
                VALUES ($1, $2, $3, $4, TRUE)
            """, row['name'], row['amount'], date(year, month, 1), row['comment'] or '')
            created += 1
        return created


async def get_month_cash_need(year: int = None, month: int = None) -> dict:
    """
    Сколько денег нужно подготовить: зарплата к выплате + расходы цеха.
    """
    today = date.today()
    year = year or today.year
    month = month or today.month

    salary_total = 0.0
    workers = await get_all_workers()
    for tid, _name in workers:
        stats = await get_worker_full_stats(tid, year, month)
        if stats['balance'] > 0:
            salary_total += stats['balance']

    expenses_total = await get_expenses_total(year, month)
    return {
        'salary': salary_total,
        'expenses': expenses_total,
        'total': salary_total + expenses_total,
        'year': year,
        'month': month,
    }


# ==================== НАПОМИНАНИЯ ====================

async def get_reminder_settings():
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM reminder_settings WHERE id = 1")
        if row:
            return {
                'evening_hour': row['evening_hour'],
                'evening_minute': row['evening_minute'],
                'late_hour': row['late_hour'],
                'late_minute': row['late_minute'],
                'report_hour': row['report_hour'],
                'report_minute': row['report_minute'],
                'evening_enabled': row['evening_enabled'],
                'late_enabled': row['late_enabled'],
                'report_enabled': row['report_enabled'],
                'month_end_enabled': row['month_end_enabled'],
                'month_end_hour': row['month_end_hour'],
                'month_end_minute': row['month_end_minute'],
            }
        return {
            'evening_hour': 18, 'evening_minute': 0,
            'late_hour': 20, 'late_minute': 0,
            'report_hour': 21, 'report_minute': 0,
            'evening_enabled': True, 'late_enabled': True, 'report_enabled': True,
            'month_end_enabled': True, 'month_end_hour': 12, 'month_end_minute': 0,
        }


async def update_reminder_settings(**kwargs):
    async with pool.acquire() as conn:
        sets = ", ".join([f"{k} = ${i+1}" for i, k in enumerate(kwargs.keys())])
        vals = list(kwargs.values())
        vals.append(1)
        await conn.execute(
            f"UPDATE reminder_settings SET {sets} WHERE id = ${len(vals)}", *vals)

# ==================== ПЕРЕСЧЁТ ЗАПИСЕЙ ====================

async def recalculate_entries_from_march(work_code: str, new_price: float) -> dict:
    """
    Пересчитывает все записи с марта 2025 для указанной работы
    Возвращает статистику: кол-во обновлённых записей и разницу сумм
    """
    async with pool.acquire() as conn:
        # Получаем все записи с 01.03.2025
        entries = await conn.fetch("""
            SELECT id, quantity, price_per_unit, total
            FROM work_log
            WHERE work_code = $1 AND work_date >= '2025-03-01' AND parent_id IS NULL
        """, work_code)
        
        if not entries:
            return {'count': 0, 'old_total': 0, 'new_total': 0, 'difference': 0}
        
        old_total = sum(e['total'] for e in entries)
        new_total = sum(e['quantity'] * new_price for e in entries)
        
        # Обновляем все записи
        await conn.execute("""
            UPDATE work_log
            SET price_per_unit = $1, total = quantity * $1
            WHERE work_code = $2 AND work_date >= '2025-03-01' AND parent_id IS NULL
        """, new_price, work_code)
        
        return {
            'count': len(entries),
            'old_total': old_total,
            'new_total': new_total,
            'difference': new_total - old_total
        }


async def get_worker_entries_by_month(worker_id: int, year: int, month: int):
    """Получает записи работника за конкретный месяц"""
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT wl.id, {WORK_NAME}, wl.quantity, wl.price_per_unit, wl.total,
                   wl.work_date::TEXT, wl.created_at::TEXT, w.name, pl.price_type
            FROM work_log wl
            JOIN price_list pl ON wl.work_code = pl.code
            JOIN workers w ON wl.worker_id = w.telegram_id
            WHERE wl.worker_id = $1
              AND EXTRACT(YEAR FROM wl.work_date) = $2
              AND EXTRACT(MONTH FROM wl.work_date) = $3
            ORDER BY wl.work_date DESC, wl.created_at DESC
        """, worker_id, year, month)
        return [tuple(row) for row in rows]
