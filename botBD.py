import asyncio
import mysql.connector
import datetime
import os
import qrcode
from io import BytesIO

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

# Бібліотеки для PDF
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# --- 1. НАЛАШТУВАННЯ ---
DB_CONFIG = {
    'host': 'localhost',
    'user': 'root',
    'password': '25801234769Az', 
    'database': 'bus_booking_system'
}

BOT_TOKEN = '8667024999:AAFtc7FkPYqthU4l0-8NOLt3LI0SIbtLGjM'

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Реєстрація шрифту для підтримки кирилиці
FONT_PATH = "C:/Windows/Fonts/times.ttf"
if os.path.exists(FONT_PATH):
    pdfmetrics.registerFont(TTFont('TimesNewRoman', FONT_PATH))
    FONT_NAME = 'TimesNewRoman'
else:
    FONT_NAME = 'Helvetica'

class BookingStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_phone = State()
    waiting_for_payment = State()

# --- 2. ФУНКЦІЇ БАЗИ ДАНИХ ---
def db_query(query, params=(), is_select=True):
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
        cursor.execute(query, params)
        if is_select:
            result = cursor.fetchall()
        else:
            conn.commit()
            result = True
        conn.close()
        return result
    except Exception as e:
        print(f"❌ Помилка БД: {e}")
        return None

# --- 3. ГЕНЕРАЦІЯ КВИТКА ---
def generate_ticket_pdf(data):
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    c.setFont(FONT_NAME, 22)
    c.drawString(100, 750, "ЕЛЕКТРОННИЙ КВИТОК")
    c.setFont(FONT_NAME, 12)
    c.drawString(100, 710, f"Пасажир: {data['full_name']}")
    c.drawString(100, 690, f"Телефон: {data['phone']}")
    c.drawString(100, 670, f"Маршрут: Рівне — {data['destination']}")
    c.drawString(100, 650, f"Місце №: {data['seat_num']}")
    c.drawString(100, 630, f"Дата замовлення: {datetime.datetime.now().strftime('%d.%m.%Y %H:%M')}")

    qr_data = f"T:{data['trip_id']}|S:{data['seat_num']}|U:{data['full_name']}"
    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(qr_data)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")
    
    c.drawInlineImage(qr_img.get_image(), 100, 420, width=150, height=150)
    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer

# --- 4. КЛАВІАТУРИ ---
def get_destinations_keyboard():
    destinations = db_query("SELECT name FROM stations WHERE name != 'Рівне'")
    builder = InlineKeyboardBuilder()
    if destinations:
        for city in destinations:
            builder.button(text=f"📍 {city[0]}", callback_data=f"dest_{city[0]}")
        builder.adjust(2)
        return builder.as_markup()
    return None

def get_trips_keyboard(dest_city):
    query = """
        SELECT t.id, t.departure_datetime, t.price FROM trips t 
        JOIN routes r ON t.route_id = r.id 
        WHERE r.route_name LIKE %s
    """
    trips = db_query(query, (f"%{dest_city}%",))
    builder = InlineKeyboardBuilder()
    if trips:
        for trip in trips:
            time_str = trip[1].strftime("%d.%m %H:%M")
            builder.button(text=f"🕒 {time_str} | {trip[2]} грн", callback_data=f"trip_{trip[0]}_{dest_city}")
    builder.button(text="⬅️ Назад", callback_data="back_to_start")
    builder.adjust(1)
    return builder.as_markup()

def get_seats_keyboard(trip_id, dest_city):
    # КРИТИЧНО: Запит, який показує тільки ВІЛЬНІ місця (яких немає в активних бронюваннях)
    query = """
        SELECT s.id, s.seat_number 
        FROM seats s 
        JOIN trips t ON s.bus_id = t.bus_id 
        WHERE t.id = %s 
        AND s.id NOT IN (
            SELECT seat_id FROM bookings 
            WHERE trip_id = %s AND status = 'active'
        )
    """
    seats = db_query(query, (trip_id, trip_id))
    builder = InlineKeyboardBuilder()
    if seats:
        for sid, snum in seats:
            builder.button(text=f"💺 {snum}", callback_data=f"book_{trip_id}_{sid}_{snum}_{dest_city}")
    else:
        builder.button(text="❌ Місць немає", callback_data="none")
    
    builder.adjust(4)
    return builder.as_markup()

def get_phone_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.button(text="📱 Поділитися номером", request_contact=True)
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=True)

# --- 5. ОБРОБНИКИ ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    kb = get_destinations_keyboard()
    if kb:
        await message.answer("🚌 Вітаємо! Оберіть місто призначення:", reply_markup=kb)
    else:
        await message.answer("😕 На жаль, зараз немає доступних рейсів.")

@dp.message(Command("my_tickets"))
async def cmd_my_tickets(message: types.Message):
    uid = message.from_user.id
    query = """
        SELECT b.id, r.route_name, t.departure_datetime, s.seat_number 
        FROM bookings b
        JOIN trips t ON b.trip_id = t.id
        JOIN routes r ON t.route_id = r.id
        JOIN seats s ON b.seat_id = s.id
        WHERE b.user_id = %s AND b.status = 'active'
    """
    my_bookings = db_query(query, (uid,))
    
    if not my_bookings:
        await message.answer("🎫 У вас немає активних бронювань.")
        return

    await message.answer("📋 Ваші активні бронювання:")
    for b_id, route, d_time, s_num in my_bookings:
        kb = InlineKeyboardBuilder()
        kb.button(text="❌ Скасувати бронювання", callback_data=f"cancel_{b_id}")
        
        text = (f"📍 Маршрут: {route}\n"
                f"📅 Дата: {d_time.strftime('%d.%m.%Y %H:%M')}\n"
                f"💺 Місце: {s_num}")
        
        await message.answer(text, reply_markup=kb.as_markup())

@dp.callback_query(F.data.startswith('cancel_'))
async def process_cancel(callback: types.CallbackQuery):
    booking_id = callback.data.split("_")[1]
    # Видаляємо запис, щоб місце знову стало доступним
    db_query("DELETE FROM bookings WHERE id = %s", (booking_id,), is_select=False)
    await callback.answer("✅ Бронювання скасовано успішно!")
    await callback.message.edit_text(callback.message.text + "\n\n🛑 СТАТУС: СКАСОВАНО")

@dp.callback_query(F.data.startswith('dest_'))
async def process_dest(callback: types.CallbackQuery):
    city = callback.data.split("_")[1]
    await callback.message.edit_text(f"🗓 Доступні рейси до {city}:", reply_markup=get_trips_keyboard(city))

@dp.callback_query(F.data.startswith('trip_'))
async def process_trip(callback: types.CallbackQuery):
    data = callback.data.split("_")
    await callback.message.edit_text("💺 Оберіть вільне місце:", reply_markup=get_seats_keyboard(data[1], data[2]))

@dp.callback_query(F.data.startswith('book_'))
async def process_booking(callback: types.CallbackQuery, state: FSMContext):
    data = callback.data.split("_")
    await state.update_data(trip_id=data[1], seat_id=data[2], seat_num=data[3], destination=data[4])
    await state.set_state(BookingStates.waiting_for_name)
    await callback.message.answer(f"Ви обрали місце №{data[3]}.\n\nВведіть Прізвище та Ім'я пасажира:")

@dp.message(BookingStates.waiting_for_name)
async def process_name(message: types.Message, state: FSMContext):
    await state.update_data(full_name=message.text)
    await state.set_state(BookingStates.waiting_for_phone)
    await message.answer("Натисніть кнопку нижче, щоб надіслати свій номер телефону:", 
                         reply_markup=get_phone_keyboard())

@dp.message(BookingStates.waiting_for_phone, F.contact)
async def process_phone_contact(message: types.Message, state: FSMContext):
    await state.update_data(phone=message.contact.phone_number)
    await state.set_state(BookingStates.waiting_for_payment)
    
    kb = InlineKeyboardBuilder()
    kb.button(text="💳 Підтвердити та оплатити", callback_data="pay_ok")
    
    await message.answer("Номер отримано! Тепер підтвердіть бронювання:", 
                         reply_markup=types.ReplyKeyboardRemove())
    await message.answer("Натисніть кнопку для оплати:", reply_markup=kb.as_markup())

@dp.callback_query(F.data == "pay_ok")
async def process_pay(callback: types.CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    uid = callback.from_user.id
    
    # Зберігаємо юзера
    db_query("INSERT INTO users (telegram_id, full_name, phone_number) VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE full_name=%s", 
             (uid, user_data['full_name'], user_data['phone'], user_data['full_name']), is_select=False)
    
    # Створюємо активне бронювання
    db_query("INSERT INTO bookings (trip_id, user_id, seat_id, status) VALUES (%s, %s, %s, 'active')",
             (user_data['trip_id'], uid, user_data['seat_id']), is_select=False)

    pdf = generate_ticket_pdf(user_data)
    file = types.BufferedInputFile(pdf.read(), filename=f"Ticket_{user_data['destination']}.pdf")
    
    # ТЕКСТ ПІСЛЯ ОПЛАТИ
    await callback.message.answer_document(
        file, 
        caption="✅ Оплата успішна! Ваш квиток прикріплено до повідомлення.\n"
                "Щоб переглянути ваш білет або скасувати напишіть команду /my_tickets"
    )
    await state.clear()

@dp.callback_query(F.data == "back_to_start")
async def back(callback: types.CallbackQuery, state: FSMContext):
    await cmd_start(callback.message, state)

async def main():
    # Реєстрація команд в меню Telegram
    await bot.set_my_commands([
        types.BotCommand(command="start", description="Запустити бота"),
        types.BotCommand(command="my_tickets", description="Мої квитки / Скасувати")
    ])
    
    await bot.delete_webhook(drop_pending_updates=True)
    print("🚀 Бот запущений!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("🛑 Бот зупинений")