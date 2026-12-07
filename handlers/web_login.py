"""
Подтверждение входа на сайт админ-панели.

Сайт даёт ссылку t.me/<бот>?start=web_<nonce>. Бот показывает код со страницы входа
и браузер — админ сверяет и жмёт «Войти». Подробно — web/auth.py.
"""

from aiogram import Router, types, F
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from utils.roles import is_admin
from web import auth

router = Router()

EXPIRED_TEXT = ("⌛ Ссылка для входа устарела или уже использована.\n"
                "Обновите страницу входа на сайте и попробуйте снова.")


@router.message(CommandStart(deep_link=True, magic=F.args.startswith("web_")))
async def web_login_link(message: types.Message, command: CommandObject, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Веб-панель доступна только администраторам.")
        return
    nonce = command.args[len("web_"):]
    login = auth.get_pending(nonce)
    if not login or login.status != 'pending':
        await message.answer(EXPIRED_TEXT)
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Войти", callback_data=f"wl:ok:{nonce}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wl:no:{nonce}"),
    ]])
    await message.answer(
        "🌐 Вход в веб-панель\n\n"
        f"Код на странице входа: {login.code}\n"
        f"Браузер: {auth.describe_browser(login.user_agent)}\n\n"
        "Нажмите «Войти», только если входите вы сами и код совпадает с тем, что на сайте.",
        reply_markup=kb)


@router.callback_query(F.data.startswith("wl:"))
async def web_login_answer(callback: types.CallbackQuery):
    _, answer, nonce = callback.data.split(":", 2)
    approve = answer == "ok"
    if approve and not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    login = auth.resolve_login(nonce, callback.from_user.id, approve)
    if login is None:
        await callback.message.edit_text(EXPIRED_TEXT)
    elif approve:
        await callback.message.edit_text(
            "✅ Вход подтверждён — вернитесь в браузер.\n\n"
            "Если это были не вы — снимите с себя сессии командой /web_logout_all.")
    else:
        await callback.message.edit_text("❌ Вход отклонён.")
    await callback.answer()


@router.message(Command("web_logout_all"))
async def web_logout_all(message: types.Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        return
    count = await auth.delete_user_sessions(message.from_user.id)
    await message.answer(f"🚪 Закрыто сессий на сайте: {count}. Чтобы войти снова — откройте сайт.")
