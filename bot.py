
import os
import io
import json
import random
import asyncio
import logging
import textwrap

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message,
    BufferedInputFile
)
from aiogram.filters import CommandStart

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
from google import genai
from google.genai import types


# =========================
# НАСТРОЙКИ
# =========================

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

MODEL = "gemini-3.5-flash-lite"

if not BOT_TOKEN:
    raise RuntimeError("Не найден BOT_TOKEN")

if not GEMINI_API_KEY:
    raise RuntimeError("Не найден GEMINI_API_KEY")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

client = genai.Client(api_key=GEMINI_API_KEY)

logging.basicConfig(level=logging.INFO)

# Фото пользователей
user_photos = {}


# =========================
# ШРИФТЫ
# =========================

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


# =========================
# ЦВЕТОВЫЕ ТЕМЫ
# =========================

THEMES = {
    "pink": ((255, 225, 238), (255, 110, 170), (120, 35, 85)),
    "blue": ((215, 235, 255), (55, 135, 230), (20, 55, 105)),
    "purple": ((235, 220, 255), (145, 85, 220), (65, 30, 110)),
    "green": ((220, 245, 220), (65, 165, 100), (25, 80, 45)),
    "orange": ((255, 230, 195), (245, 130, 45), (120, 55, 15)),
    "red": ((255, 220, 220), (220, 65, 65), (110, 25, 25)),
    "dark": ((35, 40, 55), (90, 110, 150), (255, 255, 255)),
    "white": ((250, 250, 250), (210, 220, 230), (35, 45, 60)),
    "luxury": ((35, 30, 25), (180, 145, 80), (255, 245, 220)),
    "nature": ((220, 235, 210), (95, 145, 85), (35, 70, 35)),
    "tech": ((15, 25, 50), (30, 150, 230), (240, 250, 255)),
    "beauty": ((255, 225, 230), (220, 120, 145), (100, 40, 60))
}


def choose_theme(prompt):
    p = prompt.lower()

    keywords = {
        "pink": ["розов", "pink"],
        "blue": ["син", "голуб", "blue"],
        "purple": ["фиолет", "purple"],
        "green": ["зелен", "green"],
        "orange": ["оранж", "orange"],
        "red": ["красн", "red"],
        "dark": ["черн", "темн", "dark"],
        "white": ["бел", "white", "минимал"],
        "luxury": ["премиум", "люкс", "золот", "luxury"],
        "nature": ["природ", "натурал", "эко", "nature"],
        "tech": ["технолог", "электрон", "tech"],
        "beauty": ["красот", "космет", "beauty"]
    }

    for theme, words in keywords.items():
        if any(word in p for word in words):
            return theme

    return random.choice(list(THEMES.keys()))


# =========================
# ГЕНЕРАЦИЯ ТЕКСТА
# =========================

async def gemini_request(contents):
    last_error = None

    for attempt in range(3):
        try:
            response = await asyncio.to_thread(
                client.models.generate_content,
                model=MODEL,
                contents=contents
            )

            if not response.text:
                raise RuntimeError("Gemini вернул пустой ответ")

            return response.text.strip()

        except Exception as e:
            last_error = e
            logging.exception("Ошибка Gemini")

            if attempt < 2:
                await asyncio.sleep(3 * (attempt + 1))

    raise RuntimeError(str(last_error))


async def analyze_product(photo_bytes, prompt):
    instruction = f"""
Ты профессиональный дизайнер инфографики для маркетплейсов.

Проанализируй фотографию товара и создай текст для продающей карточки.

Пожелания пользователя:
{prompt}

Правила:
- Не изменяй реальные свойства товара.
- Не придумывай характеристики, которых не видно или которые
  не указаны пользователем.
- Заголовок должен быть коротким и привлекательным.
- Преимущества должны быть понятными.
- Не обещай лечебных или неподтверждённых эффектов.
- Пиши на русском языке.

Верни только JSON такого формата:
{{
  "title": "Заголовок",
  "subtitle": "Краткое описание",
  "benefits": [
    "Преимущество 1",
    "Преимущество 2",
    "Преимущество 3",
    "Преимущество 4"
  ],
  "footer": "Короткая рекламная фраза"
}}
"""

    contents = [
        types.Part.from_bytes(
            data=photo_bytes,
            mime_type="image/jpeg"
        ),
        instruction
    ]

    result = await gemini_request(contents)

    result = result.replace("```json", "").replace("```", "").strip()

    start = result.find("{")
    end = result.rfind("}")

    if start == -1 or end == -1:
        raise RuntimeError("Не удалось прочитать ответ Gemini")

    return json.loads(result[start:end + 1])


# =========================
# РАСПОЗНАВАНИЕ ГОЛОСА
# =========================

async def voice_to_text(audio_bytes):
    instruction = """
Распознай речь в этом голосовом сообщении.
Верни только точный текст сказанного на языке пользователя.
Не добавляй комментарии и пояснения.
"""

    contents = [
        types.Part.from_bytes(
            data=audio_bytes,
            mime_type="audio/ogg"
        ),
        instruction
    ]

    return await gemini_request(contents)


# =========================
# ФОН КАРТОЧКИ
# =========================

def make_background(theme):
    light, accent, dark = THEMES[theme]

    width, height = 1200, 1500
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)

    for y in range(height):
        ratio = y / height

        color = tuple(
            int(light[i] * (1 - ratio) + accent[i] * ratio * 0.22)
            for i in range(3)
        )

        draw.line((0, y, width, y), fill=color)

    # Декоративные фигуры
    for _ in range(20):
        x = random.randint(-100, width)
        y = random.randint(-100, height)
        radius = random.randint(30, 180)

        color = tuple(
            min(255, int(c * 1.08))
            for c in light
        )

        draw.ellipse(
            (x, y, x + radius, y + radius),
            fill=color
        )

    # Большой декоративный круг
    draw.ellipse(
        (750, -250, 1450, 450),
        fill=accent
    )

    return image, dark, accent


# =========================
# ПОДГОТОВКА ФОТО ТОВАРА
# =========================

def prepare_product_image(photo_bytes):
    original = Image.open(io.BytesIO(photo_bytes)).convert("RGB")

    original.thumbnail((850, 700))

    frame = Image.new("RGB", (900, 760), "white")

    x = (900 - original.width) // 2
    y = (760 - original.height) // 2

    frame.paste(original, (x, y))

    return frame


# =========================
# РИСОВАНИЕ ТЕКСТА
# =========================

def draw_centered(draw, text, y, font, fill, width=1200):
    box = draw.textbbox((0, 0), text, font=font)
    text_width = box[2] - box[0]

    x = (width - text_width) // 2

    draw.text((x, y), text, font=font, fill=fill)


def draw_wrapped(draw, text, x, y, font, fill, max_chars=34):
    lines = textwrap.wrap(str(text), width=max_chars)

    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += 42

    return y


# =========================
# СОЗДАНИЕ КАРТОЧКИ
# =========================

def create_card(photo_bytes, prompt, data):
    theme = choose_theme(prompt)

    background, dark, accent = make_background(theme)
    draw = ImageDraw.Draw(background)

    title = str(data.get("title", "ОТЛИЧНЫЙ ВЫБОР"))
    subtitle = str(data.get("subtitle", ""))
    benefits = data.get("benefits", [])
    footer = str(data.get("footer", ""))

    # Разные варианты расположения
    layout = random.choice([1, 2, 3])

    if layout == 1:
        draw_centered(
            draw,
            title[:45],
            55,
            get_font(58, True),
            dark
        )

        draw_centered(
            draw,
            subtitle[:75],
            135,
            get_font(28),
            dark
        )

        product_y = 220

    elif layout == 2:
        draw.text(
            (65, 65),
            title[:35],
            font=get_font(55, True),
            fill=dark
        )

        draw_wrapped(
            draw,
            subtitle,
            70,
            145,
            get_font(27),
            dark,
            45
        )

        product_y = 260

    else:
        draw.rounded_rectangle(
            (40, 45, 1160, 205),
            radius=35,
            fill=accent
        )

        draw_centered(
            draw,
            title[:42],
            75,
            get_font(55, True),
            (255, 255, 255)
        )

        draw_centered(
            draw,
            subtitle[:70],
            145,
            get_font(25),
            (255, 255, 255)
        )

        product_y = 235

    # Фото товара
    product = prepare_product_image(photo_bytes)

    product = product.resize((900, 760))

    shadow = Image.new("RGBA", (940, 800), (0, 0, 0, 0))
    shadow_draw = ImageDraw.Draw(shadow)

    shadow_draw.rounded_rectangle(
        (15, 15, 925, 785),
        radius=45,
        fill=(0, 0, 0, 45)
    )

    shadow = shadow.filter(ImageFilter.GaussianBlur(18))

    background.paste(shadow, (130, product_y - 10), shadow)

    background.paste(product, (150, product_y))

    draw = ImageDraw.Draw(background)

    # Преимущества
    benefits = [
        str(item)[:90]
        for item in benefits[:4]
    ]

    start_y = product_y + 790

    draw.rounded_rectangle(
        (45, start_y, 1155, 1390),
        radius=35,
        fill=(255, 255, 255)
    )

    draw.text(
        (85, start_y + 25),
        "ПОЧЕМУ ВЫБИРАЮТ ЭТОТ ТОВАР",
        font=get_font(30, True),
        fill=dark
    )

    y = start_y + 85

    for index, benefit in enumerate(benefits):
        column = index % 2
        row = index // 2

        x = 85 if column == 0 else 625
        item_y = y + row * 115

        draw.ellipse(
            (x, item_y, x + 45, item_y + 45),
            fill=accent
        )

        draw.text(
            (x + 12, item_y + 5),
            "✓",
            font=get_font(28, True),
            fill=(255, 255, 255)
        )

        draw_wrapped(
            draw,
            benefit,
            x + 60,
            item_y + 2,
            get_font(23, True),
            dark,
            24
        )

    if footer:
        draw_centered(
            draw,
            footer[:65],
            1420,
            get_font(25, True),
            dark
        )

    output = io.BytesIO()

    background.save(
        output,
        format="JPEG",
        quality=94
    )

    return output.getvalue()


# =========================
# ОБЩАЯ ОБРАБОТКА ПРОМПТА
# =========================

async def make_product_card(message, prompt):
    uid = message.from_user.id

    if uid not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    status = await message.answer(
        "🎨 Анализирую товар и создаю карточку..."
    )

    try:
        photo_bytes = user_photos[uid]

        data = await analyze_product(
            photo_bytes,
            prompt
        )

        card_bytes = create_card(
            photo_bytes,
            prompt,
            data
        )

        photo = BufferedInputFile(
            card_bytes,
            filename="marketplace_card.jpg"
        )

        await message.answer_photo(
            photo=photo,
            caption="✅ Карточка готова!"
        )

        await status.delete()

    except Exception as e:
        logging.exception("Ошибка создания карточки")

        await status.edit_text(
            "❌ Не получилось создать карточку.\n\n"
            f"Причина: {str(e)[:250]}"
        )


# =========================
# КОМАНДА START
# =========================

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "👋 Привет! Я бот для создания карточек товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Напиши пожелания текстом или голосом.\n"
        "3. Я распознаю пожелания и создам карточку.\n\n"
        "Можешь попросить изменить фон, цвета, стиль и текст."
    )


# =========================
# ПОЛУЧЕНИЕ ФОТО
# =========================

@dp.message(F.photo)
async def receive_photo(message: Message):
    uid = message.from_user.id

    try:
        photo = message.photo[-1]

        file = await bot.get_file(photo.file_id)
        downloaded = await bot.download_file(file.file_path)

        user_photos[uid] = downloaded.read()

        await message.answer(
            "✅ Фото товара получено!\n\n"
            "Теперь отправь текстовое или голосовое сообщение "
            "с пожеланиями к дизайну карточки."
        )

    except Exception as e:
        logging.exception("Ошибка получения фото")

        await message.answer(
            f"Не удалось получить фотографию: {str(e)[:200]}"
        )


# =========================
# ПОЛУЧЕНИЕ ТЕКСТА
# =========================

@dp.message(F.text)
async def receive_text(message: Message):
    if message.text.startswith("/"):
        return

    await make_product_card(
        message,
        message.text
    )


# =========================
# ПОЛУЧЕНИЕ ГОЛОСА
# =========================

@dp.message(F.voice)
async def receive_voice(message: Message):
    uid = message.from_user.id

    if uid not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    status = await message.answer(
        "🎤 Распознаю твоё голосовое сообщение..."
    )

    try:
        file = await bot.get_file(
            message.voice.file_id
        )

        downloaded = await bot.download_file(
            file.file_path
        )

        audio_bytes = downloaded.read()

        recognized_text = await voice_to_text(
            audio_bytes
        )

        if not recognized_text:
            raise RuntimeError(
                "Не удалось распознать речь."
            )

        await status.edit_text(
            "📝 Я распознал твои слова:\n\n"
            f"{recognized_text}\n\n"
            "🎨 Создаю карточку..."
        )

        photo_bytes = user_photos[uid]

        data = await analyze_product(
            photo_bytes,
            recognized_text
        )

        card_bytes = create_card(
            photo_bytes,
            recognized_text,
            data
        )

        photo = BufferedInputFile(
            card_bytes,
            filename="marketplace_card.jpg"
        )

        await message.answer_photo(
            photo=photo,
            caption="✅ Карточка создана по твоему голосовому сообщению!"
        )

        await status.delete()

    except Exception as e:
        logging.exception("Ошибка обработки голоса")

        await status.edit_text(
            "❌ Не удалось обработать голосовое сообщение.\n\n"
            f"Причина: {str(e)[:250]}"
        )


# =========================
# ЗАПУСК
# =========================

async def main():
    logging.info("Marketplace bot started")

    await bot.delete_webhook(
        drop_pending_updates=True
    )

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
