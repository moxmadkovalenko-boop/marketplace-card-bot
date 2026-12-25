
import os
import io
import re
import json
import base64
import asyncio
import logging
import threading

import requests

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message,
    BufferedInputFile,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InputMediaPhoto
)
from aiogram.filters import CommandStart

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from google import genai
from google.genai import types


# ---------------- НАСТРОЙКИ ----------------

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

PHOTO_WORKER_URL = os.getenv("PHOTO_WORKER_URL")
PHOTO_API_KEY = os.getenv("PHOTO_API_KEY")

if not BOT_TOKEN or not GEMINI_API_KEY:
    raise RuntimeError("Не найдены BOT_TOKEN или GEMINI_API_KEY")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
client = genai.Client(api_key=GEMINI_API_KEY)

TEXT_MODEL = "gemini-3.5-flash-lite"

user_photos = {}
user_modes = {}
user_styles = {}
user_products = {}

remover = None
remover_lock = threading.Lock()

CARD_MODE = "card"
EDIT_MODE = "edit"


# ---------------- МЕНЮ ----------------

MAIN_MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🛍 Создать карточку товара")],
        [KeyboardButton(text="🖼 Создать и изменить фото")]
    ],
    resize_keyboard=True
)

STYLE_MENU = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="💎 Премиум"),
            KeyboardButton(text="✨ Минимализм")
        ],
        [
            KeyboardButton(text="🌈 Яркая инфографика"),
            KeyboardButton(text="📸 Реализм")
        ],
        [KeyboardButton(text="🛒 Маркетплейс")],
        [KeyboardButton(text="⬅️ Главное меню")]
    ],
    resize_keyboard=True
)

STYLES = {
    "💎 Премиум": "premium",
    "✨ Минимализм": "minimal",
    "🌈 Яркая инфографика": "bright",
    "📸 Реализм": "realistic",
    "🛒 Маркетплейс": "marketplace"
}

STYLE_NAMES = {
    "premium": "Премиум",
    "minimal": "Минимализм",
    "bright": "Яркая инфографика",
    "realistic": "Реализм",
    "marketplace": "Маркетплейс"
}


# ---------------- ЦВЕТОВЫЕ СХЕМЫ ----------------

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
Ты профессиональный эксперт по созданию продающих карточек
товаров для Wildberries, Ozon и других маркетплейсов.

Внимательно изучи изображение.

Пожелания пользователя:
{user_prompt}

Верни только JSON:

{{
  "title": "Название товара",
  "subtitle": "Короткий рекламный заголовок",
  "category": "electronics, beauty, bathroom, home, food или other",
  "characteristics": [
    "Характеристика",
    "Характеристика",
    "Характеристика",
    "Характеристика"
  ],
  "benefits": [
    "Преимущество",
    "Преимущество"
  ]
}}

Правила:
- Определи именно изображённый товар.
- Не путай товар с фоном и окружающими предметами.
- Не выдумывай мощность, объём, размеры, материалы и другие параметры.
- Если характеристика не видна и не указана пользователем, не добавляй её.
- Пиши грамотно и коротко на русском языке.
- Избегай повторов.
- Преимущества должны быть понятными покупателю.
- Не используй пустые рекламные фразы.
- Категорию выбирай по самому товару.

Категории:
Электроника — electronics.
Косметика — beauty.
Щётки и гигиена — bathroom.
Дом и кухня — home.
Еда — food.
Остальное — other.
"""

    response = client.models.generate_content(
        model=TEXT_MODEL,
        contents=[
            prompt,
            types.Part.from_bytes(
                data=photo_bytes,
                mime_type="image/jpeg"
            )
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json"
        )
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


# ---------------- ФОН ----------------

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

        if draw.textbbox(
            (0, 0), test, font=selected_font
        )[2] <= max_width:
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

        box = draw.textbbox(
            (x, y), line, font=selected_font
        )

        y += box[3] - box[1] + 8

    return y


def category_decoration(draw, category, palette):
    accent = (*palette["accent"], 45)

    if category == "electronics":
        for x in range(100, 1100, 150):
            draw.line(
                (x, 0, x + 250, 400),
                fill=accent,
                width=5
            )

    elif category == "beauty":
        for x, y, r in [
            (950, 200, 180),
            (150, 1250, 150),
            (1050, 1200, 100)
        ]:
            draw.ellipse(
                (x-r, y-r, x+r, y+r),
                fill=accent
            )

    elif category == "bathroom":
        for y in range(150, 1400, 180):
            draw.arc(
                (750, y, 1200, y + 250),
                0, 180,
                fill=accent,
                width=8
            )

    elif category == "home":
        draw.ellipse(
            (850, -200, 1400, 350),
            fill=accent
        )
        draw.ellipse(
            (-250, 1100, 350, 1700),
            fill=accent
        )

    elif category == "food":
        for x, y in [(950, 250), (200, 1250), (1050, 1300)]:
            draw.ellipse(
                (x-70, y-70, x+70, y+70),
                fill=accent
            )

    else:
        draw.ellipse(
            (750, -180, 1370, 440),
            fill=accent
        )


# ---------------- СОЗДАНИЕ КАРТОЧКИ ----------------

def create_card(product, data, style="bright", variant=0, settings=None):
    W, H = 1200, 1600

    settings = settings or {}

    palette = PALETTES.get(
        data.get("category", "other"),
        PALETTES["other"]
    )

    if style == "minimal":
        color_a = (245, 246, 250)
        color_b = (225, 230, 240)
        title_color = (25, 30, 45)
        text_color = (45, 50, 65)
        panel_color = (255, 255, 255, 245)

    elif style == "premium":
        color_a = (25, 25, 35)
        color_b = (65, 48, 75)
        title_color = (255, 255, 255)
        text_color = (45, 40, 50)
        panel_color = (255, 255, 255, 245)

    elif style == "realistic":
        color_a = palette["light"]
        color_b = (210, 220, 225)
        title_color = (35, 40, 50)
        text_color = (45, 50, 60)
        panel_color = (255, 255, 255, 230)

    elif style == "marketplace":
        color_a = (250, 250, 255)
        color_b = (225, 230, 245)
        title_color = (25, 35, 60)
        text_color = (45, 50, 65)
        panel_color = (255, 255, 255, 250)

    else:
        color_a = palette["a"]
        color_b = palette["b"]
        title_color = (255, 255, 255)
        text_color = (40, 45, 65)
        panel_color = (255, 255, 255, 245)

    canvas = make_gradient(
        W, H,
        color_a,
        color_b
    )

    draw = ImageDraw.Draw(canvas, "RGBA")

    category_decoration(
        draw,
        data.get("category", "other"),
        palette
    )

    if style == "premium":
        draw.rectangle(
            (30, 30, 1170, 1570),
            outline=(*palette["accent"], 170),
            width=5
        )

    title = data["title"][:55]
    subtitle = data["subtitle"][:100]

    # Разные композиции карточек
    if variant == 0:
        title_y = 150
        product_box = (420, 440, 1145, 1300)
        info_box = (55, 460, 390, 1050)

    elif variant == 1:
        title_y = 100
        product_box = (250, 390, 1150, 1250)
        info_box = (70, 1080, 1130, 1330)

    elif variant == 2:
        title_y = 180
        product_box = (80, 440, 760, 1250)
        info_box = (800, 450, 1135, 1100)

    elif variant == 3:
        title_y = 100
        product_box = (300, 360, 1130, 1130)
        info_box = (65, 400, 280, 1100)

    else:
        title_y = 160
        product_box = (250, 420, 950, 1250)
        info_box = (970, 440, 1140, 1150)

    draw_text_block(
        draw,
        title,
        65,
        title_y,
        font(55, True),
        title_color,
        1070,
        2
    )

    draw_text_block(
        draw,
        subtitle,
        70,
        title_y + 140,
        font(26),
        title_color,
        1050,
        2
    )

    rounded(
        draw,
        product_box,
        42,
        panel_color
    )

    product_copy = product.copy()

    scale = settings.get("product_scale", 1.0)

    max_w = int((product_box[2] - product_box[0] - 50) * scale)
    max_h = int((product_box[3] - product_box[1] - 50) * scale)

    product_copy.thumbnail(
        (max_w, max_h),
        Image.Resampling.LANCZOS
    )

    x = product_box[0] + (
        product_box[2] - product_box[0] - product_copy.width
    ) // 2

    y = product_box[1] + (
        product_box[3] - product_box[1] - product_copy.height
    ) // 2

    alpha = product_copy.getchannel("A")

    shadow = Image.new(
        "RGBA",
        product_copy.size,
        (0, 0, 0, 0)
    )

    shadow.putalpha(
        alpha.filter(
            ImageFilter.GaussianBlur(18)
        )
    )

    shadow_layer = Image.new(
        "RGBA",
        canvas.size,
        (0, 0, 0, 0)
    )

    shadow_layer.alpha_composite(
        shadow,
        (x + 10, y + 18)
    )

    canvas = Image.alpha_composite(
        canvas,
        shadow_layer
    )

    canvas.alpha_composite(
        product_copy,
        (x, y)
    )

    draw = ImageDraw.Draw(canvas, "RGBA")

    # Особенности
    rounded(
        draw,
        info_box,
        30,
        panel_color
    )

    info_x = info_box[0] + 25
    info_y = info_box[1] + 25
    info_width = info_box[2] - info_box[0] - 45

    draw_text_block(
        draw,
        "ОСОБЕННОСТИ",
        info_x,
        info_y,
        font(22, True),
        palette["a"],
        info_width,
        1
    )

    characteristics = data.get("characteristics", [])

    if not characteristics:
        characteristics = [
            "Характеристики не указаны на фотографии"
        ]

    y = info_y + 60

    for item in characteristics[:4]:
        draw.ellipse(
            (info_x, y + 4, info_x + 25, y + 29),
            fill=palette["a"]
        )

        draw.text(
            (info_x + 6, y + 3),
            "✓",
            font=font(17, True),
            fill="white"
        )

        y = draw_text_block(
            draw,
            item,
            info_x + 38,
            y,
            font(17, True),
            text_color,
            max(100, info_width - 45),
            3
        ) + 22

        if y > info_box[3] - 70:
            break

    # Преимущества
    rounded(
        draw,
        (55, 1360, 1145, 1530),
        30,
        panel_color
    )

    draw.text(
        (85, 1380),
        "ПРЕИМУЩЕСТВА",
        font=font(25, True),
        fill=palette["a"]
    )

    benefits = data.get("benefits", [])

    if not benefits:
        benefits = ["Товар представлен на фотографии"]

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
            font(18, True),
            text_color,
            420,
            2
        )

    output = io.BytesIO()

    canvas.convert("RGB").save(
        output,
        format="JPEG",
        quality=94,
        optimize=True
    )

    return output.getvalue()


# ---------------- ГАЛЕРЕЯ ИЗ 5 КАРТОЧЕК ----------------

async def build_cards(photo_bytes, prompt, style, settings=None):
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

    settings = settings or {}

    cards = await asyncio.gather(*[
        asyncio.to_thread(
            create_card,
            product,
            data,
            style,
            variant,
            settings
        )
        for variant in range(5)
    ])

    return cards, data, product


# ---------------- ПОДГОТОВКА ФОТО ДЛЯ FLUX ----------------

def prepare_edit_image(photo_bytes):
    image = Image.open(
        io.BytesIO(photo_bytes)
    ).convert("RGB")

    image.thumbnail(
        (511, 511),
        Image.Resampling.LANCZOS
    )

    output = io.BytesIO()

    image.save(
        output,
        format="JPEG",
        quality=88,
        optimize=True
    )

    return output.getvalue()


# ---------------- РЕДАКТИРОВАНИЕ ФОТО ----------------

def edit_photo_with_flux(photo_bytes, prompt):
    if not PHOTO_WORKER_URL or not PHOTO_API_KEY:
        raise RuntimeError(
            "Не настроены PHOTO_WORKER_URL или PHOTO_API_KEY в GitHub Secrets"
        )

    image_bytes = prepare_edit_image(photo_bytes)

    image_base64 = base64.b64encode(
        image_bytes
    ).decode("ascii")

    payload = {
        "image_base64": image_base64,
        "mime_type": "image/jpeg",
        "prompt": (
            "Edit the provided photograph according to these instructions: "
            + prompt
            + ". Preserve the main subject's identity, shape, proportions, "
              "important details and original appearance. "
              "Make the result realistic, professional and high quality."
        )
    }

    response = requests.post(
        PHOTO_WORKER_URL,
        json=payload,
        headers={
            "Authorization": f"Bearer {PHOTO_API_KEY}"
        },
        timeout=180
    )

    if response.status_code != 200:
        try:
            error_data = response.json()
            error_text = error_data.get(
                "error",
                str(error_data)
            )
        except Exception:
            error_text = response.text[:1000]

        raise RuntimeError(
            f"Cloudflare ошибка {response.status_code}: {error_text}"
        )

    content_type = response.headers.get(
        "Content-Type", ""
    )

    if not content_type.startswith("image/"):
        raise RuntimeError(
            "Worker не вернул изображение: "
            + response.text[:500]
        )

    return response.content


async def build_edited_photo(photo_bytes, prompt):
    return await asyncio.to_thread(
        edit_photo_with_flux,
        photo_bytes,
        prompt
    )


# ---------------- РЕДАКТИРОВАНИЕ ГОТОВОЙ КАРТОЧКИ ----------------

def apply_card_edit(data, command, settings):
    command_lower = command.lower()

    # Изменение заголовка
    match = re.search(
        r"(?:название|заголовок)\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:
        data["title"] = match.group(1).strip()[:70]

    # Изменение подзаголовка
    match = re.search(
        r"(?:подзаголовок|слоган)\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:
        data["subtitle"] = match.group(1).strip()[:120]

    # Увеличение и уменьшение товара
    if any(x in command_lower for x in [
        "увеличь товар", "товар больше", "увеличить товар"
    ]):
        settings["product_scale"] = min(
            1.25,
            settings.get("product_scale", 1.0) + 0.12
        )

    if any(x in command_lower for x in [
        "уменьши товар", "товар меньше", "уменьшить товар"
    ]):
        settings["product_scale"] = max(
            0.65,
            settings.get("product_scale", 1.0) - 0.12
        )

    # Изменение стиля
    style_words = {
        "премиум": "premium",
        "минимализм": "minimal",
        "минималистичный": "minimal",
        "яркую инфографику": "bright",
        "яркий стиль": "bright",
        "реалистичный стиль": "realistic",
        "маркетплейс": "marketplace"
    }

    new_style = None

    for word, style in style_words.items():
        if word in command_lower:
            new_style = style
            break

    # Удаление преимуществ
    if "убери преимущества" in command_lower:
        data["benefits"] = []

    # Удаление характеристик
    if "убери характеристики" in command_lower:
        data["characteristics"] = []

    # Добавление преимущества
    match = re.search(
        r"добавь преимущество\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:
        data.setdefault("benefits", []).append(
            match.group(1).strip()[:100]
        )
        data["benefits"] = data["benefits"][-2:]

    # Добавление характеристики
    match = re.search(
        r"добавь характеристику\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:
        data.setdefault("characteristics", []).append(
            match.group(1).strip()[:100]
        )
        data["characteristics"] = data["characteristics"][-4:]

    return data, settings, new_style


async def rebuild_saved_cards(user_id):
    saved = user_products[user_id]

    cards = await asyncio.gather(*[
        asyncio.to_thread(
            create_card,
            saved["product"],
            saved["data"],
            saved["style"],
            variant,
            saved["settings"]
        )
        for variant in range(5)
    ])

    saved["cards"] = cards

    return cards


# ---------------- СТАРТ ----------------

@dp.message(CommandStart())
async def start(message: Message):
    user_modes[message.from_user.id] = CARD_MODE

    await message.answer(
        "Привет! Я умею создавать карточки товаров "
        "и редактировать фотографии.\n\n"
        "Выбери нужный режим:",
        reply_markup=MAIN_MENU
    )


# ---------------- ВЫБОР РЕЖИМА ----------------

@dp.message(F.text == "🛍 Создать карточку товара")
async def select_card_mode(message: Message):
    user_id = message.from_user.id

    user_modes[user_id] = CARD_MODE
    user_photos.pop(user_id, None)

    await message.answer(
        "🛍 Режим создания карточек включён.\n\n"
        "Сначала выбери стиль оформления:",
        reply_markup=STYLE_MENU
    )


@dp.message(F.text == "🖼 Создать и изменить фото")
async def select_edit_mode(message: Message):
    user_id = message.from_user.id

    user_modes[user_id] = EDIT_MODE
    user_photos.pop(user_id, None)

    await message.answer(
        "🖼 Режим редактирования фото включён.\n\n"
        "Отправь фотографию и напиши, что нужно изменить.\n\n"
        "Например:\n"
        "• Убери задний фон.\n"
        "• Поставь товар в красивый магазин.\n"
        "• Сделай реалистичный фон природы.\n"
        "• Добавь красивые предметы вокруг товара.\n"
        "• Замени фон на роскошную студию.",
        reply_markup=MAIN_MENU
    )


# ---------------- ВЫБОР СТИЛЯ ----------------

@dp.message(F.text.in_(list(STYLES.keys())))
async def select_style(message: Message):
    user_id = message.from_user.id

    user_styles[user_id] = STYLES[message.text]
    user_modes[user_id] = CARD_MODE

    await message.answer(
        f"Выбран стиль: {STYLE_NAMES[user_styles[user_id]]}.\n\n"
        "Теперь отправь фотографию товара. "
        "Можешь добавить пожелания к дизайну в подписи.",
        reply_markup=MAIN_MENU
    )


@dp.message(F.text == "⬅️ Главное меню")
async def back_to_menu(message: Message):
    await message.answer(
        "Главное меню:",
        reply_markup=MAIN_MENU
    )


# ---------------- ПРИЁМ ФОТО ----------------

@dp.message(F.photo)
async def receive_photo(message: Message):
    try:
        user_id = message.from_user.id

        if user_id not in user_modes:
            user_modes[user_id] = CARD_MODE

        photo = message.photo[-1]

        file = await bot.get_file(
            photo.file_id
        )

        buffer = io.BytesIO()

        await bot.download_file(
            file.file_path,
            destination=buffer
        )

        photo_bytes = buffer.getvalue()

        user_photos[user_id] = photo_bytes

        if message.caption:
            if user_modes[user_id] == EDIT_MODE:
                await process_edit(
                    message,
                    message.caption
                )
            else:
                await process_card(
                    message,
                    message.caption
                )

        else:
            if user_modes[user_id] == EDIT_MODE:
                await message.answer(
                    "Фото получил!\n\n"
                    "Теперь напиши, что именно изменить."
                )
            else:
                if user_id not in user_styles:
                    await message.answer(
                        "Фото получил! Теперь выбери стиль оформления.",
                        reply_markup=STYLE_MENU
                    )
                else:
                    await message.answer(
                        "Фото получил! Напиши пожелания к дизайну "
                        "или напиши «создай»."
                    )

    except Exception:
        logging.exception("Ошибка получения фото")

        await message.answer(
            "Не удалось получить фотографию. Попробуй ещё раз."
        )


# ---------------- СОЗДАНИЕ ГАЛЕРЕИ ----------------

async def process_card(message: Message, prompt: str):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer(
            "Сначала отправь фотографию товара."
        )
        return

    style = user_styles.get(
        user_id,
        "bright"
    )

    status = await message.answer(
        "🔍 Анализирую товар и удаляю фон...\n\n"
        "🎨 Подбираю оформление и создаю 5 разных карточек.\n"
        "Это может занять несколько минут."
    )

    try:
        cards, data, product = await build_cards(
            user_photos[user_id],
            prompt,
            style
        )

        user_products[user_id] = {
            "data": data,
            "product": product,
            "style": style,
            "settings": {
                "product_scale": 1.0
            },
            "cards": cards,
            "original": user_photos[user_id]
        }

        media = []

        for index, card in enumerate(cards):
            media.append(
                InputMediaPhoto(
                    media=BufferedInputFile(
                        card,
                        filename=f"marketplace_card_{index + 1}.jpg"
                    ),
                    caption=(
                        f"Вариант {index + 1} из 5"
                        if index == 0 else None
                    )
                )
            )

        await message.answer_media_group(media)

        await message.answer(
            "✅ Готово! Созданы 5 разных вариантов карточки.\n\n"
            "Теперь можешь написать, что изменить.\n\n"
            "Примеры:\n"
            "• Увеличь товар.\n"
            "• Сделай минимализм.\n"
            "• Измени заголовок: Новый заголовок.\n"
            "• Добавь преимущество: Удобно использовать.\n"
            "• Убери преимущества.\n"
            "• Добавь характеристику: Компактный дизайн.",
            reply_markup=MAIN_MENU
        )

        await status.delete()

    except Exception as error:
        logging.exception("Ошибка создания карточек")

        await status.edit_text(
            "Не получилось создать карточки.\n\n"
            f"Ошибка: {str(error)[:700]}"
        )


# ---------------- ОБРАБОТКА ФОТО ----------------

async def process_edit(message: Message, prompt: str):
    user_id = message.from_user.id

    if user_id not in user_photos:
        await message.answer(
            "Сначала отправь фотографию."
        )
        return

    if not PHOTO_WORKER_URL or not PHOTO_API_KEY:
        await message.answer(
            "Редактор пока не настроен. "
            "Проверь PHOTO_WORKER_URL и PHOTO_API_KEY "
            "в GitHub Secrets."
        )
        return

    status = await message.answer(
        "🎨 Начинаю редактировать фотографию...\n\n"
        "FLUX.2 Klein 4B обрабатывает изображение. "
        "Пожалуйста, подожди."
    )

    try:
        result = await build_edited_photo(
            user_photos[user_id],
            prompt
        )

        user_photos[user_id] = result

        await message.answer_photo(
            BufferedInputFile(
                result,
                filename="edited_photo.png"
            ),
            caption="Готово! Фотография обработана."
        )

        await status.delete()

    except Exception as error:
        logging.exception("Ошибка редактирования фото")

        await status.edit_text(
            "Не получилось изменить фотографию.\n\n"
            f"Ошибка: {str(error)[:900]}"
        )


# ---------------- ТЕКСТОВЫЕ СООБЩЕНИЯ ----------------

@dp.message(F.text)
async def receive_text(message: Message):
    user_id = message.from_user.id
    text = message.text.strip()

    if user_id not in user_modes:
        user_modes[user_id] = CARD_MODE

    if text in [
        "🛍 Создать карточку товара",
        "🖼 Создать и изменить фото",
        "⬅️ Главное меню"
    ]:
        return

    if user_modes[user_id] == EDIT_MODE:
        if user_id not in user_photos:
            await message.answer(
                "Сначала отправь фотографию."
            )
            return

        await process_edit(message, text)
        return

    # Если карточка уже создана — редактируем её,
    # а не начинаем обработку оригинала заново.
    if user_id in user_products:
        saved = user_products[user_id]

        data, settings, new_style = apply_card_edit(
            saved["data"],
            text,
            saved["settings"]
        )

        saved["data"] = data

        if new_style:
            saved["style"] = new_style

        status = await message.answer(
            "✏️ Изменяю готовые карточки..."
        )

        try:
            cards = await rebuild_saved_cards(user_id)

            media = []

            for index, card in enumerate(cards):
                media.append(
                    InputMediaPhoto(
                        media=BufferedInputFile(
                            card,
                            filename=f"edited_card_{index + 1}.jpg"
                        ),
                        caption=(
                            f"Обновлённый вариант {index + 1} из 5"
                            if index == 0 else None
                        )
                    )
                )

            await message.answer_media_group(media)

            await status.delete()

        except Exception as error:
            logging.exception("Ошибка повторного создания карточек")

            await status.edit_text(
                "Не удалось обновить карточки.\n\n"
                f"Ошибка: {str(error)[:700]}"
            )

        return

    if user_id not in user_photos:
        await message.answer(
            "Сначала выбери режим и отправь фотографию.",
            reply_markup=MAIN_MENU
        )
        return

    if text.lower() in ["создай", "создать", "готово"]:
        await process_card(
            message,
            "Создай красивую профессиональную карточку товара."
        )
    else:
        await process_card(
            message,
            text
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
