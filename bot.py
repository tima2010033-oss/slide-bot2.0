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
SBER_PHONE = "+7 953 547 92 00"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

COOLDOWN = 300
REMINDER_TIME = 900  # 15 минут в секундах

# --- БАЗА ДАННЫХ ---
db = sqlite3.connect("bot.db", check_same_thread=False)
try:
    db.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        last_order INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0,
        last_feedback INTEGER DEFAULT 0,
        last_support INTEGER DEFAULT 0,
        name TEXT,
        username TEXT
    )""")
    db.commit()
except sqlite3.OperationalError:
    try: db.execute("ALTER TABLE users ADD COLUMN last_feedback INTEGER DEFAULT 0")
    except: pass
    try: db.execute("ALTER TABLE users ADD COLUMN last_support INTEGER DEFAULT 0")
    except: pass
    try: db.execute("ALTER TABLE users ADD COLUMN name TEXT")
    except: pass
    try: db.execute("ALTER TABLE users ADD COLUMN username TEXT")
    except: pass
    db.commit()

# ТАБЛИЦА ДЛЯ ОТСЛЕЖИВАНИЯ СТАТУСОВ ЗАКАЗОВ
try:
    db.execute("""CREATE TABLE IF NOT EXISTS orders (
        user_id INTEGER PRIMARY KEY,
        status TEXT,
        price TEXT DEFAULT '0'
    )""")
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

def update_user_info(uid, name, username):
    db.execute("UPDATE users SET name=?, username=? WHERE user_id=?", (name, username, uid))
    db.commit()

def set_last_order(uid, ts):
    db.execute("UPDATE users SET last_order=? WHERE user_id=?", (ts, uid))
    db.commit()

def set_banned(uid, val):
    db.execute("UPDATE users SET banned=? WHERE user_id=?", (val, uid))
    db.commit()

def set_last_feedback(uid, ts):
    db.execute("UPDATE users SET last_feedback=? WHERE user_id=?", (ts, uid))
    db.commit()

def set_last_support(uid, ts):
    db.execute("UPDATE users SET last_support=? WHERE user_id=?", (ts, uid))
    db.commit()

def get_banned_users():
    cur = db.execute("SELECT user_id, name, username FROM users WHERE banned=1")
    return cur.fetchall()

# --- ФУНКЦИИ ДЛЯ РАБОТЫ СО СТАТУСАМИ ЗАКАЗОВ ---
def create_order(uid):
    db.execute("INSERT INTO orders (user_id, status) VALUES (?, 'Ожидает предоплаты') "
               "ON CONFLICT(user_id) DO UPDATE SET status='Ожидает предоплаты'", (uid,))
    db.commit()

def update_order_status(uid, status, price="0"):
    db.execute("UPDATE orders SET status=?, price=? WHERE user_id=?", (status, price, uid))
    db.commit()

def get_order_status(uid):
    cur = db.execute("SELECT status, price FROM orders WHERE user_id=?", (uid,))
    row = cur.fetchone()
    return row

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
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Мой заказ", callback_data="my_order")], # НОВАЯ КНОПКА
        [InlineKeyboardButton(text="🌟 Отзывы", url="https://t.me/sIideotziv")],
        [InlineKeyboardButton(text="✍️ Оставить отзыв", callback_data="leave_feedback")],
        [InlineKeyboardButton(text="⏱ Сроки выполнения", callback_data="menu_deadlines")],
        [InlineKeyboardButton(text="🆘 Тех. поддержка", callback_data="support_start")]
    ])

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

# --- ФОНОВАЯ ЗАДАЧА ДЛЯ НАПОМИНАНИЙ ---
async def reminder_task():
    while True:
        await asyncio.sleep(60)
        now = int(time.time())
        cur = db.execute("SELECT user_id FROM users WHERE last_order > 0 AND last_order < ?", (now - REMINDER_TIME,))
        users = cur.fetchall()
        for (uid,) in users:
            state = dp.fsm.get_context(bot=bot, chat_id=uid, user_id=uid)
            current_state = await state.get_state()
            if current_state is None:
                try:
                    await bot.send_message(uid, "⚠️ Вы начали оформлять заказ, но не закончили. Если у вас возникли вопросы или что-то пошло не так, напишите в тех. поддержку или попробуйте снова!")
                    set_last_order(uid, 0)
                except: pass

# --- СТАРТ ---
@dp.message(Command("start"))
async def start(message: Message):
    uid = message.from_user.id
    update_user_info(uid, message.from_user.full_name, message.from_user.username)
    _, banned, _, _ = get_user(uid)
    if banned: return
    
    welcome_text = (
        "👋 <b>Здравствуйте! Рад(а) приветствовать Вас в моем боте.</b>\n\n"
        "Здесь Вы можете заказать качественную презентацию под ключ.\n\n"
        "👇 Ознакомьтесь с информацией ниже, а когда будете готовы — нажмите кнопку <b>«📝 Оформить заказ»</b>."
    )
    try:
        with open("start_photo.jpg", "rb") as f:
            photo_file = BufferedInputFile(f.read(), filename="start_photo.jpg")
        await message.answer_photo(photo=photo_file, caption=welcome_text, reply_markup=main_kb, parse_mode="HTML")
        await message.answer("Пожалуйста, выберите нужное действие в меню ниже:", reply_markup=get_start_menu())
    except FileNotFoundError:
        await message.answer(welcome_text, reply_markup=get_start_menu(), parse_mode="HTML")

# --- МОЙ ЗАКАЗ (СТАТУС) ---
@dp.callback_query(F.data == "my_order")
async def my_order_status(call: CallbackQuery):
    uid = call.from_user.id
    order = get_order_status(uid)
    
    if not order:
        await call.message.answer("У Вас пока нет активных заказов. Чтобы оформить новый, нажмите кнопку <b>«📝 Оформить заказ»</b>.", parse_mode="HTML")
        await call.answer()
        return
    
    status, price = order
    text = f"📊 <b>Статус Вашего заказа:</b>\n\n"
    
    if status == "Ожидает предоплаты":
        text += "🕒 <b>Ожидает предоплаты.</b>\n\nПожалуйста, внесите предоплату 100 руб. по реквизитам, которые я присылал(а) ранее."
    elif status == "В работе":
        text += "⚙️ <b>В работе.</b>\n\nЯ уже приступил(а) к созданию Вашей презентации. Ожидайте готовности!"
    elif status == "Готов, ожидает оплаты":
        text += f"📦 <b>Готов, ожидает оплаты.</b>\n\nВаш заказ выполнен! Сумма к оплате: <b>{price} руб.</b>\nПожалуйста, внесите оплату по реквизитам."
    elif status == "Завершен":
        text += "✅ <b>Завершен.</b>\n\nСпасибо за Ваш заказ! Буду рад(а) помочь снова."
        
    await call.message.answer(text, parse_mode="HTML")
    await call.answer()

# --- АДМИН ПАНЕЛЬ ---
@dp.message(Command("bans"))
async def show_bans(message: Message):
    if message.from_user.id != ADMIN_ID: return
    bans = get_banned_users()
    if not bans:
        await message.answer("Список забаненных пуст.")
        return
    text = "<b>🚫 Забаненные пользователи:</b>\n\n"
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, name, username in bans:
        text += f"👤 {name} (@{username}) | ID: <code>{uid}</code>\n"
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"Разбанить {name}", callback_data=f"unban_{uid}")])
    await message.answer(text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data.startswith("unban_"))
async def unban_user(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target = int(call.data.split("_")[1])
    set_banned(target, 0)
    await call.message.edit_text(f"✅ Пользователь {target} разбанен.")
    await call.answer("Готово")

# --- СРОКИ, ОТЗЫВЫ, ПОДДЕРЖКА ---
@dp.callback_query(F.data == "menu_deadlines")
async def show_deadlines(call: CallbackQuery):
    text = "<b>⏱ Сроки выполнения</b>\n\nТекстовые документы: <b>до 1,5 часов</b>.\nПрезентации: <b>до 2 часов</b>.\n\nЕсли срочно — пишите, помогу!"
    try:
        with open("deadlines.jpg", "rb") as f:
            await call.message.answer_photo(photo=BufferedInputFile(f.read(), filename="deadlines.jpg"), caption=text, parse_mode="HTML")
    except FileNotFoundError:
        await call.message.answer(text, parse_mode="HTML")
    await call.answer()

@dp.callback_query(F.data == "leave_feedback")
async def feedback_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    _, banned, last_feedback, _ = get_user(uid)
    if banned: return
    if int(time.time()) - last_feedback < COOLDOWN:
        await call.answer("Подождите немного перед новым отзывом.", show_alert=True); return
    await state.set_state(FeedbackForm.waiting_feedback)
    await call.message.answer("✍️ <b>Напишите Ваш отзыв</b>\n\nМне важно Ваше мнение!", parse_mode="HTML")
    await call.answer()

@dp.message(FeedbackForm.waiting_feedback)
async def feedback_receive(message: Message, state: FSMContext):
    await state.clear()
    if len(message.text) < 5:
        await message.answer("Слишком коротко.", reply_markup=main_kb); return
    set_last_feedback(message.from_user.id, int(time.time()))
    admin_text = f"🌟 <b>Новый отзыв!</b>\n\n👤 {message.from_user.full_name}\n\n💬 {message.text}"
    await bot.send_message(ADMIN_ID, admin_text, parse_mode="HTML")
    await message.answer("Спасибо за отзыв! 🙏", reply_markup=main_kb)

@dp.callback_query(F.data == "support_start")
async def support_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    _, banned, _, last_support = get_user(uid)
    if banned: return
    if int(time.time()) - last_support < COOLDOWN:
        await call.answer("Подождите немного перед новым обращением.", show_alert=True); return
    await state.set_state(SupportForm.waiting_support)
    await call.message.answer("🆘 <b>Тех. поддержка</b>\n\nОпишите проблему, администрация ответит Вам в ближайшее время.", parse_mode="HTML")
    await call.answer()

@dp.message(SupportForm.waiting_support)
async def support_receive(message: Message, state: FSMContext):
    await state.clear()
    if len(message.text) < 5:
        await message.answer("Опишите проблему подробнее.", reply_markup=main_kb); return
    set_last_support(message.from_user.id, int(time.time()))
    admin_text = f"🆘 <b>ОБРАЩЕНИЕ В ПОДДЕРЖКУ</b>\n\n👤 {message.from_user.full_name} (@{message.from_user.username})\n🆔 <code>{message.from_user.id}</code>\n\n💬 {message.text}"
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{message.from_user.id}")]])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=ban_kb, parse_mode="HTML")
    await message.answer("✅ Обращение принято. Ожидайте ответа.", reply_markup=main_kb)

# --- ОФОРМЛЕНИЕ ЗАКАЗА ---
@dp.message(F.text == "📝 Оформить заказ")
async def order_start(message: Message, state: FSMContext):
    uid = message.from_user.id
    last_order, banned, _, _ = get_user(uid)
    if banned: return
    if int(time.time()) - last_order < COOLDOWN:
        await message.answer("Вы уже оставляли заявку недавно."); return
    await state.set_state(OrderForm.filter_q)
    await message.answer("Для чего нужна презентация?", reply_markup=filter_keyboard(), parse_mode="HTML")

@dp.callback_query(OrderForm.filter_q, F.data == "f_business")
async def filter_business(call: CallbackQuery, state: FSMContext):
    await state.update_data(prepay_amount=100)
    await state.set_state(OrderForm.description)
    await call.message.edit_text("💼 Опишите заказ: тема, для кого, сроки, пожелания. Вы можете прикрепить файлы (примеры дизайна).")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_study")
async def filter_study(call: CallbackQuery, state: FSMContext):
    await state.update_data(prepay_amount=100)
    await state.set_state(OrderForm.description)
    await call.message.edit_text("🎓 Опишите заказ: тема, предмет, сроки. Вы можете прикрепить файлы (примеры).")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_package")
async def show_packages(call: CallbackQuery):
    await call.message.edit_text("Выберите пакет:", reply_markup=package_keyboard())
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_back")
async def filter_back(call: CallbackQuery):
    await call.message.edit_text("Для чего нужна презентация?", reply_markup=filter_keyboard(), parse_mode="HTML")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data.startswith("pkg_"))
async def package_selected(call: CallbackQuery, state: FSMContext):
    pkg = call.data.split("_")[1]
    await state.update_data(package=f"{pkg} презентаций", prepay_amount=0)
    await state.set_state(OrderForm.description)
    await call.message.edit_text(f"Вы выбрали пакет: <b>{pkg} презентаций</b>.\n\nОпишите детали и прикрепите файлы, если есть.", parse_mode="HTML")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_no")
async def filter_fail(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text("Понятно. Возвращайтесь, если понадобится помощь!")

# --- ПРИЕМ ТЕКСТА ИЛИ ФАЙЛОВ ---
@dp.message(OrderForm.description)
async def get_description(message: Message, state: FSMContext):
    uid = message.from_user.id
    data = await state.get_data()
    
    if message.text and len(message.text) < 15:
        await message.answer("Слишком коротко. Опишите заказ подробнее."); return
    if not message.text and not message.photo and not message.document:
        await message.answer("Пожалуйста, напишите текст или прикрепите файл."); return

    set_last_order(uid, int(time.time()))
    await state.clear()

    user = message.from_user
    package_info = f"\n🎁 <b>Пакет:</b> {data['package']}" if 'package' in data else ""
    admin_text = f"📩 <b>Детали заказа</b>\n\n👤 {user.full_name} (@{user.username})\n🆔 <code>{user.id}</code>{package_info}\n\n📦 <b>ТЗ:</b>\n{message.text or '[Файл без текста]'}"
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{uid}")]])
    
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=ban_kb, parse_mode="HTML")
    
    if message.photo:
        await bot.send_photo(ADMIN_ID, message.photo[-1].file_id, caption="📎 Прикрепленное фото (референс)")
    elif message.document:
        await bot.send_document(ADMIN_ID, message.document.file_id, caption="📎 Прикрепленный документ")

    # Создаем запись о заказе со статусом "Ожидает предоплаты"
    create_order(uid)

    if data.get('prepay_amount', 0) == 0:
        await message.answer("Благодарю Вас! Детали получены. Я свяжусь с Вами в ближайшее время.", reply_markup=main_kb)
        return

    await state.update_data(description=message.text or "Файл прикреплен", user_id=uid)
    await state.set_state(OrderForm.waiting_prepayment)
    await message.answer(
        f"Благодарю Вас! ТЗ принято.\n\nДля начала работы внесите предоплату <b>100 рублей</b>.\n\n"
        f"💳 <b>СберБанк:</b> <code>{SBER_PHONE}</code>\n\nПосле перевода нажмите кнопку:",
        reply_markup=prepay_keyboard(), parse_mode="HTML"
    )

# --- ПРЕДОПЛАТА И ОПЛАТА ---
@dp.callback_query(OrderForm.waiting_prepayment, F.data == "prepay_done")
async def prepay_done(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    user = call.from_user
    admin_text = f"💰 <b>КЛИЕНТ ВНЕС ПРЕДОПЛАТУ 100 руб.</b>\n\n👤 {user.full_name} (@{user.username})\n🆔 <code>{user.id}</code>\n\n📦 <b>ТЗ:</b>\n{data['description']}"
    manage_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Подтвердить предоплату", callback_data=f"admin_confirm_prepay_{user.id}")], [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{user.id}")]])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=manage_kb, parse_mode="HTML")
    await call.message.answer("✅ Благодарю! Проверяю поступление средств. Ожидайте.", reply_markup=main_kb)
    await call.answer()

@dp.callback_query(F.data.startswith("admin_confirm_prepay_"))
async def admin_confirm_prepay(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target_uid = int(call.data.split("_")[3])
    
    # Обновляем статус
    update_order_status(target_uid, "В работе")
    
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Предоплата для {target_uid} подтверждена.")
    client_text = "🎉 <b>Предоплата зачислена!</b>\n\nЯ приступил(а) к работе. Как только всё будет готово, пришлю файлы и реквизиты для окончательной оплаты."
    try: await bot.send_message(target_uid, client_text, parse_mode="HTML")
    except: pass
    ready_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📦 Заказ готов", callback_data=f"admin_order_ready_{target_uid}")]])
    await call.message.answer(f"Когда работа будет закончена, нажмите кнопку:", reply_markup=ready_kb)
    await call.answer()

@dp.callback_query(F.data.startswith("admin_order_ready_"))
async def admin_order_ready(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    target_uid = int(call.data.split("_")[3])
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer("Введите итоговую сумму к оплате (число):")
    await state.set_state("waiting_for_final_price")
    await state.update_data(target_uid=target_uid)
    await call.answer()

@dp.message(F.text.regexp(r'^\d+$'))
async def admin_input_price(message: Message, state: FSMContext):
    if await state.get_state() != "waiting_for_final_price" or message.from_user.id != ADMIN_ID: return
    price = message.text
    data = await state.get_data()
    target_uid = data['target_uid']
    await state.clear()
    
    # Обновляем статус
    update_order_status(target_uid, "Готов, ожидает оплаты", price)
    
    client_text = f"📦 <b>Ваш заказ готов!</b>\n\nСумма к оплате остатка: <b>{price} руб.</b>\n\n💳 <b>СберБанк:</b> <code>{SBER_PHONE}</code>\n\nПосле перевода нажмите кнопку:"
    pay_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Я оплатил(а)", callback_data="full_pay_done")]])
    try: await bot.send_message(target_uid, client_text, reply_markup=pay_kb, parse_mode="HTML")
    except: pass
    await message.answer(f"✅ Уведомление отправлено клиенту {target_uid}.")

@dp.callback_query(F.data == "full_pay_done")
async def client_full_pay_done(call: CallbackQuery):
    user = call.from_user
    admin_text = f"💰 <b>КЛИЕНТ ОПЛАТИЛ ЗАКАЗ!</b>\n\n👤 {user.full_name}\n🆔 <code>{user.id}</code>\n\nПроверьте средства."
    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"admin_confirm_full_{user.id}")]])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=confirm_kb, parse_mode="HTML")
    await call.message.answer("⏳ Благодарю! Проверяю поступление средств.", reply_markup=main_kb)
    await call.answer()

@dp.callback_query(F.data.startswith("admin_confirm_full_"))
async def admin_confirm_full(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target_uid = int(call.data.split("_")[3])
    
    # Обновляем статус
    update_order_status(target_uid, "Завершен")
    
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Оплата для {target_uid} подтверждена.")
    client_text = "🎉 <b>Оплата получена! Заказ закрыт.</b>\n\nСпасибо за доверие! Буду рад(а) помочь снова."
    try: await bot.send_message(target_uid, client_text, parse_mode="HTML")
    except: pass
    await call.answer()

# --- БАН ---
@dp.callback_query(F.data.startswith("ban_"))
async def ban_user(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target = int(call.data.split("_")[1])
    set_banned(target, 1)
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"🚫 Пользователь {target} забанен. Посмотреть список: /bans")
    await call.answer("Готово")

# --- ЗАПУСК ---
async def main():
    asyncio.create_task(reminder_task())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())