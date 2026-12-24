
import os
import io
import json
import asyncio
import logging
import traceback
import time

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, BufferedInputFile
from PIL import Image, ImageDraw, ImageFont
from google import genai
from google.genai import types

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MODEL = "gemini-3.5-flash-lite"

if not BOT_TOKEN:
    raise RuntimeError("Не найден BOT_TOKEN")

if not GEMINI_API_KEY:
    raise RuntimeError("Не найден GEMINI_API_KEY")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
photos = {}


def get_font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    ]

    for path in paths:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)

    return ImageFont.load_default()


def analyze_product(image_bytes, user_prompt):
    client = genai.Client(api_key=GEMINI_API_KEY)

    instructions = f"""
Ты профессиональный дизайнер карточек Wildberries и Ozon.

Проанализируй фотографию товара и пожелания пользователя.

Пожелания:
{user_prompt}

Верни только JSON:
{{
"title": "Название товара",
"subtitle": "Продающий подзаголовок",
"benefits": [
"Преимущество 1",
"Преимущество 2",
"Преимущество 3"
],
"specs": "Характеристики товара"
}}

Не выдумывай характеристики.
Не приписывай товару неподтверждённые свойства.
Пиши по-русски.
"""

    last_error = None

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=MODEL,
                contents=[
                    instructions,
                    types.Part.from_bytes(
                        data=image_bytes,
                        mime_type="image/jpeg"
                    )
                ]
            )

            result = response.text.strip()
            result = result.replace("```json", "")
            result = result.replace("```", "").strip()

            return json.loads(result)

        except Exception as error:
            last_error = error
            logging.exception(
                "Gemini attempt %s failed",
                attempt + 1
            )

            error_text = str(error).upper()

            if "503" in error_text or "UNAVAILABLE" in error_text:
                if attempt < 2:
                    time.sleep(5 * (attempt + 1))
                    continue

            raise

    raise last_error


def create_card(image_bytes, data):
    width, height = 1000, 1300

    image = Image.new("RGB", (width, height))
    pixels = image.load()

    for y in range(height):
        t = y / height

        for x in range(width):
            pixels[x, y] = (
                int(10 + 20 * t),
                int(22 + 35 * t),
                int(48 + 55 * t)
            )

    draw = ImageDraw.Draw(image)

    white = (255, 255, 255)
    accent = (70, 180, 255)

    title_font = get_font(48, True)
    subtitle_font = get_font(25)
    benefit_font = get_font(23, True)
    small_font = get_font(22)

    draw.rounded_rectangle(
        (35, 35, 965, 1265),
        radius=35,
        outline=(65, 110, 165),
        width=3
    )

    draw.text(
        (75, 65),
        "ТОВАР ДНЯ",
        font=small_font,
        fill=accent
    )

    title = str(data.get("title", "Отличный выбор"))[:45]
    subtitle = str(data.get("subtitle", ""))[:100]

    draw.text(
        (75, 115),
        title,
        font=title_font,
        fill=white
    )

    draw.text(
        (78, 185),
        subtitle,
        font=subtitle_font,
        fill=(190, 210, 235)
    )

    product = Image.open(
        io.BytesIO(image_bytes)
    ).convert("RGB")

    product.thumbnail((790, 650))

    frame = Image.new(
        "RGB",
        (850, 700),
        (255, 255, 255)
    )

    x = (850 - product.width) // 2
    y = (700 - product.height) // 2

    frame.paste(product, (x, y))
    image.paste(frame, (75, 260))

    draw = ImageDraw.Draw(image)

    draw.text(
        (75, 985),
        "ПОЧЕМУ ВЫБИРАЮТ ЭТОТ ТОВАР",
        font=small_font,
        fill=accent
    )

    benefits = data.get("benefits", [])

    for i, benefit in enumerate(benefits[:3]):
        y = 1030 + i * 58

        draw.rounded_rectangle(
            (75, y, 925, y + 46),
            radius=15,
            fill=(28, 52, 83)
        )

        draw.ellipse(
            (88, y + 10, 114, y + 36),
            fill=accent
        )

        draw.text(
            (130, y + 7),
            str(benefit)[:65],
            font=benefit_font,
            fill=white
        )

    specs = str(data.get("specs", ""))[:90]

    if specs:
        draw.text(
            (75, 1220),
            specs,
            font=get_font(17),
            fill=(190, 210, 235)
        )

    output = io.BytesIO()
    image.save(output, format="JPEG", quality=95)
    output.seek(0)

    return output


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю карточки товаров для Wildberries и Ozon.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Отправь описание дизайна.\n"
        "3. Получи готовую карточку!"
    )


@dp.message(F.photo)
async def receive_photo(message: Message):
    user_id = message.from_user.id
    photos[user_id] = message.photo[-1].file_id

    await message.answer(
        "Фото получил! Теперь отправь промт с дизайном карточки."
    )


@dp.message(F.text)
async def receive_prompt(message: Message):
    user_id = message.from_user.id

    if user_id not in photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    await message.answer(
        "Анализирую товар и создаю карточку..."
    )

    try:
        file_id = photos[user_id]

        photo_buffer = io.BytesIO()

        await bot.download(
            file_id,
            destination=photo_buffer
        )

        image_bytes = photo_buffer.getvalue()

        data = await asyncio.to_thread(
            analyze_product,
            image_bytes,
            message.text
        )

        card = await asyncio.to_thread(
            create_card,
            image_bytes,
            data
        )

        photo_file = BufferedInputFile(
            card.getvalue(),
            filename="product_card.jpg"
        )

        await message.answer_photo(
            photo=photo_file,
            caption="Ваша карточка товара готова!"
        )

        del photos[user_id]

    except Exception as error:
        traceback.print_exc()
        logging.exception("BOT ERROR")

        error_text = f"{type(error).__name__}: {error}"

        await message.answer(
            "Не получилось создать карточку.\n\n"
            "Причина:\n" + error_text[:1200]
            + "\n\nФотография сохранена. "
            "Можешь отправить промт ещё раз."
        )


async def main():
    logging.info("Marketplace Bot started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
