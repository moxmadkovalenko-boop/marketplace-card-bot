
import os
import io
import re
import json
import random
import asyncio
import logging
import requests

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import CommandStart

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from google import genai
from google.genai import types


# =========================
# SETTINGS
# =========================

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

TEXT_MODEL = "gemini-3.5-flash-lite"

if not BOT_TOKEN or not GEMINI_API_KEY:
    raise RuntimeError("Проверь BOT_TOKEN и GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_API_KEY)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

logging.basicConfig(level=logging.INFO)

user_photos = {}


# =========================
# BEAUTIFUL BACKGROUNDS
# =========================

BACKGROUNDS = [
    {
        "name": "Пляж",
        "words": ["пляж", "море", "океан", "берег"],
        "url": "https://images.unsplash.com/photo-1507525428034-b723cf961d3e?w=1200&q=85"
    },
    {
        "name": "Горы",
        "words": ["горы", "гора", "озеро"],
        "url": "https://images.unsplash.com/photo-1464822759023-fed622ff2c3b?w=1200&q=85"
    },
    {
        "name": "Лес",
        "words": ["лес", "природа", "деревья"],
        "url": "https://images.unsplash.com/photo-1448375240586-882707db888b?w=1200&q=85"
    },
    {
        "name": "Вилла",
        "words": ["вилла", "дом", "роскошь", "люкс"],
        "url": "https://images.unsplash.com/photo-1600607687939-ce8a6c25118c?w=1200&q=85"
    },
    {
        "name": "Цветочный сад",
        "words": ["сад", "цветы", "цветочный"],
        "url": "https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=1200&q=85"
    },
    {
        "name": "Город",
        "words": ["город", "улица", "небоскрёб"],
        "url": "https://images.unsplash.com/photo-1519501025264-65ba15a82390?w=1200&q=85"
    },
    {
        "name": "Закат",
        "words": ["закат", "солнце", "вечер"],
        "url": "https://images.unsplash.com/photo-1500530855697-b586d89ba3ee?w=1200&q=85"
    },
    {
        "name": "Современный интерьер",
        "words": ["интерьер", "комната", "квартира"],
        "url": "https://images.unsplash.com/photo-1600210492486-724fe5c67fb0?w=1200&q=85"
    },
    {
        "name": "Водопад",
        "words": ["водопад", "вода"],
        "url": "https://images.unsplash.com/photo-1432405972618-c60b0225b8f9?w=1200&q=85"
    }
]


# =========================
# FONTS
# =========================

def font(size, bold=False):
    if bold:
        paths = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
        ]
    else:
        paths = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
        ]

    for path in paths:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)

    return ImageFont.load_default()


# =========================
# GEMINI TEXT
# =========================

def ask_gemini(contents):
    last_error = None

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=TEXT_MODEL,
                contents=contents
            )

            if response.text:
                return response.text

            raise RuntimeError("Пустой ответ Gemini")

        except Exception as error:
            last_error = error
            logging.warning("Gemini attempt %s: %s", attempt + 1, error)

    raise RuntimeError(str(last_error))


# =========================
# PRODUCT ANALYSIS
# =========================

def analyze_product(photo_bytes):
    prompt = """
Ты эксперт по карточкам Wildberries и Ozon.

Внимательно изучи фотографию товара.

Верни только JSON:

{
  "title": "Название товара",
  "subtitle": "Короткий рекламный заголовок",
  "characteristics": [
    "Видимая характеристика 1",
    "Видимая характеристика 2",
    "Видимая характеристика 3"
  ],
  "benefits": [
    "Преимущество 1",
    "Преимущество 2"
  ],
  "footer": "Короткая рекламная фраза"
}

Правила:
- Используй только информацию, которую можно подтвердить по фото.
- Читай надписи на упаковке, если они видны.
- Не придумывай мощность, объём, материал, размеры и комплектацию.
- Если характеристика неизвестна, не указывай её.
- Пиши грамотно на русском языке.
- Не повторяй одно и то же.
- Не добавляй выдуманные скидки и гарантии.
"""

    contents = [
        types.Part.from_bytes(
            data=photo_bytes,
            mime_type="image/jpeg"
        ),
        prompt
    ]

    result = ask_gemini(contents)

    match = re.search(r"\{.*\}", result, re.S)

    if not match:
        raise RuntimeError("Не удалось прочитать характеристики")

    data = json.loads(match.group())

    return {
        "title": str(data.get("title", "Товар"))[:65],
        "subtitle": str(data.get("subtitle", ""))[:100],
        "characteristics": [
            str(x)[:90] for x in data.get("characteristics", [])[:3]
        ],
        "benefits": [
            str(x)[:90] for x in data.get("benefits", [])[:2]
        ],
        "footer": str(data.get("footer", ""))[:90]
    }


# =========================
# BACKGROUND DOWNLOAD
# =========================

def download_background(user_prompt):
    prompt = (user_prompt or "").lower()

    selected = None

    for item in BACKGROUNDS:
        if any(word in prompt for word in item["words"]):
            selected = item
            break

    if selected is None:
        selected = random.choice(BACKGROUNDS)

    try:
        response = requests.get(
            selected["url"],
            timeout=20,
            headers={"User-Agent": "MarketplaceCardBot/1.0"}
        )
        response.raise_for_status()

        image = Image.open(
            io.BytesIO(response.content)
        ).convert("RGB")

        return image, selected["name"]

    except Exception as error:
        logging.warning("Background download failed: %s", error)

        # Красивый запасной фон
        image = Image.new("RGB", (1200, 1600), (35, 45, 65))
        draw = ImageDraw.Draw(image)

        for y in range(1600):
            value = int(35 + 55 * y / 1600)
            draw.line((0, y, 1200, y), fill=(value, value + 8, value + 25))

        return image, "Премиальный фон"


# =========================
# CARD DESIGN
# =========================

def rounded_image(image, radius):
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)

    draw.rounded_rectangle(
        (0, 0, image.width - 1, image.height - 1),
        radius=radius,
        fill=255
    )

    result = image.convert("RGBA")
    result.putalpha(mask)

    return result


def make_card(photo_bytes, background, data, location):
    background = background.resize(
        (1200, 1600),
        Image.Resampling.LANCZOS
    ).convert("RGBA")

    # Лёгкое затемнение для читаемости
    dark = Image.new("RGBA", background.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(dark)

    draw.rectangle(
        (0, 0, 1200, 1600),
        fill=(0, 0, 0, 45)
    )

    background = Image.alpha_composite(background, dark)

    # Верхний заголовок
    draw = ImageDraw.Draw(background)

    draw.rounded_rectangle(
        (45, 45, 1155, 175),
        radius=30,
        fill=(15, 20, 30, 185)
    )

    draw.text(
        (85, 65),
        data["title"],
        font=font(48, True),
        fill="white"
    )

    draw.text(
        (85, 125),
        data["subtitle"],
        font=font(26),
        fill=(230, 235, 245)
    )

    # Исходное фото сохраняется целиком.
    # Фон внутри исходной фотографии не удаляется.
    product = Image.open(
        io.BytesIO(photo_bytes)
    ).convert("RGB")

    product.thumbnail((930, 820), Image.Resampling.LANCZOS)

    # Белая панель под фото
    panel = Image.new("RGBA", (1010, 900), (255, 255, 255, 255))

    px = (1010 - product.width) // 2
    py = (900 - product.height) // 2

    panel.alpha_composite(
        product.convert("RGBA"),
        (px, py)
    )

    panel = rounded_image(panel, 35)

    background.alpha_composite(panel, (95, 220))

    draw = ImageDraw.Draw(background)

    # Нижний информационный блок
    draw.rounded_rectangle(
        (45, 1160, 1155, 1550),
        radius=35,
        fill=(12, 18, 30, 225)
    )

    draw.text(
        (85, 1190),
        "ХАРАКТЕРИСТИКИ",
        font=font(34, True),
        fill=(255, 215, 120)
    )

    y = 1245

    for item in data["characteristics"]:
        draw.text(
            (90, y),
            "• " + item,
            font=font(25),
            fill="white"
        )
        y += 48

    if data["benefits"]:
        y += 8

        draw.text(
            (85, y),
            "ПРЕИМУЩЕСТВА",
            font=font(28, True),
            fill=(255, 215, 120)
        )

        y += 45

        for item in data["benefits"]:
            if y > 1485:
                break

            draw.text(
                (90, y),
                "✓ " + item,
                font=font(23),
                fill="white"
            )
            y += 40

    output = io.BytesIO()

    background.convert("RGB").save(
        output,
        format="JPEG",
        quality=92,
        optimize=True
    )

    return output.getvalue()


# =========================
# VOICE RECOGNITION
# =========================

def voice_to_text(audio_bytes):
    return ask_gemini([
        types.Part.from_bytes(
            data=audio_bytes,
            mime_type="audio/ogg"
        ),
        "Распознай голосовое сообщение. Верни только сказанный текст."
    ]).strip()


# =========================
# CREATE CARD
# =========================

async def create_product_card(message, user_prompt):
    photo_bytes = user_photos.get(message.from_user.id)

    if not photo_bytes:
        await message.answer("Сначала отправь фото товара.")
        return

    status = await message.answer(
        "Изучаю товар и оформляю красивую карточку..."
    )

    try:
        # Анализ и загрузка фона одновременно
        analysis_task = asyncio.to_thread(
            analyze_product, photo_bytes
        )

        background_task = asyncio.to_thread(
            download_background, user_prompt
        )

        data, (background, location) = await asyncio.gather(
            analysis_task,
            background_task
        )

        result = await asyncio.to_thread(
            make_card,
            photo_bytes,
            background,
            data,
            location
        )

        await message.answer_photo(
            BufferedInputFile(
                result,
                filename="marketplace_card.jpg"
            ),
            caption=f"Готово! Фон: {location}"
        )

        await status.delete()

    except Exception as error:
        logging.exception("Card error")

        await status.edit_text(
            "Не получилось создать карточку.\n\n"
            + str(error)[:900]
        )


# =========================
# TELEGRAM HANDLERS
# =========================

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю красивые карточки товаров.\n\n"
        "1. Отправь фото товара.\n"
        "2. Напиши, какой фон хочешь.\n"
        "3. Получи готовую карточку с характеристиками.\n\n"
        "Можно отправить и голосовое сообщение."
    )


@dp.message(F.photo)
async def receive_photo(message: Message):
    photo = message.photo[-1]

    file = await bot.get_file(photo.file_id)

    buffer = io.BytesIO()

    await bot.download_file(
        file.file_path,
        destination=buffer
    )

    user_photos[message.from_user.id] = buffer.getvalue()

    await message.answer(
        "Фото получил!\n\n"
        "Напиши, какой фон хочешь.\n"
        "Например: красивая вилла, пляж, горы или лес."
    )


@dp.message(F.text)
async def receive_text(message: Message):
    if message.text.startswith("/"):
        return

    if message.from_user.id not in user_photos:
        await message.answer("Сначала отправь фото товара.")
        return

    await create_product_card(message, message.text)


@dp.message(F.voice)
async def receive_voice(message: Message):
    if message.from_user.id not in user_photos:
        await message.answer("Сначала отправь фото товара.")
        return

    status = await message.answer("Распознаю голос...")

    try:
        file = await bot.get_file(message.voice.file_id)

        buffer = io.BytesIO()

        await bot.download_file(
            file.file_path,
            destination=buffer
        )

        recognized = await asyncio.to_thread(
            voice_to_text,
            buffer.getvalue()
        )

        await status.edit_text(
            "Понял: " + recognized
        )

        await create_product_card(message, recognized)

    except Exception as error:
        logging.exception("Voice error")

        await status.edit_text(
            "Ошибка распознавания: " + str(error)[:700]
        )


# =========================
# START BOT
# =========================

async def main():
    await bot.delete_webhook(drop_pending_updates=True)

    logging.info("Marketplace bot started")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
