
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
    raise RuntimeError("Не найдены BOT_TOKEN или GEMINI_API_KEY")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
client = genai.Client(api_key=GEMINI_API_KEY)

TEXT_MODEL = "gemini-3.5-flash-lite"
remover = None
user_photos = {}

# Фоны под разные категории товаров
SCENES = {
    "bathroom": [
        "https://images.unsplash.com/photo-1620626011761-996317b8d101?w=1200",
        "https://images.unsplash.com/photo-1600566753086-00f18fb6b3ea?w=1200",
    ],
    "electronics": [
        "https://images.unsplash.com/photo-1498049794561-7780e7231661?w=1200",
        "https://images.unsplash.com/photo-1519389950473-47ba0277781c?w=1200",
        "https://images.unsplash.com/photo-1550747585-347a0d4c7a2b?w=1200",
    ],
    "beauty": [
        "https://images.unsplash.com/photo-1608248543803-ba4f8c70ae0b?w=1200",
        "https://images.unsplash.com/photo-1596462502278-27bfdc403348?w=1200",
    ],
    "home": [
        "https://images.unsplash.com/photo-1600210492486-724fe5c67fb0?w=1200",
        "https://images.unsplash.com/photo-1600607687939-ce8a6c25118c?w=1200",
    ],
    "nature": [
        "https://images.unsplash.com/photo-1470770841072-f978cf4d019e?w=1200",
        "https://images.unsplash.com/photo-1441974231531-c6227db76b6e?w=1200",
    ],
}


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


def analyze_product(photo_bytes, user_prompt):
    prompt = f"""
Проанализируй фотографию товара.

Пожелания пользователя:
{user_prompt}

Верни только JSON:
{{
"title": "Название товара",
"subtitle": "Короткий рекламный заголовок",
"category": "категория товара",
"scene": "bathroom, electronics, beauty, home или nature",
"characteristics": ["Характеристика 1", "Характеристика 2", "Характеристика 3"],
"benefits": ["Преимущество 1", "Преимущество 2"]
}}

Правила выбора сцены:
- Зубные щётки, бытовая химия, средства гигиены, товары для ванной: bathroom.
- Телефоны, компьютеры, наушники, электроника: electronics.
- Кремы, косметика, духи, парфюмерия: beauty.
- Товары для дома, кухни и интерьера: home.
- Остальные товары: подходящая сцена из списка.

Не придумывай характеристики.
Не изменяй название бренда, если он виден.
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
        raise ValueError("Не удалось распознать товар")

    return json.loads(raw[start:end + 1])


def remove_background(photo_bytes):
    global remover

    if remover is None:
        remover = Remover(mode="base")

    original = Image.open(io.BytesIO(photo_bytes)).convert("RGB")
    result = remover.process(original, type="rgba").convert("RGBA")

    bbox = result.getchannel("A").getbbox()
    if bbox:
        result = result.crop(bbox)

    return result


def make_gradient():
    image = Image.new("RGB", (1200, 1600))
    draw = ImageDraw.Draw(image)

    for y in range(1600):
        ratio = y / 1600
        color = (
            int(25 + ratio * 25),
            int(35 + ratio * 40),
            int(65 + ratio * 55)
        )
        draw.line((0, y, 1200, y), fill=color)

    return image


def download_scene(scene):
    urls = SCENES.get(scene, SCENES["home"])
    choices = urls.copy()
    random.shuffle(choices)

    for url in choices:
        try:
            response = requests.get(
                url,
                timeout=25,
                headers={"User-Agent": "Mozilla/5.0"}
            )
            response.raise_for_status()

            image = Image.open(
                io.BytesIO(response.content)
            ).convert("RGB")

            return image

        except Exception:
            logging.warning("Не удалось загрузить фон: %s", url)

    return make_gradient()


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
        y += box[3] - box[1] + 8

    return y


def draw_counter(image, scene):
    # Большая цельная поверхность на всю ширину,
    # а не маленькая подставка под товар.
    draw = ImageDraw.Draw(image, "RGBA")

    if scene == "bathroom":
        top = (215, 210, 200, 255)
        bottom = (145, 140, 135, 255)
        line = (255, 255, 255, 90)

    elif scene == "electronics":
        top = (65, 75, 90, 255)
        bottom = (25, 30, 42, 255)
        line = (130, 180, 230, 100)

    elif scene == "beauty":
        top = (220, 195, 190, 255)
        bottom = (155, 125, 125, 255)
        line = (255, 240, 230, 110)

    else:
        top = (175, 165, 150, 255)
        bottom = (95, 90, 85, 255)
        line = (255, 255, 255, 70)

    draw.rectangle((0, 1090, 1200, 1600), fill=bottom)
    draw.rectangle((0, 1090, 1200, 1110), fill=top)

    # Тонкие прожилки поверхности
    for i in range(7):
        x = random.randint(0, 1200)
        y = random.randint(1140, 1530)
        draw.line(
            (x, y, x + random.randint(100, 350), y - 25),
            fill=line,
            width=2
        )

    # Отражение и блеск
    draw.line(
        (0, 1110, 1200, 1110),
        fill=(255, 255, 255, 110),
        width=3
    )


def create_card(product, data):
    scene = data.get("scene", "home")

    if scene not in SCENES:
        scene = "home"

    background = download_scene(scene)
    background = ImageOps.fit(
        background,
        (1200, 1600)
    ).convert("RGBA")

    # Лёгкое затемнение для текста
    shade = Image.new(
        "RGBA",
        background.size,
        (0, 0, 0, 35)
    )
    background = Image.alpha_composite(background, shade)

    # Большая поверхность
    draw_counter(background, scene)

    # Размещение товара немного сбоку
    product.thumbnail((650, 850), Image.Resampling.LANCZOS)

    x = 650
    y = 1100 - product.height

    # Мягкая тень
    alpha = product.getchannel("A")
    shadow = Image.new("RGBA", product.size, (0, 0, 0, 0))
    shadow.putalpha(
        alpha.filter(ImageFilter.GaussianBlur(24))
    )

    shadow_layer = Image.new(
        "RGBA",
        background.size,
        (0, 0, 0, 0)
    )

    shadow_layer.alpha_composite(
        shadow,
        (x + 15, y + 22)
    )

    background = Image.alpha_composite(
        background,
        shadow_layer
    )

    # Сам товар
    background.alpha_composite(product, (x, y))

    draw = ImageDraw.Draw(background)

    # Верхний заголовок
    draw.rounded_rectangle(
        (45, 35, 1155, 155),
        radius=28,
        fill=(12, 18, 30, 220)
    )

    title = str(data.get("title", "ТОВАР"))[:50]
    subtitle = str(data.get("subtitle", ""))[:100]

    draw.text(
        (75, 55),
        title,
        font=get_font(40, True),
        fill="white"
    )

    draw.text(
        (78, 112),
        subtitle,
        font=get_font(21),
        fill=(220, 230, 245)
    )

    # Информационная панель слева
    draw.rounded_rectangle(
        (45, 390, 610, 1010),
        radius=32,
        fill=(10, 17, 30, 220),
        outline=(255, 255, 255, 65),
        width=2
    )

    draw.text(
        (85, 430),
        "ОСОБЕННОСТИ",
        font=get_font(29, True),
        fill=(120, 220, 255)
    )

    y = 500

    for item in data.get("characteristics", [])[:3]:
        draw.ellipse(
            (85, y + 8, 105, y + 28),
            fill=(90, 210, 255)
        )

        y = draw_wrapped(
            draw,
            item,
            125,
            y,
            get_font(22),
            "white",
            430
        ) + 35

    y += 15

    draw.text(
        (85, y),
        "ПРЕИМУЩЕСТВА",
        font=get_font(25, True),
        fill=(120, 220, 255)
    )

    y += 55

    for item in data.get("benefits", [])[:2]:
        draw.text(
            (85, y),
            "✓",
            font=get_font(23, True),
            fill=(100, 230, 170)
        )

        y = draw_wrapped(
            draw,
            item,
            125,
            y,
            get_font(20),
            "white",
            430
        ) + 18

    output = io.BytesIO()

    background.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    return output.getvalue()


async def build_card(photo_bytes, user_prompt):
    data = await asyncio.to_thread(
        analyze_product,
        photo_bytes,
        user_prompt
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
        "Привет! Я создаю рекламные карточки товаров.\n\n"
        "Отправь фотографию товара, а затем напиши пожелания "
        "к дизайну и фону.\n\n"
        "Я подберу окружение по категории товара."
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
        "Фото получил! Теперь напиши, какую карточку хочешь."
    )


@dp.message(F.text)
async def receive_text(message: Message):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    status = await message.answer(
        "Определяю категорию товара, удаляю фон и создаю сцену..."
    )

    try:
        result = await build_card(
            user_photos[user_id],
            message.text.strip()
        )

        await message.answer_photo(
            BufferedInputFile(
                result,
                filename="product_card.jpg"
            ),
            caption="Готово! Товар оформлен в подходящем окружении."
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
