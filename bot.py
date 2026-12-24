
import os
import io
import re
import json
import asyncio
import logging
import threading

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import CommandStart

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from google import genai
from google.genai import types

# ---------------- НАСТРОЙКИ ----------------

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not BOT_TOKEN or not GEMINI_API_KEY:
    raise RuntimeError("Не найдены BOT_TOKEN или GEMINI_API_KEY")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
client = genai.Client(api_key=GEMINI_API_KEY)

TEXT_MODEL = "gemini-3.5-flash-lite"

user_photos = {}
remover = None
remover_lock = threading.Lock()

# Яркие цветовые схемы по категориям
PALETTES = {
    "electronics": {
        "a": (35, 95, 255),
        "b": (100, 40, 230),
        "accent": (0, 220, 255),
        "light": (235, 243, 255)
    },
    "beauty": {
        "a": (255, 65, 145),
        "b": (165, 55, 220),
        "accent": (255, 205, 80),
        "light": (255, 238, 247)
    },
    "bathroom": {
        "a": (0, 175, 190),
        "b": (35, 105, 220),
        "accent": (110, 255, 220),
        "light": (225, 250, 250)
    },
    "home": {
        "a": (255, 135, 35),
        "b": (235, 65, 65),
        "accent": (255, 220, 80),
        "light": (255, 244, 225)
    },
    "food": {
        "a": (70, 180, 75),
        "b": (20, 125, 100),
        "accent": (255, 220, 65),
        "light": (238, 255, 225)
    },
    "other": {
        "a": (115, 75, 235),
        "b": (35, 135, 220),
        "accent": (255, 205, 65),
        "light": (240, 235, 255)
    }
}


# ---------------- ШРИФТЫ ----------------

def font(size, bold=False):
    path = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    )
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


# ---------------- УДАЛЕНИЕ ФОНА ----------------

def remove_background(photo_bytes):
    global remover

    from transparent_background import Remover

    with remover_lock:
        if remover is None:
            logging.info("Загружаю модель удаления фона...")
            remover = Remover(mode="base")
            logging.info("Модель удаления фона загружена")

    original = Image.open(
        io.BytesIO(photo_bytes)
    ).convert("RGB")

    result = remover.process(
        original,
        type="rgba"
    ).convert("RGBA")

    bbox = result.getchannel("A").getbbox()

    if bbox:
        result = result.crop(bbox)

    return result


# ---------------- АНАЛИЗ ТОВАРА ----------------

def analyze_product(photo_bytes, user_prompt):
    prompt = f"""
Ты профессиональный специалист по карточкам товаров маркетплейсов.

Внимательно изучи фотографию товара.

Пожелания пользователя:
{user_prompt}

Верни ТОЛЬКО JSON такого формата:

{{
  "title": "Короткое точное название товара",
  "subtitle": "Короткая рекламная фраза без выдуманных обещаний",
  "category": "electronics, beauty, bathroom, home, food или other",
  "characteristics": [
    "Подтверждённая характеристика",
    "Подтверждённая характеристика",
    "Подтверждённая характеристика"
  ],
  "benefits": [
    "Понятное преимущество",
    "Понятное преимущество"
  ]
}}

ВАЖНЫЕ ПРАВИЛА:
1. Определи именно тот товар, который изображён.
2. Не путай товар с фоном и другими предметами.
3. Не придумывай мощность, объём, размеры, материалы,
   функции, комплектацию и технические характеристики.
4. Если характеристика не видна и не указана пользователем,
   не добавляй её.
5. Не повторяй одно и то же разными словами.
6. Пиши коротко, понятно и грамотно по-русски.
7. Не используй пустые рекламные фразы.
8. Не добавляй неподтверждённые медицинские свойства.
9. Если точная характеристика неизвестна, лучше пропусти её.

Категории:
- Электроника: electronics.
- Косметика и парфюмерия: beauty.
- Щётки, гигиена и бытовая химия: bathroom.
- Дом и кухня: home.
- Еда и напитки: food.
- Остальное: other.
"""

    response = client.models.generate_content(
        model=TEXT_MODEL,
        contents=[
            prompt,
            types.Part.from_bytes(
                data=photo_bytes,
                mime_type="image/jpeg"
            )
        ]
    )

    raw = (response.text or "").strip()
    raw = re.sub(r"^```(?:json)?", "", raw)
    raw = re.sub(r"```$", "", raw).strip()

    start = raw.find("{")
    end = raw.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("ИИ не вернул правильное описание товара")

    data = json.loads(raw[start:end + 1])

    if data.get("category") not in PALETTES:
        data["category"] = "other"

    data["title"] = str(data.get("title") or "ТОВАР")
    data["subtitle"] = str(data.get("subtitle") or "")

    if not isinstance(data.get("characteristics"), list):
        data["characteristics"] = []

    if not isinstance(data.get("benefits"), list):
        data["benefits"] = []

    data["characteristics"] = [
        str(x)[:100] for x in data["characteristics"][:4]
    ]
    data["benefits"] = [
        str(x)[:100] for x in data["benefits"][:2]
    ]

    return data


# ---------------- ФОН И ДИЗАЙН ----------------

def make_gradient(width, height, color_a, color_b):
    image = Image.new("RGB", (width, height))
    pixels = image.load()

    for y in range(height):
        t = y / max(1, height - 1)

        color = tuple(
            int(color_a[i] * (1 - t) + color_b[i] * t)
            for i in range(3)
        )

        for x in range(width):
            pixels[x, y] = color

    return image.convert("RGBA")


def rounded(draw, box, radius, fill, outline=None, width=1):
    draw.rounded_rectangle(
        box,
        radius=radius,
        fill=fill,
        outline=outline,
        width=width
    )


def wrap_text(draw, text, selected_font, max_width):
    words = str(text).split()
    lines = []
    current = ""

    for word in words:
        test = (current + " " + word).strip()

        if draw.textbbox((0, 0), test, font=selected_font)[2] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)

    return lines


def draw_text_block(
    draw, text, x, y, selected_font,
    color, max_width, max_lines=3
):
    lines = wrap_text(
        draw, text, selected_font, max_width
    )[:max_lines]

    for line in lines:
        draw.text(
            (x, y),
            line,
            font=selected_font,
            fill=color
        )
        box = draw.textbbox((x, y), line, font=selected_font)
        y += box[3] - box[1] + 8

    return y


def create_card(product, data):
    W, H = 1200, 1600

    palette = PALETTES.get(
        data.get("category", "other"),
        PALETTES["other"]
    )

    # Яркий индивидуальный фон
    canvas = make_gradient(
        W, H,
        palette["a"],
        palette["b"]
    )

    draw = ImageDraw.Draw(canvas, "RGBA")

    # Декоративные фигуры
    draw.ellipse(
        (750, -180, 1370, 440),
        fill=(*palette["accent"], 55)
    )
    draw.ellipse(
        (-260, 850, 420, 1530),
        fill=(255, 255, 255, 25)
    )
    draw.ellipse(
        (850, 1050, 1450, 1650),
        fill=(255, 255, 255, 20)
    )

    # Верхний ярлык
    rounded(
        draw,
        (55, 55, 420, 125),
        28,
        (255, 255, 255, 235)
    )

    draw.text(
        (82, 72),
        "ТОВАР ДНЯ",
        font=font(30, True),
        fill=palette["a"]
    )

    # Заголовок
    title = data["title"][:55]

    draw_text_block(
        draw,
        title,
        60, 170,
        font(57, True),
        "white",
        1080,
        2
    )

    draw_text_block(
        draw,
        data["subtitle"],
        65, 315,
        font(27),
        (255, 255, 255, 240),
        1050,
        2
    )

    # Светлая область для товара
    rounded(
        draw,
        (420, 440, 1145, 1300),
        48,
        (255, 255, 255, 240)
    )

    # Товар вырезан автоматически и не перерисовывается
    product = product.copy()
    product.thumbnail(
        (670, 790),
        Image.Resampling.LANCZOS
    )

    x = 420 + (725 - product.width) // 2
    y = 475 + (790 - product.height) // 2

    # Мягкая тень
    alpha = product.getchannel("A")

    shadow = Image.new(
        "RGBA",
        product.size,
        (0, 0, 0, 0)
    )

    shadow.putalpha(
        alpha.filter(
            ImageFilter.GaussianBlur(22)
        )
    )

    shadow_layer = Image.new(
        "RGBA",
        canvas.size,
        (0, 0, 0, 0)
    )

    shadow_layer.alpha_composite(
        shadow,
        (x + 12, y + 20)
    )

    canvas = Image.alpha_composite(
        canvas,
        shadow_layer
    )

    canvas.alpha_composite(
        product,
        (x, y)
    )

    draw = ImageDraw.Draw(canvas, "RGBA")

    # Блок характеристик
    rounded(
        draw,
        (55, 460, 390, 1050),
        35,
        (255, 255, 255, 245)
    )

    draw.text(
        (82, 495),
        "ОСОБЕННОСТИ",
        font=font(25, True),
        fill=palette["a"]
    )

    characteristics = data["characteristics"]

    if not characteristics:
        characteristics = [
            "Технические характеристики не указаны на фото"
        ]

    y = 565

    for item in characteristics[:4]:
        rounded(
            draw,
            (78, y + 2, 112, y + 36),
            12,
            palette["a"]
        )

        draw.text(
            (86, y + 4),
            "✓",
            font=font(21, True),
            fill="white"
        )

        y = draw_text_block(
            draw,
            item,
            130,
            y,
            font(20, True),
            (35, 40, 60),
            225,
            3
        ) + 28

        if y > 970:
            break

    # Нижний блок преимуществ
    rounded(
        draw,
        (55, 1360, 1145, 1530),
        35,
        (255, 255, 255, 245)
    )

    draw.text(
        (85, 1385),
        "ПОЧЕМУ ВЫБИРАЮТ ЭТОТ ТОВАР",
        font=font(27, True),
        fill=palette["a"]
    )

    benefits = data["benefits"]

    if not benefits:
        benefits = [
            "Товар представлен на фотографии"
        ]

    positions = [90, 620]

    for index, item in enumerate(benefits[:2]):
        bx = positions[index]

        draw.ellipse(
            (bx, 1450, bx + 38, 1488),
            fill=palette["a"]
        )

        draw.text(
            (bx + 8, 1451),
            "✓",
            font=font(23, True),
            fill="white"
        )

        draw_text_block(
            draw,
            item,
            bx + 52,
            1450,
            font(19, True),
            (40, 45, 65),
            420,
            2
        )

    # Сохранение
    output = io.BytesIO()

    canvas.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    return output.getvalue()


# ---------------- СОЗДАНИЕ КАРТОЧКИ ----------------

async def build_card(photo_bytes, prompt):
    # Анализ товара и удаление фона запускаются параллельно
    data, product = await asyncio.gather(
        asyncio.to_thread(
            analyze_product,
            photo_bytes,
            prompt
        ),
        asyncio.to_thread(
            remove_background,
            photo_bytes
        )
    )

    result = await asyncio.to_thread(
        create_card,
        product,
        data
    )

    return result


# ---------------- TELEGRAM ----------------

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю яркие рекламные карточки товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Напиши, какой дизайн хочешь.\n\n"
        "Я сам удалю фон, определю категорию "
        "и создам инфографику."
    )


@dp.message(F.photo)
async def receive_photo(message: Message):
    try:
        photo = message.photo[-1]

        file = await bot.get_file(photo.file_id)

        buffer = io.BytesIO()

        await bot.download_file(
            file.file_path,
            destination=buffer
        )

        user_id = message.from_user.id
        user_photos[user_id] = buffer.getvalue()

        if message.caption:
            await message.answer(
                "Фото получил! Начинаю создавать карточку..."
            )

            await process_card(
                message,
                message.caption
            )
        else:
            await message.answer(
                "Фото получил! Теперь напиши пожелания "
                "к дизайну карточки.\n\n"
                "Например: «Яркая инфографика, "
                "крупный товар, красивые характеристики»."
            )

    except Exception:
        logging.exception("Ошибка получения фото")
        await message.answer(
            "Не удалось получить фотографию."
        )


async def process_card(message: Message, prompt: str):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    status = await message.answer(
        "Анализирую товар, автоматически удаляю фон "
        "и создаю инфографику. Это может занять несколько минут..."
    )

    try:
        result = await build_card(
            user_photos[user_id],
            prompt
        )

        await message.answer_photo(
            BufferedInputFile(
                result,
                filename="marketplace_card.jpg"
            ),
            caption="Готово! Твоя карточка создана."
        )

        await status.delete()

    except Exception as error:
        logging.exception("Ошибка создания карточки")

        await status.edit_text(
            "Не получилось создать карточку.\n\n"
            f"Ошибка: {str(error)[:700]}"
        )


@dp.message(F.text)
async def receive_text(message: Message):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    await process_card(
        message,
        message.text.strip()
    )


# ---------------- ЗАПУСК ----------------

async def main():
    logging.info("Marketplace bot started")

    await bot.delete_webhook(
        drop_pending_updates=True
    )

    logging.info("Запускаю Telegram polling")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
