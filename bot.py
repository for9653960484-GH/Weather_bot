import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import telebot
from telebot import types
from dotenv import load_dotenv

import weather_app as wa

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is not set")
bot = telebot.TeleBot(BOT_TOKEN)

STATES: dict[int, dict] = {}
SAVED_LOCATIONS: dict[int, dict] = {}
FORECAST_CACHE: dict[int, dict] = {}
SUBSCRIPTIONS: dict[int, dict] = {}

NOTIFY_INTERVAL_SECONDS = 2 * 60 * 60
NOTIFY_CHECK_INTERVAL_SECONDS = 5 * 60
CACHE_DIR = ".cache"
CACHE_TTL_SECONDS = 10 * 60
WEEKDAY_LABELS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAY_FULL = [
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
]


def build_main_keyboard() -> types.ReplyKeyboardMarkup:
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True)
    keyboard.row("🌤 Погода сейчас (город)", "🗓 Прогноз 5 дней (моя гео)")
    keyboard.row("🗓 Прогноз 5 дней (город)")
    keyboard.row("📍 Отправить местоположение", "🔔 Уведомления о погоде")
    keyboard.row("⚖️ Сравнить города", "🧭 Расширенные данные")
    keyboard.row("🏠 Меню")
    return keyboard


def build_location_keyboard() -> types.ReplyKeyboardMarkup:
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    keyboard.add(
        types.KeyboardButton("📍 Отправить местоположение", request_location=True)
    )
    return keyboard


def build_notify_interval_keyboard() -> types.ReplyKeyboardMarkup:
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    keyboard.row("Каждые 2 часа", "Ежедневно")
    keyboard.row("Еженедельно")
    return keyboard


def build_weekday_keyboard() -> types.ReplyKeyboardMarkup:
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    keyboard.row("Понедельник", "Вторник", "Среда")
    keyboard.row("Четверг", "Пятница", "Суббота")
    keyboard.row("Воскресенье")
    return keyboard


def set_state(user_id: int, mode: str, data: dict | None = None) -> None:
    STATES[user_id] = {"mode": mode, "data": data or {}}


def get_state(user_id: int) -> str | None:
    return STATES.get(user_id, {}).get("mode")


def get_state_data(user_id: int) -> dict:
    return STATES.get(user_id, {}).get("data", {})


def clear_state(user_id: int) -> None:
    STATES.pop(user_id, None)


def send_with_menu(chat_id: int, text: str) -> None:
    bot.send_message(chat_id, text, reply_markup=build_main_keyboard())


def cache_file_path(latitude: float, longitude: float, endpoint: str) -> str:
    lat_key = f"{latitude:.6f}".replace(".", "_")
    lon_key = f"{longitude:.6f}".replace(".", "_")
    filename = f"{endpoint}_{lat_key}_{lon_key}.json"
    return os.path.join(CACHE_DIR, filename)


def read_cache(latitude: float, longitude: float, endpoint: str) -> dict | None:
    path = cache_file_path(latitude, longitude, endpoint)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError):
        return None
    fetched_at = payload.get("fetched_at")
    if not fetched_at:
        return None
    try:
        fetched_time = datetime.fromisoformat(fetched_at)
    except ValueError:
        return None
    if fetched_time.tzinfo is None:
        fetched_time = fetched_time.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - fetched_time).total_seconds()
    if age_seconds > CACHE_TTL_SECONDS:
        return None
    return payload.get("data")


def write_cache(latitude: float, longitude: float, endpoint: str, data: dict) -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = cache_file_path(latitude, longitude, endpoint)
    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    with open(path, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)


def get_current_weather_cached(latitude: float, longitude: float) -> dict | None:
    cached = read_cache(latitude, longitude, "current_weather")
    if cached:
        return cached
    data = wa.get_current_weather(latitude, longitude)
    if data:
        write_cache(latitude, longitude, "current_weather", data)
    return data


def get_forecast_5d_cached(latitude: float, longitude: float) -> dict | None:
    cached = read_cache(latitude, longitude, "forecast_5d")
    if cached:
        return cached
    data = wa.get_forecast_5d(latitude, longitude)
    if data:
        write_cache(latitude, longitude, "forecast_5d", data)
    return data


def get_air_pollution_cached(latitude: float, longitude: float) -> dict | None:
    cached = read_cache(latitude, longitude, "air_pollution")
    if cached:
        return cached
    data = wa.get_air_pollution(latitude, longitude)
    if data:
        write_cache(latitude, longitude, "air_pollution", data)
    return data


def parse_time_input(value: str) -> tuple[int, int] | None:
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    if not all(part.isdigit() for part in parts):
        return None
    hours = int(parts[0])
    minutes = int(parts[1])
    if hours < 0 or hours > 23 or minutes < 0 or minutes > 59:
        return None
    return hours, minutes


def format_interval_summary(schedule: dict) -> str:
    schedule_type = schedule.get("type")
    if schedule_type == "2h":
        return "каждые 2 часа"
    if schedule_type == "daily":
        return f"ежедневно в {schedule.get('time', 'н/д')}"
    if schedule_type == "weekly":
        weekday = schedule.get("weekday")
        weekday_label = WEEKDAY_FULL[weekday] if weekday is not None else "н/д"
        return f"еженедельно: {weekday_label} в {schedule.get('time', 'н/д')}"
    return "по расписанию"


def ensure_location(user_id: int, chat_id: int) -> dict | None:
    location = SAVED_LOCATIONS.get(user_id)
    if location:
        return location
    set_state(user_id, "notify_wait_location")
    bot.send_message(
        chat_id,
        "Нужно местоположение. Отправьте геолокацию.",
        reply_markup=build_location_keyboard(),
    )
    return None


def ask_notification_interval(chat_id: int) -> None:
    bot.send_message(
        chat_id,
        "Как часто присылать уведомления?",
        reply_markup=build_notify_interval_keyboard(),
    )


def create_subscription(
    user_id: int, chat_id: int, location: dict, schedule: dict
) -> None:
    SUBSCRIPTIONS[user_id] = {
        "enabled": True,
        "chat_id": chat_id,
        "lat": location["lat"],
        "lon": location["lon"],
        "schedule": schedule,
        "last_desc": None,
        "last_temp": None,
        "last_sent_at": None,
    }


def should_send_notification(sub: dict, tz_offset: int) -> bool:
    schedule = sub.get("schedule") or {"type": "2h"}
    schedule_type = schedule.get("type", "2h")
    now_utc = datetime.now(timezone.utc)
    last_sent_at_raw = sub.get("last_sent_at")
    last_sent_at = None
    if last_sent_at_raw:
        try:
            last_sent_at = datetime.fromisoformat(last_sent_at_raw)
        except ValueError:
            last_sent_at = None
    if schedule_type == "2h":
        if not last_sent_at:
            return True
        return (now_utc - last_sent_at).total_seconds() >= NOTIFY_INTERVAL_SECONDS

    time_str = schedule.get("time")
    if not time_str:
        return False
    parsed = parse_time_input(time_str)
    if not parsed:
        return False
    hours, minutes = parsed
    local_now = now_utc + timedelta(seconds=tz_offset)
    target = local_now.replace(hour=hours, minute=minutes, second=0, microsecond=0)
    if local_now < target:
        return False
    if last_sent_at:
        last_local = last_sent_at + timedelta(seconds=tz_offset)
        if last_local.date() == local_now.date():
            return False
    if schedule_type == "daily":
        return True
    if schedule_type == "weekly":
        weekday = schedule.get("weekday")
        if weekday is None:
            return False
        return local_now.weekday() == weekday
    return False


def format_time(timestamp: int | None, tz_offset: int) -> str:
    if not timestamp:
        return "н/д"
    dt_value = datetime.fromtimestamp(timestamp + tz_offset, tz=timezone.utc)
    return dt_value.strftime("%H:%M")


def format_weather_with_icons(data: dict, air_data: dict | None = None) -> str:
    name = data.get("name", "Неизвестно")
    sys_info = data.get("sys", {})
    country = sys_info.get("country", "")
    weather = data.get("weather", [{}])
    description = weather[0].get("description", "нет данных")
    main = data.get("main", {})
    temp = wa.format_temperature(main.get("temp"))
    feels_like = wa.format_temperature(main.get("feels_like"))
    humidity = main.get("humidity", "нет данных")
    wind = data.get("wind", {})
    wind_speed = wind.get("speed", "нет данных")
    precipitation = wa.format_precipitation(data)
    air_text = wa.format_air_pollution(air_data)
    if air_text:
        air_text = "🧪 " + air_text.replace("\n", "\n🧪 ")
    return (
        f"🏙️ Город: {name} {f'({country})' if country else ''}\n"
        f"🌤️ Погода: {description}\n"
        f"🌡️ Температура: {temp} °C\n"
        f"🤗 Ощущается как: {feels_like} °C\n"
        f"💧 Влажность: {humidity}%\n"
        f"☔ Осадки: {precipitation}\n"
        f"🌬️ Ветер: {wind_speed} м/с"
        + (f"\n{air_text}" if air_text else "")
    )


def format_extended_weather(data: dict, air_data: dict | None = None) -> str:
    base = format_weather_with_icons(data, air_data)
    tz_offset = data.get("timezone", 0)
    main = data.get("main", {})
    sys_info = data.get("sys", {})
    clouds = data.get("clouds", {})
    pressure = main.get("pressure", "нет данных")
    visibility = data.get("visibility", "нет данных")
    cloudiness = clouds.get("all", "нет данных")
    sunrise = format_time(sys_info.get("sunrise"), tz_offset)
    sunset = format_time(sys_info.get("sunset"), tz_offset)
    uv_index = "н/д (API не предоставляет)"
    return (
        f"{base}\n"
        f"🧭 Давление: {pressure} гПа\n"
        f"☁️ Облачность: {cloudiness}%\n"
        f"👁️ Видимость: {visibility} м\n"
        f"🌅 Восход: {sunrise}\n"
        f"🌇 Закат: {sunset}\n"
        f"🕶️ УФ индекс: {uv_index}"
    )


def resolve_city(city: str) -> tuple[dict | None, str | None]:
    locations = wa.geocode_city(city)
    if locations is None:
        return None, "Сетевая ошибка. Попробуйте позже."
    if not locations:
        return None, "Город не найден."
    return locations[0], None


def build_forecast_keyboard(daily: list[dict]) -> types.InlineKeyboardMarkup:
    keyboard = types.InlineKeyboardMarkup()
    for entry in daily:
        date_value = entry["date"]
        label = f"{WEEKDAY_LABELS[date_value.weekday()]} {date_value:%d.%m}"
        keyboard.add(
            types.InlineKeyboardButton(
                label, callback_data=f"forecast_day:{date_value.isoformat()}"
            )
        )
    keyboard.add(
        types.InlineKeyboardButton("Обновить", callback_data="forecast_refresh")
    )
    keyboard.add(
        types.InlineKeyboardButton("🏠 Меню", callback_data="forecast_menu")
    )
    return keyboard


def format_forecast_list(data: dict) -> str:
    city_info = data.get("city", {})
    name = city_info.get("name", "Неизвестно")
    country = city_info.get("country", "")
    header = f"🗓 Прогноз на 5 дней: {name} {f'({country})' if country else ''}".strip()
    daily = wa.summarize_forecast(data)[:5]
    lines = [header]
    for entry in daily:
        date_value = entry["date"]
        label = f"{WEEKDAY_LABELS[date_value.weekday()]} {date_value:%d.%m}"
        temp_min = (
            f"{round(entry['temp_min'])}" if entry["temp_min"] is not None else "нет"
        )
        temp_max = (
            f"{round(entry['temp_max'])}" if entry["temp_max"] is not None else "нет"
        )
        precip = (
            f"{entry['precip']:.1f} мм" if entry["precip"] > 0 else "без осадков"
        )
        lines.append(
            f"📅 {label} | 🌡️ {temp_min}…{temp_max} °C | 🌤️ {entry['description']} | ☔ {precip}"
        )
    return "\n".join(lines)


def format_forecast_day(data: dict, date_str: str) -> str:
    city_info = data.get("city", {})
    name = city_info.get("name", "Неизвестно")
    country = city_info.get("country", "")
    tz_offset = city_info.get("timezone", 0)
    date_value = datetime.fromisoformat(date_str).date()
    header = (
        f"📆 {name} {f'({country})' if country else ''} "
        f"— {WEEKDAY_LABELS[date_value.weekday()]} {date_value:%d.%m}"
    ).strip()
    items = []
    for item in data.get("list", []):
        dt_value = item.get("dt")
        if not dt_value:
            continue
        local_dt = datetime.fromtimestamp(dt_value + tz_offset, tz=timezone.utc)
        if local_dt.date().isoformat() != date_str:
            continue
        main = item.get("main", {})
        temp = wa.format_temperature(main.get("temp"))
        description = item.get("weather", [{}])[0].get("description", "нет данных")
        wind_speed = item.get("wind", {}).get("speed", "нет данных")
        rain = item.get("rain", {}).get("3h") or 0
        snow = item.get("snow", {}).get("3h") or 0
        precip_total = rain + snow
        precip = (
            f"осадки {precip_total:.1f} мм"
            if precip_total > 0
            else "без осадков"
        )
        items.append(
            f"⏰ {local_dt:%H:%M} | 🌡️ {temp} °C | 🌤️ {description} | 🌬️ ветер {wind_speed} м/с | ☔ {precip}"
        )
    if not items:
        return f"{header}\nℹ️ Нет данных по этому дню."
    return "\n".join([header] + items)


def send_forecast_menu(
    chat_id: int, user_id: int, lat: float, lon: float, message_id: int | None = None
) -> None:
    forecast = get_forecast_5d_cached(lat, lon)
    if not forecast:
        send_with_menu(chat_id, "Не удалось получить прогноз. Попробуйте позже.")
        return
    daily = wa.summarize_forecast(forecast)[:5]
    FORECAST_CACHE[user_id] = {
        "data": forecast,
        "lat": lat,
        "lon": lon,
    }
    text = format_forecast_list(forecast)
    keyboard = build_forecast_keyboard(daily)
    if message_id:
        bot.edit_message_text(text, chat_id, message_id, reply_markup=keyboard)
    else:
        bot.send_message(chat_id, text, reply_markup=keyboard)


def format_compare_table(city1: str, data1: dict, city2: str, data2: dict) -> str:
    def get_label(data: dict, fallback: str) -> str:
        name = data.get("name") or fallback
        country = data.get("sys", {}).get("country", "")
        return f"{name} {f'({country})' if country else ''}".strip()

    label1 = get_label(data1, city1)
    label2 = get_label(data2, city2)
    main1 = data1.get("main", {})
    main2 = data2.get("main", {})
    wind1 = data1.get("wind", {})
    wind2 = data2.get("wind", {})
    temp1 = wa.format_temperature(main1.get("temp"))
    temp2 = wa.format_temperature(main2.get("temp"))
    feels1 = wa.format_temperature(main1.get("feels_like"))
    feels2 = wa.format_temperature(main2.get("feels_like"))
    hum1 = main1.get("humidity", "нет данных")
    hum2 = main2.get("humidity", "нет данных")
    wind_speed1 = wind1.get("speed", "нет данных")
    wind_speed2 = wind2.get("speed", "нет данных")
    header = f"⚖️ Сравнение: {label1} vs {label2}"
    lines = [
        header,
        f"🌡️ Температура: {temp1} °C | {temp2} °C",
        f"🤗 Ощущается: {feels1} °C | {feels2} °C",
        f"💧 Влажность: {hum1}% | {hum2}%",
        f"🌬️ Ветер: {wind_speed1} м/с | {wind_speed2} м/с",
    ]
    winner = None
    try:
        t1 = float(temp1)
        t2 = float(temp2)
        if t1 > t2:
            winner = label1
        elif t2 > t1:
            winner = label2
    except ValueError:
        winner = None
    if winner:
        lines.append(f"🔥 Теплее сейчас: {winner}")
    return "\n".join(lines)


def is_rain_tomorrow(forecast: dict) -> bool:
    tz_offset = forecast.get("city", {}).get("timezone", 0)
    today = datetime.now(timezone.utc) + timedelta(seconds=tz_offset)
    tomorrow = (today + timedelta(days=1)).date()
    for item in forecast.get("list", []):
        dt_value = item.get("dt")
        if not dt_value:
            continue
        local_dt = datetime.fromtimestamp(dt_value + tz_offset, tz=timezone.utc)
        if local_dt.date() != tomorrow:
            continue
        rain = item.get("rain", {}).get("3h") or 0
        snow = item.get("snow", {}).get("3h") or 0
        if rain > 0:
            return True
        if item.get("weather", [{}])[0].get("description", "").lower().find("дожд") != -1:
            return True
        if snow > 0:
            return True
    return False


def notification_worker() -> None:
    while True:
        for user_id, sub in list(SUBSCRIPTIONS.items()):
            if not sub.get("enabled"):
                continue
            chat_id = sub.get("chat_id")
            lat = sub.get("lat")
            lon = sub.get("lon")
            if lat is None or lon is None:
                continue
            try:
                current = get_current_weather_cached(lat, lon)
                forecast = get_forecast_5d_cached(lat, lon)
            except Exception:
                continue
            if not current:
                continue
            tz_offset = current.get("timezone", 0)
            if not should_send_notification(sub, tz_offset):
                continue
            desc = current.get("weather", [{}])[0].get("description", "нет данных")
            temp = current.get("main", {}).get("temp")
            notify_texts = []
            last_desc = sub.get("last_desc")
            last_temp = sub.get("last_temp")
            if last_desc and desc != last_desc:
                notify_texts.append(
                    f"🔄 Погода изменилась: {last_desc} → {desc}."
                )
            if last_temp is not None and temp is not None:
                try:
                    if abs(float(temp) - float(last_temp)) >= 3:
                        notify_texts.append(
                            f"🌡️ Температура изменилась: {round(last_temp)} → {round(temp)} °C."
                        )
                except (TypeError, ValueError):
                    pass
            if forecast and is_rain_tomorrow(forecast):
                notify_texts.append("☔ Завтра ожидаются осадки.")
            if notify_texts:
                bot.send_message(
                    chat_id,
                    "🔔 Уведомление о погоде\n" + "\n".join(notify_texts),
                )
            sub["last_desc"] = desc
            sub["last_temp"] = temp
            sub["last_sent_at"] = datetime.now(timezone.utc).isoformat()
        time.sleep(NOTIFY_CHECK_INTERVAL_SECONDS)


@bot.message_handler(commands=["start", "menu"])
def handle_start(message: telebot.types.Message) -> None:
    bot.send_message(
        message.chat.id,
        "Привет! Я бот погоды. Выберите действие:",
        reply_markup=build_main_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text == "🏠 Меню")
def handle_menu_button(message: telebot.types.Message) -> None:
    clear_state(message.from_user.id)
    handle_start(message)


@bot.message_handler(func=lambda m: m.text == "📍 Отправить местоположение")
def handle_location_request(message: telebot.types.Message) -> None:
    bot.send_message(
        message.chat.id,
        "Отправьте геолокацию, чтобы получить погоду.",
        reply_markup=build_location_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text == "🌤 Погода сейчас (город)")
def handle_city_weather_start(message: telebot.types.Message) -> None:
    set_state(message.from_user.id, "city_weather")
    bot.send_message(message.chat.id, "Введите название города.")


@bot.message_handler(func=lambda m: m.text == "🗓 Прогноз 5 дней (моя гео)")
def handle_forecast_location_start(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    location = SAVED_LOCATIONS.get(user_id)
    if not location:
        set_state(user_id, "forecast_location")
        bot.send_message(
            message.chat.id,
            "Сначала отправьте местоположение.",
            reply_markup=build_location_keyboard(),
        )
        return
    send_forecast_menu(
        message.chat.id, user_id, location["lat"], location["lon"]
    )


@bot.message_handler(func=lambda m: m.text == "🗓 Прогноз 5 дней (город)")
def handle_forecast_city_start(message: telebot.types.Message) -> None:
    set_state(message.from_user.id, "forecast_city")
    bot.send_message(message.chat.id, "Введите название города для прогноза на 5 дней.")


@bot.message_handler(func=lambda m: m.text == "🔔 Уведомления о погоде")
def handle_notifications_start(message: telebot.types.Message) -> None:
    set_state(message.from_user.id, "notify_confirm")
    bot.send_message(
        message.chat.id,
        "Подписаться на уведомления о погоде? (да/нет)",
    )


@bot.message_handler(func=lambda m: m.text == "⚖️ Сравнить города")
def handle_compare_start(message: telebot.types.Message) -> None:
    set_state(message.from_user.id, "compare")
    bot.send_message(
        message.chat.id,
        "Введите два города через запятую (например: Москва, Санкт-Петербург).",
    )


@bot.message_handler(func=lambda m: m.text == "🧭 Расширенные данные")
def handle_extended_start(message: telebot.types.Message) -> None:
    set_state(message.from_user.id, "extended")
    bot.send_message(
        message.chat.id,
        "Введите город или отправьте геолокацию.",
        reply_markup=build_location_keyboard(),
    )


@bot.message_handler(content_types=["location"])
def handle_location(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    lat = message.location.latitude
    lon = message.location.longitude
    SAVED_LOCATIONS[user_id] = {"lat": lat, "lon": lon}
    mode = get_state(user_id)
    if mode == "forecast_location":
        clear_state(user_id)
        send_forecast_menu(message.chat.id, user_id, lat, lon)
        return
    if mode == "extended":
        clear_state(user_id)
        result = get_current_weather_cached(lat, lon)
        if not result:
            send_with_menu(message.chat.id, "Не удалось получить данные.")
            return
        air = get_air_pollution_cached(lat, lon)
        send_with_menu(message.chat.id, format_extended_weather(result, air))
        return
    if mode == "notify_wait_location":
        set_state(user_id, "notify_interval")
        ask_notification_interval(message.chat.id)
        return
    result = get_current_weather_cached(lat, lon)
    if not result:
        send_with_menu(message.chat.id, "Не удалось получить данные.")
        return
    send_with_menu(message.chat.id, format_weather_with_icons(result))


@bot.callback_query_handler(func=lambda call: call.data.startswith("forecast_"))
def handle_forecast_callback(call: telebot.types.CallbackQuery) -> None:
    user_id = call.from_user.id
    cache = FORECAST_CACHE.get(user_id)
    if not cache:
        bot.answer_callback_query(call.id, "Прогноз устарел. Запросите снова.")
        return
    forecast = cache["data"]
    if call.data == "forecast_back":
        daily = wa.summarize_forecast(forecast)[:5]
        text = format_forecast_list(forecast)
        keyboard = build_forecast_keyboard(daily)
        bot.edit_message_text(
            text, call.message.chat.id, call.message.message_id, reply_markup=keyboard
        )
        bot.answer_callback_query(call.id)
        return
    if call.data == "forecast_menu":
        bot.delete_message(call.message.chat.id, call.message.message_id)
        send_with_menu(call.message.chat.id, "Меню.")
        bot.answer_callback_query(call.id)
        return
    if call.data == "forecast_refresh":
        lat = cache.get("lat")
        lon = cache.get("lon")
        if lat is None or lon is None:
            bot.answer_callback_query(call.id, "Нет данных локации.")
            return
        send_forecast_menu(call.message.chat.id, user_id, lat, lon, call.message.message_id)
        bot.answer_callback_query(call.id)
        return
    if call.data.startswith("forecast_day:"):
        date_str = call.data.split(":", 1)[1]
        text = format_forecast_day(forecast, date_str)
        keyboard = types.InlineKeyboardMarkup()
        keyboard.add(
            types.InlineKeyboardButton("Назад", callback_data="forecast_back")
        )
        keyboard.add(
            types.InlineKeyboardButton("🏠 Меню", callback_data="forecast_menu")
        )
        bot.edit_message_text(
            text, call.message.chat.id, call.message.message_id, reply_markup=keyboard
        )
        bot.answer_callback_query(call.id)


@bot.message_handler(content_types=["text"])
def handle_text(message: telebot.types.Message) -> None:
    user_id = message.from_user.id
    text = message.text.strip()
    mode = get_state(user_id)

    if mode == "city_weather":
        clear_state(user_id)
        location, error = resolve_city(text)
        if error:
            send_with_menu(message.chat.id, error)
            return
        result = get_current_weather_cached(location["lat"], location["lon"])
        if not result:
            send_with_menu(message.chat.id, "Не удалось получить данные.")
            return
        send_with_menu(message.chat.id, format_weather_with_icons(result))
        return

    if mode == "forecast_city":
        clear_state(user_id)
        location, error = resolve_city(text)
        if error:
            send_with_menu(message.chat.id, error)
            return
        send_forecast_menu(
            message.chat.id, user_id, location["lat"], location["lon"]
        )
        return

    if mode == "compare":
        clear_state(user_id)
        parts = [part.strip() for part in text.replace(" vs ", ",").split(",") if part.strip()]
        if len(parts) != 2:
            send_with_menu(
                message.chat.id,
                "Нужно два города через запятую. Попробуйте снова.",
            )
            return
        loc1, error1 = resolve_city(parts[0])
        loc2, error2 = resolve_city(parts[1])
        if error1 or error2:
            send_with_menu(
                message.chat.id,
                "Не удалось определить один из городов. Проверьте название.",
            )
            return
        data1 = get_current_weather_cached(loc1["lat"], loc1["lon"])
        data2 = get_current_weather_cached(loc2["lat"], loc2["lon"])
        if not data1 or not data2:
            send_with_menu(message.chat.id, "Не удалось получить данные.")
            return
        send_with_menu(
            message.chat.id,
            format_compare_table(parts[0], data1, parts[1], data2),
        )
        return

    if mode == "extended":
        clear_state(user_id)
        location, error = resolve_city(text)
        if error:
            send_with_menu(message.chat.id, error)
            return
        result = get_current_weather_cached(location["lat"], location["lon"])
        if not result:
            send_with_menu(message.chat.id, "Не удалось получить данные.")
            return
        air = get_air_pollution_cached(location["lat"], location["lon"])
        send_with_menu(message.chat.id, format_extended_weather(result, air))
        return

    if mode == "notify_confirm":
        answer = text.lower()
        if answer in {"да", "y", "yes"}:
            location = ensure_location(user_id, message.chat.id)
            if not location:
                return
            set_state(user_id, "notify_interval")
            ask_notification_interval(message.chat.id)
            return
        if answer in {"нет", "n", "no"}:
            clear_state(user_id)
            SUBSCRIPTIONS.pop(user_id, None)
            send_with_menu(message.chat.id, "Подписка отключена.")
            return
        send_with_menu(message.chat.id, "Ответьте «да» или «нет».")
        return

    if mode == "notify_interval":
        selection = text.lower()
        if "2" in selection or "два" in selection or "каждые" in selection:
            location = ensure_location(user_id, message.chat.id)
            if not location:
                return
            schedule = {"type": "2h"}
            create_subscription(user_id, message.chat.id, location, schedule)
            clear_state(user_id)
            send_with_menu(
                message.chat.id,
                f"Подписка включена: {format_interval_summary(schedule)}.",
            )
            return
        if "ежеднев" in selection:
            set_state(user_id, "notify_daily_time")
            send_with_menu(
                message.chat.id,
                "Введите время в формате HH:MM (например, 09:30).",
            )
            return
        if "еженед" in selection:
            set_state(user_id, "notify_weekly_day")
            bot.send_message(
                message.chat.id,
                "Выберите день недели:",
                reply_markup=build_weekday_keyboard(),
            )
            return
        send_with_menu(
            message.chat.id,
            "Выберите вариант: «Каждые 2 часа», «Ежедневно» или «Еженедельно».",
        )
        return

    if mode == "notify_daily_time":
        parsed = parse_time_input(text)
        if not parsed:
            send_with_menu(
                message.chat.id,
                "Неверный формат. Введите время как HH:MM, например 08:00.",
            )
            return
        location = ensure_location(user_id, message.chat.id)
        if not location:
            return
        schedule = {"type": "daily", "time": f"{parsed[0]:02d}:{parsed[1]:02d}"}
        create_subscription(user_id, message.chat.id, location, schedule)
        clear_state(user_id)
        send_with_menu(
            message.chat.id,
            f"Подписка включена: {format_interval_summary(schedule)}.",
        )
        return

    if mode == "notify_weekly_day":
        weekday_map = {name.lower(): idx for idx, name in enumerate(WEEKDAY_FULL)}
        key = text.lower()
        if key not in weekday_map:
            bot.send_message(
                message.chat.id,
                "Выберите день недели из списка.",
                reply_markup=build_weekday_keyboard(),
            )
            return
        set_state(user_id, "notify_weekly_time", {"weekday": weekday_map[key]})
        send_with_menu(
            message.chat.id,
            "Введите время в формате HH:MM (например, 09:30).",
        )
        return

    if mode == "notify_weekly_time":
        parsed = parse_time_input(text)
        if not parsed:
            send_with_menu(
                message.chat.id,
                "Неверный формат. Введите время как HH:MM, например 08:00.",
            )
            return
        data = get_state_data(user_id)
        weekday = data.get("weekday")
        if weekday is None:
            send_with_menu(message.chat.id, "Не выбран день недели. Начните заново.")
            clear_state(user_id)
            return
        location = ensure_location(user_id, message.chat.id)
        if not location:
            return
        schedule = {
            "type": "weekly",
            "weekday": weekday,
            "time": f"{parsed[0]:02d}:{parsed[1]:02d}",
        }
        create_subscription(user_id, message.chat.id, location, schedule)
        clear_state(user_id)
        send_with_menu(
            message.chat.id,
            f"Подписка включена: {format_interval_summary(schedule)}.",
        )
        return

    bot.send_message(
        message.chat.id,
        "Выберите действие в меню или отправьте команду /menu.",
        reply_markup=build_main_keyboard(),
    )


if __name__ == "__main__":
    threading.Thread(target=notification_worker, daemon=True).start()
    bot.infinity_polling()

