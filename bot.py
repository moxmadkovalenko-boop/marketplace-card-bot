
import os
import io
import re
import json
import base64
import asyncio
import logging
import threading
import random
import sqlite3
from datetime import date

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
from aiogram import BaseMiddleware

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from google import genai
from google.genai import types


# ---------------- НАСТРОЙКИ ----------------

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

PHOTO_WORKER_URL = os.getenv("PHOTO_WORKER_URL")
PHOTO_API_KEY = os.getenv("PHOTO_API_KEY")

ADMIN_ID = 6018431912
DB_NAME = "stats.db"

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
user_waiting_prompt = {}

remover = None
remover_lock = threading.Lock()

CARD_MODE = "card"
EDIT_MODE = "edit"


# ---------------- БАЗА СТАТИСТИКИ ----------------

def init_stats():
    with sqlite3.connect(DB_NAME) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_seen TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS counters (
                name TEXT PRIMARY KEY,
                value INTEGER NOT NULL DEFAULT 0
            )
        """)

        connection.commit()


def register_user(user_id):
    today = date.today().isoformat()

    with sqlite3.connect(DB_NAME) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO users (user_id, first_seen)
            VALUES (?, ?)
            """,
            (user_id, today)
        )

        connection.commit()


def add_stat(name):
    with sqlite3.connect(DB_NAME) as connection:
        connection.execute(
            """
            INSERT INTO counters (name, value)
            VALUES (?, 1)
            ON CONFLICT(name)
            DO UPDATE SET value = value + 1
            """,
            (name,)
        )

        connection.commit()


def get_stats():
    today = date.today().isoformat()

    with sqlite3.connect(DB_NAME) as connection:
        total_users = connection.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]

        today_users = connection.execute(
            "SELECT COUNT(*) FROM users WHERE first_seen = ?",
            (today,)
        ).fetchone()[0]

        cards = connection.execute(
            "SELECT value FROM counters WHERE name = 'cards'"
        ).fetchone()

        edits = connection.execute(
            "SELECT value FROM counters WHERE name = 'edits'"
        ).fetchone()

    return {
        "users": total_users,
        "today": today_users,
        "cards": cards[0] if cards else 0,
        "edits": edits[0] if edits else 0
    }


class UserStatsMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if event.from_user:
            register_user(event.from_user.id)

        return await handler(event, data)


init_stats()
dp.message.outer_middleware(UserStatsMiddleware())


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
Ты профессиональный дизайнер продающих карточек
для Wildberries, Ozon и других маркетплейсов.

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


# ---------------- РАЗНЫЕ МАКЕТЫ ----------------

def get_layout(variant):
    layouts = [
        {
            "title": (65, 130),
            "product": (400, 390, 1140, 1280),
            "info": (55, 470, 370, 1110),
            "bottom": True,
            "product_bg": "right"
        },
        {
            "title": (65, 90),
            "product": (180, 350, 1020, 1100),
            "info": (70, 1120, 1130, 1350),
            "bottom": True,
            "product_bg": "center"
        },
        {
            "title": (65, 160),
            "product": (60, 410, 730, 1240),
            "info": (770, 430, 1140, 1130),
            "bottom": True,
            "product_bg": "left"
        },
        {
            "title": (65, 90),
            "product": (330, 330, 1130, 1060),
            "info": (65, 380, 290, 1100),
            "bottom": True,
            "product_bg": "right"
        },
        {
            "title": (65, 150),
            "product": (230, 420, 940, 1240),
            "info": (950, 430, 1140, 1190),
            "bottom": False,
            "product_bg": "center"
        }
    ]

    return layouts[variant % len(layouts)]


# ---------------- СОЗДАНИЕ КАРТОЧКИ ----------------

def create_card(product, data, style="bright", variant=0, settings=None):
    W, H = 1200, 1600
    settings = settings or {}

    palette = PALETTES.get(
        data.get("category", "other"),
        PALETTES["other"]
    )

    layout = get_layout(variant)

    if variant == 0:
        color_a = palette["a"]
        color_b = palette["b"]

    elif variant == 1:
        color_a = palette["light"]
        color_b = (255, 255, 255)

    elif variant == 2:
        color_a = (20, 25, 45)
        color_b = palette["b"]

    elif variant == 3:
        color_a = (250, 245, 235)
        color_b = palette["light"]

    else:
        color_a = palette["b"]
        color_b = palette["a"]

    if style == "minimal":
        color_a = (245, 246, 250)
        color_b = (225, 230, 240)

    elif style == "premium":
        color_a = (25, 25, 35)
        color_b = (65, 48, 75)

    elif style == "realistic":
        color_a = palette["light"]
        color_b = (210, 220, 225)

    elif style == "marketplace":
        color_a = (250, 250, 255)
        color_b = (225, 230, 245)

    canvas = make_gradient(W, H, color_a, color_b)
    draw = ImageDraw.Draw(canvas, "RGBA")

    category_decoration(draw, data.get("category", "other"), palette)

    if variant == 0:
        draw.ellipse(
            (750, -250, 1450, 450),
            fill=(*palette["accent"], 55)
        )

    elif variant == 1:
        for x in range(80, 1150, 180):
            draw.line(
                (x, 0, x, 1600),
                fill=(120, 130, 150, 18),
                width=2
            )

    elif variant == 2:
        draw.polygon(
            [(0, 0), (1200, 0), (1200, 260), (0, 480)],
            fill=(*palette["accent"], 35)
        )

    elif variant == 3:
        draw.ellipse(
            (-300, 650, 500, 1450),
            fill=(*palette["a"], 30)
        )

    else:
        for x in range(100, 1150, 140):
            draw.ellipse(
                (x, 300, x + 12, 312),
                fill=(*palette["accent"], 130)
            )

    if style == "premium":
        draw.rectangle(
            (30, 30, 1170, 1570),
            outline=(*palette["accent"], 170),
            width=5
        )

    if style in ("bright", "premium") or variant == 2 or variant == 4:
        title_color = (255, 255, 255)
    else:
        title_color = (25, 30, 45)

    text_color = (45, 50, 65)

    title_x, title_y = layout["title"]
    title_size = 55 if variant != 4 else 48

    draw_text_block(
        draw,
        data["title"][:55],
        title_x,
        title_y,
        font(title_size, True),
        title_color,
        1070,
        2
    )

    draw_text_block(
        draw,
        data["subtitle"][:100],
        title_x + 5,
        title_y + 140,
        font(26),
        title_color,
        1050,
        2
    )

    product_box = layout["product"]
    panel_color = (255, 255, 255, 235)

    rounded(
        draw,
        product_box,
        42 if variant != 3 else 100,
        panel_color
    )

    if variant in (0, 2, 4):
        rounded(
            draw,
            (
                product_box[0] + 15,
                product_box[1] + 15,
                product_box[2] - 15,
                product_box[3] - 15
            ),
            35,
            (245, 248, 255, 120)
        )

    product_copy = product.copy()

    scale = settings.get("product_scale", 1.0)

    max_w = int((product_box[2] - product_box[0] - 55) * scale)
    max_h = int((product_box[3] - product_box[1] - 55) * scale)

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

    shadow_layer.alpha_composite(shadow, (x + 10, y + 18))

    canvas = Image.alpha_composite(canvas, shadow_layer)
    canvas.alpha_composite(product_copy, (x, y))

    draw = ImageDraw.Draw(canvas, "RGBA")

    info_box = layout["info"]

    rounded(
        draw,
        info_box,
        30,
        (255, 255, 255, 240)
    )

    info_x = info_box[0] + 22
    info_y = info_box[1] + 22
    info_width = info_box[2] - info_box[0] - 42

    compact = info_width < 260

    heading_size = 19 if compact else 23
    item_size = 15 if compact else 18

    draw_text_block(
        draw,
        "ОСОБЕННОСТИ",
        info_x,
        info_y,
        font(heading_size, True),
        palette["a"],
        info_width,
        2
    )

    characteristics = data.get("characteristics", [])

    if not characteristics:
        characteristics = ["Подробности на фото товара"]

    y = info_y + 65

    for item in characteristics[:4]:
        draw.ellipse(
            (info_x, y + 3, info_x + 23, y + 26),
            fill=palette["a"]
        )

        draw.text(
            (info_x + 4, y + 1),
            "✓",
            font=font(16, True),
            fill="white"
        )

        y = draw_text_block(
            draw,
            item,
            info_x + 32,
            y,
            font(item_size, True),
            text_color,
            max(80, info_width - 35),
            3
        ) + 18

        if y > info_box[3] - 45:
            break

    benefits = data.get("benefits", [])

    if not benefits:
        benefits = ["Товар представлен на фотографии"]

    if layout["bottom"]:
        bottom_box = (55, 1370, 1145, 1530)

        rounded(
            draw,
            bottom_box,
            30,
            (255, 255, 255, 240)
        )

        draw.text(
            (85, 1385),
            "ПОЧЕМУ СТОИТ ВЫБРАТЬ",
            font=font(23, True),
            fill=palette["a"]
        )

        positions = [90, 620]

        for index, item in enumerate(benefits[:2]):
            bx = positions[index]

            draw.ellipse(
                (bx, 1450, bx + 35, 1485),
                fill=palette["a"]
            )

            draw.text(
                (bx + 6, 1450),
                "✓",
                font=font(22, True),
                fill="white"
            )

            draw_text_block(
                draw,
                item,
                bx + 45,
                1450,
                font(17, True),
                text_color,
                430,
                2
            )

    else:
        rounded(
            draw,
            (65, 1350, 1135, 1530),
            35,
            (255, 255, 255, 240)
        )

        draw.text(
            (95, 1370),
            "ПРЕИМУЩЕСТВА",
            font=font(23, True),
            fill=palette["a"]
        )

        for index, item in enumerate(benefits[:2]):
            bx = 100 + index * 520

            draw_text_block(
                draw,
                "✓ " + item,
                bx,
                1440,
                font(18, True),
                text_color,
                470,
                2
            )

    draw = ImageDraw.Draw(canvas, "RGBA")

    rounded(
        draw,
        (1030, 65, 1145, 115),
        20,
        (*palette["a"], 220)
    )

    draw.text(
        (1050, 75),
        f"0{variant + 1}",
        font=font(22, True),
        fill="white"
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
        asyncio.to_thread(analyze_product, photo_bytes, prompt),
        asyncio.to_thread(remove_background, photo_bytes)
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

    match = re.search(
        r"(?:название|заголовок)\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:
        data["title"] = match.group(1).strip()[:70]

    match = re.search(
        r"(?:подзаголовок|слоган)\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:
        data["subtitle"] = match.group(1).strip()[:120]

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

    if "убери преимущества" in command_lower:
        data["benefits"] = []

    if "убери характеристики" in command_lower:
        data["characteristics"] = []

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
    user_id = message.from_user.id

    user_modes[user_id] = CARD_MODE
    user_photos.pop(user_id, None)
    user_products.pop(user_id, None)
    user_waiting_prompt.pop(user_id, None)

    await message.answer(
        "Привет! Я умею создавать карточки товаров "
        "и редактировать фотографии.\n\n"
        "Выбери нужный режим:",
        reply_markup=MAIN_MENU
    )


# ---------------- СТАТИСТИКА АДМИНА ----------------

@dp.message(F.text == "/stats")
async def admin_stats(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    stats = get_stats()

    await message.answer(
        "📊 СТАТИСТИКА БОТА\n\n"
        f"👥 Всего пользователей: {stats['users']}\n"
        f"🆕 Новых сегодня: {stats['today']}\n\n"
        f"🛍 Создано галерей карточек: {stats['cards']}\n"
        f"🖼 Обработано фотографий: {stats['edits']}"
    )


# ---------------- ВЫБОР РЕЖИМА ----------------

@dp.message(F.text == "🛍 Создать карточку товара")
async def select_card_mode(message: Message):
    user_id = message.from_user.id

    user_modes[user_id] = CARD_MODE
    user_photos.pop(user_id, None)
    user_products.pop(user_id, None)
    user_waiting_prompt.pop(user_id, None)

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
    user_products.pop(user_id, None)
    user_waiting_prompt.pop(user_id, None)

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

    if user_id in user_photos:
        user_waiting_prompt[user_id] = True

        await message.answer(
            f"Выбран стиль: {STYLE_NAMES[user_styles[user_id]]}.\n\n"
            "Фото уже получил! Теперь напиши пожелания к дизайну "
            "или напиши «создай».",
            reply_markup=MAIN_MENU
        )
    else:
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

        file = await bot.get_file(photo.file_id)

        buffer = io.BytesIO()

        await bot.download_file(
            file.file_path,
            destination=buffer
        )

        photo_bytes = buffer.getvalue()

        user_photos[user_id] = photo_bytes

        if user_modes[user_id] == CARD_MODE:
            user_products.pop(user_id, None)
            user_waiting_prompt[user_id] = True

        if message.caption:
            if user_modes[user_id] == EDIT_MODE:
                await process_edit(message, message.caption)
            else:
                user_waiting_prompt.pop(user_id, None)
                await process_card(message, message.caption)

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

    photo_bytes = user_photos[user_id]

    user_waiting_prompt.pop(user_id, None)
    user_products.pop(user_id, None)

    style = user_styles.get(user_id, "bright")

    status = await message.answer(
        "🔍 Анализирую товар и удаляю фон...\n\n"
        "🎨 Создаю 5 разных дизайнов карточек.\n"
        "Это может занять несколько минут."
    )

    try:
        cards, data, product = await build_cards(
            photo_bytes,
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
            "original": photo_bytes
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

        add_stat("cards")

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

    photo_bytes = user_photos[user_id]

    status = await message.answer(
        "🎨 Начинаю редактировать фотографию...\n\n"
        "FLUX.2 Klein 4B обрабатывает изображение. "
        "Пожалуйста, подожди."
    )

    try:
        result = await build_edited_photo(
            photo_bytes,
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

        add_stat("edits")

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

    if user_waiting_prompt.get(user_id):
        user_waiting_prompt.pop(user_id, None)

        if text.lower() in ["создай", "создать", "готово"]:
            await process_card(
                message,
                "Создай красивую профессиональную карточку товара."
            )
        else:
            await process_card(message, text)

        return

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
        await process_card(message, text)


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
