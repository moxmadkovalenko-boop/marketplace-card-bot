
import os
import io
import json
import asyncio
import logging
import traceback

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from PIL import Image, ImageDraw, ImageFont
from google import genai
from google.genai import types

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

MODEL = "gemini-2.5-flash"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

photos = {}


def get_font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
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

    Верни только JSON следующего формата:
    {{
      "title": "Короткий заголовок товара",
      "subtitle": "Продающий подзаголовок",
      "benefits": [
        "Преимущество 1",
        "Преимущество 2",
        "Преимущество 3"
      ],
      "specs": "Краткая характеристика",
      "accent": "#55B8FF"
    }}

    Не выдумывай характеристики.
    Не приписывай товару свойства, которых нельзя подтвердить.
    Пиши по-русски.
    """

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
    result = result.replace("```json", "").replace("```", "").strip()

    return json.loads(result)


def create_card(image_bytes, data):
    width, height = 1000, 1300

    image = Image.new("RGB", (width, height))
    pixels = image.load()

    for y in range(height):
        for x in range(width):
            t = y / height
            pixels[x, y] = (
                int(10 + 20 * t),
                int(22 + 35 * t),
                int(48 + 55 * t)
            )

    draw = ImageDraw.Draw(image)

    white = (255, 255, 255)
    accent = (70, 180, 255)

    title_font = get_font(58, True)
    subtitle_font = get_font(28)
    benefit_font = get_font(27, True)
    small_font = get_font(23)

    draw.rounded_rectangle(
        (45, 40, 955, 1255),
        radius=38,
        outline=(65, 110, 165),
        width=3
    )

    draw.text(
        (75, 75),
        "ТОВАР ДНЯ",
        font=small_font,
        fill=accent
    )

    title = str(data.get("title", "Отличный выбор"))[:45]
    subtitle = str(data.get("subtitle", ""))[:100]

    draw.text(
        (75, 125),
        title,
        font=title_font,
        fill=white
    )

    draw.text(
        (78, 210),
        subtitle,
        font=subtitle_font,
        fill=(190, 210, 235)
    )

    product = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    product.thumbnail((790, 650))

    frame = Image.new("RGB", (850, 700), (255, 255, 255))

    x = (850 - product.width) // 2
    y = (700 - product.height) // 2

    frame.paste(product, (x, y))

    image.paste(frame, (75, 280))

    draw = ImageDraw.Draw(image)

    benefits = data.get("benefits", [])

    draw.text(
        (75, 1010),
        "ПОЧЕМУ ВЫБИРАЮТ ЭТОТ ТОВАР",
        font=small_font,
        fill=accent
    )

    for i, benefit in enumerate(benefits[:3]):
        y = 1060 + i * 58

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

    specs = str(data.get("specs", ""))[:100]

    if specs:
        draw.text(
            (75, 1230),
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
        "Привет! Я создаю профессиональные карточки товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Следующим сообщением отправь описание желаемого дизайна.\n"
        "3. Я создам карточку для Wildberries и Ozon."
    )


@dp.message(F.photo)
async def receive_photo(message: Message):
    user_id = message.from_user.id

    photos[user_id] = message.photo[-1].file_id

    await message.answer(
        "Фото получил! Теперь отправь промт с описанием дизайна карточки."
    )


@dp.message(F.text)
async def receive_prompt(message: Message):
    user_id = message.from_user.id

    if user_id not in photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    if not GEMINI_API_KEY:
        await message.answer("Не найден GEMINI_API_KEY в GitHub Secrets.")
        return

    await message.answer("Анализирую товар и создаю карточку...")

    try:
        file_id = photos[user_id]

        photo_buffer = io.BytesIO()
        await bot.download(file_id, destination=photo_buffer)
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

        await message.answer_photo(
            photo=card,
            caption="Ваша карточка товара готова!"
        )

        del photos[user_id]

    except Exception as error:
        traceback.print_exc()

        logging.exception("BOT ERROR")

        error_text = f"{type(error).__name__}: {error}"

        await message.answer(
            "Не получилось создать карточку.\n\n"
            "Причина ошибки:\n" + error_text[:1500]
        )


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не найден BOT_TOKEN")

    if not GEMINI_API_KEY:
        raise RuntimeError("Не найден GEMINI_API_KEY")

    logging.info("Marketplace Bot started")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
