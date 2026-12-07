from datetime import date
import logging

from aiogram import Router, types, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import ADMIN_ID, BOT_TOKEN
from utils.roles import is_staff, is_admin
from database import (
    get_price_list_for_worker, get_worker_categories,
    add_work, get_daily_total, get_monthly_total,
    get_monthly_by_days, get_price_list,
    get_worker_entries_by_custom_date, get_entry_by_id,
    delete_entry_by_id, update_entry_quantity,
    get_worker_full_stats, get_worker_advances, get_worker_penalties,
    get_worker_entries_by_month
)
from states import WorkEntry, ViewEntries, WorkerDeleteEntry, WorkerEditEntry
from keyboards import make_date_picker, make_work_buttons
from utils import (
    format_date, format_date_short, parse_user_date, send_long_message, MONTHS_RU,
    format_salary_block, format_carry_lines, unit_of, format_qty, format_qty_unit,
    SIDE_JOB_TYPE, is_month_open, MONTH_CLOSED_TEXT,
)
from keyboards import get_main_keyboard

router = Router()
bot = Bot(token=BOT_TOKEN)


# ==================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ====================

def to_date_str(value) -> str:
    """Всегда возвращает строку формата YYYY-MM-DD"""
    if value is None:
        return date.today().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value[:10]
    return date.today().isoformat()


def is_today(date_value) -> bool:
    """Проверяет является ли дата сегодняшней"""
    return to_date_str(date_value) == date.today().isoformat()


def can_edit_entry(created_at_str, user_id, work_date=None) -> bool:
    if is_staff(user_id):
        return True
    if work_date is not None and not is_month_open(work_date):
        return False
    if not created_at_str:
        return True
    try:
        from datetime import datetime
        created = datetime.fromisoformat(created_at_str[:10]).date()
        return (date.today() - created).days <= 7
    except Exception:
        return True


async def _session_lost(message: types.Message, state: FSMContext) -> None:
    """Данные шага потеряны — просим начать запись заново"""
    logging.warning(f"FSM данные потеряны, user={message.from_user.id}")
    await state.clear()
    await message.answer(
        "⚠️ Сессия сброшена (бот перезапускался).\n\n"
        "Нажмите «📝 Записать работу» и начните заново.",
        reply_markup=get_main_keyboard(message.from_user.id)
    )


async def _restart_date_step(callback: types.CallbackQuery, state: FSMContext) -> None:
    """Сессия слетела (рестарт бота или нажата старая кнопка) — начинаем с выбора даты"""
    logging.warning(f"work_date потерян в FSM, user={callback.from_user.id}, data={callback.data}")
    await state.clear()
    try:
        await callback.message.edit_text(
            "⚠️ Сессия сброшена (бот перезапускался).\n\n"
            "📅 За какой день записать работу?",
            reply_markup=_date_picker(callback.from_user.id)
        )
    except Exception:
        await callback.message.answer(
            "⚠️ Сессия сброшена (бот перезапускался).\n\n"
            "📅 За какой день записать работу?",
            reply_markup=_date_picker(callback.from_user.id)
        )
    await state.set_state(WorkEntry.choosing_date)
    await callback.answer()


def _date_picker(user_id: int):
    """Выбор даты записи: админ может писать и в закрытый месяц"""
    return make_date_picker("wdate", "cancel", allow_past_month=is_admin(user_id))


def _is_auto(entry) -> bool:
    """Запись-доля управляющего: создана автоматически с записи работника"""
    return bool(entry) and len(entry) > 11 and entry[11] is not None


AUTO_ENTRY_TEXT = ("🔗 Начислено автоматически с работы бригады.\n"
                   "Меняется и удаляется вместе с записью работника.")


def _no_edit_reason(entry) -> str:
    if not entry:
        return "❌ Запись не найдена"
    if _is_auto(entry):
        return "🔗 Эта запись начислена автоматически — меняется вместе с записью работника"
    if not is_month_open(entry[5]):
        return "🔒 Месяц закрыт — изменить запись нельзя"
    return "🔒 Запись старше 7 дней — изменение недоступно"


# ==================== ЗАПИСАТЬ РАБОТУ ====================

@router.message(F.text == "📝 Записать работу")
async def start_work_entry(message: types.Message, state: FSMContext):
    await state.clear()
    items = await get_price_list_for_worker(message.from_user.id)
    if not items:
        await message.answer("⚠️ Вам не назначены категории.")
        return
    await message.answer(
        "📅 За какой день записать работу?",
        reply_markup=_date_picker(message.from_user.id)
    )
    await state.set_state(WorkEntry.choosing_date)


@router.callback_query(F.data.startswith("wdate:"), WorkEntry.choosing_date)
async def work_date_chosen(callback: types.CallbackQuery, state: FSMContext):
    value = callback.data.split(":", 1)[1]
    if value == "custom":
        await callback.message.edit_text(
            "📅 Введите дату в формате ДД.ММ.ГГГГ\n\nНапример: 25.05.2025"
        )
        await state.set_state(WorkEntry.entering_custom_date)
        await callback.answer()
        return
    if not is_month_open(value) and not is_admin(callback.from_user.id):
        await callback.answer("🔒 Прошлый месяц закрыт", show_alert=True)
        await callback.message.edit_text(
            MONTH_CLOSED_TEXT + "\n\n📅 За какой день записать работу?",
            reply_markup=_date_picker(callback.from_user.id)
        )
        return
    await state.update_data(work_date=value)
    await show_category_or_work(callback, state, value)
    await callback.answer()


@router.message(WorkEntry.entering_custom_date)
async def custom_date_entered(message: types.Message, state: FSMContext):
    chosen = parse_user_date(message.text)
    if not chosen:
        await message.answer("❌ Неверный формат!\nВведите дату как ДД.ММ.ГГГГ\nНапример: 25.05.2025")
        return
    if chosen > date.today():
        await message.answer("❌ Нельзя записать на будущую дату!")
        return
    if not is_month_open(chosen) and not is_admin(message.from_user.id):
        await message.answer(MONTH_CLOSED_TEXT)
        return

    chosen_date = chosen.isoformat()
    await state.update_data(work_date=chosen_date)

    items = await get_price_list_for_worker(message.from_user.id)
    worker_cats = await get_worker_categories(message.from_user.id)

    if len(worker_cats) == 1:
        cat_code = worker_cats[0][0]
        cat_items = [i for i in items if i[3] == cat_code]
        buttons = make_work_buttons(cat_items)
        buttons.append([InlineKeyboardButton(text="🔙 К датам", callback_data="wdate_back")])
        buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")])
        await message.answer(
            f"📅 Дата: {format_date(chosen_date)}\n"
            f"📁 {worker_cats[0][2]} {worker_cats[0][1]}\n\nВыберите работу:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        await state.set_state(WorkEntry.choosing_work)
    else:
        buttons = []
        for cat_code, cat_name, cat_emoji in worker_cats:
            count = len([i for i in items if i[3] == cat_code])
            buttons.append([InlineKeyboardButton(
                text=f"{cat_emoji} {cat_name} ({count})",
                callback_data=f"wcat:{cat_code}"
            )])
        buttons.append([InlineKeyboardButton(text="🔙 К датам", callback_data="wdate_back")])
        buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")])
        await message.answer(
            f"📅 Дата: {format_date(chosen_date)}\n\n📂 Выберите категорию работ:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        await state.set_state(WorkEntry.choosing_category)


async def show_category_or_work(callback, state, chosen_date):
    items = await get_price_list_for_worker(callback.from_user.id)
    worker_cats = await get_worker_categories(callback.from_user.id)

    if len(worker_cats) == 1:
        cat_code = worker_cats[0][0]
        cat_items = [i for i in items if i[3] == cat_code]
        buttons = make_work_buttons(cat_items)
        buttons.append([InlineKeyboardButton(text="🔙 К датам", callback_data="wdate_back")])
        buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")])
        await callback.message.edit_text(
            f"📅 Дата: {format_date(chosen_date)}\n"
            f"📁 {worker_cats[0][2]} {worker_cats[0][1]}\n\nВыберите работу:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        await state.set_state(WorkEntry.choosing_work)
    else:
        buttons = []
        for cat_code, cat_name, cat_emoji in worker_cats:
            count = len([i for i in items if i[3] == cat_code])
            buttons.append([InlineKeyboardButton(
                text=f"{cat_emoji} {cat_name} ({count})",
                callback_data=f"wcat:{cat_code}"
            )])
        buttons.append([InlineKeyboardButton(text="🔙 К датам", callback_data="wdate_back")])
        buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")])
        await callback.message.edit_text(
            f"📅 Дата: {format_date(chosen_date)}\n\n📂 Выберите категорию работ:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        await state.set_state(WorkEntry.choosing_category)


@router.callback_query(F.data == "wdate_back")
async def work_back_to_dates(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "📅 За какой день записать работу?",
        reply_markup=_date_picker(callback.from_user.id)
    )
    await state.set_state(WorkEntry.choosing_date)
    await callback.answer()


@router.callback_query(F.data.startswith("wcat:"), WorkEntry.choosing_category)
async def work_category_chosen(callback: types.CallbackQuery, state: FSMContext):
    cat_code = callback.data.split(":")[1]
    items = await get_price_list_for_worker(callback.from_user.id)
    cat_items = [i for i in items if i[3] == cat_code]
    if not cat_items:
        await callback.answer("Нет работ в категории", show_alert=True)
        return
    cats = await get_worker_categories(callback.from_user.id)
    cat_info = next(((n, e) for c, n, e in cats if c == cat_code), ("", "📦"))
    data = await state.get_data()
    if not data.get("work_date"):
        await _restart_date_step(callback, state)
        return
    buttons = make_work_buttons(cat_items)
    buttons.append([InlineKeyboardButton(text="🔙 К категориям", callback_data="wcat_back")])
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")])
    await callback.message.edit_text(
        f"📅 Дата: {format_date(data['work_date'])}\n"
        f"{cat_info[1]} {cat_info[0]}\n\nВыберите работу:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await state.set_state(WorkEntry.choosing_work)
    await callback.answer()


@router.callback_query(F.data == "wcat_back", WorkEntry.choosing_work)
async def work_back_to_categories(callback: types.CallbackQuery, state: FSMContext):
    items = await get_price_list_for_worker(callback.from_user.id)
    worker_cats = await get_worker_categories(callback.from_user.id)
    data = await state.get_data()
    if not data.get("work_date"):
        await _restart_date_step(callback, state)
        return
    buttons = []
    for cat_code, cat_name, cat_emoji in worker_cats:
        count = len([i for i in items if i[3] == cat_code])
        buttons.append([InlineKeyboardButton(
            text=f"{cat_emoji} {cat_name} ({count})",
            callback_data=f"wcat:{cat_code}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 К датам", callback_data="wdate_back")])
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")])
    await callback.message.edit_text(
        f"📅 Дата: {format_date(data['work_date'])}\n\n📂 Выберите категорию работ:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await state.set_state(WorkEntry.choosing_category)
    await callback.answer()


@router.callback_query(F.data.startswith("work:"), WorkEntry.choosing_work)
async def work_chosen(callback: types.CallbackQuery, state: FSMContext):
    code = callback.data.split(":")[1]
    items = await get_price_list_for_worker(callback.from_user.id)
    info = next(((c, n, p, cat, pt) for c, n, p, cat, pt in items if c == code), None)
    if not info:
        await callback.answer("Не найдено", show_alert=True)
        return

    data = await state.get_data()
    if not data.get("work_date"):
        await _restart_date_step(callback, state)
        return

    price_type = info[4]
    await state.update_data(work_info={
        "code": info[0],
        "name": info[1],
        "price": info[2],
        "price_type": price_type
    })

    if price_type == SIDE_JOB_TYPE:
        prompt = f"📅 Дата: {format_date(data['work_date'])}\n" \
                 f"💵 {info[1]}\n\nВведите сумму в рублях:"
    elif price_type == 'square':
        prompt = f"📅 Дата: {format_date(data['work_date'])}\n" \
                 f"{info[1]} ({int(info[2])} руб/м²)\n\nВведите площадь (м²):"
    else:
        prompt = f"📅 Дата: {format_date(data['work_date'])}\n" \
                 f"{info[1]} ({int(info[2])} руб/шт)\n\nВведите количество:"

    await callback.message.edit_text(prompt)
    await state.set_state(WorkEntry.entering_quantity)
    await callback.answer()


@router.message(WorkEntry.entering_quantity)
async def quantity_entered(message: types.Message, state: FSMContext):
    data = await state.get_data()
    info = data.get("work_info")
    if not info or not data.get("work_date"):
        await _session_lost(message, state)
        return
    price_type = info.get("price_type", "unit")

    try:
        if price_type == 'square':
            qty = float(message.text.replace(',', '.'))
        elif price_type == SIDE_JOB_TYPE:
            qty = round(float(message.text.replace(',', '.').replace(' ', '')))
        else:
            qty = int(message.text)

        if qty <= 0:
            raise ValueError
    except ValueError:
        if price_type == 'square':
            await message.answer("❌ Введите положительное число!\nПример: 12.5")
        elif price_type == SIDE_JOB_TYPE:
            await message.answer("❌ Введите сумму числом!\nПример: 5000")
        else:
            await message.answer("❌ Введите положительное целое число!")
        return

    if price_type == SIDE_JOB_TYPE:
        await state.update_data(quantity=qty)
        await message.answer(
            f"💵 Сумма: {format_qty_unit(qty, price_type)}\n\n"
            f"✏️ Опишите коротко, что за шабашка (например: «сборка шкафа на выезде»):"
        )
        await state.set_state(WorkEntry.entering_comment)
        return

    total = qty * info["price"]

    if total > 10000:
        await state.update_data(quantity=qty)
        buttons = [
            [InlineKeyboardButton(text="✅ Да, записать!", callback_data="confirm_large:yes")],
            [InlineKeyboardButton(text="✏️ Изменить количество", callback_data="confirm_large:edit")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="confirm_large:cancel")]
        ]

        unit_label = unit_of(price_type)
        qty_display = format_qty(qty, price_type)

        await message.answer(
            f"⚠️ Внимание! Большая сумма!\n\n"
            f"📅 Дата: {format_date(data.get('work_date', date.today().isoformat()))}\n"
            f"📦 {info['name']} x {qty_display} {unit_label} = {int(total)} руб\n\nВсё верно?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        await state.set_state(WorkEntry.confirming_large)
        return

    await save_work_entry(message, state, qty)


@router.message(WorkEntry.entering_comment)
async def side_job_comment_entered(message: types.Message, state: FSMContext):
    comment = message.text.strip()
    if len(comment) < 3:
        await message.answer("❌ Напишите пару слов о шабашке (минимум 3 символа).")
        return
    comment = comment[:200]

    data = await state.get_data()
    qty = data.get("quantity")
    if qty is None or not data.get("work_info"):
        await _session_lost(message, state)
        return
    await state.update_data(comment=comment)

    if qty > 10000:
        buttons = [
            [InlineKeyboardButton(text="✅ Да, записать!", callback_data="confirm_large:yes")],
            [InlineKeyboardButton(text="✏️ Изменить сумму", callback_data="confirm_large:edit")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="confirm_large:cancel")]
        ]
        await message.answer(
            f"⚠️ Внимание! Большая сумма!\n\n"
            f"📅 Дата: {format_date(data.get('work_date', date.today().isoformat()))}\n"
            f"💵 {data['work_info']['name']}: {format_qty_unit(qty, SIDE_JOB_TYPE)}\n"
            f"📝 {comment}\n\nВсё верно?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        await state.set_state(WorkEntry.confirming_large)
        return

    await save_work_entry(message, state, qty)


@router.callback_query(F.data.startswith("confirm_large:"), WorkEntry.confirming_large)
async def confirm_large_entry(callback: types.CallbackQuery, state: FSMContext):
    action = callback.data.split(":")[1]
    if action == "yes":
        data = await state.get_data()
        qty = data.get("quantity")
        if qty is None or not data.get("work_info"):
            await _restart_date_step(callback, state)
            return
        await callback.message.delete()
        await save_work_entry(callback.message, state, qty, user=callback.from_user)
    elif action == "edit":
        data = await state.get_data()
        info = data.get("work_info")
        if not info:
            await _restart_date_step(callback, state)
            return
        price_type = info.get("price_type", "unit")

        if price_type == SIDE_JOB_TYPE:
            await callback.message.edit_text("Введите правильную сумму (₽):")
        elif price_type == 'square':
            await callback.message.edit_text("Введите правильную площадь (м²):")
        else:
            await callback.message.edit_text("Введите правильное количество:")
        await state.set_state(WorkEntry.entering_quantity)
    elif action == "cancel":
        await callback.message.edit_text("❌ Отменено.")
        await state.clear()
    await callback.answer()


async def save_work_entry(message, state, qty, user=None):
    if user is None:
        user = message.from_user

    data = await state.get_data()
    info = data.get("work_info")
    if not info:
        await _session_lost(message, state)
        return
    work_date = to_date_str(data.get("work_date", date.today().isoformat()))
    price_type = info.get("price_type", "unit")
    comment = data.get("comment", "") if price_type == SIDE_JOB_TYPE else ""

    total = await add_work(user.id, info["code"], qty, info["price"], work_date, comment)
    daily = await get_daily_total(user.id, work_date)
    day_total = sum(r[3] for r in daily)

    buttons = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Записать ещё", callback_data="write_more")],
        [InlineKeyboardButton(text="🏠 В меню", callback_data="back_to_menu")],
    ])

    if price_type == SIDE_JOB_TYPE:
        work_line = f"💵 {info['name']}: {int(total)} руб\n📝 {comment}"
    else:
        work_line = (f"📦 {info['name']} x {format_qty(qty, price_type)} "
                     f"{unit_of(price_type)} = {int(total)} руб")

    await message.answer(
        f"✅ Записано!\n\n"
        f"📅 Дата: {format_date(work_date)}\n"
        f"{work_line}\n"
        f"💰 За этот день: {int(day_total)} руб",
        reply_markup=buttons
    )

    if user.id != ADMIN_ID:
        notify_text = (
            f"📬 Новая запись!\n\n"
            f"👤 {user.full_name}\n"
            f"📅 {format_date(work_date)}\n"
            f"{work_line}\n"
            f"💰 За этот день: {int(day_total)} руб"
        )
        try:
            await bot.send_message(ADMIN_ID, notify_text)
        except Exception as e:
            logging.error(f"Notify admin: {e}")

    await state.clear()


@router.callback_query(F.data == "write_more")
async def write_more(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    items = await get_price_list_for_worker(callback.from_user.id)
    if not items:
        await callback.answer("⚠️ Вам не назначены категории.", show_alert=True)
        return
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        "📅 За какой день записать работу?",
        reply_markup=_date_picker(callback.from_user.id)
    )
    await state.set_state(WorkEntry.choosing_date)
    await callback.answer()


@router.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        "🏠 Главное меню",
        reply_markup=get_main_keyboard(callback.from_user.id)
    )
    await callback.answer()


# ==================== МОИ ЗАПИСИ ====================

@router.message(F.text == "📁 Мои записи")
async def my_entries_start(message: types.Message, state: FSMContext):
    """Выбор месяца для просмотра записей"""
    await state.clear()
    
    today = date.today()
    current_year = today.year
    current_month = today.month
    
    if current_month == 1:
        prev_month = 12
        prev_year = current_year - 1
    else:
        prev_month = current_month - 1
        prev_year = current_year
    
    buttons = [
        [InlineKeyboardButton(
            text=f"📅 {MONTHS_RU[current_month]} {current_year}",
            callback_data=f"entries_month:{current_year}:{current_month}"
        )],
        [InlineKeyboardButton(
            text=f"📅 {MONTHS_RU[prev_month]} {prev_year}",
            callback_data=f"entries_month:{prev_year}:{prev_month}"
        )],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="entries_cancel")]
    ]
    
    await message.answer(
        "📁 <b>Мои записи</b>\n\nВыберите месяц:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await state.set_state(ViewEntries.choosing_month)




@router.callback_query(F.data.startswith("view_entry:"), ViewEntries.viewing)
async def view_entry_details(callback: types.CallbackQuery, state: FSMContext):
    """Показывает детали записи с возможностью редактирования/удаления"""
    entry_id = int(callback.data.split(":")[1])
    entry = await get_entry_by_id(entry_id)
    
    if not entry:
        await callback.answer("❌ Запись не найдена", show_alert=True)
        return
    
    await state.update_data(entry_id=entry_id)
    
    price_type = entry[8] if len(entry) > 8 else "unit"
    unit = unit_of(price_type)
    created_at = entry[9] if len(entry) > 9 else None
    comment = entry[10] if len(entry) > 10 else ""
    auto = _is_auto(entry)
    editable = not auto and can_edit_entry(created_at, callback.from_user.id, entry[5])

    text = f"📦 <b>{entry[1]}</b>\n\n"
    text += f"📅 Дата: {format_date(entry[5])}\n"
    if price_type == SIDE_JOB_TYPE:
        if comment:
            text += f"📝 {comment}\n"
        text += f"💰 Сумма: {int(entry[4])} ₽"
    else:
        text += f"🔢 Количество: {format_qty(entry[2], price_type)} {unit}\n"
        text += f"💵 Расценка: {int(entry[3])} ₽/{unit}\n"
        text += f"💰 Сумма: {int(entry[4])} ₽"

    if auto:
        if comment:
            text += f"\n👤 {comment}"
        text += f"\n\n{AUTO_ENTRY_TEXT}"
    elif not editable:
        if not is_month_open(entry[5]):
            text += "\n\n🔒 Месяц закрыт — изменить запись нельзя"
        else:
            text += "\n\n🔒 Запись старше 7 дней — редактирование недоступно"

    buttons = []
    if editable:
        edit_label = "✏️ Изменить сумму" if price_type == SIDE_JOB_TYPE else "✏️ Изменить кол-во"
        buttons.append([InlineKeyboardButton(text=edit_label, callback_data="entry_edit")])
        buttons.append([InlineKeyboardButton(text="🗑 Удалить", callback_data="entry_delete")])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="entry_back")])
    
    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "entry_edit", ViewEntries.viewing)
async def entry_edit_start(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    entry = await get_entry_by_id(data["entry_id"])
    if not entry or _is_auto(entry) or not can_edit_entry(entry[9] if len(entry) > 9 else None,
                                       callback.from_user.id, entry[5] if entry else None):
        await callback.answer(_no_edit_reason(entry), show_alert=True)
        return
    price_type = entry[8] if len(entry) > 8 else "unit"
    if price_type == SIDE_JOB_TYPE:
        await callback.message.edit_text("✏️ Введите новую сумму (₽):")
    else:
        await callback.message.edit_text("✏️ Введите новое количество:")
    await state.set_state(WorkerEditEntry.entering_new_quantity)
    await callback.answer()


@router.callback_query(F.data == "entry_delete", ViewEntries.viewing)
async def entry_delete_confirm(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    entry = await get_entry_by_id(data["entry_id"])
    if not entry or _is_auto(entry) or not can_edit_entry(entry[9] if len(entry) > 9 else None,
                                       callback.from_user.id, entry[5] if entry else None):
        await callback.answer(_no_edit_reason(entry), show_alert=True)
        return
    
    buttons = [
        [InlineKeyboardButton(text="✅ Да, удалить", callback_data="entry_delete_yes")],
        [InlineKeyboardButton(text="❌ Нет", callback_data="entry_delete_no")]
    ]
    
    await callback.message.edit_text(
        f"⚠️ Удалить запись?\n\n📦 {entry[1]} × {int(entry[2])} = {int(entry[4])} ₽",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await state.set_state(WorkerDeleteEntry.confirming)
    await callback.answer()


@router.callback_query(F.data == "entry_delete_yes", WorkerDeleteEntry.confirming)
async def entry_delete_execute(callback: types.CallbackQuery, state: FSMContext):
    """Выполняет удаление"""
    data = await state.get_data()
    deleted = await delete_entry_by_id(data["entry_id"])
    
    if deleted:
        await callback.message.edit_text(
            f"✅ Удалено: {deleted[1]} × {int(deleted[2])} = {int(deleted[3])} ₽"
        )
    else:
        await callback.message.edit_text("❌ Запись не найдена")
    
    await state.clear()
    await callback.answer()


@router.callback_query(F.data == "entry_delete_no", WorkerDeleteEntry.confirming)
async def entry_delete_cancel(callback: types.CallbackQuery, state: FSMContext):
    """Отмена удаления"""
    await callback.message.edit_text("❌ Отменено")
    await state.clear()
    await callback.answer()


@router.message(WorkerEditEntry.entering_new_quantity)
async def entry_edit_quantity(message: types.Message, state: FSMContext):
    """Обработка нового количества"""
    try:
        new_qty = float(message.text.replace(",", "."))
        if new_qty <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите положительное число!")
        return
    
    data = await state.get_data()
    entry = await get_entry_by_id(data["entry_id"])
    
    if not entry:
        await message.answer("❌ Запись не найдена")
        await state.clear()
        return
    
    if _is_auto(entry) or not can_edit_entry(entry[9] if len(entry) > 9 else None,
                                             message.from_user.id, entry[5]):
        await message.answer(_no_edit_reason(entry))
        await state.clear()
        return

    price_type = entry[8] if len(entry) > 8 else "unit"
    if price_type == SIDE_JOB_TYPE:
        new_qty = round(new_qty)

    old_qty = entry[2]
    old_total = entry[4]
    new_total = new_qty * entry[3]

    await update_entry_quantity(data["entry_id"], new_qty)

    if price_type == SIDE_JOB_TYPE:
        await message.answer(
            f"✅ Изменено!\n\n"
            f"💵 {entry[1]}\n"
            f"Было: {int(old_total)} ₽\n"
            f"Стало: {int(new_total)} ₽"
        )
    else:
        unit = unit_of(price_type)
        await message.answer(
            f"✅ Изменено!\n\n"
            f"📦 {entry[1]}\n"
            f"Было: {format_qty(old_qty, price_type)} {unit} = {int(old_total)} ₽\n"
            f"Стало: {format_qty(new_qty, price_type)} {unit} = {int(new_total)} ₽"
        )
    await state.clear()


async def _render_month_entries(callback: types.CallbackQuery, state: FSMContext,
                                 year: int, month: int):
    """Общая функция отображения записей за месяц"""
    worker_id = callback.from_user.id
    entries = await get_worker_entries_by_month(worker_id, year, month)

    if not entries:
        await callback.message.edit_text(
            f"📭 У вас нет записей за {MONTHS_RU[month]} {year}"
        )
        await state.clear()
        await callback.answer()
        return

    await state.update_data(year=year, month=month)

    text = f"📁 <b>Записи за {MONTHS_RU[month]} {year}</b>\n\n"
    buttons = []
    current_date = ""
    total_month = 0

    for eid, name, qty, price, total, wdate, created, worker_name, price_type in entries:
        if wdate != current_date:
            text += f"\n📅 <b>{format_date(wdate)}</b>:\n"
            current_date = wdate

        if price_type == SIDE_JOB_TYPE:
            text += f"   • 💵 {name} = {int(total)} ₽\n"
            btn_text = f"💵 {name} {int(total)}₽ ({format_date(wdate)})"
        else:
            qty_display = f"{format_qty(qty, price_type)} {unit_of(price_type)}"
            text += f"   • {name} × {qty_display} = {int(total)} ₽\n"
            btn_text = f"📝 {name} ×{qty_display} ({format_date(wdate)})"
        total_month += total

        buttons.append([InlineKeyboardButton(
            text=btn_text,
            callback_data=f"view_entry:{eid}"
        )])

    text += f"\n💰 <b>Итого: {int(total_month):,} ₽</b>"
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="entries_back")])

    if len(text) > 4000:
        text = text[:4000] + "..."

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons[:20]),
        parse_mode="HTML"
    )
    await state.set_state(ViewEntries.viewing)
    await callback.answer()


@router.callback_query(F.data.startswith("entries_month:"), ViewEntries.choosing_month)
async def my_entries_month_chosen(callback: types.CallbackQuery, state: FSMContext):
    """Показывает записи за выбранный месяц"""
    parts = callback.data.split(":")
    year = int(parts[1])
    month = int(parts[2])
    await _render_month_entries(callback, state, year, month)


@router.callback_query(F.data == "entry_back", ViewEntries.viewing)
async def entry_back_to_list(callback: types.CallbackQuery, state: FSMContext):
    """Возврат к списку записей"""
    data = await state.get_data()
    year = data.get("year", date.today().year)
    month = data.get("month", date.today().month)
    await _render_month_entries(callback, state, year, month)


@router.callback_query(F.data == "entries_back")
async def entries_back_to_months(callback: types.CallbackQuery, state: FSMContext):
    """Возврат к выбору месяца"""
    today = date.today()
    current_year = today.year
    current_month = today.month
    
    if current_month == 1:
        prev_month = 12
        prev_year = current_year - 1
    else:
        prev_month = current_month - 1
        prev_year = current_year
    
    buttons = [
        [InlineKeyboardButton(
            text=f"📅 {MONTHS_RU[current_month]} {current_year}",
            callback_data=f"entries_month:{current_year}:{current_month}"
        )],
        [InlineKeyboardButton(
            text=f"📅 {MONTHS_RU[prev_month]} {prev_year}",
            callback_data=f"entries_month:{prev_year}:{prev_month}"
        )],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="entries_cancel")]
    ]
    
    await callback.message.edit_text(
        "📁 <b>Мои записи</b>\n\nВыберите месяц:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await state.set_state(ViewEntries.choosing_month)
    await callback.answer()


@router.callback_query(F.data == "entries_cancel")
async def entries_cancel(callback: types.CallbackQuery, state: FSMContext):
    """Отмена просмотра записей"""
    await callback.message.edit_text("👌 Ок")
    await state.clear()
    await callback.answer()


# ==================== МОЙ БАЛАНС ====================

def _month_picker_kb(prefix: str) -> InlineKeyboardMarkup:
    today = date.today()
    if today.month == 1:
        pm, py = 12, today.year - 1
    else:
        pm, py = today.month - 1, today.year
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"📅 {MONTHS_RU[today.month]} {today.year} (текущий)",
            callback_data=f"{prefix}:{today.year}:{today.month}"
        )],
        [InlineKeyboardButton(
            text=f"📅 {MONTHS_RU[pm]} {py} (прошлый)",
            callback_data=f"{prefix}:{py}:{pm}"
        )],
    ])


@router.message(F.text == "💳 Мой баланс")
async def my_balance(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("💳 Мой баланс\n\nВыберите месяц:", reply_markup=_month_picker_kb("bal_m"))


@router.callback_query(F.data.startswith("bal_m:"))
async def balance_month_chosen(callback: types.CallbackQuery, state: FSMContext):
    _, year, month = callback.data.split(":")
    year, month = int(year), int(month)
    uid = callback.from_user.id

    stats = await get_worker_full_stats(uid, year, month)
    advances = await get_worker_advances(uid, year, month)
    penalties = await get_worker_penalties(uid, year, month)

    text = f"💳 Мой баланс — {MONTHS_RU[month]} {year}\n\n"
    text += format_salary_block(stats)

    if advances:
        text += f"\n\n📋 Авансы:\n"
        for adv_id, amount, comment, adv_date, created in advances:
            text += f"   ▪️ {format_date(adv_date)}: {int(amount):,} руб"
            if comment:
                text += f" ({comment})"
            text += "\n"

    if penalties:
        text += f"\n⚠️ Штрафы:\n"
        for pen_id, amount, reason, pen_date, created in penalties:
            text += f"   ▪️ {format_date(pen_date)}: {int(amount):,} руб"
            if reason:
                text += f" ({reason})"
            text += "\n"

    if stats['work_days'] > 0:
        avg = stats['earned'] / stats['work_days']
        text += f"\n\n📈 Среднее в день: {int(avg):,} руб"

    await callback.message.edit_text(text)
    await callback.answer()


# ==================== ЗАРАБОТОК ====================

@router.message(F.text == "💰 За сегодня")
async def show_daily(message: types.Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    today = date.today()

    rows = await get_daily_total(uid)
    if not rows:
        await message.answer("📭 Сегодня нет записей.")
        return

    text = f"📊 {today.strftime('%d.%m.%Y')}:\n\n"
    total = 0
    for name, qty, price, sub, price_type in rows:
        unit = unit_of(price_type)
        qty_display = format_qty(qty, price_type)
        text += f"▪️ {name}: {qty_display} {unit} x {int(price)} руб = {int(sub)} руб\n"
        total += sub
    text += f"\n💰 Итого за день: {int(total)} руб"

    stats = await get_worker_full_stats(uid, today.year, today.month)
    text += f"\n\n━━━━━━━━━━━━━━━━━━━\n"
    text += f"📊 За {MONTHS_RU[today.month]}:\n"
    text += f"💰 Заработано: {int(stats['earned'])} руб\n"
    if stats['advances'] > 0:
        text += f"💳 Авансы: {int(stats['advances'])} руб\n"
    if stats['penalties'] > 0:
        text += f"⚠️ Штрафы: {int(stats['penalties'])} руб\n"
    text += format_carry_lines(stats)
    text += f"📊 Остаток: {int(stats['balance'])} руб"

    await message.answer(text)


@router.message(F.text == "📊 За месяц")
async def show_monthly(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("📊 За месяц\n\nВыберите месяц:", reply_markup=_month_picker_kb("mon_m"))


@router.callback_query(F.data.startswith("mon_m:"))
async def monthly_month_chosen(callback: types.CallbackQuery, state: FSMContext):
    _, year, month = callback.data.split(":")
    year, month = int(year), int(month)
    uid = callback.from_user.id

    rows = await get_monthly_by_days(uid, year, month)
    if not rows:
        await callback.message.edit_text(f"📭 В {MONTHS_RU[month]} {year} нет записей.")
        await callback.answer()
        return

    text = f"📊 {MONTHS_RU[month]} {year}:\n\n"
    current_date = ""
    day_total = 0
    grand_total = 0
    work_days = 0
    for work_date, name, qty, price, subtotal, price_type in rows:
        if work_date != current_date:
            if current_date != "":
                text += f"   💰 За день: {int(day_total)} руб\n\n"
            text += f"📅 {format_date(work_date)}:\n"
            current_date = work_date
            day_total = 0
            work_days += 1
        unit = unit_of(price_type)
        qty_display = format_qty(qty, price_type)
        text += f"   ▪️ {name} x {qty_display} {unit} = {int(subtotal)} руб\n"
        day_total += subtotal
        grand_total += subtotal
    if current_date != "":
        text += f"   💰 За день: {int(day_total)} руб\n"

    stats = await get_worker_full_stats(uid, year, month)
    text += f"\n━━━━━━━━━━━━━━━━━━━\n"
    text += format_salary_block(stats, work_days=work_days)

    if work_days > 0:
        avg = grand_total / work_days
        text += f"\n📈 Среднее в день: {int(avg):,} руб"

    await send_long_message(callback.message, text)
    await callback.answer()


# ==================== БЭКАП ====================

@router.message(F.text == "💾 Бэкап БД")
async def manual_backup(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    from bot import send_backup
    await send_backup(message.from_user.id)


# ==================== ИМПОРТ ИЗ JSON ====================

@router.message(F.document.file_name.endswith('.json'))
async def import_from_json(message: types.Message):
    """Админ отправляет .json файл — бот переносит данные в PostgreSQL"""
    if message.from_user.id != ADMIN_ID:
        return

    await message.answer("⏳ Начинаю импорт из JSON...\n🧹 Очищаю старые данные...")

    import tempfile
    import os
    import json
    from datetime import datetime, date as date_type

    def parse_datetime(value):
        if value is None:
            return None
        if isinstance(value, (datetime, date_type)):
            return value
        try:
            return datetime.fromisoformat(value)
        except:
            return None

    def parse_date_local(value):
        if value is None:
            return None
        if isinstance(value, date_type):
            return value
        try:
            return datetime.fromisoformat(value).date() if 'T' in value else datetime.strptime(value, '%Y-%m-%d').date()
        except:
            return None

    try:
        file = await bot.get_file(message.document.file_id)

        with tempfile.NamedTemporaryFile(delete=False, suffix='.json', mode='w', encoding='utf-8') as tmp:
            tmp_path = tmp.name

        await bot.download_file(file.file_path, tmp_path)

        with open(tmp_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        from database import pool

        stats = {
            'workers': 0, 'categories': 0, 'prices': 0,
            'worker_cats': 0, 'work_logs': 0, 'advances': 0, 'penalties': 0
        }

        async with pool.acquire() as pg:
            await pg.execute("DELETE FROM work_log")
            await pg.execute("DELETE FROM advances")
            await pg.execute("DELETE FROM penalties")
            await pg.execute("DELETE FROM worker_categories")
            await pg.execute("DELETE FROM price_list")
            await pg.execute("DELETE FROM workers")
            await pg.execute("DELETE FROM categories")
            await pg.execute("DELETE FROM reminder_settings")

            await pg.execute("ALTER SEQUENCE IF EXISTS work_log_id_seq RESTART WITH 1")
            await pg.execute("ALTER SEQUENCE IF EXISTS advances_id_seq RESTART WITH 1")
            await pg.execute("ALTER SEQUENCE IF EXISTS penalties_id_seq RESTART WITH 1")

            for row in data.get('categories', []):
                await pg.execute(
                    "INSERT INTO categories (code, name, emoji) VALUES ($1, $2, $3)",
                    row['code'], row['name'], row['emoji'])
            stats['categories'] = len(data.get('categories', []))

            for row in data.get('workers', []):
                await pg.execute(
                    "INSERT INTO workers (telegram_id, name, registered_at) VALUES ($1, $2, $3)",
                    row['telegram_id'], row['name'], parse_datetime(row['registered_at']))
            stats['workers'] = len(data.get('workers', []))

            # управляющий категории ссылается на работника — ставим после работников
            for row in data.get('categories', []):
                if row.get('share_manager_id'):
                    await pg.execute(
                        "UPDATE categories SET share_manager_id = $1 WHERE code = $2 "
                        "AND EXISTS (SELECT 1 FROM workers WHERE telegram_id = $1)",
                        row['share_manager_id'], row['code'])

            for row in data.get('price_list', []):
                price_type = row.get('price_type', 'unit')
                await pg.execute(
                    "INSERT INTO price_list (code, name, price, price_type, category_code, is_active, manager_rate) VALUES ($1, $2, $3, $4, $5, $6, $7)",
                    row['code'], row['name'], row['price'], price_type, row['category_code'], row.get('is_active', True),
                    row.get('manager_rate') or 0)
            stats['prices'] = len(data.get('price_list', []))

            for row in data.get('worker_categories', []):
                await pg.execute(
                    "INSERT INTO worker_categories (worker_id, category_code) VALUES ($1, $2)",
                    row['worker_id'], row['category_code'])
            stats['worker_cats'] = len(data.get('worker_categories', []))

            # id сохраняем: на них ссылаются доли управляющего (parent_id).
            # Родитель всегда старше доли, поэтому вставляем по возрастанию id.
            work_rows = sorted(data.get('work_log', []), key=lambda r: r.get('id') or 0)
            for row in work_rows:
                if row.get('id'):
                    await pg.execute(
                        "INSERT INTO work_log (id, worker_id, work_code, quantity, price_per_unit, total, work_date, created_at, comment, parent_id) "
                        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
                        row['id'], row['worker_id'], row['work_code'], row['quantity'], row['price_per_unit'], row['total'],
                        parse_date_local(row['work_date']), parse_datetime(row['created_at']),
                        row.get('comment') or '', row.get('parent_id'))
                else:
                    await pg.execute(
                        "INSERT INTO work_log (worker_id, work_code, quantity, price_per_unit, total, work_date, created_at, comment) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
                        row['worker_id'], row['work_code'], row['quantity'], row['price_per_unit'], row['total'],
                        parse_date_local(row['work_date']), parse_datetime(row['created_at']),
                        row.get('comment') or '')
            await pg.execute(
                "SELECT setval('work_log_id_seq', COALESCE((SELECT MAX(id) FROM work_log), 0) + 1, false)")
            stats['work_logs'] = len(work_rows)

            await pg.execute("DELETE FROM bot_settings")
            for row in data.get('bot_settings', []):
                await pg.execute(
                    "INSERT INTO bot_settings (key, value) VALUES ($1, $2)",
                    row['key'], row['value'])

            for row in data.get('advances', []):
                await pg.execute(
                    "INSERT INTO advances (worker_id, amount, comment, advance_date, created_at) VALUES ($1, $2, $3, $4, $5)",
                    row['worker_id'], row['amount'], row.get('comment', ''),
                    parse_date_local(row['advance_date']), parse_datetime(row['created_at']))
            stats['advances'] = len(data.get('advances', []))

            for row in data.get('penalties', []):
                await pg.execute(
                    "INSERT INTO penalties (worker_id, amount, reason, penalty_date, created_at) VALUES ($1, $2, $3, $4, $5)",
                    row['worker_id'], row['amount'], row.get('reason', ''),
                    parse_date_local(row['penalty_date']), parse_datetime(row['created_at']))
            stats['penalties'] = len(data.get('penalties', []))

            for row in data.get('reminder_settings', []):
                await pg.execute("""
                    INSERT INTO reminder_settings
                    (id, evening_hour, evening_minute, late_hour, late_minute,
                     report_hour, report_minute, evening_enabled, late_enabled, report_enabled)
                    VALUES (1, $1, $2, $3, $4, $5, $6, $7, $8, $9)
                """, row['evening_hour'], row['evening_minute'], row['late_hour'], row['late_minute'],
                    row['report_hour'], row['report_minute'], row['evening_enabled'], row['late_enabled'], row['report_enabled'])

        os.unlink(tmp_path)

        await message.answer(
            f"✅ Импорт из JSON завершён!\n\n"
            f"📊 Перенесено:\n"
            f"👥 Работников: {stats['workers']}\n"
            f"📂 Категорий: {stats['categories']}\n"
            f"💰 Позиций прайса: {stats['prices']}\n"
            f"🔗 Связей: {stats['worker_cats']}\n"
            f"📝 Записей работ: {stats['work_logs']}\n"
            f"💳 Авансов: {stats['advances']}\n"
            f"⚠️ Штрафов: {stats['penalties']}"
        )

    except Exception as e:
        logging.error(f"JSON Import error: {e}")
        await message.answer(f"❌ Ошибка импорта: {e}")