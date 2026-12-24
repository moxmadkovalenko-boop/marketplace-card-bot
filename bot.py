
import os
import json
import re
import asyncio
from io import BytesIO

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import CommandStart

from google import genai
from PIL import Image, ImageDraw, ImageFont, ImageOps

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

photos = {}

W, H = 1000, 1300


def font(size, bold=False):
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


def analyze_product(photo_bytes, user_prompt):
    image = Image.open(BytesIO(photo_bytes)).convert("RGB")

    instruction = f"""
Ты профессиональный дизайнер карточек Wildberries и Ozon.

Проанализируй фотографию товара и выполни задание пользователя:

{user_prompt}

Верни ТОЛЬКО JSON такого формата:
{{
"title": "Короткий продающий заголовок",
"subtitle": "Краткое описание товара",
"benefits": ["Преимущество 1", "Преимущество 2", "Преимущество 3"],
"specs": ["Характеристика 1", "Характеристика 2"],
"accent": "#36A9E1"
}}

Правила:
- Определи товар по фотографии.
- Не выдумывай характеристики.
- Используй данные пользователя, если они указаны.
- Если характеристика неизвестна, не указывай её.
- Заголовок должен быть коротким.
- Преимущества должны быть понятными и продающими.
- Соблюдай стиль из промпта.
- Не описывай то, чего не видно и не указано.
"""

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[image, instruction]
    )

    raw = response.text.strip()
    raw = re.sub(r"^```json\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)

    return json.loads(raw)


def create_card(photo_bytes, data, prompt):
    image = Image.new("RGB", (W, H), "#10172A")
    pixels = image.load()

    for y in range(H):
        t = y / H
        color = (
            int(12 + 15 * t),
            int(20 + 20 * t),
            int(40 + 35 * t)
        )
        for x in range(W):
            pixels[x, y] = color

    draw = ImageDraw.Draw(image)

    accent = data.get("accent", "#36A9E1")
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", accent):
        accent = "#36A9E1"

    title = str(data.get("title", "ТОВАР ДНЯ"))[:65]
    subtitle = str(data.get("subtitle", ""))[:100]
    benefits = data.get("benefits", [])[:3]
    specs = data.get("specs", [])[:2]

    draw.rounded_rectangle(
        (45, 35, 955, 125),
        radius=28,
        fill=accent
    )

    draw.text(
        (500, 80),
        "ТОВАР ДНЯ",
        font=font(37, True),
        fill="white",
        anchor="mm"
    )

    draw.text(
        (55, 155),
        title,
        font=font(49, True),
        fill="white"
    )

    draw.text(
        (58, 220),
        subtitle,
        font=font(23),
        fill="#C5D3E8"
    )

    # Большое окно с оригинальной фотографией товара
    draw.rounded_rectangle(
        (55, 285, 945, 835),
        radius=35,
        fill="#FFFFFF"
    )

    product = Image.open(BytesIO(photo_bytes)).convert("RGB")
    product.thumbnail((820, 490), Image.Resampling.LANCZOS)

    px = (W - product.width) // 2
    py = 300 + (510 - product.height) // 2

    image.paste(product, (px, py))

    draw = ImageDraw.Draw(image)

    draw.text(
        (55, 875),
        "ПОЧЕМУ ВЫБИРАЮТ ЭТОТ ТОВАР",
        font=font(28, True),
        fill=accent
    )

    y = 930

    for index, benefit in enumerate(benefits):
        benefit = str(benefit)[:85]

        draw.rounded_rectangle(
            (55, y, 945, y + 75),
            radius=20,
            fill="#202D47",
            outline=accent,
            width=2
        )

        draw.ellipse(
            (75, y + 17, 115, y + 57),
            fill=accent
        )

        draw.text(
            (95, y + 37),
            str(index + 1),
            font=font(20, True),
            fill="white",
            anchor="mm"
        )

        draw.text(
            (135, y + 23),
            benefit,
            font=font(23, True),
            fill="white"
        )

        y += 88

    if specs:
        draw.text(
            (55, 1200),
            "ХАРАКТЕРИСТИКИ",
            font=font(20, True),
            fill=accent
        )

        draw.text(
            (55, 1235),
            "  •  ".join(str(s)[:40] for s in specs),
            font=font(18),
            fill="#D6E0EF"
        )

    output = BytesIO()
    image.save(output, format="JPEG", quality=94)
    output.seek(0)

    return output.getvalue()


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю продающие карточки товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Следом отправь свой промпт.\n"
        "3. Получи готовую карточку!"
    )


@dp.message(F.photo)
async def receive_photo(message: Message):
    photos[message.from_user.id] = message.photo[-1].file_id

    await message.answer(
        "Фото получил! Теперь отправь промпт с описанием "
        "желаемого дизайна и карточки."
    )


@dp.message(F.text)
async def receive_prompt(message: Message):
    user_id = message.from_user.id

    if user_id not in photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    if not client:
        await message.answer(
            "Не подключён GEMINI_API_KEY. "
            "Добавь ключ в GitHub Secrets."
        )
        return

    await message.answer("Анализирую товар и создаю карточку...")

    try:
        file = await bot.get_file(photos[user_id])
        photo_buffer = BytesIO()

        await bot.download_file(
            file.file_path,
            destination=photo_buffer
        )

        photo_bytes = photo_buffer.getvalue()

        data = await asyncio.to_thread(
            analyze_product,
            photo_bytes,
            message.text
        )

        card = await asyncio.to_thread(
            create_card,
            photo_bytes,
            data,
            message.text
        )

        await message.answer_photo(
            BufferedInputFile(card, filename="product_card.jpg"),
            caption="Готово! Твоя продающая карточка."
        )

        photos.pop(user_id, None)

    except Exception as error:
        print("BOT ERROR:", repr(error))
        await message.answer(
            "Не получилось создать карточку. "
            "Проверь API-ключ и попробуй ещё раз."
        )


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
