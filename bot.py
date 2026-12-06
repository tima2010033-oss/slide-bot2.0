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
SBER_PHONE = "+7 953 547 92 00" # Твой номер Сбера

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

COOLDOWN = 300  # Кулдаун 5 минут (в секундах)

# --- БАЗА ДАННЫХ ---
db = sqlite3.connect("bot.db")
try:
    db.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        last_order INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0,
        last_feedback INTEGER DEFAULT 0,
        last_support INTEGER DEFAULT 0
    )""")
    db.commit()
except sqlite3.OperationalError:
    db.execute("ALTER TABLE users ADD COLUMN last_feedback INTEGER DEFAULT 0")
    db.commit()
    try:
        db.execute("ALTER TABLE users ADD COLUMN last_support INTEGER DEFAULT 0")
        db.commit()
    except:
        pass

def get_user(uid):
    cur = db.execute("SELECT last_order, banned, last_feedback, last_support FROM users WHERE user_id=?", (uid,))
    row = cur.fetchone()
    if not row:
        db.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
        db.commit()
        return (0, 0, 0, 0)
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

def set_last_support(uid, ts):
    db.execute("INSERT INTO users (user_id, last_support) VALUES (?, ?) "
               "ON CONFLICT(user_id) DO UPDATE SET last_support=?",
               (uid, ts, ts))
    db.commit()

# --- СОСТОЯНИЯ ---
class OrderForm(StatesGroup):
    filter_q = State()
    description = State()
    waiting_prepayment = State()

class FeedbackForm(StatesGroup):
    waiting_feedback = State()

class SupportForm(StatesGroup):
    waiting_support = State()

# --- КЛАВИАТУРЫ ---
main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📝 Оформить заказ")]],
    resize_keyboard=True
)

def get_start_menu():
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌟 Отзывы", url="https://t.me/sIideotziv")],
        [InlineKeyboardButton(text="✍️ Оставить отзыв", callback_data="leave_feedback")],
        [InlineKeyboardButton(text="⏱ Сроки выполнения", callback_data="menu_deadlines")],
        [InlineKeyboardButton(text="🆘 Тех. поддержка", callback_data="support_start")] # НОВАЯ КНОПКА
    ])
    return kb

def filter_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💼 Для бизнеса / работы", callback_data="f_business")],
        [InlineKeyboardButton(text="🎓 Для учёбы / защиты", callback_data="f_study")],
        [InlineKeyboardButton(text="📦 Пакет презентаций", callback_data="f_package")],
        [InlineKeyboardButton(text="👀 Просто интересно / посмотреть", callback_data="f_no")],
    ])

def package_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="5 презентаций - 1190 руб.", callback_data="pkg_5")],
        [InlineKeyboardButton(text="10 презентаций - 1990 руб.", callback_data="pkg_10")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="f_back")]
    ])

def prepay_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Я внес(ла) предоплату", callback_data="prepay_done")]
    ])

# --- СТАРТ И МЕНЮ ---
@dp.message(Command("start"))
async def start(message: Message):
    uid = message.from_user.id
    _, banned, _, _ = get_user(uid)
    if banned:
        return
    
    welcome_text = (
        "👋 <b>Здравствуйте! Рад(а) приветствовать Вас в моем боте.</b>\n\n"
        "Здесь Вы можете заказать качественную презентацию под ключ. "
        "Я создаю слайды, которые помогут Вам достойно выступить перед инвесторами, преподавателями или руководством.\n\n"
        "👇 Ознакомьтесь с информацией ниже, а когда будете готовы — нажмите кнопку <b>«📝 Оформить заказ»</b>."
    )
    
    try:
        with open("start_photo.jpg", "rb") as f:
            photo_file = BufferedInputFile(f.read(), filename="start_photo.jpg")
        
        await message.answer_photo(
            photo=photo_file,
            caption=welcome_text,
            reply_markup=main_kb,
            parse_mode="HTML"
        )
        await message.answer(
            "Пожалуйста, выберите нужное действие в меню ниже:",
            reply_markup=get_start_menu()
        )
    except FileNotFoundError:
        await message.answer(welcome_text, reply_markup=get_start_menu(), parse_mode="HTML")

# --- СРОКИ ---
@dp.callback_query(F.data == "menu_deadlines")
async def show_deadlines(call: CallbackQuery):
    text = (
        "<b>⏱ Сроки выполнения</b>\n\n"
        "Текстовые документы: <b>не более 1,5 часов</b>.\n"
        "Презентации: <b>не более 2 часов</b>.\n\n"
        "Если Вам нужно срочно — напишите, я постараюсь помочь в кратчайшие сроки."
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
    _, banned, last_feedback, _ = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return

    now = int(time.time())
    if now - last_feedback < COOLDOWN:
        left = COOLDOWN - (now - last_feedback)
        mins = left // 60 + 1
        await call.answer(f"Вы уже оставляли отзыв недавно. Пожалуйста, попробуйте через ~{mins} мин.", show_alert=True)
        return

    await state.set_state(FeedbackForm.waiting_feedback)
    await call.message.answer(
        "✍️ <b>Напишите Ваш отзыв о презентации</b>\n\n"
        "Буду очень признателен(льна), если Вы поделитесь впечатлениями о работе. "
        "Вы можете написать, что понравилось, а что можно улучшить. Мне важно Ваше мнение!",
        parse_mode="HTML"
    )
    await call.answer()

@dp.message(FeedbackForm.waiting_feedback)
async def feedback_receive(message: Message, state: FSMContext):
    uid = message.from_user.id
    text = message.text
    await state.clear()

    if not text or len(text) < 5:
        await message.answer(
            "Извините, отзыв слишком короткий. Пожалуйста, напишите хотя бы пару предложений.",
            reply_markup=main_kb
        )
        return

    set_last_feedback(uid, int(time.time()))

    user = message.from_user
    admin_text = (
        "🌟 <b>Новый отзыв!</b>\n\n"
        f"👤 <b>От кого:</b> {user.full_name}\n\n"
        f"💬 <b>Текст отзыва:</b>\n{text}"
    )
    await bot.send_message(ADMIN_ID, admin_text, parse_mode="HTML")
    await message.answer(
        "Огромное спасибо за Ваш отзыв! Мне очень приятно и важно знать Ваше мнение. 🙏",
        reply_markup=main_kb
    )

# --- ТЕХ. ПОДДЕРЖКА ---
@dp.callback_query(F.data == "support_start")
async def support_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    _, banned, _, last_support = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return

    now = int(time.time())
    if now - last_support < COOLDOWN:
        left = COOLDOWN - (now - last_support)
        mins = left // 60 + 1
        await call.answer(f"Вы уже обращались в поддержку недавно. Пожалуйста, попробуйте через ~{mins} мин.", show_alert=True)
        return

    await state.set_state(SupportForm.waiting_support)
    await call.message.answer(
        "🆘 <b>Техническая поддержка</b>\n\n"
        "Пожалуйста, опишите проблему, с которой Вы столкнулись, или задайте свой вопрос. "
        "Администрация постарается ответить Вам в ближайшее время.",
        parse_mode="HTML"
    )
    await call.answer()

@dp.message(SupportForm.waiting_support)
async def support_receive(message: Message, state: FSMContext):
    uid = message.from_user.id
    text = message.text
    await state.clear()

    if not text or len(text) < 5:
        await message.answer(
            "Извините, сообщение слишком короткое. Пожалуйста, опишите проблему подробнее.",
            reply_markup=main_kb
        )
        return

    set_last_support(uid, int(time.time()))

    user = message.from_user
    admin_text = (
        "🆘 <b>ОБРАЩЕНИЕ В ТЕХ. ПОДДЕРЖКУ</b>\n\n"
        f"👤 {user.full_name} (@{user.username})\n"
        f"🆔 <code>{user.id}</code>\n\n"
        f"💬 <b>Сообщение:</b>\n{text}"
    )
    
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{user.id}")]
    ])
    
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=ban_kb, parse_mode="HTML")
    
    await message.answer(
        "✅ Благодарю Вас! Ваше обращение принято. Администрация свяжется с Вами в ближайшее время.",
        reply_markup=main_kb
    )

# --- ОФОРМЛЕНИЕ ЗАКАЗА (ФИЛЬТР) ---
@dp.message(F.text == "📝 Оформить заказ")
async def order_start(message: Message, state: FSMContext):
    uid = message.from_user.id
    last_order, banned, _, _ = get_user(uid)

    if banned:
        return

    now = int(time.time())
    if now - last_order < COOLDOWN:
        left = COOLDOWN - (now - last_order)
        mins = left // 60 + 1
        await message.answer(f"Вы уже оставляли заявку недавно. Пожалуйста, попробуйте через ~{mins} мин.")
        return

    await state.set_state(OrderForm.filter_q)
    await message.answer(
        "Для начала мне нужно понять Вашу задачу. <b>Для чего нужна презентация?</b>",
        reply_markup=filter_keyboard(),
        parse_mode="HTML"
    )

@dp.callback_query(OrderForm.filter_q, F.data == "f_business")
async def filter_business(call: CallbackQuery, state: FSMContext):
    await state.update_data(prepay_amount=100)
    await state.set_state(OrderForm.description)
    await call.message.edit_text(
        "💼 Отлично. Пожалуйста, опишите Ваш заказ: какая тема презентации, для кого она предназначена, в какие сроки нужна и есть ли особые пожелания по дизайну."
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_study")
async def filter_study(call: CallbackQuery, state: FSMContext):
    await state.update_data(prepay_amount=100)
    await state.set_state(OrderForm.description)
    await call.message.edit_text(
        "🎓 Отлично. Пожалуйста, опишите Ваш заказ: какая тема презентации, для какого предмета, в какие сроки нужна и есть ли особые пожелания."
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_package")
async def show_packages(call: CallbackQuery):
    uid = call.from_user.id
    last_order, banned, _, _ = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return
        
    now = int(time.time())
    if now - last_order < COOLDOWN:
        left = COOLDOWN - (now - last_order)
        mins = left // 60 + 1
        await call.answer(f"Пожалуйста, подождите еще ~{mins} мин.", show_alert=True)
        return

    text = (
        "<b>📦 Пакеты презентаций</b>\n\n"
        "Если Вам нужно сразу несколько презентаций, выгоднее приобрести пакет:\n\n"
        "• <b>5 презентаций</b> — 1190 руб.\n"
        "• <b>10 презентаций</b> — 1990 руб.\n\n"
        "Пожалуйста, выберите подходящий вариант:"
    )
    await call.message.edit_text(text, reply_markup=package_keyboard(), parse_mode="HTML")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_back")
async def filter_back(call: CallbackQuery):
    await call.message.edit_text(
        "Для начала мне нужно понять Вашу задачу. <b>Для чего нужна презентация?</b>",
        reply_markup=filter_keyboard(),
        parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data.startswith("pkg_"))
async def package_selected(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    last_order, banned, _, _ = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return

    now = int(time.time())
    if now - last_order < COOLDOWN:
        left = COOLDOWN - (now - last_order)
        mins = left // 60 + 1
        await call.answer(f"Пожалуйста, подождите еще ~{mins} мин.", show_alert=True)
        return

    pkg = call.data.split("_")[1]
    package_name = f"{pkg} презентаций"
    
    await state.update_data(package=package_name, prepay_amount=0)
    await state.set_state(OrderForm.description)
    set_last_order(uid, now)
    
    await call.message.edit_text(
        f"Вы выбрали пакет: <b>{package_name}</b>.\n\n"
        "Пожалуйста, опишите детали: какие темы презентаций, для кого они предназначены, в какие сроки нужны.",
        parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_no")
async def filter_fail(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "Понятно. Если понадобится презентация — буду рад(а) помочь. Возвращайтесь!"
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
            "Извините, описание слишком короткое. Пожалуйста, расскажите о заказе подробнее (минимум пару предложений).",
            reply_markup=main_kb
        )
        return

    set_last_order(uid, int(time.time()))

    user = message.from_user
    package_info = f"\n🎁 <b>Пакет:</b> {data['package']}" if 'package' in data else ""
    
    if data.get('prepay_amount', 0) == 0:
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
            "Благодарю Вас! Детали заказа получены. Я свяжусь с Вами в ближайшее время для уточнения деталей.",
            reply_markup=main_kb
        )
        return

    await state.update_data(description=text, user_id=uid)
    await state.set_state(OrderForm.waiting_prepayment)
    
    await message.answer(
        f"Благодарю Вас! Ваше техническое задание принято в работу.\n\n"
        f"Для подтверждения серьезности намерений и начала работы необходимо внести предоплату в размере <b>100 рублей</b>.\n\n"
        f"💳 <b>Реквизиты для перевода:</b>\n"
        f"СберБанк: <code>{SBER_PHONE}</code>\n\n"
        f"После перевода, пожалуйста, нажмите кнопку ниже:",
        reply_markup=prepay_keyboard(),
        parse_mode="HTML"
    )

# --- ОБРАБОТКА ПРЕДОПЛАТЫ ---
@dp.callback_query(OrderForm.waiting_prepayment, F.data == "prepay_done")
async def prepay_done(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    
    user = call.from_user
    
    admin_text = (
        "💰 <b>КЛИЕНТ ВНЕС ПРЕДОПЛАТУ 100 руб.</b>\n\n"
        f"👤 {user.full_name} (@{user.username})\n"
        f"🆔 <code>{user.id}</code>\n\n"
        f"📦 <b>ТЗ:</b>\n{data['description']}"
    )
    
    manage_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить предоплату", callback_data=f"admin_confirm_prepay_{user.id}")],
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{user.id}")]
    ])
    
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=manage_kb, parse_mode="HTML")
    
    await call.message.answer(
        "✅ Благодарю Вас! Я проверяю поступление средств. Пожалуйста, ожидайте подтверждения.",
        reply_markup=main_kb
    )
    await call.answer()

# --- КНОПКИ АДМИНА (В ЛС) ---
@dp.callback_query(F.data.startswith("admin_confirm_prepay_"))
async def admin_confirm_prepay(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Не для тебя кнопка :)", show_alert=True)
        return
    
    target_uid = int(call.data.split("_")[3])
    
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Предоплата для {target_uid} подтверждена. Клиент уведомлен.")
    
    client_text = (
        "🎉 <b>Предоплата успешно зачислена!</b>\n\n"
        "Я приступил(а) к работе над Вашим заказом. Постараюсь выполнить все максимально быстро и качественно.\n\n"
        "Как только работа будет готова, я пришлю Вам файлы и реквизиты для окончательной оплаты."
    )
    try:
        await bot.send_message(target_uid, client_text, parse_mode="HTML")
    except Exception as e:
        await call.message.answer(f"Не удалось отправить сообщение клиенту: {e}")
    
    ready_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Заказ готов (выслать клиенту)", callback_data=f"admin_order_ready_{target_uid}")]
    ])
    await call.message.answer(
        f"Когда работа будет закончена, нажмите кнопку ниже, чтобы уведомить клиента {target_uid}.",
        reply_markup=ready_kb
    )
    await call.answer()

@dp.callback_query(F.data.startswith("admin_order_ready_"))
async def admin_order_ready(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Не для тебя кнопка :)", show_alert=True)
        return
    
    target_uid = int(call.data.split("_")[3])
    
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer("Введите итоговую сумму к оплате (просто число):")
    
    await state.set_state("waiting_for_final_price")
    await state.update_data(target_uid=target_uid)
    await call.answer()

@dp.message(F.text.regexp(r'^\d+$'))
async def admin_input_price(message: Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state != "waiting_for_final_price":
        return
    
    if message.from_user.id != ADMIN_ID:
        return
        
    price = message.text
    data = await state.get_data()
    target_uid = data['target_uid']
    await state.clear()
    
    client_text = (
        f"📦 <b>Ваш заказ готов!</b>\n\n"
        f"Сумма к оплате остатка: <b>{price} руб.</b>\n\n"
        f"💳 <b>Реквизиты для перевода:</b>\nСберБанк: <code>{SBER_PHONE}</code>\n\n"
        f"После перевода, пожалуйста, нажмите кнопку ниже, чтобы я мог(ла) подтвердить получение:"
    )
    
    pay_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Я оплатил(а)", callback_data="full_pay_done")]
    ])
    
    try:
        await bot.send_message(target_uid, client_text, reply_markup=pay_kb, parse_mode="HTML")
        await message.answer(f"✅ Клиенту {target_uid} отправлено уведомление о готовности с суммой {price} руб.")
    except Exception as e:
        await message.answer(f"Ошибка при отправке клиенту: {e}")

@dp.callback_query(F.data == "full_pay_done")
async def client_full_pay_done(call: CallbackQuery):
    user = call.from_user
    
    admin_text = (
        "💰 <b>КЛИЕНТ ОПЛАТИЛ ЗАКАЗ!</b>\n\n"
        f"👤 {user.full_name} (@{user.username})\n"
        f"🆔 <code>{user.id}</code>\n\n"
        "Пожалуйста, проверьте поступление средств и подтвердите."
    )
    
    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить полную оплату", callback_data=f"admin_confirm_full_{user.id}")]
    ])
    
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=confirm_kb, parse_mode="HTML")
    
    await call.message.answer(
        "⏳ Благодарю Вас! Я проверяю поступление средств. Пожалуйста, ожидайте подтверждения.",
        reply_markup=main_kb
    )
    await call.answer()

@dp.callback_query(F.data.startswith("admin_confirm_full_"))
async def admin_confirm_full(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Не для тебя кнопка :)", show_alert=True)
        return
    
    target_uid = int(call.data.split("_")[3])
    
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Полная оплата для {target_uid} подтверждена. Заказ закрыт!")
    
    client_text = (
        "🎉 <b>Оплата получена! Ваш заказ полностью выполнен и закрыт.</b>\n\n"
        "Благодарю Вас за доверие и сотрудничество! Буду рад(а) помочь снова. Если понадобится что-то еще — обращайтесь."
    )
    try:
        await bot.send_message(target_uid, client_text, parse_mode="HTML")
    except Exception as e:
        await call.message.answer(f"Не удалось отправить клиенту: {e}")
    
    await call.answer()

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