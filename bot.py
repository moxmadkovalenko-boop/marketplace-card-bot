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
import time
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

PHOTO_WORKER_URL = os.getenv("PHOTO_WORKER_URL")
PHOTO_API_KEY = os.getenv("PHOTO_API_KEY")

ADMIN_ID = 6018431912
DB_NAME = "stats.db"

if not BOT_TOKEN or not GEMINI_API_KEY:
    raise RuntimeError(
        "Не найдены BOT_TOKEN или GEMINI_API_KEY"
    )

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

client = genai.Client(
    api_key=GEMINI_API_KEY
)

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

dp.message.outer_middleware(
    UserStatsMiddleware()
)


# ---------------- МЕНЮ ----------------

MAIN_MENU = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(
                text="🛍 Создать карточку товара"
            )
        ],
        [
            KeyboardButton(
                text="🖼 Создать и изменить фото"
            )
        ]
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
        [
            KeyboardButton(text="🛒 Маркетплейс")
        ],
        [
            KeyboardButton(text="⬅️ Главное меню")
        ]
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
            logging.info(
                "Загружаю модель удаления фона..."
            )

            remover = Remover(
                mode="base"
            )

            logging.info(
                "Модель удаления фона загружена"
            )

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


# ---------------- ПОВТОРНЫЕ ПОПЫТКИ GEMINI ----------------

def is_temporary_error(error):
    text = str(error).lower()

    temporary_words = [
        "429",
        "500",
        "502",
        "503",
        "504",
        "unavailable",
        "resource_exhausted",
        "high demand",
        "temporarily",
        "timeout",
        "timed out",
        "connection",
        "internal server error",
        "overloaded"
    ]

    return any(
        word in text
        for word in temporary_words
    )


def generate_gemini_content(photo_bytes, prompt):

    last_error = None

    for attempt in range(3):

        try:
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

            return response

        except Exception as error:
            last_error = error

            logging.warning(
                "Ошибка Gemini, попытка %s из 3: %s",
                attempt + 1,
                error
            )

            if not is_temporary_error(error):
                raise

            if attempt < 2:
                time.sleep(2 * (attempt + 1))

    raise RuntimeError(
        "Сервис ИИ временно перегружен. "
        "Попробуй ещё раз немного позже. "
        f"Подробности: {str(last_error)[:250]}"
    )


# ---------------- АНАЛИЗ ТОВАРА ----------------

def analyze_product(photo_bytes, user_prompt):

    prompt = f"""
Ты профессиональный дизайнер продающих карточек
для Wildberries, Ozon и других маркетплейсов.

Твоя задача — внимательно изучить фотографию товара
и подготовить качественный текст для карточек.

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

ВАЖНЫЕ ПРАВИЛА:

- Определи именно изображённый товар.
- Не путай товар с фоном и окружающими предметами.
- Не выдумывай мощность, объём, размеры и материалы.
- Не придумывай технические характеристики.
- Если характеристика неизвестна, лучше не добавляй её.
- Пиши грамотно на русском языке.
- Заголовок должен быть коротким и понятным.
- Не используй пустые рекламные фразы.
- Избегай повторов.
- Преимущества должны быть понятными покупателю.
- Не повторяй одно и то же разными словами.
- Не добавляй характеристики, которых нет на фото
  или в пожеланиях пользователя.

Категории:

Электроника — electronics.
Косметика — beauty.
Щётки и гигиена — bathroom.
Дом и кухня — home.
Еда — food.
Остальное — other.
"""

    response = generate_gemini_content(
        photo_bytes,
        prompt
    )

    raw = (
        response.text or ""
    ).strip()

    raw = re.sub(
        r"^```(?:json)?",
        "",
        raw
    )

    raw = re.sub(
        r"```$",
        "",
        raw
    ).strip()

    start = raw.find("{")
    end = raw.rfind("}")

    if start == -1 or end == -1:
        raise ValueError(
            "ИИ не вернул правильное описание товара"
        )

    data = json.loads(
        raw[start:end + 1]
    )

    if not isinstance(data, dict):
        raise ValueError(
            "Неправильный формат ответа ИИ"
        )

    if data.get("category") not in PALETTES:
        data["category"] = "other"

    data["title"] = str(
        data.get("title") or "ТОВАР"
    )[:70]

    data["subtitle"] = str(
        data.get("subtitle") or ""
    )[:120]

    if not isinstance(
        data.get("characteristics"),
        list
    ):
        data["characteristics"] = []

    if not isinstance(
        data.get("benefits"),
        list
    ):
        data["benefits"] = []

    data["characteristics"] = [
        str(x)[:100]
        for x in data["characteristics"][:4]
        if str(x).strip()
    ]

    data["benefits"] = [
        str(x)[:100]
        for x in data["benefits"][:2]
        if str(x).strip()
    ]

    return data


# ---------------- ГРАДИЕНТ ----------------

def make_gradient(width, height, color_a, color_b):

    image = Image.new(
        "RGB",
        (width, height)
    )

    pixels = image.load()

    for y in range(height):

        t = y / max(
            1,
            height - 1
        )

        color = tuple(
            int(
                color_a[i] * (1 - t)
                + color_b[i] * t
            )
            for i in range(3)
        )

        for x in range(width):
            pixels[x, y] = color

    return image.convert("RGBA")


# ---------------- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ----------------

def rounded(
    draw,
    box,
    radius,
    fill,
    outline=None,
    width=1
):

    draw.rounded_rectangle(
        box,
        radius=radius,
        fill=fill,
        outline=outline,
        width=width
    )


def wrap_text(
    draw,
    text,
    selected_font,
    max_width
):

    words = str(text).split()

    lines = []
    current = ""

    for word in words:

        test = (
            current + " " + word
        ).strip()

        if draw.textbbox(
            (0, 0),
            test,
            font=selected_font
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
    draw,
    text,
    x,
    y,
    selected_font,
    color,
    max_width,
    max_lines=3
):

    lines = wrap_text(
        draw,
        text,
        selected_font,
        max_width
    )[:max_lines]

    for line in lines:

        draw.text(
            (x, y),
            line,
            font=selected_font,
            fill=color
        )

        box = draw.textbbox(
            (x, y),
            line,
            font=selected_font
        )

        y += (
            box[3] - box[1] + 8
        )

    return y


# ---------------- РАЗНЫЕ ДЕКОРАЦИИ ----------------

def category_decoration(
    draw,
    category,
    palette,
    rng
):

    accent = (
        *palette["accent"],
        38
    )

    if category == "electronics":

        for _ in range(9):

            x = rng.randint(0, 1100)
            y = rng.randint(0, 1500)

            draw.line(
                (
                    x,
                    y,
                    x + rng.randint(80, 260),
                    y + rng.randint(80, 260)
                ),
                fill=accent,
                width=rng.randint(2, 6)
            )

    elif category == "beauty":

        for _ in range(7):

            x = rng.randint(0, 1200)
            y = rng.randint(0, 1600)
            r = rng.randint(40, 180)

            draw.ellipse(
                (
                    x - r,
                    y - r,
                    x + r,
                    y + r
                ),
                fill=accent
            )

    elif category == "bathroom":

        for _ in range(7):

            x = rng.randint(650, 1100)
            y = rng.randint(100, 1400)

            draw.arc(
                (
                    x,
                    y,
                    x + 250,
                    y + 200
                ),
                0,
                180,
                fill=accent,
                width=7
            )

    elif category == "home":

        for _ in range(5):

            x = rng.randint(0, 1100)
            y = rng.randint(0, 1500)
            r = rng.randint(70, 190)

            draw.ellipse(
                (
                    x - r,
                    y - r,
                    x + r,
                    y + r
                ),
                fill=accent
            )

    elif category == "food":

        for _ in range(12):

            x = rng.randint(0, 1200)
            y = rng.randint(0, 1600)
            r = rng.randint(15, 65)

            draw.ellipse(
                (
                    x - r,
                    y - r,
                    x + r,
                    y + r
                ),
                fill=accent
            )

    else:

        for _ in range(9):

            x = rng.randint(0, 1200)
            y = rng.randint(0, 1600)
            r = rng.randint(30, 150)

            draw.ellipse(
                (
                    x - r,
                    y - r,
                    x + r,
                    y + r
                ),
                fill=accent
            )


# ---------------- РАЗНЫЕ ФОНЫ ----------------

def decorate_background(
    canvas,
    draw,
    palette,
    style,
    variant,
    rng
):

    W, H = canvas.size

    accent = palette["accent"]
    primary = palette["a"]

    background_type = variant % 5

    if style == "premium":

        draw.rectangle(
            (25, 25, W - 25, H - 25),
            outline=(*accent, 180),
            width=4
        )

        for _ in range(12):

            x = rng.randint(40, W - 40)
            y = rng.randint(40, H - 40)

            draw.ellipse(
                (
                    x - 3,
                    y - 3,
                    x + 3,
                    y + 3
                ),
                fill=(*accent, 180)
            )

    elif style == "minimal":

        draw.line(
            (65, 300, 1135, 300),
            fill=(*primary, 35),
            width=3
        )

        draw.line(
            (65, 1320, 1135, 1320),
            fill=(*primary, 35),
            width=3
        )

    elif style == "bright":

        draw.ellipse(
            (750, -250, 1450, 450),
            fill=(*accent, 65)
        )

        draw.ellipse(
            (-300, 1150, 350, 1750),
            fill=(*primary, 55)
        )

    elif style == "realistic":

        draw.ellipse(
            (780, -200, 1400, 420),
            fill=(255, 255, 255, 75)
        )

        draw.ellipse(
            (-250, 1150, 350, 1750),
            fill=(255, 255, 255, 65)
        )

    else:

        draw.rectangle(
            (0, 0, W, 15),
            fill=(*primary, 180)
        )

    if background_type == 0:

        draw.ellipse(
            (750, -250, 1450, 450),
            fill=(*accent, 48)
        )

    elif background_type == 1:

        for x in range(70, 1150, 140):

            draw.line(
                (x, 0, x, H),
                fill=(*primary, 20),
                width=2
            )

    elif background_type == 2:

        draw.polygon(
            [
                (0, 0),
                (W, 0),
                (W, 270),
                (0, 500)
            ],
            fill=(*accent, 38)
        )

    elif background_type == 3:

        draw.ellipse(
            (-300, 650, 500, 1450),
            fill=(*primary, 35)
        )

        draw.ellipse(
            (850, 850, 1450, 1450),
            fill=(*accent, 30)
        )

    else:

        for _ in range(35):

            x = rng.randint(20, W - 20)
            y = rng.randint(20, H - 20)
            r = rng.randint(3, 10)

            draw.ellipse(
                (
                    x - r,
                    y - r,
                    x + r,
                    y + r
                ),
                fill=(*accent, rng.randint(40, 120))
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

def create_card(
    product,
    data,
    style="bright",
    variant=0,
    settings=None
):

    W, H = 1200, 1600

    settings = settings or {}

    seed = settings.get(
        "design_seed",
        12345
    )

    rng = random.Random(
        seed + variant * 1009
    )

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

    canvas = make_gradient(
        W,
        H,
        color_a,
        color_b
    )

    draw = ImageDraw.Draw(
        canvas,
        "RGBA"
    )

    decorate_background(
        canvas,
        draw,
        palette,
        style,
        variant,
        rng
    )

    category_decoration(
        draw,
        data.get("category", "other"),
        palette,
        rng
    )

    if style == "premium":

        draw.rectangle(
            (30, 30, 1170, 1570),
            outline=(*palette["accent"], 170),
            width=5
        )

    if style in (
        "bright",
        "premium"
    ) or variant in (2, 4):

        title_color = (255, 255, 255)

    else:

        title_color = (25, 30, 45)

    text_color = (45, 50, 65)

    if style == "premium":
        text_color = (35, 35, 45)

    title_x, title_y = layout["title"]

    title_size = (
        55 if variant != 4 else 48
    )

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

    panel_color = (
        255,
        255,
        255,
        235
    )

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

    scale = settings.get(
        "product_scale",
        1.0
    )

    max_w = int(
        (
            product_box[2]
            - product_box[0]
            - 55
        ) * scale
    )

    max_h = int(
        (
            product_box[3]
            - product_box[1]
            - 55
        ) * scale
    )

    max_w = max(50, max_w)
    max_h = max(50, max_h)

    product_copy.thumbnail(
        (max_w, max_h),
        Image.Resampling.LANCZOS
    )

    x = product_box[0] + (
        product_box[2]
        - product_box[0]
        - product_copy.width
    ) // 2

    y = product_box[1] + (
        product_box[3]
        - product_box[1]
        - product_copy.height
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

    draw = ImageDraw.Draw(
        canvas,
        "RGBA"
    )

    # Информационная панель

    info_box = layout["info"]

    rounded(
        draw,
        info_box,
        30,
        (255, 255, 255, 240)
    )

    info_x = info_box[0] + 22
    info_y = info_box[1] + 22

    info_width = (
        info_box[2]
        - info_box[0]
        - 42
    )

    compact = info_width < 260

    heading_size = (
        19 if compact else 23
    )

    item_size = (
        15 if compact else 18
    )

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

    characteristics = data.get(
        "characteristics",
        []
    )

    if not characteristics:

        characteristics = [
            "Подробности на фото товара"
        ]

    y = info_y + 65

    for item in characteristics[:4]:

        draw.ellipse(
            (
                info_x,
                y + 3,
                info_x + 23,
                y + 26
            ),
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

    # Преимущества

    benefits = data.get(
        "benefits",
        []
    )

    if not benefits:

        benefits = [
            "Товар представлен на фотографии"
        ]

    if layout["bottom"]:

        bottom_box = (
            55,
            1370,
            1145,
            1530
        )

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

        positions = [
            90,
            620
        ]

        for index, item in enumerate(
            benefits[:2]
        ):

            bx = positions[index]

            draw.ellipse(
                (
                    bx,
                    1450,
                    bx + 35,
                    1485
                ),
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

        for index, item in enumerate(
            benefits[:2]
        ):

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

    # Номер варианта

    draw = ImageDraw.Draw(
        canvas,
        "RGBA"
    )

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

async def build_cards(
    photo_bytes,
    prompt,
    style,
    settings=None
):

    settings = settings or {}

    settings.setdefault(
        "product_scale",
        1.0
    )

    settings.setdefault(
        "design_seed",
        random.randint(100000, 999999999)
    )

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

    return cards, data, product, settings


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

def edit_photo_with_flux(
    photo_bytes,
    prompt
):

    if not PHOTO_WORKER_URL or not PHOTO_API_KEY:

        raise RuntimeError(
            "Не настроены PHOTO_WORKER_URL "
            "или PHOTO_API_KEY в GitHub Secrets"
        )

    image_bytes = prepare_edit_image(
        photo_bytes
    )

    image_base64 = base64.b64encode(
        image_bytes
    ).decode("ascii")

    payload = {
        "image_base64": image_base64,

        "mime_type": "image/jpeg",

        "prompt": (
            "Edit the provided photograph according "
            "to these instructions: "
            + prompt
            + ". Preserve the main subject's identity, "
              "shape, proportions, important details "
              "and original appearance. "
              "Make the result realistic, professional "
              "and high quality."
        )
    }

    last_error = None

    for attempt in range(3):

        try:

            response = requests.post(
                PHOTO_WORKER_URL,
                json=payload,
                headers={
                    "Authorization": (
                        f"Bearer {PHOTO_API_KEY}"
                    )
                },
                timeout=180
            )

            if response.status_code == 200:

                content_type = response.headers.get(
                    "Content-Type",
                    ""
                )

                if not content_type.startswith("image/"):

                    raise RuntimeError(
                        "Worker не вернул изображение: "
                        + response.text[:500]
                    )

                try:

                    Image.open(
                        io.BytesIO(response.content)
                    ).verify()

                except Exception:

                    raise RuntimeError(
                        "Сервис вернул повреждённое изображение."
                    )

                return response.content

            try:

                error_data = response.json()

                error_text = error_data.get(
                    "error",
                    str(error_data)
                )

            except Exception:

                error_text = response.text[:1000]

            full_error = (
                f"Cloudflare ошибка "
                f"{response.status_code}: "
                f"{error_text}"
            )

            lower_error = full_error.lower()

            # Ошибки фильтра безопасности не повторяем.

            if any(word in lower_error for word in [
                "flagged",
                "safety",
                "choose another prompt",
                "content policy"
            ]):

                raise RuntimeError(
                    "Запрос не прошёл проверку безопасности. "
                    "Попробуй описать изменение фотографии "
                    "другими словами."
                )

            if response.status_code not in [
                429,
                500,
                502,
                503,
                504
            ]:

                raise RuntimeError(
                    full_error
                )

            last_error = full_error

            logging.warning(
                "Ошибка Cloudflare, попытка %s из 3: %s",
                attempt + 1,
                full_error
            )

        except requests.RequestException as error:

            last_error = str(error)

            logging.warning(
                "Ошибка соединения с Cloudflare: %s",
                error
            )

        if attempt < 2:

            time.sleep(
                3 * (attempt + 1)
            )

    raise RuntimeError(
        "Не удалось обработать фотографию после "
        "нескольких попыток. Попробуй позже. "
        f"Причина: {str(last_error)[:300]}"
    )


async def build_edited_photo(
    photo_bytes,
    prompt
):

    return await asyncio.to_thread(
        edit_photo_with_flux,
        photo_bytes,
        prompt
    )


# ---------------- РЕДАКТИРОВАНИЕ ГОТОВОЙ КАРТОЧКИ ----------------

def apply_card_edit(
    data,
    command,
    settings
):

    command_lower = command.lower()

    match = re.search(
        r"(?:название|заголовок)\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:

        data["title"] = (
            match.group(1).strip()[:70]
        )

    match = re.search(
        r"(?:подзаголовок|слоган)\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:

        data["subtitle"] = (
            match.group(1).strip()[:120]
        )

    if any(x in command_lower for x in [
        "увеличь товар",
        "товар больше",
        "увеличить товар"
    ]):

        settings["product_scale"] = min(
            1.25,
            settings.get("product_scale", 1.0) + 0.12
        )

    if any(x in command_lower for x in [
        "уменьши товар",
        "товар меньше",
        "уменьшить товар"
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

        data.setdefault(
            "benefits",
            []
        ).append(
            match.group(1).strip()[:100]
        )

        data["benefits"] = data["benefits"][-2:]

    match = re.search(
        r"добавь характеристику\s*[:=]\s*(.+)",
        command,
        re.IGNORECASE
    )

    if match:

        data.setdefault(
            "characteristics",
            []
        ).append(
            match.group(1).strip()[:100]
        )

        data["characteristics"] = (
            data["characteristics"][-4:]
        )

    return data, settings, new_style


# ---------------- ПОВТОРНОЕ СОЗДАНИЕ КАРТОЧЕК ----------------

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


# ---------------- КРАСИВОЕ ПРИВЕТСТВИЕ ----------------

@dp.message(CommandStart())
async def start(message: Message):

    user_id = message.from_user.id

    user_modes[user_id] = CARD_MODE

    user_photos.pop(user_id, None)
    user_products.pop(user_id, None)
    user_waiting_prompt.pop(user_id, None)

    welcome = (
        "✨ ДОБРО ПОЖАЛОВАТЬ!\n\n"

        "Я — AI Marketplace Bot 🤖\n"
        "Твой помощник для создания красивых "
        "и профессиональных изображений товаров.\n\n"

        "🛍 ЧТО Я УМЕЮ:\n"
        "• Создавать карточки товаров.\n"
        "• Делать 5 вариантов дизайна за один раз.\n"
        "• Удалять фон с товара.\n"
        "• Создавать продающие заголовки.\n"
        "• Редактировать готовые карточки.\n"
        "• Изменять фотографии с помощью ИИ.\n\n"

        "💎 ДОСТУП К БОТУ:\n"
        "✅ Полностью бесплатно.\n"
        "✅ Без подписок.\n"
        "✅ Без рекламы.\n"
        "✅ Без скрытых платежей.\n"
        "✅ Без ограничений на количество созданий.\n\n"

        "Здесь можно создавать и редактировать "
        "изображения столько, сколько нужно.\n\n"

        "👇 Выбери, что хочешь сделать:"
    )

    await message.answer(
        welcome,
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

@dp.message(
    F.text == "🛍 Создать карточку товара"
)
async def select_card_mode(message: Message):

    user_id = message.from_user.id

    user_modes[user_id] = CARD_MODE

    user_photos.pop(user_id, None)
    user_products.pop(user_id, None)
    user_waiting_prompt.pop(user_id, None)

    await message.answer(
        "🛍 РЕЖИМ СОЗДАНИЯ КАРТОЧЕК\n\n"
        "Сначала выбери стиль оформления.\n\n"
        "После этого отправь фотографию товара.\n"
        "Я создам для тебя 5 вариантов дизайна.",
        reply_markup=STYLE_MENU
    )


@dp.message(
    F.text == "🖼 Создать и изменить фото"
)
async def select_edit_mode(message: Message):

    user_id = message.from_user.id

    user_modes[user_id] = EDIT_MODE

    user_photos.pop(user_id, None)
    user_products.pop(user_id, None)
    user_waiting_prompt.pop(user_id, None)

    await message.answer(
        "🖼 РЕЖИМ РЕДАКТИРОВАНИЯ ФОТО\n\n"
        "Отправь фотографию и напиши, "
        "что нужно изменить.\n\n"

        "Например:\n"
        "• Убери задний фон.\n"
        "• Поставь товар в красивый магазин.\n"
        "• Сделай реалистичный фон природы.\n"
        "• Добавь красивые предметы вокруг товара.\n"
        "• Замени фон на роскошную студию.\n"
        "• Сделай профессиональную предметную фотографию.",
        reply_markup=MAIN_MENU
    )


# ---------------- ВЫБОР СТИЛЯ ----------------

@dp.message(
    F.text.in_(list(STYLES.keys()))
)
async def select_style(message: Message):

    user_id = message.from_user.id

    user_styles[user_id] = STYLES[message.text]

    user_modes[user_id] = CARD_MODE

    if user_id in user_photos:

        user_waiting_prompt[user_id] = True

        await message.answer(
            f"✅ Выбран стиль: "
            f"{STYLE_NAMES[user_styles[user_id]]}.\n\n"
            "Фото уже получил!\n\n"
            "Теперь напиши пожелания к дизайну "
            "или напиши «создай».",
            reply_markup=MAIN_MENU
        )

    else:

        await message.answer(
            f"✅ Выбран стиль: "
            f"{STYLE_NAMES[user_styles[user_id]]}.\n\n"
            "Теперь отправь фотографию товара.\n"
            "Можешь добавить пожелания к дизайну "
            "в подписи к фотографии.",
            reply_markup=MAIN_MENU
        )


# ---------------- ВОЗВРАТ В МЕНЮ ----------------

@dp.message(
    F.text == "⬅️ Главное меню"
)
async def back_to_menu(message: Message):

    await message.answer(
        "Главное меню 👇",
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

        if user_modes[user_id] == CARD_MODE:

            user_products.pop(
                user_id,
                None
            )

            user_waiting_prompt[user_id] = True

        if message.caption:

            if user_modes[user_id] == EDIT_MODE:

                await process_edit(
                    message,
                    message.caption
                )

            else:

                user_waiting_prompt.pop(
                    user_id,
                    None
                )

                await process_card(
                    message,
                    message.caption
                )

        else:

            if user_modes[user_id] == EDIT_MODE:

                await message.answer(
                    "✅ Фото получил!\n\n"
                    "Теперь напиши, что именно изменить."
                )

            else:

                if user_id not in user_styles:

                    await message.answer(
                        "✅ Фото получил!\n\n"
                        "Теперь выбери стиль оформления.",
                        reply_markup=STYLE_MENU
                    )

                else:

                    await message.answer(
                        "✅ Фото получил!\n\n"
                        "Напиши пожелания к дизайну "
                        "или напиши «создай»."
                    )

    except Exception:

        logging.exception(
            "Ошибка получения фото"
        )

        await message.answer(
            "Не удалось получить фотографию. "
            "Попробуй отправить её ещё раз."
        )


# ---------------- СОЗДАНИЕ ГАЛЕРЕИ ----------------

async def process_card(
    message: Message,
    prompt: str
):

    user_id = message.from_user.id

    if user_id not in user_photos:

        await message.answer(
            "Сначала отправь фотографию товара."
        )

        return

    photo_bytes = user_photos[user_id]

    user_waiting_prompt.pop(
        user_id,
        None
    )

    user_products.pop(
        user_id,
        None
    )

    style = user_styles.get(
        user_id,
        "bright"
    )

    status = await message.answer(
        "🔍 АНАЛИЗИРУЮ ТОВАР\n\n"
        "✂️ Удаляю фон.\n"
        "🎨 Подготавливаю оформление.\n"
        "✨ Создаю 5 разных дизайнов.\n\n"
        "Это может занять несколько минут."
    )

    try:

        cards, data, product, settings = await build_cards(
            photo_bytes,
            prompt,
            style
        )

        user_products[user_id] = {
            "data": data,
            "product": product,
            "style": style,
            "settings": settings,
            "cards": cards,
            "original": photo_bytes
        }

        media = []

        for index, card in enumerate(cards):

            media.append(
                InputMediaPhoto(
                    media=BufferedInputFile(
                        card,
                        filename=(
                            f"marketplace_card_{index + 1}.jpg"
                        )
                    ),

                    caption=(
                        f"✨ Вариант {index + 1} из 5"
                        if index == 0 else None
                    )
                )
            )

        await message.answer_media_group(
            media
        )

        add_stat("cards")

        await message.answer(
            "🎉 ГОТОВО!\n\n"
            "Созданы 5 вариантов карточки товара.\n\n"
            "Можешь попросить меня изменить оформление.\n\n"

            "✏️ ПРИМЕРЫ КОМАНД:\n"
            "• Увеличь товар.\n"
            "• Уменьши товар.\n"
            "• Сделай минимализм.\n"
            "• Сделай премиум.\n"
            "• Измени заголовок: Новый заголовок.\n"
            "• Измени подзаголовок: Новая фраза.\n"
            "• Добавь преимущество: Удобно использовать.\n"
            "• Убери преимущества.\n"
            "• Добавь характеристику: Компактный дизайн.\n\n"

            "💎 Напоминаю: бот бесплатный и безлимитный.",
            reply_markup=MAIN_MENU
        )

        await status.delete()

    except Exception as error:

        logging.exception(
            "Ошибка создания карточек"
        )

        error_text = str(error)

        if is_temporary_error(error):

            error_text = (
                "Сервис ИИ сейчас перегружен. "
                "Я попробовал повторить запрос, "
                "но сервис пока не ответил. "
                "Попробуй ещё раз немного позже."
            )

        await status.edit_text(
            "❌ Не получилось создать карточки.\n\n"
            f"Причина: {error_text[:700]}"
        )


# ---------------- ОБРАБОТКА ФОТО ----------------

async def process_edit(
    message: Message,
    prompt: str
):

    user_id = message.from_user.id

    if user_id not in user_photos:

        await message.answer(
            "Сначала отправь фотографию."
        )

        return

    if not PHOTO_WORKER_URL or not PHOTO_API_KEY:

        await message.answer(
            "Редактор пока не настроен.\n\n"
            "Проверь PHOTO_WORKER_URL и PHOTO_API_KEY "
            "в GitHub Secrets."
        )

        return

    photo_bytes = user_photos[user_id]

    status = await message.answer(
        "🎨 НАЧИНАЮ РЕДАКТИРОВАНИЕ\n\n"
        "FLUX.2 Klein 4B обрабатывает изображение.\n"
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
            caption=(
                "🎉 Готово!\n\n"
                "Фотография обработана."
            )
        )

        add_stat("edits")

        await status.delete()

    except Exception as error:

        logging.exception(
            "Ошибка редактирования фото"
        )

        await status.edit_text(
            "❌ Не получилось изменить фотографию.\n\n"
            f"Причина: {str(error)[:900]}"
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

    if text == "/start":
        return

    if text == "/stats":
        return

    # Режим редактирования фотографии

    if user_modes[user_id] == EDIT_MODE:

        if user_id not in user_photos:

            await message.answer(
                "Сначала отправь фотографию."
            )

            return

        await process_edit(
            message,
            text
        )

        return

    # Пользователь отправил фото
    # и теперь вводит пожелания

    if user_waiting_prompt.get(user_id):

        user_waiting_prompt.pop(
            user_id,
            None
        )

        if text.lower() in [
            "создай",
            "создать",
            "готово"
        ]:

            await process_card(
                message,
                "Создай красивую профессиональную "
                "карточку товара."
            )

        else:

            await process_card(
                message,
                text
            )

        return

    # Редактирование уже созданных карточек

    if user_id in user_products:

        saved = user_products[user_id]

        data, settings, new_style = apply_card_edit(
            saved["data"],
            text,
            saved["settings"]
        )

        saved["data"] = data

        saved["settings"] = settings

        if new_style:
            saved["style"] = new_style

        status = await message.answer(
            "✏️ Изменяю готовые карточки..."
        )

        try:

            cards = await rebuild_saved_cards(
                user_id
            )

            media = []

            for index, card in enumerate(cards):

                media.append(
                    InputMediaPhoto(
                        media=BufferedInputFile(
                            card,
                            filename=(
                                f"edited_card_{index + 1}.jpg"
                            )
                        ),

                        caption=(
                            f"✨ Обновлённый вариант "
                            f"{index + 1} из 5"
                            if index == 0 else None
                        )
                    )
                )

            await message.answer_media_group(
                media
            )

            await message.answer(
                "✅ Карточки обновлены!\n\n"
                "Можешь продолжать редактирование."
            )

            await status.delete()

        except Exception as error:

            logging.exception(
                "Ошибка повторного создания карточек"
            )

            await status.edit_text(
                "❌ Не удалось обновить карточки.\n\n"
                f"Ошибка: {str(error)[:700]}"
            )

        return

    # Если пользователь ещё не отправил фотографию

    if user_id not in user_photos:

        await message.answer(
            "Сначала выбери режим и отправь фотографию.",
            reply_markup=MAIN_MENU
        )

        return

    # Создание карточек

    if text.lower() in [
        "создай",
        "создать",
        "готово"
    ]:

        await process_card(
            message,
            "Создай красивую профессиональную "
            "карточку товара."
        )

    else:

        await process_card(
            message,
            text
        )


# ---------------- ЗАПУСК ----------------

async def main():

    logging.info(
        "Marketplace Bot started"
    )

    await bot.delete_webhook(
        drop_pending_updates=True
    )

    logging.info(
        "Запускаю Telegram polling"
    )

    await dp.start_polling(
        bot
    )


if __name__ == "__main__":

    asyncio.run(
        main()
    )
