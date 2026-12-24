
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

if not BOT_TOKEN:
    raise RuntimeError("Не найден BOT_TOKEN")
if not GEMINI_API_KEY:
    raise RuntimeError("Не найден GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_API_KEY)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

TEXT_MODEL = "gemini-3.5-flash-lite"

user_photos = {}

BACKGROUNDS = [
    "https://images.unsplash.com/photo-1507525428034-b723cf961d3e?w=1200",
    "https://images.unsplash.com/photo-1470770841072-f978cf4d019e?w=1200",
    "https://images.unsplash.com/photo-1441974231531-c6227db76b6e?w=1200",
    "https://images.unsplash.com/photo-1600210492486-724fe5c67fb0?w=1200",
    "https://images.unsplash.com/photo-1518837695005-2083093ee35b?w=1200",
    "https://images.unsplash.com/photo-1518005020951-eccb494ad742?w=1200",
    "https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=1200",
    "https://images.unsplash.com/photo-1470252649378-9c29740c9fa8?w=1200",
]

remover = None


def get_font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in paths:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def analyze_product(photo_bytes):
    prompt = """
Посмотри на фотографию товара и составь данные для продающей карточки.
Верни только JSON без Markdown:
{
"title": "Короткое название товара",
"subtitle": "Короткая привлекательная фраза",
"characteristics": ["Характеристика 1", "Характеристика 2", "Характеристика 3"],
"benefits": ["Преимущество 1", "Преимущество 2"]
}
ВАЖНО:
- Не придумывай характеристики, которых нельзя подтвердить по фото.
- Не выдумывай мощность, объём, материал, размеры и комплектацию.
- Если характеристика неизвестна, напиши только то, что действительно видно.
- Пиши коротко и грамотно на русском языке.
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
    if start == -1 or end == -1:
        raise ValueError("ИИ не вернул данные товара")

    data = json.loads(raw[start:end + 1])
    return data


def remove_background(photo_bytes):
    global remover

    if remover is None:
        remover = Remover(mode="base")

    original = Image.open(io.BytesIO(photo_bytes)).convert("RGB")
    result = remover.process(original, type="rgba")
    return result.convert("RGBA")


def download_background(prompt):
    keywords = {
        "пляж": 0,
        "море": 0,
        "горы": 1,
        "горы": 1,
        "лес": 2,
        "природа": 2,
        "интерьер": 3,
        "комната": 3,
        "вода": 4,
        "город": 5,
        "цветы": 6,
        "закат": 7,
    }

    chosen = None
    lower = prompt.lower()

    for word, index in keywords.items():
        if word in lower:
            chosen = index
            break

    if chosen is None:
        chosen = random.randrange(len(BACKGROUNDS))

    try:
        response = requests.get(
            BACKGROUNDS[chosen],
            timeout=25,
            headers={"User-Agent": "Mozilla/5.0"}
        )
        response.raise_for_status()
        return Image.open(io.BytesIO(response.content)).convert("RGB")
    except Exception:
        return None


def make_gradient():
    image = Image.new("RGB", (1200, 1600))
    pixels = image.load()

    for y in range(1600):
        ratio = y / 1600
        color = (
            int(24 + ratio * 35),
            int(35 + ratio * 45),
            int(65 + ratio * 75)
        )
        for x in range(1200):
            pixels[x, y] = color

    return image


def fit_text(draw, text, font, max_width):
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


def draw_wrapped(draw, text, x, y, font, color, max_width, spacing=8):
    lines = fit_text(draw, text, font, max_width)

    for line in lines:
        draw.text((x, y), line, font=font, fill=color)
        box = draw.textbbox((x, y), line, font=font)
        y += box[3] - box[1] + spacing

    return y


def create_card(product, data, prompt):
    background = download_background(prompt)
    if background is None:
        background = make_gradient()

    background = ImageOps.fit(background, (1200, 1600))
    background = background.convert("RGBA")

    # Затемнение для читаемости текста
    shade = Image.new("RGBA", background.size, (0, 0, 0, 55))
    background = Image.alpha_composite(background, shade)

    # Подготовка вырезанного товара
    product.thumbnail((900, 850), Image.Resampling.LANCZOS)

    # Мягкая тень под товаром
    alpha = product.getchannel("A")
    shadow = Image.new("RGBA", product.size, (0, 0, 0, 0))
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(25)))

    x = (1200 - product.width) // 2
    y = 180

    shadow_layer = Image.new("RGBA", background.size, (0, 0, 0, 0))
    shadow_layer.alpha_composite(shadow, (x + 12, y + 22))
    background = Image.alpha_composite(background, shadow_layer)

    background.alpha_composite(product, (x, y))

    draw = ImageDraw.Draw(background)

    # Заголовок
    draw.rounded_rectangle(
        (45, 35, 1155, 145),
        radius=28,
        fill=(10, 15, 30, 190)
    )

    title = str(data.get("title", "ТОВАР"))[:55]
    draw.text(
        (75, 58),
        title,
        font=get_font(43, True),
        fill="white"
    )

    subtitle = str(data.get("subtitle", ""))[:100]
    draw.text(
        (78, 112),
        subtitle,
        font=get_font(21),
        fill=(220, 230, 245)
    )

    # Нижняя информационная панель
    draw.rounded_rectangle(
        (45, 1080, 1155, 1550),
        radius=38,
        fill=(10, 16, 30, 225)
    )

    draw.text(
        (85, 1120),
        "ОСОБЕННОСТИ ТОВАРА",
        font=get_font(32, True),
        fill=(255, 255, 255)
    )

    characteristics = data.get("characteristics", [])
    benefits = data.get("benefits", [])

    y = 1180
    for item in characteristics[:3]:
        draw.ellipse((88, y + 8, 108, y + 28), fill=(90, 210, 255))
        y = draw_wrapped(
            draw, item, 130, y,
            get_font(24), "white", 950, 5
        ) + 13

    y += 8
    draw.text(
        (85, y),
        "ПРЕИМУЩЕСТВА",
        font=get_font(27, True),
        fill=(120, 220, 255)
    )
    y += 48

    for item in benefits[:2]:
        draw.text(
            (90, y),
            "✓",
            font=get_font(25, True),
            fill=(100, 230, 170)
        )
        y = draw_wrapped(
            draw, item, 130, y,
            get_font(22), "white", 950, 4
        ) + 8

    output = io.BytesIO()
    background.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )
    output.seek(0)
    return output.getvalue()


async def build_card(photo_bytes, prompt):
    data = await asyncio.to_thread(analyze_product, photo_bytes)
    product = await asyncio.to_thread(remove_background, photo_bytes)
    result = await asyncio.to_thread(create_card, product, data, prompt)
    return result


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Я создаю профессиональные карточки товаров.\n\n"
        "1. Отправь фотографию товара.\n"
        "2. Напиши, какой фон хочешь: пляж, горы, лес, интерьер или другой.\n"
        "3. Я вырежу товар, оформлю фон и добавлю характеристики."
    )


@dp.message(F.photo)
async def receive_photo(message: Message):
    photo = message.photo[-1]
    file = await bot.get_file(photo.file_id)

    buffer = io.BytesIO()
    await bot.download_file(file.file_path, destination=buffer)

    user_photos[message.from_user.id] = buffer.getvalue()

    await message.answer(
        "Фото получил! Теперь напиши, какой фон и оформление хочешь."
    )


@dp.message(F.text)
async def receive_prompt(message: Message):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer("Сначала отправь фотографию товара.")
        return

    photo_bytes = user_photos[user_id]
    prompt = message.text.strip()

    status = await message.answer(
        "Обрабатываю фото, удаляю старый фон и создаю карточку. Это может занять несколько минут..."
    )

    try:
        result = await build_card(photo_bytes, prompt)

        await message.answer_photo(
            BufferedInputFile(result, filename="product_card.jpg"),
            caption="Готово! Карточка товара создана."
        )

    except Exception as error:
        logging.exception("Ошибка создания карточки")
        await status.edit_text(
            "Не получилось создать карточку.\n"
            f"Ошибка: {str(error)[:700]}"
        )
        return

    try:
        await status.delete()
    except Exception:
        pass


async def main():
    logging.info("Marketplace bot started")

    # Модель удаления фона загружается при первом запуске обработки.
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
