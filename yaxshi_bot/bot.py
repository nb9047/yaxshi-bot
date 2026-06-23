import asyncio
import sqlite3
import aiohttp
from datetime import datetime, timedelta, timezone
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from aiogram.exceptions import TelegramBadRequest

BOT_TOKEN = ""

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Toshkent vaqt mintaqasi (Server qayerda bo'lishidan qat'iy nazar to'g'ri ishlashi uchun)
TASHKENT_TZ = timezone(timedelta(hours=5))

REGIONS = {
    "Toshkent": "Toshkent", "Andijon": "Andijon", "Buxoro": "Buxoro",
    "Farg'ona": "Farg'ona", "Jizzax": "Jizzax", "Namangan": "Namangan",
    "Navoiy": "Navoiy", "Qashqadaryo": "Qarshi", "Samarqand": "Samarqand",
    "Sirdaryo": "Guliston", "Surxondaryo": "Termiz", "Xorazm": "Urganch"
}

cached_times = {}
last_fetch_date = None

# --- TARJIMALAR LUG'ATI ---
TEXTS = {
    "uz": {
        "choose_region": "Viloyatingizni tanlang:",
        "loading": "⏳ Vaqtlar yuklanmoqda...",
        "error": "Kechirasiz, vaqtlarni yuklashda xatolik yuz berdi. Iltimos, keyinroq urinib ko'ring.",
        "success": "✅ Bajarildi! Viloyat: **{region}**\n\n📅 **Bugungi namoz vaqtlari:**\n🌅 Bomdod: {bomdod}\n☀️ Peshin: {peshin}\n🌇 Asr: {asr}\n🌆 Shom: {shom}\n🌃 Xufton: {hufton}\n\n⏳ Namoz vaqti kirganda bot o'zi sizga xabar yuboradi.",
        "reminder": "🕌 **{region}** vaqti bilan **{prayer}** namozi vaqti kirdi!",
        "prayers": {"tong_saharlik": "Bomdod", "peshin": "Peshin", "asr": "Asr", "shom_iftor": "Shom", "hufton": "Xufton"}
    },
    "ru": {
        "choose_region": "Выберите вашу область:",
        "loading": "⏳ Загрузка времени...",
        "error": "Извините, произошла ошибка при загрузке времени. Пожалуйста, попробуйте позже.",
        "success": "✅ Готово! Область: **{region}**\n\n📅 **Время намаза на сегодня:**\n🌅 Фаджр: {bomdod}\n☀️ Зухр: {peshin}\n🌇 Аср: {asr}\n🌆 Магриб: {shom}\n🌃 Иша: {hufton}\n\n⏳ Бот автоматически отправит уведомление при наступлении времени намаза.",
        "reminder": "🕌 Наступило время намаза **{prayer}** (по времени: **{region}**)!",
        "prayers": {"tong_saharlik": "Фаджр", "peshin": "Зухр", "asr": "Аср", "shom_iftor": "Магриб", "hufton": "Иша"}
    },
    "en": {
        "choose_region": "Select your region:",
        "loading": "⏳ Loading times...",
        "error": "Sorry, an error occurred while loading the times. Please try again later.",
        "success": "✅ Done! Region: **{region}**\n\n📅 **Today's prayer times:**\n🌅 Fajr: {bomdod}\n☀️ Dhuhr: {peshin}\n🌇 Asr: {asr}\n🌆 Maghrib: {shom}\n🌃 Isha: {hufton}\n\n⏳ The bot will automatically notify you when it's time to pray.",
        "reminder": "🕌 It is time for **{prayer}** prayer in **{region}**!",
        "prayers": {"tong_saharlik": "Fajr", "peshin": "Dhuhr", "asr": "Asr", "shom_iftor": "Maghrib", "hufton": "Isha"}
    }
}

# --- BAZA UCHUN FUNKSIYALAR ---
def init_db():
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, language TEXT, region TEXT)''')
    conn.commit()
    conn.close()

def save_language(user_id, lang):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute('INSERT INTO users (user_id, language) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET language=?', (user_id, lang, lang))
    conn.commit()
    conn.close()

def save_region(user_id, region):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET region=? WHERE user_id=?", (region, user_id))
    conn.commit()
    conn.close()

def get_user_data(user_id):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT language, region FROM users WHERE user_id=?", (user_id,))
    user = cursor.fetchone()
    conn.close()
    return user if user else ("uz", None) # Standart til: O'zbek

def get_users_by_region(region):
    conn = sqlite3.connect("users.db")
    cursor = conn.cursor()
    cursor.execute("SELECT user_id, language FROM users WHERE region=?", (region,))
    users = cursor.fetchall()
    conn.close()
    return users

# --- API BILAN ISHLASH ---
async def get_prayer_times(region_name: str):
    global last_fetch_date, cached_times
    now = datetime.now(TASHKENT_TZ)
    today_str = now.strftime("%Y-%m-%d")
    
    api_city = REGIONS.get(region_name, "Toshkent")
    
    if last_fetch_date != today_str or api_city not in cached_times:
        url = f"https://islomapi.uz/api/daily?region={api_city}&month={now.month}&day={now.day}"
        headers = {"User-Agent": "Mozilla/5.0"}
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers) as response:
                    if response.status == 200:
                        data = await response.json()
                        cached_times[api_city] = data.get("times")
                        last_fetch_date = today_str
        except Exception:
            pass
    
    return cached_times.get(api_city)

# --- TAYMER MANTIG'I ---
async def check_and_send_reminders():
    now = datetime.now(TASHKENT_TZ).strftime("%H:%M")
    
    for region in REGIONS.keys():
        times = await get_prayer_times(region)
        if not times:
            continue
        
        current_prayer = None
        prayer_key_for_lang = None
        for prayer_name, prayer_time in times.items():
            if prayer_name == "quyosh": # Quyosh chiqishini namoz sifatida xabar qilmaymiz
                continue
            try:
                formatted_api_time = datetime.strptime(prayer_time, "%H:%M").strftime("%H:%M")
                if now == formatted_api_time:
                    current_prayer = prayer_name
                    prayer_key_for_lang = prayer_name
                    break
            except Exception:
                continue
        
        if current_prayer:
            users = get_users_by_region(region)
            for user in users:
                user_id, lang = user[0], user[1]
                if lang not in TEXTS: lang = "uz" # Xavfsizlik uchun
                
                translated_prayer = TEXTS[lang]["prayers"].get(prayer_key_for_lang, current_prayer.capitalize())
                msg = TEXTS[lang]["reminder"].format(region=region, prayer=translated_prayer)
                
                try:
                    await bot.send_message(user_id, msg)
                except Exception:
                    pass
                await asyncio.sleep(0.05)

# --- KEYBOARD YASOVCHILAR ---
def get_language_keyboard():
    builder = InlineKeyboardBuilder()
    builder.add(
        types.InlineKeyboardButton(text="🇺🇿 O'zbekcha", callback_data="lang_uz"),
        types.InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang_ru"),
        types.InlineKeyboardButton(text="🇬🇧 English", callback_data="lang_en")
    )
    builder.adjust(1)
    return builder.as_markup()

def get_regions_keyboard():
    builder = InlineKeyboardBuilder()
    for region in REGIONS.keys():
        builder.add(types.InlineKeyboardButton(text=region, callback_data=f"region_{region}"))
    builder.adjust(2)
    return builder.as_markup()

# --- BUYRUQLAR (COMMANDS) ---
@dp.message(CommandStart())
async def start_command(message: types.Message):
    await message.answer(
        text="Iltimos, tilni tanlang:\nПожалуйста, выберите язык:\nPlease choose a language: yangi",
        reply_markup=get_language_keyboard()
    )

@dp.message(Command("language"))
async def language_command(message: types.Message):
    await message.answer(
        text="Tilni o'zgartirish / Изменить язык / Change language:",
        reply_markup=get_language_keyboard()
    )

@dp.message(Command("region"))
async def region_command(message: types.Message):
    user_data = get_user_data(message.from_user.id)
    lang = user_data[0] if user_data[0] in TEXTS else "uz"
    await message.answer(text=TEXTS[lang]["choose_region"], reply_markup=get_regions_keyboard())

# --- CALLBACK TUGMALAR ---
@dp.callback_query(F.data.startswith("lang_"))
async def language_callback(callback: types.CallbackQuery):
    selected_lang = callback.data.split("_")[1]
    user_id = callback.from_user.id
    save_language(user_id, selected_lang)

    text = TEXTS[selected_lang]["choose_region"]
    
    try:
        await callback.message.edit_text(text=text, reply_markup=get_regions_keyboard())
    except TelegramBadRequest:
        pass # Agar xabar o'zgarmagan bo'lsa, xatoni e'tiborsiz qoldiramiz
        
    await callback.answer()

@dp.callback_query(F.data.startswith("region_"))
async def region_callback(callback: types.CallbackQuery):
    selected_region = callback.data.split("_")[1]
    user_id = callback.from_user.id
    save_region(user_id, selected_region)
    
    user_data = get_user_data(user_id)
    lang = user_data[0] if user_data[0] in TEXTS else "uz"

    try:
        await callback.message.edit_text(TEXTS[lang]["loading"])
    except TelegramBadRequest:
        pass

    times = await get_prayer_times(selected_region)

    if times:
        text = TEXTS[lang]["success"].format(
            region=selected_region,
            bomdod=times['tong_saharlik'],
            peshin=times['peshin'],
            asr=times['asr'],
            shom=times['shom_iftor'],
            hufton=times['hufton']
        )
    else:
        text = TEXTS[lang]["error"]

    try:
        await callback.message.edit_text(text=text)
    except TelegramBadRequest:
        pass

    await callback.answer()

# --- ASOSIY FUNKSIYA ---
async def main():
    try:
        init_db()
        print("Bot ishga tushishga tayyorlanmoqda...")
        
        scheduler = AsyncIOScheduler(timezone=TASHKENT_TZ)
        scheduler.add_job(check_and_send_reminders, trigger='cron', minute='*')
        scheduler.start()
        
        print("Bot tayyor! Habarlarni kutyapti...")
        
        # MANA SHU QATOR QO'SHILADI: Bot o'chiq paytida kelgan eski xabarlarni o'chirib yuborish
        await bot.delete_webhook(drop_pending_updates=True) 
        
        await dp.start_polling(bot)
    except Exception as e:
        print(f"XATOLIK YUZ BERDI: {e}")

if __name__ == "__main__":
    asyncio.run(main())