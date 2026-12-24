import asyncio
import os
from io import BytesIO

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import CommandStart
from PIL import Image, ImageDraw, ImageFont

TOKEN = os.getenv("BOT_TOKEN")

bot = Bot(token=TOKEN)
dp = Dispatcher()

users = {}

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🔥 Добро пожаловать в Marketplace Card AI!\n\n"
        "Я помогу создавать карточки товаров для Wildberries и Ozon.\n\n"
        "📸 Отправь фотографию своего товара."
    )

@dp.message(F.photo)
async def photo(message: Message):
    users[message.from_user.id] = message.photo[-1].file_id
    await message.answer(
        "Отлично! Фото получено 📸\n\n"
        "Теперь напиши название товара."
    )

@dp.message(F.text)
async def product_name(message: Message):
    user_id = message.from_user.id

    if user_id not in users:
        await message.answer("Сначала отправь фотографию товара 📸")
        return

    file = await bot.get_file(users[user_id])
    data = BytesIO()
    await bot.download_file(file.file_path, data)
    data.seek(0)

    img = Image.open(data).convert("RGB")
    img.thumbnail((900, 1100))

    canvas = Image.new("RGB", (1000, 1300), "white")
    canvas.paste(img, ((1000-img.width)//2, 40))

    draw = ImageDraw.Draw(canvas)

    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 48)
    except:
        font = ImageFont.load_default()

    draw.text((50, 1160), message.text[:50], fill="black", font=font)

    output = BytesIO()
    canvas.save(output, format="JPEG", quality=95)

    await message.answer_document(
        BufferedInputFile(output.getvalue(), filename="product_card.jpg"),
        caption="✅ Твоя карточка товара готова!"
    )

    del users[user_id]

async def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
