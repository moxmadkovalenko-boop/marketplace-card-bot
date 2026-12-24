
import os
import io
import re
import json
import random
import asyncio
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import CommandStart

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from google import genai
from google.genai import types
from rembg import remove


# =========================
# НАСТРОЙКИ
# =========================

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

TEXT_MODEL = "gemini-3.5-flash-lite"
IMAGE_MODEL = "gemini-3.1-flash-image"

if not BOT_TOKEN:
    raise RuntimeError("Не найден BOT_TOKEN")

if not GEMINI_API_KEY:
    raise RuntimeError("Не найден GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_API_KEY)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

logging.basicConfig(level=logging.INFO)

user_photos = {}


# =========================
# ФОНЫ И КОМПОЗИЦИИ
# =========================

LOCATIONS = [
    "beautiful tropical beach with turquoise water",
    "luxury modern villa with panoramic windows",
    "green forest with soft sunlight",
    "mountain lake surrounded by mountains",
    "premium minimalist interior",
    "luxury flower garden",
    "modern city street at golden hour",
    "snowy mountain landscape",
    "beautiful seaside sunset",
    "luxury stone terrace",
    "waterfall surrounded by green nature",
    "elegant marble interior",
    "desert landscape with warm sunlight",
    "modern architectural background",
    "luxury outdoor swimming pool"
]

COMPOSITIONS = [
    "product positioned in the center",
    "product positioned slightly to the right",
    "product positioned slightly to the left",
    "product shown in a premium close-up composition",
    "product placed on an elegant pedestal",
    "product positioned diagonally in a dynamic composition",
    "product floating visually above a subtle platform"
]


# =========================
# ШРИФТЫ
# =========================

def get_font(size, bold=False):
    paths = []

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
# ЗАПРОС К GEMINI
# =========================

def ask_text_model(contents):
    last_error = None

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=TEXT_MODEL,
                contents=contents
            )

            if response.text:
                return response.text

            raise RuntimeError("ИИ не вернул текст")

        except Exception as error:
            last_error = error
            logging.warning(
                "Text request attempt %s: %s",
                attempt + 1,
                error
            )

    raise RuntimeError(str(last_error))


# =========================
# АНАЛИЗ ТОВАРА
# =========================

def analyze_product(photo_bytes, user_prompt):
    prompt = f"""
Ты профессиональный маркетолог маркетплейсов Wildberries и Ozon.

Проанализируй фотографию товара.

Пользовательский запрос:
{user_prompt}

ВАЖНО:
- Описывай только то, что действительно видно.
- Не придумывай характеристики.
- Не выдумывай объём, мощность, материал, комплектацию.
- Не придумывай скидки и гарантии.
- Не добавляй неподтверждённые преимущества.
- Сделай короткий продающий текст.
- Пиши на русском языке.

Верни только JSON следующего вида:

{{
"title": "Короткое название товара",
"subtitle": "Короткий рекламный заголовок",
"benefits": [
"Преимущество 1",
"Преимущество 2",
"Преимущество 3"
],
"footer": "Короткая фраза"
}}

Если характеристика неизвестна, не указывай её.
"""

    contents = [
        types.Part.from_bytes(
            data=photo_bytes,
            mime_type="image/jpeg"
        ),
        prompt
    ]

    result = ask_text_model(contents)

    match = re.search(r"\{.*\}", result, re.S)

    if not match:
        raise RuntimeError("Не удалось разобрать описание товара")

    data = json.loads(match.group())

    return {
        "title": str(data.get("title", "Товар"))[:65],
        "subtitle": str(data.get("subtitle", ""))[:100],
        "benefits": [
            str(item)[:75]
            for item in data.get("benefits", [])[:3]
        ],
        "footer": str(data.get("footer", ""))[:80]
    }


# =========================
# ГОЛОСОВОЙ ЗАПРОС
# =========================

def voice_to_text(audio_bytes):
    contents = [
        types.Part.from_bytes(
            data=audio_bytes,
            mime_type="audio/ogg"
        ),
        """
Распознай речь пользователя.
Верни только точный текст сказанного.
Не добавляй пояснений.
"""
    ]

    return ask_text_model(contents).strip()


# =========================
# СОЗДАНИЕ ФОНА
# =========================

def generate_background(user_prompt):
    location = None

    if user_prompt:
        location = user_prompt.strip()

    if not location or len(location) < 3:
        location = random.choice(LOCATIONS)

    composition = random.choice(COMPOSITIONS)

    prompt = f"""
Create a premium photorealistic vertical 3:4 background
for a professional e-commerce product advertising card.

SCENE:
{location}

STYLE:
Luxury commercial product photography.
Realistic professional studio lighting.
Beautiful depth and atmosphere.
High-end advertising campaign.
Natural shadows and realistic materials.
Clean composition and premium color grading.

COMPOSITION:
{composition}

VERY IMPORTANT:
- Generate ONLY the environment and background.
- Do NOT generate any product.
- Do NOT generate objects that look like products.
- Do NOT generate text, letters, logos, labels or watermarks.
- Leave a clear central area for placing a real product later.
- The background must look realistic and beautiful.
- Avoid clutter.
- Vertical 3:4 image.
"""

    last_error = None

    for attempt in range(2):
        try:
            response = client.models.generate_content(
                model=IMAGE_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(
                        aspect_ratio="3:4"
                    )
                )
            )

            for candidate in response.candidates or []:
                for part in candidate.content.parts or []:
                    if part.inline_data and part.inline_data.data:
                        return part.inline_data.data

            raise RuntimeError("ИИ не вернул изображение фона")

        except Exception as error:
            last_error = error
            logging.warning(
                "Background attempt %s: %s",
                attempt + 1,
                error
            )

    raise RuntimeError(str(last_error))


# =========================
# УДАЛЕНИЕ СТАРОГО ФОНА
# =========================

def cut_out_product(photo_bytes):
    """
    Удаляет фон с фотографии.
    Сам товар не перерисовывается.
    """

    result = remove(photo_bytes)

    product = Image.open(
        io.BytesIO(result)
    ).convert("RGBA")

    return product


# =========================
# ПОДГОТОВКА КАРТОЧКИ
# =========================

def make_card(background_bytes, product, data):
    background = Image.open(
        io.BytesIO(background_bytes)
    ).convert("RGB")

    background = background.resize(
        (1200, 1600),
        Image.Resampling.LANCZOS
    )

    # Затемнение нижней части под текст
    overlay = Image.new("RGBA", background.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for y in range(1050, 1600):
        alpha = int(150 * (y - 1050) / 550)
        draw.line(
            (0, y, 1200, y),
            fill=(0, 0, 0, alpha)
        )

    background = Image.alpha_composite(
        background.convert("RGBA"),
        overlay
    )

    # Подготовка настоящего товара
    product.thumbnail((790, 970), Image.Resampling.LANCZOS)

    # Тень под товаром
    alpha = product.getchannel("A")

    shadow = Image.new(
        "RGBA",
        product.size,
        (0, 0, 0, 0)
    )

    shadow.putalpha(
        alpha.point(lambda value: int(value * 0.35))
    )

    shadow = shadow.filter(
        ImageFilter.GaussianBlur(24)
    )

    # Разные позиции товара
    positions = [
        (600, 110),
        (360, 140),
        (500, 90),
        (600, 180),
        (400, 180)
    ]

    x, y = random.choice(positions)

    shadow_x = x - product.width // 2 + 15
    shadow_y = y + 25

    product_x = x - product.width // 2
    product_y = y

    background.alpha_composite(
        shadow,
        (shadow_x, shadow_y)
    )

    background.alpha_composite(
        product,
        (product_x, product_y)
    )

    draw = ImageDraw.Draw(background)

    # Заголовок
    title_font = get_font(66, bold=True)
    subtitle_font = get_font(35, bold=True)
    benefit_font = get_font(29)
    footer_font = get_font(25, bold=True)

    title = data["title"]
    subtitle = data["subtitle"]

    draw.text(
        (65, 1100),
        title,
        font=title_font,
        fill="white",
        stroke_width=2,
        stroke_fill=(0, 0, 0, 100)
    )

    draw.text(
        (65, 1190),
        subtitle,
        font=subtitle_font,
        fill=(255, 255, 255)
    )

    current_y = 1270

    for benefit in data["benefits"]:
        draw.rounded_rectangle(
            (65, current_y, 1135, current_y + 65),
            radius=20,
            fill=(255, 255, 255, 225)
        )

        draw.text(
            (90, current_y + 13),
            "✓",
            font=get_font(30, bold=True),
            fill=(20, 130, 80)
        )

        draw.text(
            (140, current_y + 15),
            benefit,
            font=benefit_font,
            fill=(30, 30, 30)
        )

        current_y += 78

    draw.text(
        (65, 1530),
        data["footer"],
        font=footer_font,
        fill="white"
    )

    output = io.BytesIO()

    background.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    return output.getvalue()


# =========================
# ОБРАБОТКА ТОВАРА
# =========================

async def create_product_card(message, user_prompt):
    photo_bytes = user_photos.get(message.from_user.id)

    if not photo_bytes:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    status = await message.answer(
        "Анализирую товар и создаю карточку..."
    )

    try:
        # Анализ и создание фона выполняются параллельно
        analysis_task = asyncio.to_thread(
            analyze_product,
            photo_bytes,
            user_prompt
        )

        background_task = asyncio.to_thread(
            generate_background,
            user_prompt
        )

        data, background_bytes = await asyncio.gather(
            analysis_task,
            background_task
        )

        # Вырезаем оригинальный товар
        product = await asyncio.to_thread(
            cut_out_product,
            photo_bytes
        )

        # Собираем карточку
        result = await asyncio.to_thread(
            make_card,
            background_bytes,
            product,
            data
        )

        await message.answer_photo(
            BufferedInputFile(
                result,
                filename="product_card.jpg"
            ),
            caption="Ваша карточка готова!"
        )

        await status.delete()

    except Exception as error:
        logging.exception("Card generation error")

        await status.edit_text(
            "Не получилось создать карточку.\n\n"
            f"Ошибка: {str(error)[:900]}\n\n"
            "Попробуй ещё раз позже."
        )


# =========================
# КОМАНДА START
# =========================

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю профессиональные карточки товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Напиши, какой фон и дизайн хочешь.\n"
        "3. Я создам карточку.\n\n"
        "Можно также отправить голосовое сообщение."
    )


# =========================
# ПОЛУЧЕНИЕ ФОТО
# =========================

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
        "Теперь напиши, какой дизайн хочешь.\n"
        "Например: «Удали старый фон, сделай красивую "
        "виллу и размести товар справа»."
    )


# =========================
# ПОЛУЧЕНИЕ ТЕКСТА
# =========================

@dp.message(F.text)
async def receive_text(message: Message):
    if message.text.startswith("/"):
        return

    if message.from_user.id not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    await create_product_card(
        message,
        message.text
    )


# =========================
# ПОЛУЧЕНИЕ ГОЛОСА
# =========================

@dp.message(F.voice)
async def receive_voice(message: Message):
    if message.from_user.id not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    status = await message.answer(
        "Распознаю голосовое сообщение..."
    )

    try:
        file = await bot.get_file(
            message.voice.file_id
        )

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
            "Понял запрос: " + recognized
        )

        await create_product_card(
            message,
            recognized
        )

    except Exception as error:
        logging.exception("Voice error")

        await status.edit_text(
            "Не получилось распознать голос.\n"
            f"Ошибка: {str(error)[:700]}"
        )


# =========================
# ЗАПУСК
# =========================

async def main():
    await bot.delete_webhook(drop_pending_updates=True)

    logging.info("Marketplace bot started")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
