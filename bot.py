import asyncio
import logging
from datetime import datetime, date

from aiogram import Bot, Dispatcher, types
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import BOT_TOKEN, ADMIN_ID
from database import (
    init_db, close_db, get_reminder_settings, load_role_sets,
    get_workers_without_records, get_all_workers_daily_summary,
    get_inactive_workers, get_active_workers, get_monthly_total,
    rollover_recurring_expenses, get_month_cash_need
)
from handlers import setup_routers
from handlers.reminders import set_scheduler
from middlewares import RoleMiddleware
from web import start_web
from utils import MONTHS_RU, days_left_in_month, apply_roles

logging.basicConfig(level=logging.INFO)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
scheduler = AsyncIOScheduler()


# ==================== ERROR HANDLER ====================

@dp.error()
async def global_error_handler(event: types.ErrorEvent):
    if "message is not modified" in str(event.exception):
        return True
    logging.exception(f"Ошибка: {event.exception}")
    try:
        error_text = f"🚨 Ошибка бота:\n\n{type(event.exception).__name__}: {str(event.exception)[:500]}"
        await bot.send_message(ADMIN_ID, error_text)
    except Exception:
        pass


# ==================== БЭКАП ====================

async def send_backup(chat_id=None):
    """Бэкап PostgreSQL в JSON"""
    if chat_id is None:
        chat_id = ADMIN_ID
    
    import json
    import tempfile
    import os
    from aiogram.types import FSInputFile
    from database import pool
    
    try:
        async with pool.acquire() as pg:
            backup_data = {}
            
            tables = ['categories', 'workers', 'price_list', 'worker_categories', 
                      'work_log', 'advances', 'penalties', 'reminder_settings',
                      'expenses', 'bot_settings', 'salary_payments',
                      'salary_carryover', 'payroll_cash']
            
            for table in tables:
                # salary_payments создаёт сайт — без него таблицы может не быть
                if not await pg.fetchval("SELECT to_regclass($1) IS NOT NULL", table):
                    continue
                rows = await pg.fetch(f"SELECT * FROM {table}")
                backup_data[table] = [dict(row) for row in rows]
        
        # Конвертируем даты в строки
        def convert_dates(obj):
            if isinstance(obj, dict):
                return {k: convert_dates(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [convert_dates(i) for i in obj]
            elif hasattr(obj, 'isoformat'):
                return obj.isoformat()
            return obj
        
        backup_data = convert_dates(backup_data)
        
        now = datetime.now()
        filename = f"backup_{now.strftime('%Y%m%d_%H%M')}.json"
        
        with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json', encoding='utf-8') as f:
            json.dump(backup_data, f, ensure_ascii=False, indent=2)
            tmp_path = f.name
        
        stats = (
            f"💾 Бэкап PostgreSQL\n"
            f"📅 {now.strftime('%d.%m.%Y %H:%M')}\n\n"
            f"👥 Работников: {len(backup_data.get('workers', []))}\n"
            f"📝 Записей: {len(backup_data.get('work_log', []))}\n"
            f"💳 Авансов: {len(backup_data.get('advances', []))}\n"
            f"⚠️ Штрафов: {len(backup_data.get('penalties', []))}"
        )
        
        await bot.send_document(
            chat_id,
            FSInputFile(tmp_path, filename=filename),
            caption=stats
        )
        
        os.unlink(tmp_path)
        
    except Exception as e:
        logging.error(f"Backup error: {e}")
        await bot.send_message(chat_id, f"❌ Ошибка бэкапа: {e}")


async def safe_backup():
    """Безопасный wrapper для автобэкапа"""
    try:
        await send_backup(ADMIN_ID)
    except Exception as e:
        logging.exception(f"Backup failed: {e}")


# ==================== НАПОМИНАНИЯ ====================

async def send_evening_reminder():
    settings = await get_reminder_settings()
    if not settings['evening_enabled']:
        return
    for tid, name in await get_workers_without_records():
        try:
            await bot.send_message(tid, "🔔 Запишите работу за сегодня!")
        except Exception as e:
            logging.error(f"Reminder {name}: {e}")


async def send_late_reminder():
    settings = await get_reminder_settings()
    if not settings['late_enabled']:
        return
    for tid, name in await get_workers_without_records():
        try:
            await bot.send_message(tid, "⚠️ Вы не записали работу! Нужно для зарплаты.")
        except Exception as e:
            logging.error(f"Late {name}: {e}")


async def rollover_expenses():
    """1-го числа переносим постоянные расходы (аренда, свет) в новый месяц"""
    created = await rollover_recurring_expenses()
    if not created:
        return
    try:
        await bot.send_message(
            ADMIN_ID,
            f"🧾 Новый месяц: перенёс постоянные расходы ({created} шт.)\n\n"
            f"Суммы взяты из прошлого месяца — проверьте и поправьте, "
            f"если аренда или свет изменились: «💰 Деньги» → «🧾 Расходы»."
        )
    except Exception as e:
        logging.error(f"Rollover notify: {e}")


async def safe_rollover_expenses():
    try:
        await rollover_expenses()
    except Exception as e:
        logging.exception(f"Rollover expenses failed: {e}")


async def send_month_end_reminder():
    """
    Последние 3 дня месяца: напоминаем внести все записи.
    С 1-го числа записи за прошлый месяц уже не добавить.
    """
    settings = await get_reminder_settings()
    if not settings.get('month_end_enabled', True):
        return

    days_left = days_left_in_month()
    if days_left > 2:
        return

    today = date.today()
    month_name = MONTHS_RU[today.month].lower()
    if days_left == 0:
        deadline = f"⏳ СЕГОДНЯ последний день ({month_name})!"
    elif days_left == 1:
        deadline = f"⏳ До конца месяца остался 1 день ({month_name})."
    else:
        deadline = f"⏳ До конца месяца осталось {days_left} дня ({month_name})."

    sent = 0
    failed = 0
    for tid, name in await get_active_workers():
        try:
            rows = await get_monthly_total(tid)
            earned = f"{int(sum(r[3] for r in rows)):,}".replace(",", " ")
            text = (
                f"{deadline}\n\n"
                f"📝 Внесите ВСЕ свои записи за {month_name}!\n\n"
                f"💰 Сейчас у вас записано: {earned} руб\n\n"
                f"⚠️ С 1-го числа записи за {month_name} добавить будет НЕЛЬЗЯ — "
                f"месяц закрывается, зарплата считается по тому, что записано."
            )
            await bot.send_message(tid, text)
            sent += 1
        except Exception as e:
            failed += 1
            logging.error(f"Month-end reminder {name}: {e}")

    try:
        need = await get_month_cash_need()
        money = lambda v: f"{int(v):,}".replace(",", " ")
        await bot.send_message(
            ADMIN_ID,
            f"📢 Напоминание о закрытии месяца отправлено\n"
            f"✅ Доставлено: {sent}\n"
            f"❌ Не доставлено: {failed}\n"
            f"📅 Дней до конца месяца: {days_left}\n\n"
            f"💰 Сколько готовить денег:\n"
            f"👷 Зарплата: {money(need['salary'])} ₽\n"
            f"🧾 Расходы цеха: {money(need['expenses'])} ₽\n"
            f"📦 ВСЕГО: {money(need['total'])} ₽"
        )
    except Exception as e:
        logging.error(f"Month-end admin summary: {e}")


async def send_admin_report():
    settings = await get_reminder_settings()
    if not settings['report_enabled']:
        return
    summary = await get_all_workers_daily_summary()
    text = f"📊 Итоги {date.today().strftime('%d.%m.%Y')}:\n\n"
    total = 0
    for tid, name, dt in summary:
        icon = '✅' if dt > 0 else '❌'
        text += f"{icon} {name}: {int(dt)} руб\n"
        total += dt
    text += f"\n💰 Итого: {int(total)} руб"
    try:
        await bot.send_message(ADMIN_ID, text)
    except Exception as e:
        logging.error(f"Admin report: {e}")


# ==================== НЕАКТИВНЫЕ РАБОТНИКИ ====================

async def check_inactive_workers():
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    inactive = await get_inactive_workers(days=14)
    for wid, name, last_date, days_inactive in inactive:
        if wid == ADMIN_ID:
            continue
        last_str = last_date.strftime('%d.%m.%Y') if last_date else "никогда"
        text = (
            f"⚠️ Работник не активен!\n\n"
            f"👤 {name}\n"
            f"📅 Последняя запись: {last_str}\n"
            f"🕐 Дней без работы: {days_inactive}"
        )
        buttons = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Всё нормально, работает", callback_data=f"inactive_ok:{wid}")],
            [InlineKeyboardButton(text="🗑 Уволить (удалить)", callback_data=f"inactive_fire:{wid}")]
        ])
        try:
            await bot.send_message(ADMIN_ID, text, reply_markup=buttons)
        except Exception as e:
            logging.error(f"Inactive notify {name}: {e}")


async def safe_check_inactive():
    try:
        await check_inactive_workers()
    except Exception as e:
        logging.exception(f"Inactive check failed: {e}")


# Safe wrappers
async def safe_evening_reminder():
    try:
        await send_evening_reminder()
    except Exception as e:
        logging.exception(f"Evening reminder failed: {e}")


async def safe_late_reminder():
    try:
        await send_late_reminder()
    except Exception as e:
        logging.exception(f"Late reminder failed: {e}")


async def safe_admin_report():
    try:
        await send_admin_report()
    except Exception as e:
        logging.exception(f"Admin report failed: {e}")


async def safe_month_end_reminder():
    try:
        await send_month_end_reminder()
    except Exception as e:
        logging.exception(f"Month-end reminder failed: {e}")


async def reschedule_reminders():
    settings = await get_reminder_settings()
    for job_id in ['evening_reminder', 'late_reminder', 'admin_report', 'month_end_reminder']:
        try:
            scheduler.remove_job(job_id)
        except Exception:
            pass
    if settings['evening_enabled']:
        scheduler.add_job(safe_evening_reminder, "cron",
            hour=settings['evening_hour'], minute=settings['evening_minute'],
            id='evening_reminder', replace_existing=True)
    if settings['late_enabled']:
        scheduler.add_job(safe_late_reminder, "cron",
            hour=settings['late_hour'], minute=settings['late_minute'],
            id='late_reminder', replace_existing=True)
    if settings['report_enabled']:
        scheduler.add_job(safe_admin_report, "cron",
            hour=settings['report_hour'], minute=settings['report_minute'],
            id='admin_report', replace_existing=True)
    if settings.get('month_end_enabled', True):
        scheduler.add_job(safe_month_end_reminder, "cron",
            hour=settings['month_end_hour'], minute=settings['month_end_minute'],
            id='month_end_reminder', replace_existing=True)


# ==================== ЗАПУСК ====================

async def main():
    # Инициализация БД (PostgreSQL)
    await init_db()

    # Роли участников — в кеш, чтобы фильтры отвечали без запросов к базе
    admins, managers = await load_role_sets()
    apply_roles(admins, managers)
    logging.info(f"Роли загружены: админов {len(admins)}, управляющих {len(managers)}")
    
    # Подключение middleware
    dp.message.middleware(RoleMiddleware())
    dp.callback_query.middleware(RoleMiddleware())
    
    # Подключение роутеров
    main_router = setup_routers()
    dp.include_router(main_router)
    
    # Передаём scheduler в reminders
    set_scheduler(scheduler)
    
    # Настройка планировщика
    settings = await get_reminder_settings()
    if settings['evening_enabled']:
        scheduler.add_job(safe_evening_reminder, "cron",
            hour=settings['evening_hour'], minute=settings['evening_minute'],
            id='evening_reminder')
    if settings['late_enabled']:
        scheduler.add_job(safe_late_reminder, "cron",
            hour=settings['late_hour'], minute=settings['late_minute'],
            id='late_reminder')
    if settings['report_enabled']:
        scheduler.add_job(safe_admin_report, "cron",
            hour=settings['report_hour'], minute=settings['report_minute'],
            id='admin_report')
    if settings.get('month_end_enabled', True):
        scheduler.add_job(safe_month_end_reminder, "cron",
            hour=settings['month_end_hour'], minute=settings['month_end_minute'],
            id='month_end_reminder')
    
    # Бэкап каждые 5 часов
    scheduler.add_job(safe_backup, "interval", hours=5, id='auto_backup_interval')

    # Бэкап в 23:00 (перед сном)
    scheduler.add_job(safe_backup, "cron", hour=23, minute=0, id='auto_backup_night')

    # Проверка неактивных работников — каждый день в 12:00
    scheduler.add_job(safe_check_inactive, "cron", hour=12, minute=0, id='inactive_check')

    # Перенос постоянных расходов — 1-го числа в 00:30
    scheduler.add_job(safe_rollover_expenses, "cron", day=1, hour=0, minute=30,
                      id='expenses_rollover')

    # Догоняем перенос, если 1-е число бот проспал (был выключен)
    await safe_rollover_expenses()
    
    scheduler.start()
    
    logging.info("Бот запущен с PostgreSQL!")

    # Сайт админ-панели — в том же процессе, на том же пуле соединений
    web_runner = None
    try:
        web_runner = await start_web(bot)
    except Exception as e:
        logging.exception(f"Сайт админ-панели не запустился: {e}")

    try:
        await dp.start_polling(bot)
    finally:
        if web_runner:
            await web_runner.cleanup()
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())