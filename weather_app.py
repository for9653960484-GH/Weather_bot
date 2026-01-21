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
        return get_current_weather(selected["lat"], selected["lon"])
    location = locations[0]
    return get_current_weather(location["lat"], location["lon"])


def get_current_weather(latitude: float, longitude: float) -> dict:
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


def get_forecast_5d(latitude: float, longitude: float) -> dict | None:
    if not API_KEY:
        print("API_KEY не задан. Проверьте файл .env.")
        return None
    url = (
        "https://api.openweathermap.org/data/2.5/forecast"
        f"?lat={latitude}&lon={longitude}&appid={API_KEY}&units=metric&lang=ru"
    )
    response = request_with_retry(url)
    if response is None:
        print("Сетевая ошибка. Прогноз недоступен.")
        return None
    if response.status_code == 200:
        try:
            return response.json()
        except ValueError:
            print("Ошибка обработки ответа прогноза.")
            return None
    message = "неизвестная ошибка"
    try:
        message = response.json().get("message", message)
    except ValueError:
        pass
    print(f"Ошибка: {response.status_code} ({localize_api_message(message, response.status_code)})")
    return None


def get_air_pollution(latitude: float, longitude: float) -> dict | None:
    if not API_KEY:
        print("API_KEY не задан. Проверьте файл .env.")
        return None
    url = (
        "http://api.openweathermap.org/data/2.5/air_pollution"
        f"?lat={latitude}&lon={longitude}&appid={API_KEY}"
    )
    response = request_with_retry(url)
    if response is None:
        print("Сетевая ошибка. Данные качества воздуха недоступны.")
        return None
    if response.status_code == 200:
        try:
            return response.json()
        except ValueError:
            print("Ошибка обработки ответа качества воздуха.")
            return None
    message = "неизвестная ошибка"
    try:
        message = response.json().get("message", message)
    except ValueError:
        pass
    print(f"Ошибка: {response.status_code} ({localize_api_message(message, response.status_code)})")
    return None


def format_air_pollution(data: dict | None) -> str | None:
    if not data:
        return None
    items = data.get("list") or []
    if not items:
        return None
    main = items[0].get("main", {})
    aqi = main.get("aqi")
    components = items[0].get("components", {})
    aqi_labels = {
        1: "Хорошо",
        2: "Приемлемо",
        3: "Умеренно",
        4: "Плохо",
        5: "Очень плохо",
    }
    aqi_label = aqi_labels.get(aqi, "н/д")
    headers = [
        "Качественный уровень",
        "Индекс",
        "SO2",
        "NO2",
        "PM10",
        "PM2.5",
        "O3",
        "CO",
    ]
    good_limits = {
        "so2": 20,
        "no2": 40,
        "pm10": 20,
        "pm2_5": 10,
        "o3": 60,
        "co": 4400,
    }

    def format_value(value: float | int | str | None, limit: float | None) -> str:
        if value is None:
            return "н/д"
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return "н/д"
        marker = " ↑" if limit is not None and numeric > limit else ""
        return f"{numeric}{marker}"

    current_row = [
        "Текущее",
        f"{aqi}" if aqi is not None else "н/д",
        format_value(components.get("so2"), good_limits["so2"]),
        format_value(components.get("no2"), good_limits["no2"]),
        format_value(components.get("pm10"), good_limits["pm10"]),
        format_value(components.get("pm2_5"), good_limits["pm2_5"]),
        format_value(components.get("o3"), good_limits["o3"]),
        format_value(components.get("co"), good_limits["co"]),
    ]
    scale_rows = [
        ("Хорошо", "1", "[0;20]", "[0;40]", "[0;20]", "[0;10]", "[0;60]", "[0;4400]"),
        ("Приемлемо", "2", "[20;80]", "[40;70]", "[20;50]", "[10;25]", "[60;100]", "[4400;9400]"),
        ("Умеренно", "3", "[80;250]", "[70;150]", "[50;100]", "[25;50]", "[100;140]", "[9400;12400]"),
        ("Плохо", "4", "[250;350]", "[150;200]", "[100;200]", "[50;75]", "[140;180]", "[12400;15400]"),
        ("Очень плохо", "5", ">=350", ">=200", ">=200", ">=75", ">=180", ">=15400"),
    ]

    def render_table(table_headers: list[str], rows: list[list[str]]) -> str:
        widths = [len(h) for h in table_headers]
        for row in rows:
            for idx, value in enumerate(row):
                widths[idx] = max(widths[idx], len(str(value)))
        header_line = " | ".join(
            str(value).ljust(widths[idx]) for idx, value in enumerate(table_headers)
        )
        separator = "-+-".join("-" * width for width in widths)
        row_lines = [
            " | ".join(str(value).ljust(widths[idx]) for idx, value in enumerate(row))
            for row in rows
        ]
        return "\n".join([header_line, separator] + row_lines)

    table = render_table(headers, [current_row] + [list(row) for row in scale_rows])
    return (
        f"Качество воздуха (AQI): {aqi} ({aqi_label})\n"
        f"{table}\n"
        "Примечание: ↑ выше нормы (уровень «Хорошо»)."
    )


def format_weather(data: dict, air_data: dict | None = None) -> str:
    name = data.get("name", "Неизвестно")
    sys_info = data.get("sys", {})
    country = sys_info.get("country", "")
    weather = data.get("weather", [{}])
    description = weather[0].get("description", "нет данных")
    main = data.get("main", {})
    temp = format_temperature(main.get("temp"))
    feels_like = format_temperature(main.get("feels_like"))
    humidity = main.get("humidity", "нет данных")
    wind = data.get("wind", {})
    wind_speed = wind.get("speed", "нет данных")
    air_text = format_air_pollution(air_data)
    return (
        f"Город: {name} {f'({country})' if country else ''}\n"
        f"Погода: {description}\n"
        f"Температура: {temp} °C\n"
        f"Ощущается как: {feels_like} °C\n"
        f"Влажность: {humidity}%\n"
        f"Осадки: {format_precipitation(data)}\n"
        f"Ветер: {wind_speed} м/с"
        + (f"\n{air_text}" if air_text else "")
    )


def format_weather_short(data: dict) -> str:
    name = data.get("name", "Неизвестно")
    sys_info = data.get("sys", {})
    country = sys_info.get("country", "")
    weather = data.get("weather", [{}])
    description = weather[0].get("description", "нет данных")
    main = data.get("main", {})
    temp = format_temperature(main.get("temp"))
    city_label = f"{name} {f'({country})' if country else ''}".strip()
    parts = [city_label, f"{temp} °C", description]
    precipitation = format_precipitation_short(data)
    if precipitation:
        parts.append(precipitation)
    return " | ".join(parts)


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


def format_temperature(value: float | int | str | None) -> str:
    if value is None:
        return "нет данных"
    try:
        return f"{round(float(value))}"
    except (TypeError, ValueError):
        return "нет данных"


def format_precipitation_short(data: dict) -> str | None:
    rain = data.get("rain", {})
    snow = data.get("snow", {})
    rain_amount = rain.get("1h") or rain.get("3h")
    snow_amount = snow.get("1h") or snow.get("3h")
    if rain_amount:
        return f"дождь {rain_amount} мм"
    if snow_amount:
        return f"снег {snow_amount} мм"
    return None


def summarize_forecast(data: dict) -> list[dict]:
    items = data.get("list", [])
    daily: dict = {}
    for item in items:
        dt_value = item.get("dt")
        if not dt_value:
            continue
        day = datetime.fromtimestamp(dt_value, tz=timezone.utc).date()
        entry = daily.setdefault(
            day,
            {"temps_min": [], "temps_max": [], "descriptions": [], "precip": 0.0},
        )
        main = item.get("main", {})
        if "temp_min" in main:
            entry["temps_min"].append(main["temp_min"])
        if "temp_max" in main:
            entry["temps_max"].append(main["temp_max"])
        weather = item.get("weather", [{}])
        description = weather[0].get("description")
        if description:
            entry["descriptions"].append(description)
        rain = item.get("rain", {})
        snow = item.get("snow", {})
        entry["precip"] += float(rain.get("3h") or 0) + float(snow.get("3h") or 0)
    result = []
    for day in sorted(daily.keys()):
        entry = daily[day]
        temp_min = min(entry["temps_min"]) if entry["temps_min"] else None
        temp_max = max(entry["temps_max"]) if entry["temps_max"] else None
        description = most_common(entry["descriptions"]) or "нет данных"
        result.append(
            {
                "date": day,
                "temp_min": temp_min,
                "temp_max": temp_max,
                "description": description,
                "precip": entry["precip"],
            }
        )
    return result


def most_common(values: list[str]) -> str | None:
    if not values:
        return None
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return max(counts, key=counts.get)


def format_forecast(data: dict) -> str:
    city_info = data.get("city", {})
    name = city_info.get("name", "Неизвестно")
    country = city_info.get("country", "")
    header = f"Прогноз на 5 дней: {name} {f'({country})' if country else ''}".strip()
    daily = summarize_forecast(data)[:5]
    lines = [header]
    for entry in daily:
        date_str = entry["date"].strftime("%d.%m")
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
            f"{date_str}: {temp_min}…{temp_max} °C, {entry['description']}"
        )
    return "\n".join(lines)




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
            result = get_current_weather(primary["lat"], primary["lon"])
            if result:
                air = get_air_pollution(primary["lat"], primary["lon"])
                print("\n" + format_weather_short(result))
                print("-" * 40)
                print(format_weather(result, air))
                forecast = get_forecast_5d(primary["lat"], primary["lon"])
                if forecast:
                    print("-" * 40)
                    print(format_forecast(forecast))

            if len(locations) > 1:
                answer = input("Показать другие варианты? (y/n): ").strip().lower()
                if answer in {"y", "yes", "д", "да"}:
                    selected = prompt_select_location(locations[1:])
                    if selected:
                        alt_result = get_current_weather(
                            selected["lat"], selected["lon"]
                        )
                        if alt_result:
                            alt_air = get_air_pollution(
                                selected["lat"], selected["lon"]
                            )
                            print("\n" + format_weather_short(alt_result))
                            print("-" * 40)
                            print(format_weather(alt_result, alt_air))
                            alt_forecast = get_forecast_5d(
                                selected["lat"], selected["lon"]
                            )
                            if alt_forecast:
                                print("-" * 40)
                                print(format_forecast(alt_forecast))
        elif choice == "2":
            latitude = read_float("Введите широту: ")
            longitude = read_float("Введите долготу: ")
            if latitude is None or longitude is None:
                print("Координаты не заданы.")
                continue
            result = get_current_weather(latitude, longitude)
            if result:
                air = get_air_pollution(latitude, longitude)
                print("\n" + format_weather_short(result))
                print("-" * 40)
                print(format_weather(result, air))
                forecast = get_forecast_5d(latitude, longitude)
                if forecast:
                    print("-" * 40)
                    print(format_forecast(forecast))
        elif choice == "3":
            print("Выход.")
            break
        else:
            print("Неизвестный пункт меню.")


if __name__ == "__main__":
    run_menu()

