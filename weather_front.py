import json
import os
import tkinter as tk
from tkinter import messagebox, ttk
from datetime import datetime
from tkinter import font as tkfont

import weather_app as backend


class WeatherAppGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Погода")
        self.root.resizable(False, False)

        self.city_var = tk.StringVar()
        self.lat_var = tk.StringVar()
        self.lon_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Готово.")
        self.history = []
        self.history_file = "weather_history.json"

        self._build_ui()
        self._load_history()

    def _build_ui(self) -> None:
        padding = {"padx": 10, "pady": 6}

        city_frame = ttk.LabelFrame(self.root, text="Поиск по названию города")
        city_frame.grid(row=0, column=0, sticky="ew", **padding)

        ttk.Label(city_frame, text="Город:").grid(row=0, column=0, sticky="w")
        ttk.Entry(city_frame, textvariable=self.city_var, width=30).grid(
            row=0, column=1, sticky="ew", padx=8
        )
        ttk.Button(
            city_frame, text="Найти", command=self.on_search_city
        ).grid(row=0, column=2, sticky="e")

        coords_frame = ttk.LabelFrame(self.root, text="Поиск по координатам")
        coords_frame.grid(row=1, column=0, sticky="ew", **padding)

        ttk.Label(coords_frame, text="Широта:").grid(row=0, column=0, sticky="w")
        ttk.Entry(coords_frame, textvariable=self.lat_var, width=12).grid(
            row=0, column=1, sticky="w", padx=(8, 16)
        )
        ttk.Label(coords_frame, text="Долгота:").grid(row=0, column=2, sticky="w")
        ttk.Entry(coords_frame, textvariable=self.lon_var, width=12).grid(
            row=0, column=3, sticky="w", padx=8
        )
        ttk.Button(
            coords_frame, text="Найти", command=self.on_search_coordinates
        ).grid(row=0, column=4, sticky="e")

        output_frame = ttk.LabelFrame(self.root, text="Результат")
        output_frame.grid(row=2, column=0, sticky="ew", **padding)

        self.output = tk.Text(
            output_frame, width=60, height=10, wrap="word", state="disabled"
        )
        self.output.grid(row=0, column=0, sticky="ew")
        base_font = tkfont.Font(font=self.output["font"])
        short_font = base_font.copy()
        short_font.configure(size=base_font["size"] + 2, weight="bold")
        self.output.tag_configure("short_line", font=short_font)

        history_frame = ttk.LabelFrame(self.root, text="История запросов")
        history_frame.grid(row=3, column=0, sticky="ew", **padding)

        self.history_list = tk.Listbox(history_frame, width=60, height=6)
        self.history_list.grid(row=0, column=0, sticky="ew")
        self.history_list.bind("<<ListboxSelect>>", self.on_history_select)

        status_frame = ttk.Frame(self.root)
        status_frame.grid(row=4, column=0, sticky="ew", **padding)
        ttk.Label(status_frame, textvariable=self.status_var).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(status_frame, text="Выход", command=self.root.destroy).grid(
            row=0, column=1, sticky="e"
        )

    def on_search_city(self) -> None:
        city = self.city_var.get().strip()
        self._fetch_weather_by_city(city)

    def _fetch_weather_by_city(self, city: str) -> None:
        if not city:
            messagebox.showinfo("Ввод", "Введите название города.")
            return
        if not backend.API_KEY:
            messagebox.showerror("Ошибка", "API_KEY не задан. Проверьте файл .env.")
            return

        self._set_status("Идёт поиск города...")
        locations = backend.geocode_city(city)
        if locations is None:
            cached = self._try_use_cache_for_city(city)
            if cached:
                self._show_result(cached)
            else:
                self._set_status("Сетевая ошибка.")
            return

        if not locations:
            self._set_status("Город не найден.")
            messagebox.showinfo("Результат", "Город не найден.")
            return

        if len(locations) > 1:
            primary = locations[0]
            self._fetch_weather_by_coordinates(primary["lat"], primary["lon"])
            show_more = messagebox.askyesno(
                "Выбор города",
                "Показать другие варианты с таким названием?",
            )
            if not show_more:
                return
            selected = self._prompt_select_location(locations[1:])
            if selected is None:
                self._set_status("Выбор отменён.")
                return
            self._fetch_weather_by_coordinates(selected["lat"], selected["lon"])
            return

        location = locations[0]
        self._fetch_weather_by_coordinates(location["lat"], location["lon"])

    def on_search_coordinates(self) -> None:
        lat = self._parse_float(self.lat_var.get().strip())
        lon = self._parse_float(self.lon_var.get().strip())
        if lat is None or lon is None:
            messagebox.showinfo("Ввод", "Введите корректные координаты.")
            return
        if not backend.API_KEY:
            messagebox.showerror("Ошибка", "API_KEY не задан. Проверьте файл .env.")
            return
        self._fetch_weather_by_coordinates(lat, lon)

    def _fetch_weather_by_coordinates(self, lat: float, lon: float) -> None:
        self._set_status("Запрос погоды по координатам...")
        url = (
            "https://api.openweathermap.org/data/2.5/weather"
            f"?lat={lat}&lon={lon}&appid={backend.API_KEY}&units=metric&lang=ru"
        )
        response = backend.request_with_retry(url)
        if response is None:
            cached = self._try_use_cache_for_coordinates(lat, lon)
            if cached:
                self._show_result(cached)
            else:
                self._set_status("Сетевая ошибка.")
            return
        if response.status_code == 200:
            data = response.json()
            backend.update_cache(latitude=lat, longitude=lon, data=data)
            self._show_result(data)
            return
        message = "неизвестная ошибка"
        try:
            message = response.json().get("message", message)
        except ValueError:
            pass
        localized = backend.localize_api_message(message, response.status_code)
        self._set_status(f"Ошибка: {response.status_code} ({localized})")
        messagebox.showerror("Ошибка", f"{response.status_code}: {localized}")

    def _show_result(self, data: dict) -> None:
        short_text = backend.format_weather_short(data)
        full_text = backend.format_weather(data)
        self.output.configure(state="normal")
        self.output.delete("1.0", tk.END)
        self.output.insert(tk.END, short_text + "\n", "short_line")
        self.output.insert(tk.END, "-" * 40 + "\n")
        self.output.insert(tk.END, full_text)
        self.output.configure(state="disabled")
        self._set_status("Готово.")
        self._add_history_entry(data)

    def _set_output(self, text: str) -> None:
        self.output.configure(state="normal")
        self.output.delete("1.0", tk.END)
        self.output.insert(tk.END, text)
        self.output.configure(state="disabled")

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _add_history_entry(self, data: dict) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        label = f"{timestamp} | {backend.format_weather_short(data)}"
        city = data.get("name")
        if not city:
            return
        self.history.append({"label": label, "city": city})
        self.history_list.insert(tk.END, label)
        if len(self.history) > 3:
            self.history.pop(0)
            self.history_list.delete(0)
        self._save_history()

    def on_history_select(self, event: tk.Event) -> None:
        if not self.history_list.curselection():
            return
        index = self.history_list.curselection()[0]
        entry = self.history[index]
        city = entry.get("city")
        if not city:
            return
        self.city_var.set(city)
        self._fetch_weather_by_city(city)

    def _load_history(self) -> None:
        if not os.path.exists(self.history_file):
            return
        try:
            with open(self.history_file, "r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, list):
            return
        for item in data[-3:]:
            if not isinstance(item, dict):
                continue
            label = item.get("label")
            city = item.get("city")
            if label and city:
                self.history.append({"label": label, "city": city})
                self.history_list.insert(tk.END, label)

    def _save_history(self) -> None:
        try:
            with open(self.history_file, "w", encoding="utf-8") as file:
                json.dump(self.history[-3:], file, ensure_ascii=False, indent=2)
        except OSError:
            return

    def _parse_float(self, value: str) -> float | None:
        if not value:
            return None
        try:
            return float(value.replace(",", "."))
        except ValueError:
            return None

    def _try_use_cache_for_city(self, city: str) -> dict | None:
        cache = backend.load_cache()
        key_city = city.strip().lower()
        for entry in cache["entries"]:
            if entry.get("city", "").lower() == key_city and backend.is_cache_fresh(
                entry
            ):
                if self._prompt_use_cache(entry):
                    return entry.get("data")
                return None
        return None

    def _try_use_cache_for_coordinates(self, lat: float, lon: float) -> dict | None:
        cache = backend.load_cache()
        for entry in cache["entries"]:
            if (
                entry.get("lat") is not None
                and entry.get("lon") is not None
                and abs(entry["lat"] - lat) < 1e-6
                and abs(entry["lon"] - lon) < 1e-6
                and backend.is_cache_fresh(entry)
            ):
                if self._prompt_use_cache(entry):
                    return entry.get("data")
                return None
        return None

    def _prompt_use_cache(self, entry: dict) -> bool:
        age_text = backend.format_cache_age(entry)
        message = "Сетевая ошибка. Использовать кэшированные данные"
        if age_text:
            message += f" ({age_text})"
        return messagebox.askyesno("Кэш", message + "?")

    def _prompt_select_location(self, locations: list[dict]) -> dict | None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Выбор города")
        dialog.resizable(False, False)
        dialog.grab_set()

        ttk.Label(
            dialog, text="Найдено несколько городов. Выберите нужный вариант:"
        ).grid(row=0, column=0, columnspan=2, padx=10, pady=8, sticky="w")

        listbox = tk.Listbox(dialog, width=60, height=min(8, len(locations)))
        listbox.grid(row=1, column=0, columnspan=2, padx=10, pady=6)

        for loc in locations:
            name = loc.get("name", "Неизвестно")
            state = loc.get("state")
            country = loc.get("country", "")
            lat = loc.get("lat")
            lon = loc.get("lon")
            state_part = f", {state}" if state else ""
            country_part = f", {country}" if country else ""
            listbox.insert(tk.END, f"{name}{state_part}{country_part} | {lat}, {lon}")

        selected = {"value": None}

        def confirm() -> None:
            if listbox.curselection():
                index = listbox.curselection()[0]
                selected["value"] = locations[index]
                dialog.destroy()
            else:
                messagebox.showinfo("Выбор", "Выберите вариант из списка.")

        def cancel() -> None:
            dialog.destroy()

        ttk.Button(dialog, text="Выбрать", command=confirm).grid(
            row=2, column=0, padx=10, pady=10, sticky="e"
        )
        ttk.Button(dialog, text="Отмена", command=cancel).grid(
            row=2, column=1, padx=10, pady=10, sticky="w"
        )

        dialog.wait_window()
        return selected["value"]


if __name__ == "__main__":
    root = tk.Tk()
    app = WeatherAppGUI(root)
    root.mainloop()
