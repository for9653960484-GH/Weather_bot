import json
import os
import time
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("API_KEY")
CACHE_FILE = "weather_cache.json"
CACHE_MAX_AGE_SECONDS = 3 * 60 * 60

def get_current_weather(city: str=None, latitude: float=None, longitude: float=None) -> dict:

    if city:
        print(f"Получаем погоду для города: {city}")
        return get_weather_by_city(city)

    if latitude and longitude:
        print(f"Получаем погоду для координат: {latitude}, {longitude}")
        return get_weather_by_coordinates(latitude, longitude)

def get_weather_by_city(city: str) -> dict:
    if not API_KEY:
        print("API_KEY не задан. Проверьте файл .env.")
        return None
    locations = geocode_city(city)
    if locations is None:
        cached = try_use_cache_for_city(city)
        if cached:
            return cached
        print("Сетевая ошибка. Кэшированные данные недоступны или устарели.")
        return None
    if not locations:
        print("Город не найден.")
        return None
    if len(locations) > 1:
        selected = prompt_select_location(locations)
        if selected is None:
            print("Выбор отменен.")
            return None
        return get_weather_by_coordinates(selected["lat"], selected["lon"])
    location = locations[0]
    return get_weather_by_coordinates(location["lat"], location["lon"])


def get_weather_by_coordinates(latitude: float, longitude: float) -> dict:
    if not API_KEY:
        print("API_KEY не задан. Проверьте файл .env.")
        return None
    url = (
        "https://api.openweathermap.org/data/2.5/weather"
        f"?lat={latitude}&lon={longitude}&appid={API_KEY}&units=metric&lang=ru"
    )
    response = request_with_retry(url)
    if response is None:
        cached = try_use_cache_for_coordinates(latitude, longitude)
        if cached:
            return cached
        print("Сетевая ошибка. Кэшированные данные недоступны или устарели.")
        return None
    if response.status_code == 200:
        data = response.json()
        update_cache(latitude=latitude, longitude=longitude, data=data)
        return data
    else:
        message = "неизвестная ошибка"
        try:
            message = response.json().get("message", message)
        except ValueError:
            pass
        print(f"Ошибка: {response.status_code} ({localize_api_message(message, response.status_code)})")
        return None


def format_weather(data: dict) -> str:
    name = data.get("name", "Неизвестно")
    sys_info = data.get("sys", {})
    country = sys_info.get("country", "")
    weather = data.get("weather", [{}])
    description = weather[0].get("description", "нет данных")
    main = data.get("main", {})
    temp = main.get("temp", "нет данных")
    feels_like = main.get("feels_like", "нет данных")
    humidity = main.get("humidity", "нет данных")
    wind = data.get("wind", {})
    wind_speed = wind.get("speed", "нет данных")
    precipitation = format_precipitation(data)
    return (
        f"Город: {name} {f'({country})' if country else ''}\n"
        f"Погода: {description}\n"
        f"Температура: {temp} °C\n"
        f"Ощущается как: {feels_like} °C\n"
        f"Влажность: {humidity}%\n"
        f"Осадки: {precipitation}\n"
        f"Ветер: {wind_speed} м/с"
    )


def format_weather_short(data: dict) -> str:
    name = data.get("name", "Неизвестно")
    sys_info = data.get("sys", {})
    country = sys_info.get("country", "")
    weather = data.get("weather", [{}])
    main = data.get("main", {})
    temp = main.get("temp", "нет данных")
    precipitation = format_precipitation(data)
    city_label = f"{name} {f'({country})' if country else ''}".strip()
    return f"{city_label} | {temp} °C | {precipitation}"


def format_precipitation(data: dict) -> str:
    rain = data.get("rain", {})
    snow = data.get("snow", {})
    rain_amount = rain.get("1h") or rain.get("3h")
    snow_amount = snow.get("1h") or snow.get("3h")

    if rain_amount:
        return f"дождь {rain_amount} мм"
    if snow_amount:
        return f"снег {snow_amount} мм"
    return "без осадков"




def request_with_retry(url: str) -> requests.Response | None:
    delays = [1, 2, 4]
    for attempt in range(len(delays) + 1):
        try:
            response = requests.get(url, timeout=10)
        except requests.RequestException:
            if attempt < len(delays):
                print(
                    f"Сетевая ошибка. Повторная попытка через {delays[attempt]} сек."
                )
                time.sleep(delays[attempt])
                continue
            return None
        if response.status_code == 429 and attempt < len(delays):
            print(
                "Слишком много запросов. "
                f"Повторная попытка через {delays[attempt]} сек."
            )
            time.sleep(delays[attempt])
            continue
        return response
    return None


def geocode_city(city: str) -> list[dict] | None:
    url = (
        "https://api.openweathermap.org/geo/1.0/direct"
        f"?q={city}&limit=5&appid={API_KEY}"
    )
    response = request_with_retry(url)
    if response is None:
        return None
    if response.status_code == 200:
        try:
            return response.json()
        except ValueError:
            print("Ошибка обработки ответа геокодирования.")
            return []
    message = "неизвестная ошибка"
    try:
        message = response.json().get("message", message)
    except ValueError:
        pass
    print(f"Ошибка: {response.status_code} ({localize_api_message(message, response.status_code)})")
    return []


def prompt_select_location(locations: list[dict]) -> dict | None:
    print("Найдено несколько городов. Выберите нужный вариант:")
    for index, loc in enumerate(locations, start=1):
        name = loc.get("name", "Неизвестно")
        state = loc.get("state")
        country = loc.get("country", "")
        lat = loc.get("lat")
        lon = loc.get("lon")
        state_part = f", {state}" if state else ""
        country_part = f", {country}" if country else ""
        print(f"{index}. {name}{state_part}{country_part} | {lat}, {lon}")
    while True:
        choice = input("Введите номер (или пусто для отмены): ").strip()
        if not choice:
            return None
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(locations):
                return locations[idx - 1]
        print("Неверный выбор. Попробуйте снова.")


def load_cache() -> dict:
    if not os.path.exists(CACHE_FILE):
        return {"entries": []}
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"entries": []}


def save_cache(cache: dict) -> None:
    with open(CACHE_FILE, "w", encoding="utf-8") as file:
        json.dump(cache, file, ensure_ascii=False, indent=2)


def update_cache(
    city: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    data: dict | None = None,
) -> None:
    cache = load_cache()
    entries = cache["entries"]
    now = datetime.now(timezone.utc).isoformat()
    key_city = city.strip().lower() if city else None
    updated = False

    for entry in entries:
        if key_city and entry.get("city", "").lower() == key_city:
            entry.update({"city": city, "fetched_at": now, "data": data})
            updated = True
            break
        if (
            key_city is None
            and entry.get("lat") is not None
            and entry.get("lon") is not None
            and abs(entry["lat"] - latitude) < 1e-6
            and abs(entry["lon"] - longitude) < 1e-6
        ):
            entry.update(
                {"lat": latitude, "lon": longitude, "fetched_at": now, "data": data}
            )
            updated = True
            break

    if not updated:
        entry = {"fetched_at": now, "data": data}
        if key_city:
            entry["city"] = city
        else:
            entry["lat"] = latitude
            entry["lon"] = longitude
        entries.append(entry)

    cache["entries"] = entries[-50:]
    save_cache(cache)


def is_cache_fresh(entry: dict) -> bool:
    fetched_at = entry.get("fetched_at")
    if not fetched_at:
        return False
    try:
        fetched_time = datetime.fromisoformat(fetched_at)
    except ValueError:
        return False
    if fetched_time.tzinfo is None:
        fetched_time = fetched_time.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - fetched_time).total_seconds()
    return age_seconds <= CACHE_MAX_AGE_SECONDS


def format_cache_age(entry: dict) -> str:
    fetched_at = entry.get("fetched_at")
    if not fetched_at:
        return ""
    try:
        fetched_time = datetime.fromisoformat(fetched_at)
    except ValueError:
        return ""
    if fetched_time.tzinfo is None:
        fetched_time = fetched_time.replace(tzinfo=timezone.utc)
    minutes = int((datetime.now(timezone.utc) - fetched_time).total_seconds() // 60)
    return f"{minutes} мин назад"


def prompt_use_cache(entry: dict) -> bool:
    age_text = format_cache_age(entry)
    prompt = (
        "Сетевая ошибка. Использовать кэшированные данные"
        + (f" ({age_text})" if age_text else "")
        + "? (y/n): "
    )
    answer = input(prompt).strip().lower()
    return answer in {"y", "yes", "д", "да"}


def try_use_cache_for_city(city: str) -> dict | None:
    cache = load_cache()
    key_city = city.strip().lower()
    for entry in cache["entries"]:
        if entry.get("city", "").lower() == key_city and is_cache_fresh(entry):
            if entry.get("data") and prompt_use_cache(entry):
                return entry["data"]
            return None
    return None


def try_use_cache_for_coordinates(latitude: float, longitude: float) -> dict | None:
    cache = load_cache()
    for entry in cache["entries"]:
        if (
            entry.get("lat") is not None
            and entry.get("lon") is not None
            and abs(entry["lat"] - latitude) < 1e-6
            and abs(entry["lon"] - longitude) < 1e-6
            and is_cache_fresh(entry)
        ):
            if entry.get("data") and prompt_use_cache(entry):
                return entry["data"]
            return None
    return None


def localize_api_message(message: str, status_code: int) -> str:
    if not message:
        message = "неизвестная ошибка"
    normalized = message.strip().lower()
    mapping = {
        "city not found": "город не найден",
        "nothing to geocode": "пустой запрос",
        "invalid api key": "неверный API ключ",
        "invalid api key. please see https://openweathermap.org/faq#error401 for more info.": "неверный API ключ",
        "invalid api key. please see https://openweathermap.org/faq#error401": "неверный API ключ",
        "api key expired": "срок действия API ключа истек",
        "too many requests": "слишком много запросов, попробуйте позже",
    }
    if normalized in mapping:
        return mapping[normalized]
    if status_code == 401:
        return "неверный API ключ"
    if status_code == 404:
        return "город не найден"
    if status_code == 429:
        return "слишком много запросов, попробуйте позже"
    if status_code >= 500:
        return "ошибка сервера, попробуйте позже"
    return message


def read_float(prompt: str) -> float | None:
    value = input(prompt).strip().replace(",", ".")
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        print("Нужно число.")
        return None


def run_menu() -> None:
    while True:
        print(
            "\nМеню:\n"
            "1. Поиск по названию города\n"
            "2. Поиск по координатам\n"
            "3. Выход"
        )
        choice = input("Выберите пункт меню: ").strip()

        if choice == "1":
            city = input("Введите город: ").strip()
            if not city:
                print("Город не задан.")
                continue
            locations = geocode_city(city)
            if locations is None:
                cached = try_use_cache_for_city(city)
                if cached:
                    print("\n" + format_weather_short(cached))
                    print("-" * 40)
                    print(format_weather(cached))
                else:
                    print("Сетевая ошибка. Кэшированные данные недоступны или устарели.")
                continue
            if not locations:
                print("Город не найден.")
                continue

            primary = locations[0]
            result = get_weather_by_coordinates(primary["lat"], primary["lon"])
            if result:
                print("\n" + format_weather_short(result))
                print("-" * 40)
                print(format_weather(result))

            if len(locations) > 1:
                answer = input("Показать другие варианты? (y/n): ").strip().lower()
                if answer in {"y", "yes", "д", "да"}:
                    selected = prompt_select_location(locations[1:])
                    if selected:
                        alt_result = get_weather_by_coordinates(
                            selected["lat"], selected["lon"]
                        )
                        if alt_result:
                            print("\n" + format_weather_short(alt_result))
                            print("-" * 40)
                            print(format_weather(alt_result))
        elif choice == "2":
            latitude = read_float("Введите широту: ")
            longitude = read_float("Введите долготу: ")
            if latitude is None or longitude is None:
                print("Координаты не заданы.")
                continue
            result = get_current_weather(latitude=latitude, longitude=longitude)
            if result:
                print("\n" + format_weather_short(result))
                print("-" * 40)
                print(format_weather(result))
        elif choice == "3":
            print("Выход.")
            break
        else:
            print("Неизвестный пункт меню.")


if __name__ == "__main__":
    run_menu()

