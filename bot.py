
import os
import io
import textwrap

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, BufferedInputFile
from PIL import Image, ImageDraw, ImageFont, ImageOps

TOKEN = os.getenv("BOT_TOKEN")

bot = Bot(token=TOKEN)
dp = Dispatcher()

users = {}

W, H = 1000, 1300


def get_font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    path = "/usr/share/fonts/truetype/dejavu/" + name
    return ImageFont.truetype(path, size)


def create_card(photo_data, description):
    image = Image.new("RGB", (W, H), "#101E2D")
    draw = ImageDraw.Draw(image)

    # Градиентный фон
    for y in range(H):
        t = y / H
        color = (
            int(12 + 15 * t),
            int(32 + 22 * t),
            int(52 + 35 * t)
        )
        draw.line((0, y, W, y), fill=color)

    # Декоративные элементы
    draw.ellipse((720, -180, 1150, 250), fill="#174C63")
    draw.ellipse((-180, 850, 220, 1250), fill="#183F58")

    lines = [x.strip(" •-") for x in description.splitlines() if x.strip()]
    title = lines[0][:55] if lines else "НОВИНКА"
    benefits = lines[1:4]

    # Верхний заголовок
    draw.rounded_rectangle(
        (55, 55, 350, 115),
        radius=25,
        fill="#00AFA0"
    )
    draw.text((80, 68), "ТОВАР ДНЯ", font=get_font(27, True), fill="white")

    # Название
    title_font = get_font(53, True)
    words = title.split()
    rows = []
    current = ""

    for word in words:
        test = (current + " " + word).strip()
        if draw.textbbox((0, 0), test, font=title_font)[2] < 890:
            current = test
        else:
            rows.append(current)
            current = word

    if current:
        rows.append(current)

    y = 150
    for row in rows[:2]:
        draw.text((55, y), row, font=title_font, fill="white")
        y += 65

    # Область товара
    draw.rounded_rectangle(
        (55, 300, 945, 900),
        radius=35,
        fill="#FFFFFF"
    )

    product = Image.open(io.BytesIO(photo_data)).convert("RGB")
    product.thumbnail((820, 530))

    x = (W - product.width) // 2
    py = 320 + (550 - product.height) // 2
    image.paste(product, (x, py))

    draw = ImageDraw.Draw(image)

    # Преимущества
    draw.text(
        (60, 950),
        "ПОЧЕМУ ВЫБИРАЮТ ЭТОТ ТОВАР",
        font=get_font(27, True),
        fill="#54E5D2"
    )

    y = 1015
    for benefit in benefits:
        draw.rounded_rectangle(
            (55, y, 945, y + 75),
            radius=22,
            fill="#203B50"
        )
        draw.ellipse((78, y + 22, 108, y + 52), fill="#00C9A7")
        draw.text((84, y + 19), "✓", font=get_font(24, True), fill="white")
        draw.text(
            (130, y + 19),
            benefit[:65],
            font=get_font(25, True),
            fill="white"
        )
        y += 90

    draw.text(
        (55, 1240),
        "КАЧЕСТВО • СТИЛЬ • УДОБСТВО",
        font=get_font(22, True),
        fill="#9AB9C9"
    )

    result = io.BytesIO()
    image.save(result, format="JPEG", quality=95)
    return result.getvalue()


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю рекламные карточки товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Напиши название товара первой строкой.\n"
        "3. Ниже напиши до трёх преимуществ."
    )


@dp.message(F.photo)
async def photo_handler(message: Message):
    users[message.from_user.id] = message.photo[-1].file_id
    await message.answer(
        "Фото получил! Теперь отправь название товара "
        "и до трёх преимуществ, каждое с новой строки."
    )


@dp.message(F.text)
async def text_handler(message: Message):
    user_id = message.from_user.id

    if user_id not in users:
        await message.answer("Сначала отправь фотографию товара.")
        return

    await message.answer("Создаю рекламную карточку... 🎨")

    try:
        file = await bot.get_file(users[user_id])
        photo_data = io.BytesIO()
        await bot.download_file(file.file_path, destination=photo_data)

        card = create_card(photo_data.getvalue(), message.text)

        await message.answer_photo(
            BufferedInputFile(card, filename="product_card.jpg"),
            caption="Готово! Твоя карточка товара создана."
        )

        del users[user_id]

    except Exception as error:
        await message.answer("Ошибка при создании карточки. Попробуй ещё раз.")
        print(error)


if __name__ == "__main__":
    import asyncio

    async def main():
        await dp.start_polling(bot)

    asyncio.run(main())
