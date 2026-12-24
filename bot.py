
import os
import io
import re
import json
import random
import asyncio
import logging
import threading
import requests

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import CommandStart

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
from google import genai
from google.genai import types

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
remover_lock = threading.Lock()
user_photos = {}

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


def wants_background_removal(prompt):
    text = prompt.lower().replace("ё", "е")

    commands = [
        "убери фон",
        "удали фон",
        "убрать фон",
        "удалить фон",
        "убери задний фон",
        "удали задний фон",
        "убрать задний фон",
        "удалить задний фон",
        "сделай прозрачный фон",
        "прозрачный задний фон",
        "вырежи товар",
        "вырезать товар",
        "remove background",
        "remove the background",
    ]

    return any(command in text for command in commands)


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
Проанализируй товар на фотографии.

Пожелания:
{user_prompt}

Верни только JSON:
{{
"title": "Название товара",
"subtitle": "Короткий заголовок",
"category": "Категория",
"scene": "bathroom, electronics, beauty, home или nature",
"characteristics": ["Характеристика 1", "Характеристика 2", "Характеристика 3"],
"benefits": ["Преимущество 1", "Преимущество 2"]
}}

Выбор окружения:
- Зубные щётки, бытовая химия, гигиена: bathroom.
- Телефоны, компьютеры, электроника: electronics.
- Косметика, духи, кремы: beauty.
- Дом и кухня: home.
- Остальное: подходящая сцена.

Не выдумывай характеристики.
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

    raw = (response.text or "").strip()
    raw = re.sub(r"^```(?:json)?", "", raw)
    raw = re.sub(r"```$", "", raw).strip()

    start = raw.find("{")
    end = raw.rfind("}")

    if start < 0 or end < 0:
        raise ValueError("Не удалось распознать товар")

    data = json.loads(raw[start:end + 1])

    if data.get("scene") not in SCENES:
        data["scene"] = "home"

    return data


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


def download_scene(scene):
    urls = SCENES.get(scene, SCENES["home"])
    choices = urls.copy()
    random.shuffle(choices)

    for url in choices:
        try:
            response = requests.get(
                url,
                timeout=20,
                headers={"User-Agent": "Mozilla/5.0"}
            )
            response.raise_for_status()

            return Image.open(
                io.BytesIO(response.content)
            ).convert("RGB")

        except Exception:
            logging.exception("Ошибка загрузки фона")

    return Image.new("RGB", (1200, 1600), (35, 45, 65))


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
    draw = ImageDraw.Draw(image, "RGBA")

    if scene == "bathroom":
        top = (215, 210, 200, 255)
        bottom = (145, 140, 135, 255)
    elif scene == "electronics":
        top = (65, 75, 90, 255)
        bottom = (25, 30, 42, 255)
    elif scene == "beauty":
        top = (220, 195, 190, 255)
        bottom = (155, 125, 125, 255)
    else:
        top = (175, 165, 150, 255)
        bottom = (95, 90, 85, 255)

    draw.rectangle((0, 1090, 1200, 1600), fill=bottom)
    draw.rectangle((0, 1090, 1200, 1110), fill=top)
    draw.line(
        (0, 1110, 1200, 1110),
        fill=(255, 255, 255, 110),
        width=3
    )


def create_card(product, data):
    scene = data.get("scene", "home")
    if scene not in SCENES:
        scene = "home"

    background = ImageOps.fit(
        download_scene(scene),
        (1200, 1600)
    ).convert("RGBA")

    shade = Image.new("RGBA", background.size, (0, 0, 0, 25))
    background = Image.alpha_composite(background, shade)

    draw_counter(background, scene)

    product.thumbnail((560, 850), Image.Resampling.LANCZOS)

    x = 1200 - product.width - 55
    y = 1100 - product.height

    alpha = product.getchannel("A")
    shadow = Image.new("RGBA", product.size, (0, 0, 0, 0))
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(24)))

    shadow_layer = Image.new("RGBA", background.size, (0, 0, 0, 0))
    shadow_layer.alpha_composite(shadow, (x + 15, y + 22))

    background = Image.alpha_composite(background, shadow_layer)
    background.alpha_composite(product, (x, y))

    draw = ImageDraw.Draw(background)

    draw.rounded_rectangle(
        (35, 35, 1165, 155),
        radius=28,
        fill=(12, 18, 30, 220)
    )

    draw.text(
        (65, 55),
        str(data.get("title", "ТОВАР"))[:50],
        font=get_font(40, True),
        fill="white"
    )

    draw.text(
        (68, 112),
        str(data.get("subtitle", ""))[:100],
        font=get_font(21),
        fill=(220, 230, 245)
    )

    draw.rounded_rectangle(
        (35, 390, 590, 1010),
        radius=32,
        fill=(10, 17, 30, 220),
        outline=(255, 255, 255, 65),
        width=2
    )

    draw.text(
        (75, 430),
        "ОСОБЕННОСТИ",
        font=get_font(29, True),
        fill=(120, 220, 255)
    )

    y = 500

    for item in data.get("characteristics", [])[:3]:
        draw.ellipse((75, y + 8, 95, y + 28), fill=(90, 210, 255))
        y = draw_wrapped(
            draw, item, 115, y, get_font(22), "white", 430
        ) + 35

    y += 15

    if y < 900:
        draw.text(
            (75, y),
            "ПРЕИМУЩЕСТВА",
            font=get_font(25, True),
            fill=(120, 220, 255)
        )

        y += 55

        for item in data.get("benefits", [])[:2]:
            if y > 960:
                break

            draw.text(
                (75, y),
                "✓",
                font=get_font(23, True),
                fill=(100, 230, 170)
            )

            y = draw_wrapped(
                draw, item, 115, y, get_font(20), "white", 430
            ) + 18

    output = io.BytesIO()
    background.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    return output.getvalue()


def create_original_photo_card(photo_bytes, data):
    # Если фон не просили удалять, используем исходное фото.
    original = Image.open(
        io.BytesIO(photo_bytes)
    ).convert("RGB")

    canvas = ImageOps.fit(
        original,
        (1200, 1600)
    ).convert("RGBA")

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    draw.rounded_rectangle(
        (35, 35, 1165, 175),
        radius=28,
        fill=(12, 18, 30, 215)
    )

    draw.text(
        (65, 55),
        str(data.get("title", "ТОВАР"))[:50],
        font=get_font(40, True),
        fill="white"
    )

    draw.text(
        (68, 115),
        str(data.get("subtitle", ""))[:100],
        font=get_font(21),
        fill=(220, 230, 245)
    )

    draw.rounded_rectangle(
        (35, 1120, 1165, 1555),
        radius=30,
        fill=(10, 17, 30, 220)
    )

    y = 1160

    draw.text(
        (75, y),
        "ОСОБЕННОСТИ",
        font=get_font(27, True),
        fill=(120, 220, 255)
    )

    y += 55

    for item in data.get("characteristics", [])[:3]:
        y = draw_wrapped(
            draw, item, 80, y, get_font(21), "white", 1030
        ) + 12

    canvas = Image.alpha_composite(canvas, overlay)

    output = io.BytesIO()
    canvas.convert("RGB").save(
        output,
        format="JPEG",
        quality=94
    )

    return output.getvalue()


async def build_card(photo_bytes, prompt):
    data = await asyncio.to_thread(
        analyze_product, photo_bytes, prompt
    )

    if wants_background_removal(prompt):
        product = await asyncio.to_thread(
            remove_background, photo_bytes
        )
        result = await asyncio.to_thread(
            create_card, product, data
        )
    else:
        result = await asyncio.to_thread(
            create_original_photo_card, photo_bytes, data
        )

    return result


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю рекламные карточки товаров.\n\n"
        "1. Отправь фотографию.\n"
        "2. Напиши пожелания к карточке.\n\n"
        "Если хочешь удалить фон, напиши: «Убери задний фон».\n"
        "Без этой команды я сохраню исходный фон."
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

        user_photos[message.from_user.id] = buffer.getvalue()

        await message.answer(
            "Фото получил! Напиши пожелания к карточке.\n"
            "Если нужно удалить фон, скажи об этом."
        )

    except Exception:
        logging.exception("Ошибка получения фото")
        await message.answer("Не удалось получить фотографию.")


@dp.message(F.text)
async def receive_text(message: Message):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    prompt = message.text.strip()
    status = await message.answer("Начинаю обработку фотографии...")

    try:
        if wants_background_removal(prompt):
            product = await asyncio.to_thread(
                remove_background,
                user_photos[user_id]
            )

            output = io.BytesIO()
            product.save(output, format="PNG")

            await message.answer_document(
                BufferedInputFile(
                    output.getvalue(),
                    filename="product_without_background.png"
                ),
                caption="Готово! Фон удалён. Это PNG с прозрачностью."
            )

        else:
            result = await build_card(
                user_photos[user_id],
                prompt
            )

            await message.answer_photo(
                BufferedInputFile(
                    result,
                    filename="product_card.jpg"
                ),
                caption="Готово! Карточка создана. Исходный фон сохранён."
            )

        await status.delete()

    except Exception as error:
        logging.exception("Ошибка обработки")

        await status.edit_text(
            "Не получилось обработать фото.\n"
            f"Ошибка: {str(error)[:700]}"
        )


async def main():
    logging.info("Marketplace bot started")
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Запускаю Telegram polling")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
