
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

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
from google import genai
from google.genai import types
from transparent_background import Remover


logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not BOT_TOKEN or not GEMINI_API_KEY:
    raise RuntimeError("Проверь BOT_TOKEN и GEMINI_API_KEY в GitHub Secrets")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
client = genai.Client(api_key=GEMINI_API_KEY)

TEXT_MODEL = "gemini-3.5-flash-lite"
remover = None
user_photos = {}

BACKGROUNDS = [
    "https://images.unsplash.com/photo-1600210492486-724fe5c67fb0?w=1200",
    "https://images.unsplash.com/photo-1507525428034-b723cf961d3e?w=1200",
    "https://images.unsplash.com/photo-1470770841072-f978cf4d019e?w=1200",
    "https://images.unsplash.com/photo-1441974231531-c6227db76b6e?w=1200",
    "https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=1200",
    "https://images.unsplash.com/photo-1518005020951-eccb494ad742?w=1200",
    "https://images.unsplash.com/photo-1470252649378-9c29740c9fa8?w=1200",
]


def get_font(size, bold=False):
    path = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    )
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


def analyze_product(photo_bytes):
    prompt = """
Проанализируй фотографию товара.
Верни только JSON:
{
"title": "Название товара",
"subtitle": "Короткий рекламный подзаголовок",
"category": "категория товара",
"characteristics": ["Характеристика 1", "Характеристика 2", "Характеристика 3"],
"benefits": ["Преимущество 1", "Преимущество 2"],
"scene": "Подходящее место для демонстрации товара",
"surface": "Подходящая поверхность или подставка"
}

Не выдумывай характеристики, которых нельзя подтвердить.
Выбирай реалистичное окружение, соответствующее товару.
Например: электроника — современный стол или подиум;
зубная щётка — полка в стильной ванной;
косметика — мраморная поверхность;
обувь — дизайнерский постамент.
Пиши на русском.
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

    raw = response.text.strip()
    raw = re.sub(r"^```(?:json)?", "", raw)
    raw = re.sub(r"```$", "", raw).strip()

    start = raw.find("{")
    end = raw.rfind("}")

    if start < 0 or end < 0:
        raise ValueError("Не удалось распознать описание товара")

    return json.loads(raw[start:end + 1])


def remove_background(photo_bytes):
    global remover

    if remover is None:
        remover = Remover(mode="base")

    original = Image.open(io.BytesIO(photo_bytes)).convert("RGB")
    result = remover.process(original, type="rgba")
    result = result.convert("RGBA")

    # Убираем пустые прозрачные края
    bbox = result.getchannel("A").getbbox()
    if bbox:
        result = result.crop(bbox)

    return result


def download_background(prompt):
    lower = prompt.lower()

    keywords = {
        "пляж": 1,
        "море": 1,
        "горы": 2,
        "лес": 3,
        "природа": 3,
        "цветы": 4,
        "город": 5,
        "закат": 6,
        "интерьер": 0,
        "комната": 0,
    }

    index = None

    for word, number in keywords.items():
        if word in lower:
            index = number
            break

    if index is None:
        index = random.randrange(len(BACKGROUNDS))

    try:
        response = requests.get(
            BACKGROUNDS[index],
            timeout=25,
            headers={"User-Agent": "Mozilla/5.0"}
        )
        response.raise_for_status()
        return Image.open(io.BytesIO(response.content)).convert("RGB")
    except Exception:
        return make_gradient()


def make_gradient():
    image = Image.new("RGB", (1200, 1600))
    draw = ImageDraw.Draw(image)

    for y in range(1600):
        ratio = y / 1600
        color = (
            int(20 + 30 * ratio),
            int(35 + 35 * ratio),
            int(65 + 60 * ratio)
        )
        draw.line((0, y, 1200, y), fill=color)

    return image


def choose_stage(category):
    text = str(category).lower()

    if any(x in text for x in ["космет", "крем", "парфюм", "духи"]):
        return (205, 190, 170), (245, 230, 210)

    if any(x in text for x in ["электрон", "телефон", "техник", "гаджет"]):
        return (65, 75, 95), (145, 165, 190)

    if any(x in text for x in ["обув", "кроссов", "одежд"]):
        return (80, 90, 105), (170, 180, 195)

    if any(x in text for x in ["зуб", "ванн", "гигиен"]):
        return (115, 155, 165), (205, 225, 225)

    return (95, 105, 125), (190, 200, 215)


def draw_stage(image, product, category):
    draw = ImageDraw.Draw(image, "RGBA")

    dark, light = choose_stage(category)

    center_x = 600
    top_y = 985
    width = min(980, max(620, product.width * 1.3))
    half = width // 2

    # Мягкая тень на поверхности
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.ellipse(
        (center_x - half * 0.8, top_y - 24,
         center_x + half * 0.8, top_y + 55),
        fill=(0, 0, 0, 110)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(24))
    image.alpha_composite(shadow)

    draw = ImageDraw.Draw(image, "RGBA")

    # Боковая часть подиума
    draw.polygon(
        [
            (center_x - half, top_y),
            (center_x + half, top_y),
            (center_x + half - 35, top_y + 100),
            (center_x - half + 35, top_y + 100)
        ],
        fill=(*dark, 255)
    )

    # Передняя грань
    draw.rounded_rectangle(
        (center_x - half + 25, top_y + 65,
         center_x + half - 25, top_y + 112),
        radius=18,
        fill=(*dark, 255)
    )

    # Верхняя поверхность
    draw.ellipse(
        (center_x - half, top_y - 38,
         center_x + half, top_y + 38),
        fill=(*light, 255),
        outline=(255, 255, 255, 150),
        width=4
    )

    # Светящаяся окантовка
    draw.arc(
        (center_x - half + 10, top_y - 28,
         center_x + half - 10, top_y + 28),
        start=0,
        end=180,
        fill=(255, 255, 255, 180),
        width=4
    )


def wrap_text(draw, text, font, max_width):
    words = str(text).split()
    lines = []
    current = ""

    for word in words:
        test = (current + " " + word).strip()

        if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)

    return lines


def draw_wrapped(draw, text, x, y, font, color, max_width):
    for line in wrap_text(draw, text, font, max_width):
        draw.text((x, y), line, font=font, fill=color)
        box = draw.textbbox((x, y), line, font=font)
        y += box[3] - box[1] + 7

    return y


def create_card(product, data):
    background = download_background(
        str(data.get("scene", ""))
    )

    background = ImageOps.fit(
        background,
        (1200, 1600)
    ).convert("RGBA")

    # Затемнение фона
    overlay = Image.new(
        "RGBA",
        background.size,
        (0, 0, 0, 45)
    )
    background = Image.alpha_composite(background, overlay)

    # Подгоняем товар
    product.thumbnail((820, 760), Image.Resampling.LANCZOS)

    # Подставка рисуется до товара
    draw_stage(
        background,
        product,
        data.get("category", "")
    )

    # Позиция товара: нижняя часть касается подставки
    x = (1200 - product.width) // 2
    y = 985 - product.height

    # Контактная тень под товаром
    alpha = product.getchannel("A")

    shadow = Image.new(
        "RGBA",
        product.size,
        (0, 0, 0, 0)
    )
    shadow.putalpha(
        alpha.filter(ImageFilter.GaussianBlur(18))
    )

    shadow_layer = Image.new(
        "RGBA",
        background.size,
        (0, 0, 0, 0)
    )

    shadow_layer.alpha_composite(
        shadow,
        (x + 8, y + 15)
    )

    background = Image.alpha_composite(
        background,
        shadow_layer
    )

    # Сам товар
    background.alpha_composite(product, (x, y))

    draw = ImageDraw.Draw(background)

    # Верхняя карточка
    draw.rounded_rectangle(
        (45, 35, 1155, 145),
        radius=28,
        fill=(12, 18, 35, 215)
    )

    title = str(data.get("title", "ТОВАР"))[:55]
    subtitle = str(data.get("subtitle", ""))[:100]

    draw.text(
        (75, 55),
        title,
        font=get_font(42, True),
        fill="white"
    )

    draw.text(
        (78, 110),
        subtitle,
        font=get_font(21),
        fill=(220, 230, 245)
    )

    # Информационная панель
    draw.rounded_rectangle(
        (45, 1115, 1155, 1550),
        radius=38,
        fill=(10, 16, 30, 230)
    )

    draw.text(
        (85, 1145),
        "ХАРАКТЕРИСТИКИ",
        font=get_font(30, True),
        fill="white"
    )

    y = 1200

    for item in data.get("characteristics", [])[:3]:
        draw.ellipse(
            (88, y + 7, 108, y + 27),
            fill=(90, 210, 255)
        )

        y = draw_wrapped(
            draw,
            item,
            130,
            y,
            get_font(23),
            "white",
            950
        ) + 12

    draw.text(
        (85, 1390),
        "ПРЕИМУЩЕСТВА",
        font=get_font(26, True),
        fill=(120, 220, 255)
    )

    y = 1435

    for item in data.get("benefits", [])[:2]:
        draw.text(
            (90, y),
            "✓",
            font=get_font(23, True),
            fill=(100, 230, 170)
        )

        y = draw_wrapped(
            draw,
            item,
            130,
            y,
            get_font(20),
            "white",
            950
        ) + 5

    output = io.BytesIO()

    background.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    return output.getvalue()


async def build_card(photo_bytes):
    data = await asyncio.to_thread(
        analyze_product,
        photo_bytes
    )

    product = await asyncio.to_thread(
        remove_background,
        photo_bytes
    )

    result = await asyncio.to_thread(
        create_card,
        product,
        data
    )

    return result


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю профессиональные карточки товаров.\n\n"
        "1. Отправь фото товара.\n"
        "2. Напиши, какой фон хочешь.\n"
        "3. Я удалю старый фон и поставлю товар на красивую подставку."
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
        "Фото получил! Напиши, какой фон хочешь: "
        "природа, море, интерьер или студия."
    )


@dp.message(F.text)
async def receive_text(message: Message):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    status = await message.answer(
        "Удаляю фон, анализирую товар и создаю композицию..."
    )

    try:
        result = await build_card(user_photos[user_id])

        await message.answer_photo(
            BufferedInputFile(
                result,
                filename="product_card.jpg"
            ),
            caption="Готово! Товар размещён на подставке."
        )

        await status.delete()

    except Exception as error:
        logging.exception("Ошибка создания карточки")

        await status.edit_text(
            "Не получилось создать карточку.\n"
            f"Ошибка: {str(error)[:700]}"
        )


async def main():
    logging.info("Marketplace bot started")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
