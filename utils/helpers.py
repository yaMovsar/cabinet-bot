import logging
from aiogram import types

from .formatters import unit_of, format_qty, SIDE_JOB_TYPE


def format_salary_block(stats: dict, work_days: int = None) -> str:
    """Форматирует блок расчёта зарплаты: сдельно + оклад + премия → начислено → к выплате"""
    earned = int(stats['earned'])
    fixed = int(stats.get('fixed_salary', 0))
    bonus = int(stats.get('bonus', 0))
    advances = int(stats.get('advances', 0))
    penalties = int(stats.get('penalties', 0))
    total_accrued = earned + fixed + bonus
    to_pay = int(stats['balance'])

    days = work_days if work_days is not None else stats.get('work_days', 0)
    text = f"📅 Рабочих дней: {days}\n\n"
    text += f"💰 Сдельно: {earned:,} руб\n"
    if fixed > 0:
        text += f"🏢 Оклад: +{fixed:,} руб\n"
    if bonus > 0:
        text += f"🏆 Премия: +{bonus:,} руб\n"
    if fixed > 0 or bonus > 0:
        text += f"─────────────────\n"
        text += f"📋 Начислено: {total_accrued:,} руб\n"
    if advances > 0:
        text += f"💳 Авансы: -{advances:,} руб\n"
    if penalties > 0:
        text += f"⚠️ Штрафы: -{penalties:,} руб\n"
    text += format_carry_lines(stats)
    text += f"─────────────────\n"
    text += f"✅ К выплате: {to_pay:,} руб"
    return text


def format_carry_lines(stats: dict) -> str:
    """Строки про перенос остатка зарплаты между месяцами (пусто, если переноса нет)."""
    text = ""
    carry_in = int(round(stats.get('carry_in', 0) or 0))
    carry_out = int(round(stats.get('carry_out', 0) or 0))
    if carry_in > 0:
        text += f"↪️ Остаток с прошлого месяца: +{carry_in:,} руб\n"
    elif carry_in < 0:
        text += f"↪️ Переплата в прошлом месяце: {carry_in:,} руб\n"
    if carry_out > 0:
        text += f"↪️ Перенесено на следующий месяц: -{carry_out:,} руб\n"
    elif carry_out < 0:
        text += f"↪️ Выдано вперёд (вычтется в следующем): +{-carry_out:,} руб\n"
    return text


def format_work_summary(details) -> str:
    """Строка «Что сделал» для ведомости: сдельные работы."""
    parts = []
    for pl_name, c_emoji, c_name, qty, price, total, price_type in details:
        if price_type == SIDE_JOB_TYPE:
            parts.append(f"{pl_name}: {int(total)} руб")
            continue
        qty_str = format_qty(qty, price_type)
        parts.append(f"{pl_name}: {qty_str} {unit_of(price_type)} = {int(total)} руб")
    return "\n".join(parts) if parts else "нет записей"


async def send_long_message(target, text: str, parse_mode=None, max_len=4000):
    """Отправка длинного сообщения частями"""
    if len(text) <= max_len:
        try:
            await target.answer(text, parse_mode=parse_mode)
        except Exception:
            await target.answer(text, parse_mode=None)
        return

    parts = []
    current = ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > max_len:
            parts.append(current)
            current = line + "\n"
        else:
            current += line + "\n"
    if current:
        parts.append(current)

    for part in parts:
        if part.strip():
            try:
                await target.answer(part, parse_mode=parse_mode)
            except Exception:
                await target.answer(part, parse_mode=None)


async def safe_edit_text(message: types.Message, text: str, reply_markup=None):
    """Безопасное редактирование сообщения"""
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except Exception as e:
        if "message is not modified" not in str(e):
            logging.error(f"Edit error: {e}")