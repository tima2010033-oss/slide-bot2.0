import asyncio
import logging
import time
import sqlite3
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove,
    InlineKeyboardMarkup, InlineKeyboardButton,
    BufferedInputFile
)
from aiogram.fsm.storage.memory import MemoryStorage

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.environ.get("BOT_TOKEN")
ADMIN_ID = int(os.environ.get("ADMIN_ID", 0))

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

COOLDOWN = 300  # Кулдаун 5 минут (в секундах)

# --- БАЗА ДАННЫХ ---
db = sqlite3.connect("bot.db")
# Создаем таблицу с новой колонкой last_feedback
try:
    db.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        last_order INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0,
        last_feedback INTEGER DEFAULT 0
    )""")
    db.commit()
except sqlite3.OperationalError:
    # Если старая база уже есть, добавляем колонку
    db.execute("ALTER TABLE users ADD COLUMN last_feedback INTEGER DEFAULT 0")
    db.commit()

def get_user(uid):
    cur = db.execute("SELECT last_order, banned, last_feedback FROM users WHERE user_id=?", (uid,))
    row = cur.fetchone()
    if not row:
        db.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
        db.commit()
        return (0, 0, 0)
    return row

def set_last_order(uid, ts):
    db.execute("INSERT INTO users (user_id, last_order) VALUES (?, ?) "
               "ON CONFLICT(user_id) DO UPDATE SET last_order=?",
               (uid, ts, ts))
    db.commit()

def set_banned(uid, val):
    db.execute("INSERT INTO users (user_id, banned) VALUES (?, ?) "
               "ON CONFLICT(user_id) DO UPDATE SET banned=?",
               (uid, val, val))
    db.commit()

def set_last_feedback(uid, ts):
    db.execute("INSERT INTO users (user_id, last_feedback) VALUES (?, ?) "
               "ON CONFLICT(user_id) DO UPDATE SET last_feedback=?",
               (uid, ts, ts))
    db.commit()

# --- СОСТОЯНИЯ ---
class OrderForm(StatesGroup):
    filter_q = State()
    description = State()

class FeedbackForm(StatesGroup):
    waiting_feedback = State()

# --- КЛАВИАТУРЫ ---
main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📝 Оформить заказ")]],
    resize_keyboard=True
)

def get_start_menu():
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌟 Отзывы", url="https://t.me/sIideotziv")], # Твоя ссылка
        [InlineKeyboardButton(text="✍️ Оставить отзыв", callback_data="leave_feedback")],
        [InlineKeyboardButton(text="⏱ Сроки выполнения", callback_data="menu_deadlines")]
    ])
    return kb

def filter_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💼 Для бизнеса / работы", callback_data="f_ok")],
        [InlineKeyboardButton(text="🎓 Для учёбы / защиты", callback_data="f_ok")],
        [InlineKeyboardButton(text="📦 Пакет презентаций", callback_data="f_package")],
        [InlineKeyboardButton(text="👀 Просто интересно / посмотреть", callback_data="f_no")],
    ])

def package_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="5 презентаций - 1190 руб.", callback_data="pkg_5")],
        [InlineKeyboardButton(text="10 презентаций - 1990 руб.", callback_data="pkg_10")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="f_back")]
    ])

# --- СТАРТ И МЕНЮ ---
@dp.message(Command("start"))
async def start(message: Message):
    uid = message.from_user.id
    _, banned, _ = get_user(uid)
    if banned:
        return
    
    welcome_text = (
        "👋 <b>Привет! Тут ты можешь заказать качественную презентацию под ключ.</b>\n\n"
        "Я делаю слайды, которые не стыдно показать инвесторам, преподавателям или начальству.\n\n"
        "👇 Ознакомься с информацией ниже, а когда будешь готов — жми кнопку <b>«📝 Оформить заказ»</b>."
    )
    
    try:
        with open("start_photo.jpg", "rb") as f:
            photo_file = BufferedInputFile(f.read(), filename="start_photo.jpg")
        
        await message.answer_photo(
            photo=photo_file,
            caption=welcome_text,
            reply_markup=get_start_menu(),
            parse_mode="HTML"
        )
    except FileNotFoundError:
        await message.answer(welcome_text, reply_markup=get_start_menu(), parse_mode="HTML")

    await message.answer(
        "Для заказа используй кнопку ниже 👇",
        reply_markup=main_kb
    )

# --- СРОКИ ---
@dp.callback_query(F.data == "menu_deadlines")
async def show_deadlines(call: CallbackQuery):
    text = (
        "<b>⏱ Сроки выполнения</b>\n\n"
        "Текстовые документы: <b>не более 1,5 часов</b>.\n"
        "Презентации: <b>не более 2 часов</b>.\n\n"
        "Если нужно срочно — пиши, постараюсь помочь!"
    )
    
    try:
        with open("deadlines.jpg", "rb") as f:
            photo_file = BufferedInputFile(f.read(), filename="deadlines.jpg")
        await call.message.answer_photo(photo=photo_file, caption=text, parse_mode="HTML")
    except FileNotFoundError:
        await call.message.answer(text, parse_mode="HTML")
        
    await call.answer()

# --- ОСТАВИТЬ ОТЗЫВ ---
@dp.callback_query(F.data == "leave_feedback")
async def feedback_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    _, banned, last_feedback = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return

    now = int(time.time())
    if now - last_feedback < COOLDOWN:
        left = COOLDOWN - (now - last_feedback)
        mins = left // 60 + 1
        await call.answer(f"Ты уже оставлял отзыв недавно. Попробуй через ~{mins} мин.", show_alert=True)
        return

    await state.set_state(FeedbackForm.waiting_feedback)
    # ИСПОЛЬЗУЕМ answer ВМЕСТО edit_text (исправление ошибки)
    await call.message.answer(
        "✍️ <b>Напиши свой отзыв о презентации</b>\n\n"
        "Можешь написать, что понравилось, что можно улучшить, или просто слова благодарности. "
        "Я прочитаю и обязательно учту!"
    )
    await call.answer()

@dp.message(FeedbackForm.waiting_feedback)
async def feedback_receive(message: Message, state: FSMContext):
    uid = message.from_user.id
    text = message.text
    await state.clear()

    if not text or len(text) < 5:
        await message.answer(
            "Слишком короткий отзыв. Напиши хотя бы пару предложений.",
            reply_markup=main_kb
        )
        return

    # Ставим кулдаун на отзыв
    set_last_feedback(uid, int(time.time()))

    user = message.from_user
    # Отправляем тебе ТОЛЬКО ник и текст (без юзернейма и айди)
    admin_text = (
        "🌟 <b>Новый отзыв!</b>\n\n"
        f"👤 <b>От кого:</b> {user.full_name}\n\n"
        f"💬 <b>Текст отзыва:</b>\n{text}"
    )
    await bot.send_message(ADMIN_ID, admin_text, parse_mode="HTML")
    await message.answer(
        "Спасибо большое за отзыв! Мне очень важно твое мнение. 🙏",
        reply_markup=main_kb
    )

# --- ОФОРМЛЕНИЕ ЗАКАЗА (ФИЛЬТР) ---
@dp.message(F.text == "📝 Оформить заказ")
async def order_start(message: Message, state: FSMContext):
    uid = message.from_user.id
    last_order, banned, _ = get_user(uid)

    if banned:
        return

    now = int(time.time())
    if now - last_order < COOLDOWN:
        left = COOLDOWN - (now - last_order)
        mins = left // 60 + 1
        await message.answer(f"Ты уже оставлял заявку недавно. Попробуй через ~{mins} мин.")
        return

    await state.set_state(OrderForm.filter_q)
    await message.answer(
        "Перед заявкой один короткий вопрос: <b>для чего нужна презентация?</b>",
        reply_markup=filter_keyboard(),
        parse_mode="HTML"
    )

@dp.callback_query(OrderForm.filter_q, F.data == "f_package")
async def show_packages(call: CallbackQuery):
    uid = call.from_user.id
    last_order, banned, _ = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return
        
    now = int(time.time())
    if now - last_order < COOLDOWN:
        left = COOLDOWN - (now - last_order)
        mins = left // 60 + 1
        await call.answer(f"Кулдаун! Жди еще ~{mins} мин.", show_alert=True)
        return

    text = (
        "<b>📦 Пакеты презентаций</b>\n\n"
        "Если тебе нужно сразу несколько презентаций, выгоднее взять пакет:\n\n"
        "• <b>5 презентаций</b> — 1190 руб.\n"
        "• <b>10 презентаций</b> — 1990 руб.\n\n"
        "Выбери подходящий вариант:"
    )
    await call.message.edit_text(text, reply_markup=package_keyboard(), parse_mode="HTML")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_back")
async def filter_back(call: CallbackQuery):
    await call.message.edit_text(
        "Перед заявкой один короткий вопрос: <b>для чего нужна презентация?</b>",
        reply_markup=filter_keyboard(),
        parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data.startswith("pkg_"))
async def package_selected(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    last_order, banned, _ = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return

    now = int(time.time())
    if now - last_order < COOLDOWN:
        left = COOLDOWN - (now - last_order)
        mins = left // 60 + 1
        await call.answer(f"Ты уже оставлял заявку недавно. Попробуй через ~{mins} мин.", show_alert=True)
        return

    pkg = call.data.split("_")[1]
    package_name = f"{pkg} презентаций"
    
    await state.update_data(package=package_name)
    await state.set_state(OrderForm.description)
    set_last_order(uid, now)

    user = call.from_user
    admin_alert = (
        "🔥 <b>КЛИЕНТ ВЫБРАЛ ПАКЕТ!</b>\n\n"
        f"👤 {user.full_name} (@{user.username})\n"
        f"🆔 <code>{user.id}</code>\n"
        f"🎁 <b>Пакет:</b> {package_name}"
    )
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{user.id}")]
    ])
    await bot.send_message(ADMIN_ID, admin_alert, reply_markup=ban_kb, parse_mode="HTML")
    
    await call.message.edit_text(
        f"Ты выбрал пакет: <b>{package_name}</b>.\n\n"
        "Теперь опиши детали: какие темы презентаций, для кого, сроки, пожелания.",
        parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_no")
async def filter_fail(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "Понял. Если понадобится презентация — возвращайся, я тут."
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_ok")
async def filter_pass(call: CallbackQuery, state: FSMContext):
    await state.set_state(OrderForm.description)
    await call.message.edit_text(
        "Отлично. Теперь опиши заказ: что за презентация, тема, сроки, пожелания."
    )
    await call.answer()

# --- ПРИЕМ ТЕКСТА ЗАКАЗА ---
@dp.message(OrderForm.description)
async def get_description(message: Message, state: FSMContext):
    uid = message.from_user.id
    text = message.text
    data = await state.get_data()
    await state.clear()

    if not text or len(text) < 15:
        await message.answer(
            "Слишком коротко. Опиши заказ подробнее (минимум пара предложений).",
            reply_markup=main_kb
        )
        return

    set_last_order(uid, int(time.time()))

    user = message.from_user
    package_info = f"\n🎁 <b>Пакет:</b> {data['package']}" if 'package' in data else ""

    admin_text = (
        "📩 <b>Детали заказа от клиента</b>\n\n"
        f"👤 {user.full_name} (@{user.username})\n"
        f"🆔 <code>{user.id}</code>"
        f"{package_info}\n\n"
        f"📦 <b>ТЗ:</b>\n{text}"
    )
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{uid}")]
    ])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=ban_kb, parse_mode="HTML")
    await message.answer(
        "Готово! Детали заказа ушли, я свяжусь с тобой.",
        reply_markup=main_kb
    )

# --- БАН ---
@dp.callback_query(F.data.startswith("ban_"))
async def ban_user(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Не для тебя кнопка :)", show_alert=True)
        return
    target = int(call.data.split("_")[1])
    set_banned(target, 1)
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"🚫 Пользователь {target} забанен.")
    await call.answer("Готово")

# --- ЗАПУСК ---
async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())