import asyncio
import logging
import time
import sqlite3
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, CommandObject, Command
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
REMINDER_TIME = 900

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
        username TEXT,
        referrer_id INTEGER DEFAULT 0,
        invited_count INTEGER DEFAULT 0,
        discount INTEGER DEFAULT 0,
        invited_by_order INTEGER DEFAULT 0,
        created_at INTEGER DEFAULT 0
    )""")
    db.commit()
except sqlite3.OperationalError:
    pass

try:
    db.execute("ALTER TABLE users ADD COLUMN created_at INTEGER DEFAULT 0")
    db.commit()
except sqlite3.OperationalError:
    pass

try:
    db.execute("""CREATE TABLE IF NOT EXISTS orders (
        user_id INTEGER PRIMARY KEY,
        status TEXT,
        price TEXT DEFAULT '0'
    )""")
    db.commit()
except: pass

def get_user(uid):
    cur = db.execute("SELECT last_order, banned, last_feedback, last_support, referrer_id, invited_count, discount, created_at FROM users WHERE user_id=?", (uid,))
    row = cur.fetchone()
    if not row:
        now = int(time.time())
        db.execute("INSERT INTO users (user_id, created_at) VALUES (?, ?)", (uid, now))
        db.commit()
        return (0, 0, 0, 0, 0, 0, 0, now)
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

def create_order(uid):
    db.execute("INSERT INTO orders (user_id, status) VALUES (?, 'Ожидает предоплаты') "
               "ON CONFLICT(user_id) DO UPDATE SET status='Ожидает предоплаты'", (uid,))
    db.commit()

def update_order_status(uid, status, price="0"):
    db.execute("UPDATE orders SET status=?, price=? WHERE user_id=?", (status, price, uid))
    db.commit()

def get_order_status(uid):
    cur = db.execute("SELECT status, price FROM orders WHERE user_id=?", (uid,))
    return cur.fetchone()

def get_all_active_orders():
    cur = db.execute("SELECT o.user_id, u.name, u.username, o.status, o.price FROM orders o JOIN users u ON o.user_id = u.user_id WHERE o.status != 'Завершен'")
    return cur.fetchall()

def register_referral(new_uid, ref_uid):
    if new_uid == ref_uid: 
        return None
    
    cur = db.execute("SELECT referrer_id, created_at FROM users WHERE user_id=?", (new_uid,))
    row = cur.fetchone()
    
    if row:
        referrer_id, created_at = row
        now = int(time.time())
        if now - created_at > 3600: return None
        if referrer_id != 0: return None
        return None

    now = int(time.time())
    db.execute("INSERT INTO users (user_id, referrer_id, invited_count, created_at) VALUES (?, ?, 1, ?)", (new_uid, ref_uid, now))
    db.execute("UPDATE users SET invited_count = invited_count + 1 WHERE user_id=?", (ref_uid,))
    db.commit()

    cur = db.execute("SELECT invited_count, discount FROM users WHERE user_id=?", (ref_uid,))
    invited_count, discount = cur.fetchone()
    
    if invited_count >= 5 and discount == 0:
        db.execute("UPDATE users SET discount=20 WHERE user_id=?", (ref_uid,))
        db.commit()
        return "20"
    return None

def check_referral_order(new_uid):
    cur = db.execute("SELECT referrer_id, invited_by_order FROM users WHERE user_id=?", (new_uid,))
    ref_uid, invited_by_order = cur.fetchone()
    
    if ref_uid != 0 and invited_by_order == 0:
        db.execute("UPDATE users SET invited_by_order=1 WHERE user_id=?", (new_uid,))
        db.execute("UPDATE users SET discount=50 WHERE user_id=?", (ref_uid,))
        db.commit()
        return ref_uid
    return None

# --- СОСТОЯНИЯ ---
class OrderForm(StatesGroup):
    filter_q = State()
    description = State()
    waiting_prepayment = State()

class FeedbackForm(StatesGroup):
    waiting_feedback = State()

class SupportForm(StatesGroup):
    waiting_support = State()

class AdminBroadcast(StatesGroup):
    waiting_text = State()

class AdminReply(StatesGroup):
    waiting_reply = State()

class ClientReply(StatesGroup):
    waiting_reply = State()

# --- КЛАВИАТУРЫ ---
main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📝 Оформить заказ")]],
    resize_keyboard=True
)

def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="back_to_menu")]
    ])

def get_start_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 Мой заказ", callback_data="my_order"),
            InlineKeyboardButton(text="🎁 Приведи друга", callback_data="referral_menu")
        ],
        [
            InlineKeyboardButton(text="🌟 Отзывы", url="https://t.me/sIideotziv"),
            InlineKeyboardButton(text="✍️ Оставить отзыв", callback_data="leave_feedback")
        ],
        [
            InlineKeyboardButton(text="⏱ Сроки", callback_data="menu_deadlines"),
            InlineKeyboardButton(text="❗ Важная информация", callback_data="important_info")
        ],
        [
            InlineKeyboardButton(text="🆘 Тех. поддержка", callback_data="support_start")
        ]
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

def client_reply_kb(target_uid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✉️ Ответить администрации", callback_data=f"client_reply_{target_uid}")]
    ])

# --- ФОНОВАЯ ЗАДАЧА ---
async def reminder_task():
    while True:
        await asyncio.sleep(60)
        now = int(time.time())
        cur = db.execute("""
            SELECT u.user_id FROM users u 
            LEFT JOIN orders o ON u.user_id = o.user_id 
            WHERE u.last_order > 0 AND u.last_order < ? AND (o.status IS NULL OR o.status != 'Завершен')
        """, (now - REMINDER_TIME,))
        users = cur.fetchall()
        for (uid,) in users:
            state = dp.fsm.get_context(bot=bot, chat_id=uid, user_id=uid)
            current_state = await state.get_state()
            if current_state is None:
                try:
                    await bot.send_message(uid, "⚠️ Вы начали оформлять заказ, но не закончили. Если у вас возникли вопросы, напишите в тех. поддержку!")
                    set_last_order(uid, 0)
                except: pass

# --- СТАРТ ---
@dp.message(CommandStart(deep_link=True))
async def start_ref(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    ref_arg = command.args 
    is_self_referral = False
    
    if ref_arg and ref_arg.startswith("ref_"):
        try:
            ref_uid = int(ref_arg.split("_")[1])
            if ref_uid == uid:
                is_self_referral = True
            else:
                discount_status = register_referral(uid, ref_uid)
                if discount_status == "20":
                    try:
                        await bot.send_message(ref_uid, "🎉 <b>Поздравляем!</b>\n\nВы пригласили 5 друзей и получаете <b>скидку 20%</b> на следующую презентацию!", parse_mode="HTML")
                    except: pass
        except Exception as e:
            print(f"Ошибка при обработке реферала: {e}")

    update_user_info(uid, message.from_user.full_name, message.from_user.username)
    _, banned, _, _, _, _, _, _ = get_user(uid)
    if banned: return
    
    if is_self_referral:
        await message.answer("😉 <b>Ого, это же ваша собственная ссылка!</b>\n\nХитро, но так рефералы не засчитываются. Перешлите её друзьям, чтобы получить скидку!", parse_mode="HTML")
    else:
        await message.answer("👋 Здравствуйте! Вы попали в бота по приглашению друга. Добро пожаловать!", reply_markup=main_kb)
    await message.answer("Выберите действие:", reply_markup=get_start_menu())

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    update_user_info(uid, message.from_user.full_name, message.from_user.username)
    _, banned, _, _, _, _, _, _ = get_user(uid)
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

# --- ВОЗВРАТ В МЕНЮ ---
@dp.callback_query(F.data == "back_to_menu")
async def back_to_main_menu(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.delete()
    await call.message.answer("Главное меню:", reply_markup=get_start_menu())
    await call.answer()

# --- МОЙ ЗАКАЗ ---
@dp.callback_query(F.data == "my_order")
async def my_order_status(call: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = call.from_user.id
    order = get_order_status(uid)
    if not order:
        await call.message.answer("У Вас пока нет активных заказов.")
        await call.answer()
        return
    status, price = order
    text = f"📊 <b>Статус Вашего заказа:</b>\n\n"
    if status == "Ожидает предоплаты":
        text += "🕒 <b>Ожидает предоплаты.</b>"
    elif status == "В работе":
        text += "⚙️ <b>В работе.</b>"
    elif status == "Готов, ожидает оплаты":
        text += f"📦 <b>Готов, ожидает оплаты.</b> Сумма: <b>{price} руб.</b>"
    elif status == "Завершен":
        text += "✅ <b>Завершен.</b>"
    await call.message.delete()
    await call.message.answer(text, parse_mode="HTML", reply_markup=back_keyboard())
    await call.answer()

# --- АДМИН КОМАНДЫ ---
@dp.message(Command("orders"))
async def show_orders(message: Message):
    if message.from_user.id != ADMIN_ID: return
    orders = get_all_active_orders()
    if not orders:
        await message.answer("Сейчас нет активных заказов.")
        return
    for uid, name, username, status, price in orders:
        text = (
            f"👤 <b>{name}</b> (@{username}) | ID: <code>{uid}</code>\n"
            f"📌 Статус: <b>{status}</b>\n"
        )
        if status == "Готов, ожидает оплаты":
            text += f"💰 Сумма: <b>{price} руб.</b>\n"
        
        kb_list = []
        if status == "Ожидает предоплаты":
            kb_list.append([InlineKeyboardButton(text=f"✅ Подтвердить предоплату", callback_data=f"admin_confirm_prepay_{uid}")])
        elif status == "В работе":
            kb_list.append([InlineKeyboardButton(text=f"📦 Заказ готов", callback_data=f"admin_order_ready_{uid}")])
        elif status == "Готов, ожидает оплаты":
            kb_list.append([InlineKeyboardButton(text=f"✅ Подтвердить оплату", callback_data=f"admin_confirm_full_{uid}")])
        
        kb_list.append([InlineKeyboardButton(text="✉️ Ответить клиенту", callback_data=f"admin_reply_{uid}")])
        kb = InlineKeyboardMarkup(inline_keyboard=kb_list)
        
        await message.answer(text, reply_markup=kb, parse_mode="HTML")

@dp.message(Command("stats"))
async def show_stats(message: Message):
    if message.from_user.id != ADMIN_ID: return
    total_users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    active_orders = db.execute("SELECT COUNT(*) FROM orders WHERE status != 'Завершен'").fetchone()[0]
    completed_orders = db.execute("SELECT COUNT(*) FROM orders WHERE status = 'Завершен'").fetchone()[0]
    discounts_count = db.execute("SELECT COUNT(*) FROM users WHERE discount > 0").fetchone()[0]
    banned_count = db.execute("SELECT COUNT(*) FROM users WHERE banned = 1").fetchone()[0]
    
    text = (
        "📊 <b>Статистика бота:</b>\n\n"
        f"👥 Всего пользователей: <b>{total_users}</b>\n"
        f"🔄 Активных заказов: <b>{active_orders}</b>\n"
        f"✅ Завершено заказов: <b>{completed_orders}</b>\n"
        f"🎁 Людей со скидкой: <b>{discounts_count}</b>\n"
        f"🚫 Забанено: <b>{banned_count}</b>"
    )
    await message.answer(text, parse_mode="HTML")

@dp.message(Command("find"))
async def find_user(message: Message):
    if message.from_user.id != ADMIN_ID: return
    args = message.text.split()
    if len(args) < 2:
        await message.answer("Использование: <code>/find ID</code> или <code>/find @username</code>", parse_mode="HTML")
        return
    query = args[1].replace("@", "")
    if query.isdigit():
        cur = db.execute("SELECT user_id, name, username, discount, banned, referrer_id FROM users WHERE user_id=?", (int(query),))
    else:
        cur = db.execute("SELECT user_id, name, username, discount, banned, referrer_id FROM users WHERE username=?", (query,))
    user = cur.fetchone()
    if not user:
        await message.answer("Пользователь не найден.")
        return
    uid, name, username, discount, banned, referrer_id = user
    order = get_order_status(uid)
    
    text = (
        f"👤 <b>Информация о клиенте:</b>\n\n"
        f"Имя: <b>{name}</b>\n"
        f"Юзернейм: @{username}\n"
        f"ID: <code>{uid}</code>\n"
        f"Скидка: <b>{discount}%</b>\n"
        f"Статус: {'🚫 Забанен' if banned else '✅ Активен'}\n"
        f"Пригласил людей: {db.execute('SELECT invited_count FROM users WHERE user_id=?', (uid,)).fetchone()[0]}\n"
    )
    if order:
        text += f"📦 Заказ: <b>{order[0]}</b> (Сумма: {order[1]} руб.)\n"
    else:
        text += "📦 Активных заказов нет.\n"
    
    reply_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✉️ Написать клиенту", callback_data=f"admin_reply_{uid}")]])
    await message.answer(text, reply_markup=reply_kb, parse_mode="HTML")

@dp.message(Command("reset"))
async def reset_cooldown(message: Message):
    if message.from_user.id != ADMIN_ID: return
    args = message.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await message.answer("Использование: <code>/reset ID</code>", parse_mode="HTML")
        return
    target_uid = int(args[1])
    set_last_order(target_uid, 0)
    set_last_feedback(target_uid, 0)
    set_last_support(target_uid, 0)
    await message.answer(f"✅ Все кулдауны для пользователя {target_uid} сброшены.")

@dp.message(Command("broadcast"))
async def broadcast_start(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    await state.set_state(AdminBroadcast.waiting_text)
    await message.answer("Введите текст для рассылки всем пользователям:")

@dp.message(AdminBroadcast.waiting_text)
async def broadcast_send(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    text = message.text
    await state.clear()
    users = db.execute("SELECT user_id FROM users WHERE banned = 0").fetchall()
    success = 0
    fail = 0
    await message.answer(f"Начинаю рассылку для {len(users)} пользователей...")
    for (uid,) in users:
        try:
            await bot.send_message(uid, text)
            success += 1
            await asyncio.sleep(0.05)
        except:
            fail += 1
    await message.answer(f"✅ Рассылка завершена!\nУспешно: {success}\nОшибок: {fail}")

@dp.message(Command("work"))
async def show_work(message: Message):
    if message.from_user.id != ADMIN_ID: return
    cur = db.execute("SELECT o.user_id, u.name, u.username FROM orders o JOIN users u ON o.user_id = u.user_id WHERE o.status = 'В работе'")
    work_orders = cur.fetchall()
    if not work_orders:
        await message.answer("Нет заказов в работе.")
        return
    text = "⚙️ <b>Заказы в работе:</b>\n\n"
    for uid, name, username in work_orders:
        text += f"👤 {name} (@{username}) | <code>{uid}</code>\n"
    await message.answer(text, parse_mode="HTML")

@dp.message(Command("help"))
async def show_help(message: Message):
    if message.from_user.id != ADMIN_ID: return
    text = (
        "🛠 <b>Админ-команды:</b>\n\n"
        "/orders — Список всех активных заказов\n"
        "/work — Только те, что в работе\n"
        "/stats — Статистика бота\n"
        "/find ID или @username — Найти клиента\n"
        "/reset ID — Сбросить кулдаун\n"
        "/broadcast — Сделать рассылку\n"
        "/bans — Список забаненных\n"
        "/discounts — Кто имеет скидку"
    )
    await message.answer(text, parse_mode="HTML")

# --- ОТВЕТ АДМИНА КЛИЕНТУ ---
@dp.callback_query(F.data.startswith("admin_reply_"))
async def admin_reply_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return
    target_uid = int(call.data.split("_")[2])
    await state.set_state(AdminReply.waiting_reply)
    await state.update_data(target_uid=target_uid)
    await call.message.answer(f"Введите текст, который хотите отправить клиенту {target_uid}:")
    await call.answer()

@dp.message(AdminReply.waiting_reply)
async def admin_reply_send(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    data = await state.get_data()
    target_uid = data['target_uid']
    text = message.text
    await state.clear()
    
    try:
        await bot.send_message(
            target_uid, 
            f"💬 <b>Сообщение от администрации:</b>\n\n{text}", 
            reply_markup=client_reply_kb(target_uid),
            parse_mode="HTML"
        )
        await message.answer(f"✅ Сообщение успешно отправлено клиенту {target_uid}.")
    except Exception as e:
        await message.answer(f"❌ Ошибка при отправке: {e}")

# --- ОТВЕТ КЛИЕНТА АДМИНУ ---
@dp.callback_query(F.data.startswith("client_reply_"))
async def client_reply_start(call: CallbackQuery, state: FSMContext):
    target_admin_uid = int(call.data.split("_")[2])
    await state.set_state(ClientReply.waiting_reply)
    await state.update_data(target_admin_uid=target_admin_uid)
    await call.message.answer("✍️ <b>Напишите ваш ответ:</b>", parse_mode="HTML")
    await call.answer()

@dp.message(ClientReply.waiting_reply)
async def client_reply_send(message: Message, state: FSMContext):
    data = await state.get_data()
    target_admin_uid = data.get('target_admin_uid')
    text = message.text
    await state.clear()
    
    user = message.from_user
    admin_text = (
        f"📩 <b>Ответ от клиента!</b>\n\n"
        f"👤 <b>{user.full_name}</b> (@{user.username})\n"
        f"🆔 <code>{user.id}</code>\n\n"
        f"💬 <b>Текст:</b>\n{text}"
    )
    
    reply_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✉️ Ответить клиенту", callback_data=f"admin_reply_{user.id}")],
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{user.id}")]
    ])
    
    try:
        await bot.send_message(ADMIN_ID, admin_text, reply_markup=reply_kb, parse_mode="HTML")
        await message.answer("✅ Ваше сообщение отправлено администрации. Ожидайте ответа.", reply_markup=main_kb)
    except Exception as e:
        await message.answer(f"❌ Не удалось отправить сообщение: {e}")

# --- МЕГА АВТООТВЕТЧИК ---
@dp.message(SupportForm.waiting_support)
async def support_receive(message: Message, state: FSMContext):
    await state.clear()
    user_text = message.text.lower()
    
    # Огромный список сценариев
    bot_answer = None
    
    if any(word in user_text for word in ["привет", "здравств", "добрый день", "добрый вечер"]):
        bot_answer = "Здравствуйте! Чем я могу Вам помочь?"
    elif any(word in user_text for word in ["цена", "стоимость", "сколько стоит", "прайс", "почем"]):
        bot_answer = "Стоимость зависит от количества слайдов и сложности. Ознакомьтесь с ценами в меню «❗ Важная информация»."
    elif any(word in user_text for word in ["оплат", "сбер", "перевод", "реквизит", "карта", "куда платить", "оплатить"]):
        bot_answer = f"Оплата производится на карту Сбербанка: <code>{SBER_PHONE}</code>. После перевода нажмите кнопку «Я оплатил»."
    elif any(word in user_text for word in ["срок", "когда", "быстро", "время", "готово", "успеешь"]):
        bot_answer = "Сроки: до 2 часов на презентацию, до 1.5 часов на текст. Если нужно срочно — пишите, постараюсь успеть."
    elif any(word in user_text for word in ["предоплат", "аванс", "100"]):
        bot_answer = "Предоплата составляет 100 рублей. Она нужна для резерва времени. Остальная сумма — после сдачи работы."
    elif any(word in user_text for word in ["правк", "переделать", "изменить", "не нравится", "доработ"]):
        bot_answer = "Мы вносим правки абсолютно бесплатно, пока вы не скажете, что результат вас полностью устраивает."
    elif any(word in user_text for word in ["гарант", "кидалово", "обман", "доверие", "лохотрон"]):
        bot_answer = "Мы работаем честно. Сначала вы вносите предоплату 100 руб., затем мы делаем работу. Полную сумму вы платите только после проверки презентации."
    elif any(word in user_text for word in ["исходник", "pptx", "powerpoint", "редактировать", "ворд", "pdf"]):
        bot_answer = "По умолчанию отдаем PDF. Если нужен файл PowerPoint (.pptx) — напишите об этом в ТЗ при заказе."
    elif any(word in user_text for word in ["скидк", "реферал", "друг", "промокод", "акция"]):
        bot_answer = "У нас есть партнерская программа! Пригласите 5 друзей и получите скидку 20%. Если они закажут — скидка вырастет до 50%. Подробности в меню «🎁 Приведи друга»."
    elif any(word in user_text for word in ["спасибо", "пока", "до свид", "благодар"]):
        bot_answer = "Всегда рад помочь! Если появятся еще вопросы — обращайтесь."
    elif any(word in user_text for word in ["как заказать", "оформить", "хочу заказ", "сделать заказ", "заказ"]):
        bot_answer = "Чтобы сделать заказ, нажмите кнопку «📝 Оформить заказ» внизу экрана и следуйте инструкциям."
    elif any(word in user_text for word in ["дизайн", "красиво", "стиль", "шаблон"]):
        bot_answer = "Мы делаем современные и стильные презентации. Примеры можно посмотреть в нашем канале с отзывами (кнопка «🌟 Отзывы»)."
    elif any(word in user_text for word in ["тема", "о чем", "не знаю", "придумать"]):
        bot_answer = "Если у вас нет темы, напишите мне вашу сферу деятельности или предмет, я предложу несколько вариантов."
    elif any(word in user_text for word in ["защита", "диплом", "курсовая", "вуз", "универ", "колледж"]):
        bot_answer = "Мы делаем презентации для защит дипломов, курсовых и проектов. Учтем требования вашего вуза и методички."
    elif any(word in user_text for word in ["бизнес", "инвестор", "компания", "фирма", "работодатель"]):
        bot_answer = "Мы создаем бизнес-презентации для инвесторов, руководства и сотрудников. Сделаем строго и профессионально."
    elif any(word in user_text for word in ["слайд", "сколько слайдов", "много"]):
        bot_answer = "Количество слайдов не ограничено. Вы говорите, сколько нужно — мы делаем."
    elif any(word in user_text for word in ["бонус", "подарок", "бесплатно"]):
        bot_answer = "При заказе пакета у нас есть бонус — следующие 5 слайдов бесплатно. А если пригласите друга — скидка 20%."
    elif any(word in user_text for word in ["связь", "телефон", "позвонить", "написать"]):
        bot_answer = "Все общение происходит в этом боте. Можете задать вопрос прямо здесь."
    elif any(word in user_text for word in ["отзыв", "почитать", "мнение"]):
        bot_answer = "Отзывы вы можете найти в нашем канале по кнопке «🌟 Отзывы»."
    elif any(word in user_text for word in ["админ", "вы кто", "кто вы", "человек"]):
        bot_answer = "Я бот-помощник. Если вам нужен живой человек, я передам вопрос администрации, и они скоро ответят."
    elif any(word in user_text for word in ["не работает", "глючит", "ошибка", "баг"]):
        bot_answer = "Приношу извинения за неудобства. Передал информацию администрации, они проверят и исправят."
    
    # Отправляем копию тебе
    admin_text = f"🆘 <b>ВОПРОС В ПОДДЕРЖКУ</b>\n\n👤 {message.from_user.full_name} (@{message.from_user.username})\n🆔 <code>{message.from_user.id}</code>\n\n💬 {message.text}"
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✉️ Ответить клиенту", callback_data=f"admin_reply_{message.from_user.id}")],
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{message.from_user.id}")]
    ])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=ban_kb, parse_mode="HTML")

    if bot_answer:
        # Бот понял вопрос и отвечает
        await message.answer(f"🤖 <b>Автоответчик:</b>\n\n{bot_answer}", parse_mode="HTML", reply_markup=main_kb)
        await bot.send_message(ADMIN_ID, "🤖 Бот сам ответил на вопрос (см. выше).")
    else:
        # Бот не понял (ИСПРАВЛЕНА ОШИБКА С ТЕГАМИ)
        await message.answer(
            "🤖 <b>Я не совсем понял ваш вопрос.</b>\n\n"
            "Передал его администрации. Пожалуйста, ожидайте ответа, я скоро подключусь.",
            reply_markup=main_kb,
            parse_mode="HTML"
        )
        set_last_support(message.from_user.id, int(time.time()))

# --- ОБНОВЛЕННЫЕ ОБРАБОТЧИКИ БИЗНЕСА И УЧЕБЫ ---
@dp.callback_query(OrderForm.filter_q, F.data == "f_business")
async def filter_business(call: CallbackQuery, state: FSMContext):
    await state.update_data(prepay_amount=100)
    await state.set_state(OrderForm.description)
    await call.message.edit_text(
        "💼 <b>Отлично! Теперь опишите Ваш заказ, чтобы я мог сразу приступить к работе.</b>\n\n"
        "Пожалуйста, ответьте на несколько вопросов (можно одним сообщением):\n"
        "1️⃣ <b>Тема:</b> О чем будет презентация?\n"
        "2️⃣ <b>Количество слайдов:</b> Примерно сколько нужно?\n"
        "3️⃣ <b>Сроки:</b> К какому числу или времени нужно?\n"
        "4️⃣ <b>Пожелания:</b> Есть ли примеры дизайна, цвета, которые вам нравятся? Можете прикрепить файлы.\n\n"
        "Напишите всё в одном сообщении, и я сразу скажу точную стоимость.",
        parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_study")
async def filter_study(call: CallbackQuery, state: FSMContext):
    await state.update_data(prepay_amount=100)
    await state.set_state(OrderForm.description)
    await call.message.edit_text(
        "🎓 <b>Отлично! Опишите Ваш учебный заказ.</b>\n\n"
        "Пожалуйста, ответьте на несколько вопросов (можно одним сообщением):\n"
        "1️⃣ <b>Тема:</b> Тема диплома, курсовой или предмета?\n"
        "2️⃣ <b>Количество слайдов:</b> Сколько нужно для защиты?\n"
        "3️⃣ <b>Сроки:</b> Когда у вас защита или сдача?\n"
        "4️⃣ <b>Пожелания:</b> Вуз, методичка, примеры оформления (можете прикрепить файл).\n\n"
        "Напишите всё в одном сообщении, и я сразу скажу точную стоимость.",
        parse_mode="HTML"
    )
    await call.answer()

# --- ОСТАЛЬНЫЕ ОБРАБОТЧИКИ ---
@dp.callback_query(F.data == "important_info")
async def show_important_info(call: CallbackQuery, state: FSMContext):
    await state.clear()
    text = (
        "❗ <b>Важная информация перед заказом</b>\n\n"
        "💸 <b>По поводу цены:</b>\n"
        "Итоговая стоимость зависит от количества слайдов, сложности дизайна и сроков. Чем больше слайдов и чем быстрее нужно — тем выше цена. Мы всегда говорим финальную сумму до начала работы.\n\n"
        "✏️ <b>Насчет правок:</b>\n"
        "Мы вносим правки абсолютно <b>бесплатно</b>, пока вы не скажете, что результат вас полностью устраивает.\n\n"
        "📁 <b>Про исходники:</b>\n"
        "По умолчанию отдаем готовую презентацию в PDF. Если нужен файл PowerPoint (.pptx) для редактирования — напишите об этом в ТЗ при заказе.\n\n"
        "🎁 <b>Насчет пакетов презентаций:</b>\n"
        "Вся наша команда (нас двое) работает над вашим заказом. Пакет у нас работает по системе: вы покупаете основную презентацию, и <b>следующие 5 слайдов к ней идут абсолютно бесплатно!</b> Это отличный способ сделать объемную работу выгоднее.\n\n"
        "🤝 <b>Насчет предоплаты и отмены:</b>\n"
        "Предоплата (100 руб.) — это резерв времени. Если вы передумали уже ПОСЛЕ того, как мы сделали презентацию — предоплата не возвращается. Это честно: мы потратили свое время и силы на ваш заказ.\n\n"
        "💬 <b>Связь:</b>\n"
        "Иногда мы можем отвечать не мгновенно (ночью или когда рисуем слайды). Все вопросы решаем в чате, либо через тех. поддержку.\n\n"
        "Надеемся на понимание! ✊"
    )
    await call.message.delete()
    await call.message.answer(text, parse_mode="HTML", reply_markup=back_keyboard())
    await call.answer()

@dp.callback_query(F.data == "support_start")
async def support_start(call: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = call.from_user.id
    _, banned, _, last_support, _, _, _, _ = get_user(uid)
    if banned: return
    if int(time.time()) - last_support < COOLDOWN:
        await call.answer("Подождите немного перед новым обращением.", show_alert=True); return
    await state.set_state(SupportForm.waiting_support)
    await call.message.delete()
    await call.message.answer("🆘 <b>Тех. поддержка</b>\n\nОпишите проблему, и я постараюсь помочь вам автоматически.", parse_mode="HTML", reply_markup=back_keyboard())
    await call.answer()

@dp.callback_query(F.data == "leave_feedback")
async def feedback_start(call: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = call.from_user.id
    _, banned, last_feedback, _, _, _, _, _ = get_user(uid)
    if banned: return
    if int(time.time()) - last_feedback < COOLDOWN:
        await call.answer("Подождите немного перед новым отзывом.", show_alert=True); return
    await state.set_state(FeedbackForm.waiting_feedback)
    await call.message.delete()
    await call.message.answer("✍️ <b>Напишите Ваш отзыв</b>", parse_mode="HTML", reply_markup=back_keyboard())
    await call.answer()

@dp.message(F.text == "📝 Оформить заказ", SupportForm.waiting_support)
async def support_cancel_order(message: Message, state: FSMContext):
    await state.clear()
    await order_start(message, state)

@dp.message(F.text == "📝 Оформить заказ", FeedbackForm.waiting_feedback)
async def feedback_cancel_order(message: Message, state: FSMContext):
    await state.clear()
    await order_start(message, state)

@dp.callback_query(F.data == "referral_menu")
async def referral_menu(call: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = call.from_user.id
    bot_info = await bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{uid}"
    _, _, _, _, _, invited_count, discount, _ = get_user(uid)
    text = (
        "🎁 <b>Партнерская программа</b>\n\n"
        "Приглашайте друзей и получайте скидки!\n\n"
        f"👥 Вы пригласили: <b>{invited_count} чел.</b>\n"
    )
    if discount > 0:
        text += f"🎉 Ваша текущая скидка: <b>{discount}%</b>\n\n"
    else:
        text += "\n"
    text += (
        "📌 <b>Как это работает:</b>\n"
        "1. Пригласите 5 друзей по вашей ссылке -> получите скидку 20%.\n"
        "2. Если кто-то из них закажет презентацию -> ваша скидка вырастет до 50%!\n\n"
        f"🔗 <b>Ваша ссылка:</b>\n<code>{ref_link}</code>"
    )
    await call.message.delete()
    await call.message.answer(text, parse_mode="HTML", reply_markup=back_keyboard())
    await call.answer()

@dp.callback_query(F.data == "menu_deadlines")
async def show_deadlines(call: CallbackQuery, state: FSMContext):
    await state.clear()
    text = "<b>⏱ Сроки выполнения</b>\n\nТекстовые документы: <b>до 1,5 часов</b>.\nПрезентации: <b>до 2 часов</b>."
    try:
        with open("deadlines.jpg", "rb") as f:
            photo_file = BufferedInputFile(f.read(), filename="deadlines.jpg")
        await call.message.delete()
        await call.message.answer_photo(photo=photo_file, caption=text, parse_mode="HTML", reply_markup=back_keyboard())
    except FileNotFoundError:
        await call.message.delete()
        await call.message.answer(text, parse_mode="HTML", reply_markup=back_keyboard())
    await call.answer()

@dp.message(Command("discounts"))
async def show_discounts(message: Message):
    if message.from_user.id != ADMIN_ID: return
    cur = db.execute("SELECT user_id, name, username, invited_count, discount FROM users WHERE discount > 0 ORDER BY discount DESC")
    users = cur.fetchall()
    if not users:
        await message.answer("Пока ни у кого нет скидок.")
        return
    text = "🎁 <b>Список клиентов со скидками:</b>\n\n"
    for uid, name, username, invited, discount in users:
        text += f"👤 <b>{name}</b> (@{username})\n🆔 <code>{uid}</code>\n👥 Приглашено: {invited} чел.\n💰 Скидка: <b>{discount}%</b>\n\n"
    await message.answer(text, parse_mode="HTML")

@dp.message(Command("bans"))
async def show_bans(message: Message):
    if message.from_user.id != ADMIN_ID: return
    cur = db.execute("SELECT user_id, name, username FROM users WHERE banned=1")
    bans = cur.fetchall()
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

@dp.message(FeedbackForm.waiting_feedback)
async def feedback_receive(message: Message, state: FSMContext):
    await state.clear()
    if not message.text or len(message.text) < 5:
        await message.answer("Слишком коротко.", reply_markup=main_kb); return
    set_last_feedback(message.from_user.id, int(time.time()))
    admin_text = f"🌟 <b>Новый отзыв!</b>\n\n👤 {message.from_user.full_name}\n\n💬 {message.text}"
    await bot.send_message(ADMIN_ID, admin_text, parse_mode="HTML")
    await message.answer("Спасибо за отзыв! 🙏", reply_markup=main_kb)

# --- ОФОРМЛЕНИЕ ЗАКАЗА ---
@dp.message(F.text == "📝 Оформить заказ")
async def order_start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    last_order, banned, _, _, _, _, _, _ = get_user(uid)
    if banned: return
    if int(time.time()) - last_order < COOLDOWN:
        await message.answer("Вы уже оставляли заявку недавно."); return
    await state.set_state(OrderForm.filter_q)
    await message.answer("Для чего нужна презентация?", reply_markup=filter_keyboard(), parse_mode="HTML")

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
    await call.message.edit_text(f"Вы выбрали пакет: <b>{pkg} презентаций</b>.\n\nОпишите детали и прикрепите файлы.", parse_mode="HTML")
    await call.answer()

@dp.callback_query(OrderForm.filter_q, F.data == "f_no")
async def filter_fail(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text("Понятно. Возвращайтесь!")

@dp.message(OrderForm.description)
async def get_description(message: Message, state: FSMContext):
    uid = message.from_user.id
    data = await state.get_data()
    
    text_content = message.text or message.caption
    
    if text_content and len(text_content) < 15:
        await message.answer("Слишком коротко. Опишите заказ подробнее."); return
    if not text_content and not message.photo and not message.document:
        await message.answer("Пожалуйста, напишите текст или прикрепите файл."); return

    set_last_order(uid, 0)
    await state.clear()

    user = message.from_user
    _, _, _, _, _, _, discount, _ = get_user(uid)
    discount_tag = f"\n\n🎁 <b>У КЛИЕНТА СКИДКА {discount}%</b> 🎁" if discount > 0 else ""
    
    package_info = f"\n🎁 <b>Пакет:</b> {data['package']}" if 'package' in data else ""
    display_text = text_content if text_content else "Текст не прикреплен, но отправлен файл."
    
    admin_text = f"📩 <b>Детали заказа</b>{discount_tag}\n\n👤 {user.full_name} (@{user.username})\n🆔 <code>{user.id}</code>{package_info}\n\n📦 <b>ТЗ:</b>\n{display_text}"
    ban_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✉️ Ответить клиенту", callback_data=f"admin_reply_{uid}")],
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{uid}")]
    ])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=ban_kb, parse_mode="HTML")
    
    if message.photo:
        await bot.send_photo(ADMIN_ID, message.photo[-1].file_id, caption="📎 Фото (референс)")
    elif message.document:
        await bot.send_document(ADMIN_ID, message.document.file_id, caption="📎 Документ")

    create_order(uid)

    if data.get('prepay_amount', 0) == 0:
        await message.answer("Благодарю Вас! Детали получены.", reply_markup=main_kb)
        return

    await state.update_data(description=display_text, user_id=uid)
    await state.set_state(OrderForm.waiting_prepayment)
    await message.answer(
        f"Благодарю Вас! ТЗ принято.\n\nДля начала работы внесите предоплату <b>100 рублей</b>.\n\n"
        f"💳 <b>СберБанк:</b> <code>{SBER_PHONE}</code>\n\nПосле перевода нажмите кнопку:",
        reply_markup=prepay_keyboard(), parse_mode="HTML"
    )

@dp.callback_query(OrderForm.waiting_prepayment, F.data == "prepay_done")
async def prepay_done(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    user = call.from_user
    
    ref_uid = check_referral_order(user.id)
    if ref_uid:
        try:
            await bot.send_message(ref_uid, "🔥 <b>Отличные новости!</b>\n\nОдин из ваших приглашенных друзей оформил заказ! Ваша скидка увеличена до <b>50%</b>!", parse_mode="HTML")
        except: pass

    _, _, _, _, _, _, discount, _ = get_user(user.id)
    discount_tag = f"\n\n🎁 <b>У КЛИЕНТА СКИДКА {discount}%</b> 🎁" if discount > 0 else ""

    admin_text = f"💰 <b>ВНЕСЕНА ПРЕДОПЛАТА 100 руб.</b>{discount_tag}\n\n👤 {user.full_name} (@{user.username})\n🆔 <code>{user.id}</code>\n\n📦 <b>ТЗ:</b>\n{data['description']}"
    manage_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить предоплату", callback_data=f"admin_confirm_prepay_{user.id}")],
        [InlineKeyboardButton(text="✉️ Ответить клиенту", callback_data=f"admin_reply_{user.id}")],
        [InlineKeyboardButton(text="🚫 Забанить", callback_data=f"ban_{user.id}")]
    ])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=manage_kb, parse_mode="HTML")
    await call.message.answer("✅ Благодарю! Ожидайте.", reply_markup=main_kb)
    await call.answer()

@dp.callback_query(F.data.startswith("admin_confirm_prepay_"))
async def admin_confirm_prepay(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target_uid = int(call.data.split("_")[3])
    update_order_status(target_uid, "В работе")
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Предоплата для {target_uid} подтверждена.")
    client_text = "🎉 <b>Предоплата зачислена!</b>\n\nЯ приступил(а) к работе."
    try: await bot.send_message(target_uid, client_text, parse_mode="HTML")
    except: pass
    ready_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📦 Заказ готов", callback_data=f"admin_order_ready_{target_uid}")]])
    await call.message.answer(f"Когда всё будет готово, нажмите:", reply_markup=ready_kb)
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
    update_order_status(target_uid, "Готов, ожидает оплаты", price)
    
    _, _, _, _, _, _, discount, _ = get_user(target_uid)
    discount_text = f"\n🎁 У вас есть скидка <b>{discount}%</b>!" if discount > 0 else ""
    
    client_text = f"📦 <b>Ваш заказ готов!</b>\n\nСумма к оплате остатка: <b>{price} руб.</b>{discount_text}\n\n💳 <b>СберБанк:</b> <code>{SBER_PHONE}</code>\n\nПосле перевода нажмите кнопку:"
    pay_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Я оплатил(а)", callback_data="full_pay_done")]])
    try: await bot.send_message(target_uid, client_text, reply_markup=pay_kb, parse_mode="HTML")
    except: pass
    await message.answer(f"✅ Уведомление отправлено клиенту {target_uid}.")

@dp.callback_query(F.data == "full_pay_done")
async def client_full_pay_done(call: CallbackQuery):
    user = call.from_user
    admin_text = f"💰 <b>КЛИЕНТ ОПЛАТИЛ ЗАКАЗ!</b>\n\n👤 {user.full_name}\n🆔 <code>{user.id}</code>\n\nПроверьте средства."
    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"admin_confirm_full_{user.id}")],
        [InlineKeyboardButton(text="✉️ Ответить клиенту", callback_data=f"admin_reply_{user.id}")]
    ])
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=confirm_kb, parse_mode="HTML")
    await call.message.answer("⏳ Благодарю! Проверяю поступление.", reply_markup=main_kb)
    await call.answer()

@dp.callback_query(F.data.startswith("admin_confirm_full_"))
async def admin_confirm_full(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target_uid = int(call.data.split("_")[3])
    update_order_status(target_uid, "Завершен")
    set_last_order(target_uid, 0) 
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"✅ Оплата для {target_uid} подтверждена.")
    client_text = "🎉 <b>Оплата получена! Заказ закрыт.</b>\n\nСпасибо за доверие!"
    try: await bot.send_message(target_uid, client_text, parse_mode="HTML")
    except: pass
    await call.answer()

@dp.callback_query(F.data.startswith("ban_"))
async def ban_user(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return
    target = int(call.data.split("_")[1])
    set_banned(target, 1)
    await call.message.edit_reply_markup(reply_markup=None)
    await call.message.answer(f"🚫 Пользователь {target} забанен.")
    await call.answer("Готово")

async def main():
    asyncio.create_task(reminder_task())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())