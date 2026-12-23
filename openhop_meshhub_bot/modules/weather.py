"""US NWS Weather & Severe Alert module (no MQTT/Nominatim dependencies)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Any

import requests

from ..mesh.text import format_template, shorten_to_bytes, split_to_byte_chunks
from ..mesh.txqueue import PRIORITY_ALERT, PRIORITY_BROADCAST, PRIORITY_REPLY
from .base import BaseModule

logger = logging.getLogger("openhop.meshhub-bot.weather")

MAX_ALERTS_PER_POLL = 3
MAX_FORECAST_BROADCAST_BYTES = 130
VALID_FORECAST_STYLES = ("no_wind", "compact_wind", "custom")


def get_emoji_for_forecast(forecast_text: str) -> str:
    text = (forecast_text or "").lower()
    if "thunder" in text or "storm" in text:
        return "⛈️"
    if any(x in text for x in ("snow", "ice", "sleet", "freeze", "flurry")):
        return "❄️"
    if any(x in text for x in ("rain", "shower", "drizzle")):
        return "🌧️"
    if any(x in text for x in ("fog", "mist", "haze")):
        return "🌫️"
    if any(x in text for x in ("wind", "breezy", "windy")):
        return "💨"
    if any(x in text for x in ("mostly sunny", "partly sunny", "mostly clear", "partly cloudy")):
        return "🌤️"
    if any(x in text for x in ("sunny", "clear")):
        return "☀️"
    if any(x in text for x in ("cloud", "overcast", "gloomy")):
        return "☁️"
    return "⛅"


def get_wind_emoji(top_speed: int | float) -> str:
    if top_speed < 5:
        return "🌬️"
    if top_speed <= 20:
        return "💨"
    return "🌪️"


def degrees_to_compass16(degrees: float | int) -> str:
    directions = [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    ]
    index = round(float(degrees) / 22.5) % 16
    return directions[index]


def extract_precip_chance(period: dict[str, Any] | None) -> int | None:
    if not isinstance(period, dict):
        return None
    pop = period.get("probabilityOfPrecipitation")
    val = pop.get("value") if isinstance(pop, dict) else pop
    if val is None or isinstance(val, bool):
        return None
    try:
        return max(0, min(100, int(round(float(val)))))
    except (ValueError, TypeError):
        return None


def convert_speed_to_mph(value: Any, unit_code: str | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (ValueError, TypeError):
        return None
    u = str(unit_code or "").lower()
    if "km_h" in u or "km/h" in u or "kph" in u:
        v *= 0.621371
    elif "m_s" in u or "m/s" in u:
        v *= 2.23694
    elif "kt" in u or "knot" in u:
        v *= 1.15078
    return int(round(v))


def convert_temp_to_f(value: Any, unit_code: str | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (ValueError, TypeError):
        return None
    u = str(unit_code or "").lower()
    if "degc" in u or u.endswith(":c") or u == "c":
        v = (v * 9.0 / 5.0) + 32.0
    return int(round(v))


def format_wind_info(
    wind_speed: Any,
    wind_direction: Any,
    *,
    compact_range: bool = False,
    include_unit: bool = True,
) -> str:
    speed_raw = str(wind_speed or "").strip()
    dir_str = str(wind_direction or "").strip()
    unit = "mph" if include_unit else ""
    matches = re.findall(r"\d+", speed_raw)
    if matches:
        nums = [int(n) for n in matches]
        top_speed = max(nums)
        emoji = get_wind_emoji(top_speed)
        if len(nums) >= 2:
            compact_speed = f"~{top_speed}{unit}" if compact_range else f"{nums[0]}-{nums[-1]}{unit}"
        else:
            compact_speed = f"{nums[0]}{unit}"
        return f"{emoji}{dir_str} {compact_speed}" if dir_str else f"{emoji}{compact_speed}"
    if speed_raw.lower() == "calm":
        return "🌬️Calm"
    return ""


def format_current_conditions(
    zipcode: str,
    station_id: str,
    obs_props: dict[str, Any] | None,
    hourly_period: dict[str, Any] | None = None,
    *,
    wind_only: bool = False,
) -> str:
    obs = obs_props if isinstance(obs_props, dict) else {}
    hourly = hourly_period if isinstance(hourly_period, dict) else {}

    temp_obj = obs.get("temperature")
    temp_f = (
        convert_temp_to_f(temp_obj.get("value"), temp_obj.get("unitCode"))
        if isinstance(temp_obj, dict)
        else None
    )
    if temp_f is None and hourly.get("temperature") is not None:
        temp_f = convert_temp_to_f(hourly.get("temperature"), hourly.get("temperatureUnit"))

    rh: int | None = None
    rh_obj = obs.get("relativeHumidity")
    if isinstance(rh_obj, dict) and rh_obj.get("value") is not None:
        try:
            rh = int(round(float(rh_obj["value"])))
        except (ValueError, TypeError):
            rh = None
    if (
        rh is None
        and isinstance(hourly.get("relativeHumidity"), dict)
        and hourly["relativeHumidity"].get("value") is not None
    ):
        try:
            rh = int(round(float(hourly["relativeHumidity"]["value"])))
        except (ValueError, TypeError):
            rh = None

    desc = str(obs.get("textDescription") or hourly.get("shortForecast") or "")

    wind_obj = obs.get("windSpeed")
    wind_mph = (
        convert_speed_to_mph(wind_obj.get("value"), wind_obj.get("unitCode"))
        if isinstance(wind_obj, dict)
        else None
    )
    gust_obj = obs.get("windGust")
    gust_mph = (
        convert_speed_to_mph(gust_obj.get("value"), gust_obj.get("unitCode"))
        if isinstance(gust_obj, dict)
        else None
    )
    dir_obj = obs.get("windDirection")
    wind_deg = dir_obj.get("value") if isinstance(dir_obj, dict) else None
    wind_dir = ""
    if wind_deg is not None and not isinstance(wind_deg, bool):
        try:
            wind_dir = degrees_to_compass16(wind_deg)
        except (ValueError, TypeError):
            wind_dir = ""

    if wind_mph is not None:
        top_mph = max(wind_mph, gust_mph) if gust_mph is not None else wind_mph
        w_emoji = get_wind_emoji(top_mph)
        dir_prefix = f"{wind_dir} " if wind_dir else ""
        gust_suffix = f" (G{gust_mph})" if (gust_mph is not None and gust_mph > wind_mph) else ""
        wind_str = f"{w_emoji}{dir_prefix}{wind_mph}mph{gust_suffix}"
    elif hourly.get("windSpeed"):
        wind_str = format_wind_info(hourly.get("windSpeed"), wind_dir or hourly.get("windDirection", ""))
    else:
        wind_str = ""

    loc_label = f"{zipcode} ({station_id})" if station_id else f"{zipcode}"
    if wind_only:
        return f"Wind {loc_label}: {wind_str}" if wind_str else f"Wind {loc_label}: Unavailable"

    parts: list[str] = []
    if desc:
        parts.append(get_emoji_for_forecast(desc))
    if temp_f is not None:
        parts.append(f"{temp_f}°F")
    if rh is not None:
        parts.append(f"RH:{rh}%")
    if wind_str:
        parts.append(wind_str)

    if not parts:
        return f"Now {loc_label}: Unavailable"
    return f"Now {loc_label}: {' '.join(parts)}"


def extract_forecast_days(
    periods: list[dict[str, Any]], max_days: int = 3
) -> list[dict[str, Any]]:
    """Group NWS forecast periods into structured per-day dicts."""
    groups: dict[str, dict[str, Any]] = {}
    for p in periods:
        start_time = str(p.get("startTime", ""))
        if not start_time:
            continue
        date_str = start_time[:10]
        if date_str not in groups:
            groups[date_str] = {"dateStr": date_str, "daytime": None, "nighttime": None}
        if p.get("isDaytime"):
            groups[date_str]["daytime"] = p
        else:
            groups[date_str]["nighttime"] = p

    sorted_groups = [groups[k] for k in sorted(groups.keys())][:max_days]
    weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    days: list[dict[str, Any]] = []

    for idx, group in enumerate(sorted_groups):
        if idx == 0:
            day_label = "Today"
        else:
            try:
                dt = datetime.strptime(group["dateStr"], "%Y-%m-%d")
                day_label = weekdays[(dt.weekday() + 1) % 7]
            except Exception:
                day_label = group["dateStr"]

        rep = group["daytime"] or group["nighttime"]
        forecast_text = str(rep.get("shortForecast", "") if rep else "")
        emoji = get_emoji_for_forecast(forecast_text)

        day_temp = group["daytime"].get("temperature") if group["daytime"] else None
        night_temp = group["nighttime"].get("temperature") if group["nighttime"] else None
        high = str(day_temp) if day_temp is not None else ""
        low = str(night_temp) if night_temp is not None else ""

        hl_parts: list[str] = []
        if high:
            hl_parts.append(f"H:{high}")
        if low:
            hl_parts.append(f"L:{low}")
        hl = " ".join(hl_parts)

        if high and low:
            temps = f"{high}/{low}"
        elif high:
            temps = f"H:{high}"
        elif low:
            temps = f"L:{low}"
        else:
            temps = ""

        pops = [
            p
            for p in (
                extract_precip_chance(group["daytime"]),
                extract_precip_chance(group["nighttime"]),
            )
            if p is not None
        ]
        max_pop = max(pops) if pops else None
        precip = f"💧{max_pop}%" if (max_pop is not None and max_pop >= 20) else ""
        precip_plain = f"{max_pop}%" if (max_pop is not None and max_pop >= 20) else ""
        precip_pct = f"{max_pop}%" if max_pop is not None else ""

        wind_str = (
            format_wind_info(rep.get("windSpeed", ""), rep.get("windDirection", ""))
            if rep
            else ""
        )
        wind_short = (
            format_wind_info(
                rep.get("windSpeed", ""),
                rep.get("windDirection", ""),
                compact_range=True,
                include_unit=True,
            )
            if rep
            else ""
        )
        wind_short_nounit = (
            format_wind_info(
                rep.get("windSpeed", ""),
                rep.get("windDirection", ""),
                compact_range=True,
                include_unit=False,
            )
            if rep
            else ""
        )

        no_wind_parts = [p for p in (emoji, hl, precip) if p]
        compact_parts = [p for p in (emoji, temps, precip, wind_str) if p]
        days.append(
            {
                "name": day_label,
                "emoji": emoji,
                "high": high,
                "low": low,
                "hl": hl,
                "temps": temps,
                "precip": precip,
                "precip_plain": precip_plain,
                "precip_pct": precip_pct,
                "wind": wind_str,
                "wind_short": wind_short,
                "wind_short_nounit": wind_short_nounit,
                "short": forecast_text,
                "line_no_wind": f"{day_label}: {' '.join(no_wind_parts)}",
                "line_compact_wind": f"{day_label}: {' '.join(compact_parts)}",
            }
        )

    return days


def format_compressed_forecast(
    label_or_zip: str,
    periods: list[dict[str, Any]],
    *,
    style: str = "compact_wind",
    max_bytes: int = MAX_FORECAST_BROADCAST_BYTES,
) -> str:
    """Format a compact 3-day LoRa weather forecast string ('no_wind' or 'compact_wind').

    When style='compact_wind' exceeds max_bytes UTF-8 bytes, applies staged auto-compacting:
      1. Compact wind ranges (20-25mph -> ~25mph)
      2. Drop 'mph' unit (~25mph -> ~25)
      3. Drop droplet emoji (💧80% -> 80%)
    """
    days = extract_forecast_days(periods, max_days=3)
    header = f"Wx {label_or_zip}:\n" if label_or_zip else "Wx:\n"

    if style == "no_wind":
        msg = header + "\n".join(d["line_no_wind"] for d in days)
        if len(msg.encode("utf-8")) <= max_bytes:
            return msg
        lines = [
            f"{d['name']}: {' '.join(p for p in (d['emoji'], d['hl'], d['precip_plain']) if p)}"
            for d in days
        ]
        return header + "\n".join(lines)

    stages = (
        ("precip", "wind"),
        ("precip", "wind_short"),
        ("precip", "wind_short_nounit"),
        ("precip_plain", "wind_short_nounit"),
    )
    msg = ""
    for precip_key, wind_key in stages:
        lines = [
            f"{d['name']}: {' '.join(p for p in (d['emoji'], d['temps'], d[precip_key], d[wind_key]) if p)}"
            for d in days
        ]
        msg = header + "\n".join(lines)
        if len(msg.encode("utf-8")) <= max_bytes:
            return msg
    return msg


def render_custom_forecast_template(
    template: str,
    label_or_zip: str,
    periods: list[dict[str, Any]],
    *,
    zipcode: str = "",
    city: str = "",
) -> str:
    """Render a customizable multi-line weather forecast template with per-day and summary tags."""
    if not template or not template.strip():
        return format_compressed_forecast(label_or_zip, periods, style="compact_wind")

    days = extract_forecast_days(periods, max_days=3)
    p0 = periods[0] if periods else {}

    fields: dict[str, Any] = {
        "location": label_or_zip,
        "zip": zipcode or "",
        "city": city or label_or_zip,
        "days_no_wind": "\n".join(d["line_no_wind"] for d in days),
        "days_compact": "\n".join(d["line_compact_wind"] for d in days),
        # Legacy period-0 compatibility tags
        "period": p0.get("name", "Today"),
        "temp": f"{p0.get('temperature', '')}{p0.get('temperatureUnit', 'F')}",
        "short": p0.get("shortForecast", ""),
        "wind": f"{p0.get('windSpeed', '')} {p0.get('windDirection', '')}".strip(),
        "emoji": days[0]["emoji"] if days else "",
        "high": days[0]["high"] if days else "",
        "low": days[0]["low"] if days else "",
    }

    for idx in (1, 2, 3):
        d = days[idx - 1] if len(days) >= idx else {}
        for key in (
            "name",
            "emoji",
            "high",
            "low",
            "hl",
            "temps",
            "precip",
            "wind",
            "wind_short",
            "short",
        ):
            fields[f"d{idx}_{key}"] = d.get(key, "")

    rendered = format_template(template, fields)
    cleaned_lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in rendered.splitlines()]
    while cleaned_lines and not cleaned_lines[0]:
        cleaned_lines.pop(0)
    while cleaned_lines and not cleaned_lines[-1]:
        cleaned_lines.pop()
    return "\n".join(cleaned_lines)


def format_iso_short(date_str: str | None) -> str:
    if not date_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(date_str))
        return dt.strftime("%m/%d %H:%M")
    except Exception:
        return str(date_str)[:16]


async def resolve_us_zip(zipcode: str, user_agent: str) -> dict[str, Any] | None:
    """Resolve a 5-digit US ZIP code via api.zippopotam.us."""
    zipcode = str(zipcode or "").strip()
    if not re.match(r"^\d{5}$", zipcode):
        return None
    url = f"https://api.zippopotam.us/us/{zipcode}"

    def _fetch():
        res = requests.get(url, headers={"User-Agent": user_agent}, timeout=8)
        if res.status_code == 200:
            return res.json()
        return None

    try:
        data = await asyncio.to_thread(_fetch)
        if data and isinstance(data.get("places"), list) and data["places"]:
            place = data["places"][0]
            return {
                "lat": float(place["latitude"]),
                "lon": float(place["longitude"]),
                "displayName": f"{place.get('place name', '')}, {place.get('state abbreviation', '')}".strip(
                    ", "
                ),
            }
    except Exception as exc:
        logger.warning("ZIP lookup failed for %s: %s", zipcode, exc)
    return None


async def fetch_nws_json(url: str, user_agent: str) -> dict[str, Any] | None:
    """Fetch JSON from api.weather.gov in a worker thread."""
    def _fetch():
        headers = {"User-Agent": user_agent, "Accept": "application/geo+json"}
        res = requests.get(url, headers=headers, timeout=10)
        if res.status_code == 200:
            return res.json()
        logger.warning("NWS HTTP %s for %s", res.status_code, url)
        return None

    try:
        return await asyncio.to_thread(_fetch)
    except Exception as exc:
        logger.warning("Error fetching NWS URL %s: %s", url, exc)
        return None


class WeatherBotModule(BaseModule):
    """NWS Severe Alerts, Scheduled Daily Forecast, OTA ZIP lookup, and DM Subscriptions."""

    def __init__(self, hub: Any, config: dict[str, Any]):
        self.zip_code: str = "76131"
        self.latitude: float = 32.8998
        self.longitude: float = -97.3473
        self.weather_channel: str = "#weather"
        self.alerts_channel: str = "#weather"
        self.weather_alarm: str = "0 7 * * *"
        self.nws_alerts_enabled: bool = True
        self.alert_poll_seconds: int = 300
        self.user_agent: str = (
            "openHopMeshHubBot/2.1.0 (https://github.com/Dhovin/meshhub-bot-openhop)"
        )
        self.ignore_severities: list[str] = ["Minor", "Unknown"]
        self.ignore_events: list[str] = []
        self.alert_template: str = (
            "⚠️ {event} ({severity}) for {region} until {end}: {headline}"
        )
        self.clear_template: str = "🟢 CLEAR: {event} has ended for {region}."
        self.daily_forecast_enabled: bool = True
        self.forecast_style: str = "compact_wind"
        self.forecast_template: str = ""

        self.location_name: str = "Fort Worth, TX"
        self.nws_timezone: str = ""
        self.cached_forecast_url: str | None = None
        self.last_forecast_ts: int | None = None
        self.last_alert_check_ts: int | None = None

        self._unschedule_alarm: Any = None
        self._alert_task: asyncio.Task | None = None
        self._running: bool = False

        self._seen_alerts: dict[str, dict[str, Any]] = {}
        self._zip_cache: dict[str, dict[str, Any]] = {
            "76131": {
                "lat": 32.8998,
                "lon": -97.3473,
                "displayName": "Fort Worth, TX",
            }
        }
        super().__init__("weather_bot", hub, config)
        loaded_seen = self._load_json_file(self._seen_alerts_path(), {})
        if isinstance(loaded_seen, dict):
            self._seen_alerts = loaded_seen
        loaded_cache = self._load_json_file(self._cache_path(), {})
        if isinstance(loaded_cache, dict):
            self._zip_cache.update(loaded_cache)

    def _subscriptions_path(self) -> str:
        return os.path.join(self.hub.get_data_dir(), "weather_subscriptions.json")

    def _seen_alerts_path(self) -> str:
        return os.path.join(self.hub.get_data_dir(), "weather_seen_alerts.json")

    def _cache_path(self) -> str:
        return os.path.join(self.hub.get_data_dir(), "weather_cache.json")

    @staticmethod
    def _load_json_file(path: str, default: Any) -> Any:
        if not path or not os.path.isfile(path):
            return default
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return default

    @staticmethod
    def _save_json_file(path: str, data: Any) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, path)
        except Exception as exc:
            logger.warning("Failed saving %s: %s", path, exc)

    def apply_config(self, config: dict[str, Any]) -> None:
        prev_zip = getattr(self, "zip_code", None)
        prev_lat = getattr(self, "latitude", None)
        prev_lon = getattr(self, "longitude", None)
        prev_alarm = getattr(self, "weather_alarm", None)
        prev_daily = getattr(self, "daily_forecast_enabled", True)
        prev_enabled = getattr(self, "enabled", False)

        super().apply_config(config)
        self.zip_code = str(self.config.get("zipCode", "76131") or "76131").strip()
        try:
            self.latitude = float(self.config.get("latitude", 32.8998))
            self.longitude = float(self.config.get("longitude", -97.3473))
        except (ValueError, TypeError):
            self.latitude = 32.8998
            self.longitude = -97.3473
        if self.zip_code == "76131" and not self.location_name:
            self.location_name = "Fort Worth, TX"

        self.weather_channel = str(
            self.config.get("weatherChannel")
            or self.config.get("channel")
            or "#weather"
        ).strip()
        self.alerts_channel = str(
            self.config.get("alertsChannel")
            or self.config.get("channel")
            or self.weather_channel
        ).strip()
        self.weather_alarm = str(
            self.config.get("weatherAlarm") or self.config.get("cron") or "0 7 * * *"
        ).strip()
        self.nws_alerts_enabled = bool(self.config.get("nws_alerts", True))
        try:
            self.alert_poll_seconds = max(60, int(self.config.get("alertPollSeconds", 300)))
        except (ValueError, TypeError):
            self.alert_poll_seconds = 300

        self.user_agent = str(
            self.config.get("userAgent")
            or "openHopMeshHubBot/2.0.0 (https://github.com/Dhovin/meshhub-bot-openhop)"
        ).strip()

        raw_ign_sev = self.config.get("ignore_severities", ["Minor", "Unknown"])
        self.ignore_severities = (
            [str(x).strip() for x in raw_ign_sev if str(x).strip()]
            if isinstance(raw_ign_sev, list)
            else ["Minor", "Unknown"]
        )
        raw_ign_ev = self.config.get("ignore_events", [])
        if isinstance(raw_ign_ev, str):
            self.ignore_events = [x.strip() for x in raw_ign_ev.split(",") if x.strip()]
        elif isinstance(raw_ign_ev, list):
            self.ignore_events = [str(x).strip() for x in raw_ign_ev if str(x).strip()]
        else:
            self.ignore_events = []

        self.alert_template = str(
            self.config.get("alertTemplate")
            or "⚠️ {event} ({severity}) for {region} until {end}: {headline}"
        )
        self.clear_template = str(
            self.config.get("clearTemplate") or "🟢 CLEAR: {event} has ended for {region}."
        )
        self.daily_forecast_enabled = bool(self.config.get("dailyForecastEnabled", True))
        raw_style = str(self.config.get("forecastStyle") or "compact_wind").strip().lower()
        self.forecast_style = (
            raw_style if raw_style in VALID_FORECAST_STYLES else "compact_wind"
        )
        self.forecast_template = str(self.config.get("forecastTemplate") or "")

        if (
            prev_zip != self.zip_code
            or prev_lat != self.latitude
            or prev_lon != self.longitude
        ):
            self.cached_forecast_url = None

        # If already running, reschedule or restart tasks on config change
        if getattr(self, "_running", False):
            if not self.enabled and prev_enabled:
                asyncio.create_task(self.stop())
            elif self.enabled:
                if (
                    prev_alarm != self.weather_alarm
                    or prev_daily != self.daily_forecast_enabled
                    or not prev_enabled
                ):
                    self._schedule_daily_alarm()
                if prev_zip != self.zip_code or prev_lat != self.latitude or prev_lon != self.longitude:
                    asyncio.create_task(self._resolve_default_location())
                self._ensure_alert_loop()

    def required_channels(self) -> list[str]:
        if not self.enabled or not self.daily_forecast_enabled:
            return []
        chs: list[str] = []
        if self.weather_channel:
            chs.append(self.weather_channel)
        if self.alerts_channel and self.alerts_channel not in chs:
            chs.append(self.alerts_channel)
        return chs

    async def start(self) -> None:
        self._running = True
        if not self.enabled or not self.daily_forecast_enabled:
            return
        await self._resolve_default_location()
        self._schedule_daily_alarm()
        self._ensure_alert_loop()
        logger.info(
            "[weather_bot] Started (location=%s, weatherChannel=%s, alertsChannel=%s, alarm=%s)",
            self.location_name or f"{self.latitude:.4f},{self.longitude:.4f}",
            self.weather_channel,
            self.alerts_channel,
            self.weather_alarm,
        )

    async def stop(self) -> None:
        self._running = False
        if self._unschedule_alarm:
            self._unschedule_alarm()
            self._unschedule_alarm = None
        if self._alert_task and not self._alert_task.done():
            self._alert_task.cancel()
            try:
                await asyncio.wait_for(self._alert_task, timeout=1.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        self._alert_task = None

    def _schedule_daily_alarm(self) -> None:
        if self._unschedule_alarm:
            self._unschedule_alarm()
            self._unschedule_alarm = None
        if not self.enabled or not self.daily_forecast_enabled:
            return
        tz = self.nws_timezone or self.hub.timezone
        try:
            self._unschedule_alarm = self.hub.scheduler.schedule(
                self.weather_alarm,
                self.broadcast_now,
                name="weather_daily_forecast",
                timezone=tz,
            )
        except Exception as exc:
            logger.error("[weather_bot] Invalid weatherAlarm cron '%s': %s", self.weather_alarm, exc)

    def _ensure_alert_loop(self) -> None:
        if not self.enabled or not self.nws_alerts_enabled:
            if self._alert_task and not self._alert_task.done():
                self._alert_task.cancel()
            self._alert_task = None
            return
        if self._alert_task is None or self._alert_task.done():
            self._alert_task = asyncio.create_task(self._alert_poll_loop())

    async def _resolve_default_location(self) -> None:
        """Resolve zipCode (if set) or latitude/longitude against NWS /points."""
        if self.zip_code and re.match(r"^\d{5}$", self.zip_code):
            cached = self._zip_cache.get(self.zip_code)
            if not cached:
                cached = await resolve_us_zip(self.zip_code, self.user_agent)
                if cached:
                    self._zip_cache[self.zip_code] = cached
                    self._save_json_file(self._cache_path(), self._zip_cache)
            if cached:
                self.latitude = float(cached["lat"])
                self.longitude = float(cached["lon"])
                self.location_name = str(cached.get("displayName", self.zip_code))

        points_url = f"https://api.weather.gov/points/{self.latitude:.4f},{self.longitude:.4f}"
        points_data = await fetch_nws_json(points_url, self.user_agent)
        if points_data and isinstance(points_data.get("properties"), dict):
            props = points_data["properties"]
            self.cached_forecast_url = props.get("forecast")
            tz = props.get("timeZone")
            if tz:
                self.nws_timezone = str(tz)
                self._schedule_daily_alarm()
            rel_loc = props.get("relativeLocation", {}).get("properties", {})
            if not self.location_name and rel_loc.get("city"):
                self.location_name = f"{rel_loc.get('city')}, {rel_loc.get('state', '')}".strip(", ")

    # ------------------------------------------------------------------
    # Subscriptions management
    # ------------------------------------------------------------------

    def read_subscriptions(self) -> dict[str, dict[str, Any]]:
        data = self._load_json_file(self._subscriptions_path(), {})
        return data if isinstance(data, dict) else {}

    def write_subscriptions(self, subs: dict[str, dict[str, Any]]) -> None:
        self._save_json_file(self._subscriptions_path(), subs)

    async def add_subscriber_manual(self, recipient: str, zipcode: str) -> dict[str, Any]:
        recipient = str(recipient or "").strip()
        zipcode = str(zipcode or "").strip()
        if not recipient:
            return {"error": "Recipient name or public key required"}
        if not re.match(r"^\d{5}$", zipcode):
            return {"error": "Valid 5-digit US ZIP code required"}

        res = self._zip_cache.get(zipcode) or await resolve_us_zip(zipcode, self.user_agent)
        if not res:
            return {"error": f"Could not resolve ZIP code {zipcode}"}
        self._zip_cache[zipcode] = res
        self._save_json_file(self._cache_path(), self._zip_cache)

        points_url = f"https://api.weather.gov/points/{res['lat']:.4f},{res['lon']:.4f}"
        points = await fetch_nws_json(points_url, self.user_agent)
        forecast_url = (
            points.get("properties", {}).get("forecast") if isinstance(points, dict) else None
        )

        subs = self.read_subscriptions()
        subs[recipient] = {
            "recipient": recipient,
            "publicKeyHex": recipient,
            "zipCode": zipcode,
            "displayName": res.get("displayName", zipcode),
            "lat": res["lat"],
            "lon": res["lon"],
            "forecastUrl": forecast_url,
            "subscribedAt": int(time.time() * 1000),
        }
        self.write_subscriptions(subs)
        return {
            "ok": True,
            "message": f"Added subscriber {recipient} ({res.get('displayName', zipcode)})",
        }

    def remove_subscriber_manual(self, recipient: str) -> dict[str, Any]:
        recipient = str(recipient or "").strip()
        subs = self.read_subscriptions()
        if recipient in subs:
            del subs[recipient]
            self.write_subscriptions(subs)
            return {"ok": True, "message": f"Removed subscriber {recipient}"}
        return {"error": f"Subscriber '{recipient}' not found"}

    # ------------------------------------------------------------------
    # Forecast & NWS Alerts Execution
    # ------------------------------------------------------------------

    async def fetch_forecast_text(
        self,
        *,
        zipcode: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
        forecast_url: str | None = None,
    ) -> str:
        target_zip = zipcode if zipcode is not None else self.zip_code
        target_lat = lat if lat is not None else self.latitude
        target_lon = lon if lon is not None else self.longitude
        url = forecast_url or (self.cached_forecast_url if zipcode is None else None)

        if not url:
            points_url = f"https://api.weather.gov/points/{target_lat:.4f},{target_lon:.4f}"
            points = await fetch_nws_json(points_url, self.user_agent)
            if points and isinstance(points.get("properties"), dict):
                url = points["properties"].get("forecast")
                if zipcode is None:
                    self.cached_forecast_url = url
        if not url:
            return "Weather Forecast Unavailable: NWS gridpoint unresolved."

        data = await fetch_nws_json(url, self.user_agent)
        if not data or not isinstance(data.get("properties"), dict):
            return "Weather Forecast Unavailable: NWS fetch failed."
        periods = data["properties"].get("periods") or []
        if not periods:
            return "Weather Forecast Unavailable: No forecast periods."

        label = target_zip or self.location_name or f"{target_lat:.2f},{target_lon:.2f}"
        cached_zip = self._zip_cache.get(target_zip or "", {}) if target_zip else {}
        city = str(
            cached_zip.get("displayName")
            or (self.location_name if (zipcode is None or zipcode == self.zip_code) else "")
            or label
        )
        if self.forecast_style == "custom" and self.forecast_template.strip():
            return render_custom_forecast_template(
                self.forecast_template,
                label,
                periods,
                zipcode=target_zip or "",
                city=city,
            )
        return format_compressed_forecast(label, periods, style=self.forecast_style)

    async def fetch_live_conditions(
        self,
        *,
        zipcode: str,
        lat: float,
        lon: float,
        wind_only: bool = False,
    ) -> str:
        points_url = f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}"
        points = await fetch_nws_json(points_url, self.user_agent)
        if not points or not isinstance(points.get("properties"), dict):
            return f"Error: NWS metadata not resolved for {zipcode}."

        props = points["properties"]
        stations_url = props.get("observationStations")
        hourly_url = props.get("forecastHourly")

        station_id = ""
        obs_props: dict[str, Any] | None = None
        if stations_url:
            stations_data = await fetch_nws_json(stations_url, self.user_agent)
            features = stations_data.get("features", []) if isinstance(stations_data, dict) else []
            if features:
                station_id = str(
                    features[0].get("properties", {}).get("stationIdentifier", "")
                ).strip()
                if station_id:
                    obs_data = await fetch_nws_json(
                        f"https://api.weather.gov/stations/{station_id}/observations/latest",
                        self.user_agent,
                    )
                    if isinstance(obs_data, dict):
                        obs_props = obs_data.get("properties")

        hourly_period: dict[str, Any] | None = None
        need_hourly = not isinstance(obs_props, dict)
        if not need_hourly and isinstance(obs_props, dict):
            has_wind = (
                isinstance(obs_props.get("windSpeed"), dict)
                and obs_props["windSpeed"].get("value") is not None
            )
            has_temp = (
                isinstance(obs_props.get("temperature"), dict)
                and obs_props["temperature"].get("value") is not None
            )
            need_hourly = (not has_wind) or (not wind_only and not has_temp)

        if need_hourly and hourly_url:
            hourly_data = await fetch_nws_json(hourly_url, self.user_agent)
            h_periods = (
                hourly_data.get("properties", {}).get("periods", [])
                if isinstance(hourly_data, dict)
                else []
            )
            if h_periods:
                hourly_period = h_periods[0]

        return format_current_conditions(
            zipcode, station_id, obs_props, hourly_period, wind_only=wind_only
        )

    async def broadcast_now(self) -> dict[str, Any]:
        """Broadcast the 3-day forecast to weatherChannel and DM subscribers."""
        if not self.cached_forecast_url:
            await self._resolve_default_location()

        forecast_text = await self.fetch_forecast_text()
        chunks = split_to_byte_chunks(forecast_text, 130)
        target_ch = self.hub.resolve_channel_target(self.weather_channel)
        for chunk in chunks:
            await self.hub.tx_queue.send_channel(
                target_ch,
                chunk,
                priority=PRIORITY_BROADCAST,
                module="weather_bot",
                min_spacing=3.0,
                wait=False,
            )

        subs = self.read_subscriptions()
        for recipient, sub in list(subs.items()):
            asyncio.create_task(self._send_subscriber_dm(recipient, sub))

        self.last_forecast_ts = int(time.time())
        self.hub.record_activity(
            module="weather_bot",
            event="forecast_broadcast",
            sender="weather_bot",
            channel=self.weather_channel,
            detail=forecast_text.replace("\n", " | "),
        )
        self.hub.notify_state_change()
        return {"ok": True, "message": f"Broadcasted forecast to {self.weather_channel}"}

    async def _send_subscriber_dm(self, recipient: str, sub: dict[str, Any]) -> None:
        try:
            text = await self.fetch_forecast_text(
                zipcode=sub.get("zipCode"),
                lat=sub.get("lat"),
                lon=sub.get("lon"),
                forecast_url=sub.get("forecastUrl"),
            )
            for chunk in split_to_byte_chunks(text, 130):
                await self.hub.tx_queue.send_dm(
                    recipient,
                    chunk,
                    priority=PRIORITY_BROADCAST,
                    module="weather_bot",
                    min_spacing=3.0,
                    wait=False,
                )
        except Exception as exc:
            logger.warning("Failed sending subscriber DM to %s: %s", recipient, exc)

    async def _alert_poll_loop(self) -> None:
        while self._running and self.enabled and self.nws_alerts_enabled:
            try:
                await self.check_alerts_now()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("[weather_bot] Alert poll error: %s", exc, exc_info=True)
            try:
                await asyncio.sleep(self.alert_poll_seconds)
            except asyncio.CancelledError:
                break

    async def check_alerts_now(self) -> dict[str, Any]:
        """Poll NWS active alerts for the configured coordinates and broadcast new/cleared alerts."""
        now_ms = int(time.time() * 1000)
        retention_ms = 24 * 3600 * 1000
        # Prune old cleared alerts (>24h)
        dirty_seen = False
        for fid, entry in list(self._seen_alerts.items()):
            if entry.get("cleared") and (now_ms - int(entry.get("timestamp", 0))) > retention_ms:
                del self._seen_alerts[fid]
                dirty_seen = True

        url = f"https://api.weather.gov/alerts/active?point={self.latitude:.4f},{self.longitude:.4f}"
        data = await fetch_nws_json(url, self.user_agent)
        self.last_alert_check_ts = int(time.time())
        if not data or not isinstance(data.get("features"), list):
            if dirty_seen:
                self._save_json_file(self._seen_alerts_path(), self._seen_alerts)
            return {"ok": False, "message": "NWS active alerts request failed"}

        ignore_sev = {s.lower() for s in self.ignore_severities}
        ignore_ev = [e.lower() for e in self.ignore_events if e]
        active_ids: set[str] = set()
        new_warnings: list[dict[str, Any]] = []

        for feature in data["features"]:
            props = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(props, dict):
                continue
            fid = str(props.get("identifier") or feature.get("id") or "").strip()
            if not fid:
                continue

            end_str = props.get("expires") or props.get("ends")
            if end_str:
                try:
                    if datetime.fromisoformat(str(end_str)).timestamp() < time.time():
                        continue
                except Exception:
                    pass

            severity = str(props.get("severity") or "Unknown").strip()
            event_name = str(props.get("event") or "Weather Alert").strip()
            if severity.lower() in ignore_sev:
                continue
            if ignore_ev and any(kw in event_name.lower() for kw in ignore_ev):
                continue

            active_ids.add(fid)
            if fid in self._seen_alerts:
                continue

            new_warnings.append(
                {
                    "id": fid,
                    "event": event_name,
                    "severity": severity,
                    "certainty": str(props.get("certainty") or ""),
                    "region": str(props.get("areaDesc") or self.location_name or "Local Area"),
                    "start": format_iso_short(props.get("onset") or props.get("effective")),
                    "end": format_iso_short(end_str),
                    "headline": str(props.get("headline") or ""),
                }
            )

        target_ch = self.hub.resolve_channel_target(self.alerts_channel)
        sent_count = 0

        for item in new_warnings[:MAX_ALERTS_PER_POLL]:
            msg_text = format_template(self.alert_template, item)
            shortened = shorten_to_bytes(msg_text, 135)
            await self.hub.tx_queue.send_channel(
                target_ch,
                shortened,
                priority=PRIORITY_ALERT,
                module="weather_bot",
                min_spacing=4.0,
                wait=False,
            )
            self._seen_alerts[item["id"]] = {
                "timestamp": now_ms,
                "event": item["event"],
                "severity": item["severity"],
                "region": item["region"],
                "end": item["end"],
                "cleared": False,
            }
            dirty_seen = True
            sent_count += 1
            self.hub.record_activity(
                module="weather_bot",
                event="nws_alert",
                sender="NWS",
                channel=self.alerts_channel,
                detail=shortened,
            )

        # Record any excess warnings beyond cap as seen so we don't spam later
        for item in new_warnings[MAX_ALERTS_PER_POLL:]:
            self._seen_alerts[item["id"]] = {
                "timestamp": now_ms,
                "event": item["event"],
                "severity": item["severity"],
                "region": item["region"],
                "end": item["end"],
                "cleared": False,
            }
            dirty_seen = True

        # Check for cleared alerts
        for fid, cached in list(self._seen_alerts.items()):
            if fid in active_ids or cached.get("cleared"):
                continue
            clear_text = format_template(
                self.clear_template,
                {
                    "event": cached.get("event", "Weather Alert"),
                    "region": cached.get("region", "Local Area"),
                },
            )
            shortened_clear = shorten_to_bytes(clear_text, 135)
            await self.hub.tx_queue.send_channel(
                target_ch,
                shortened_clear,
                priority=PRIORITY_ALERT,
                module="weather_bot",
                min_spacing=4.0,
                wait=False,
            )
            cached["cleared"] = True
            cached["timestamp"] = now_ms
            dirty_seen = True
            self.hub.record_activity(
                module="weather_bot",
                event="nws_clear",
                sender="NWS",
                channel=self.alerts_channel,
                detail=shortened_clear,
            )

        if dirty_seen:
            self._save_json_file(self._seen_alerts_path(), self._seen_alerts)
        self.hub.notify_state_change()
        return {
            "ok": True,
            "active_count": len(active_ids),
            "new_broadcasted": sent_count,
            "message": f"Checked NWS alerts ({len(active_ids)} active, {sent_count} new)",
        }

    # ------------------------------------------------------------------
    # Over-the-Air Message Handling
    # ------------------------------------------------------------------

    async def on_message(self, msg: dict[str, Any]) -> None:
        if not self.enabled or not self.daily_forecast_enabled:
            return
        sender = str(msg.get("sender", "unknown"))
        if self.hub.is_self(sender):
            return
        raw_text = str(msg.get("text", "")).strip()
        if not raw_text:
            return

        channel = msg.get("channel")
        is_dm = channel is None

        # Strip optional @[BotName] mention or any "<SenderName>: " prefix
        clean_text = re.sub(r"^@\[[^\]]+\]\s*", "", raw_text).strip()
        clean_text = re.sub(r"^[^:\[\]\r\n]{1,40}:\s*", "", clean_text).strip()
        clean_text = re.sub(r"^@\[[^\]]+\]\s*", "", clean_text).strip()
        lower = clean_text.lower()

        if is_dm:
            if lower in ("help", "menu", "wx"):
                help_msg = "WxBot: Send <ZIP> for forecast, !now/!wind [ZIP], 'subscribe <ZIP>', or 'unsub'."
                await self.hub.tx_queue.send_dm(
                    sender, help_msg, priority=PRIORITY_REPLY, module="weather_bot", wait=False
                )
                return

            if lower.startswith("subscribe") or lower.startswith("sub "):
                m = re.match(r"^(?:subscribe|sub)\s+(\d{5})(?:\s+.*)?$", clean_text, re.IGNORECASE)
                if not m:
                    await self.hub.tx_queue.send_dm(
                        sender,
                        "Usage: subscribe <5-digit ZIP>",
                        priority=PRIORITY_REPLY,
                        module="weather_bot",
                        wait=False,
                    )
                    return
                z = m.group(1)
                res = await self.add_subscriber_manual(sender, z)
                reply = (
                    f"Subscribed to daily forecasts for {z}!"
                    if res.get("ok")
                    else f"Error: {res.get('error', 'Failed')}"
                )
                await self.hub.tx_queue.send_dm(
                    sender, reply, priority=PRIORITY_REPLY, module="weather_bot", wait=False
                )
                self.hub.notify_state_change()
                return

            if lower in ("unsubscribe", "unsub"):
                res = self.remove_subscriber_manual(sender)
                reply = (
                    "Unsubscribed from daily forecasts."
                    if res.get("ok")
                    else "No active subscription found."
                )
                await self.hub.tx_queue.send_dm(
                    sender, reply, priority=PRIORITY_REPLY, module="weather_bot", wait=False
                )
                self.hub.notify_state_change()
                return

        # Live current conditions (!now [ZIP], !wind [ZIP])
        m_live = re.match(r"^[!/#]?(now|wind)(?:\s+(\d{5}))?$", clean_text, re.IGNORECASE)
        if m_live:
            if not is_dm:
                if not (
                    self.hub.matches_channel(channel, self.weather_channel)
                    or self.hub.matches_channel(channel, self.alerts_channel)
                ):
                    return
            if not self.hub.can_send_user(sender):
                return
            self.hub.record_user_send(sender)

            mode = m_live.group(1).lower()
            target_zip = m_live.group(2) or self.zip_code
            if target_zip == self.zip_code and self.latitude is not None and self.longitude is not None:
                loc = {"lat": self.latitude, "lon": self.longitude}
            else:
                loc = self._zip_cache.get(target_zip) or await resolve_us_zip(
                    target_zip, self.user_agent
                )
                if loc:
                    self._zip_cache[target_zip] = loc
                    self._save_json_file(self._cache_path(), self._zip_cache)

            if not loc:
                live_text = f"Could not resolve ZIP {target_zip}."
            else:
                live_text = await self.fetch_live_conditions(
                    zipcode=target_zip,
                    lat=float(loc["lat"]),
                    lon=float(loc["lon"]),
                    wind_only=(mode == "wind"),
                )

            chunks = split_to_byte_chunks(live_text, 130)
            for chunk in chunks:
                if is_dm:
                    await self.hub.tx_queue.send_dm(
                        sender,
                        chunk,
                        priority=PRIORITY_REPLY,
                        module="weather_bot",
                        min_spacing=2.5,
                        wait=False,
                    )
                else:
                    target_ch = self.hub.resolve_channel_target(
                        self.weather_channel, fallback=channel
                    )
                    await self.hub.tx_queue.send_channel(
                        target_ch,
                        chunk,
                        priority=PRIORITY_REPLY,
                        module="weather_bot",
                        min_spacing=2.5,
                        wait=False,
                    )
            self.hub.record_activity(
                module="weather_bot",
                event=f"wx_{mode}",
                sender=sender,
                channel="DM" if is_dm else self.weather_channel,
                detail=live_text[:200],
            )
            return

        # Interactive ZIP query (DM or weather channel)
        zipcode: str | None = None
        if re.match(r"^\d{5}$", clean_text):
            zipcode = clean_text
        else:
            m_wx = re.match(r"^[!/#]?(?:weather|wx)(?:\s+(\d{5}))?$", clean_text, re.IGNORECASE)
            if m_wx:
                zipcode = m_wx.group(1) or self.zip_code

        if not zipcode:
            return

        if not is_dm:
            if not (
                self.hub.matches_channel(channel, self.weather_channel)
                or self.hub.matches_channel(channel, self.alerts_channel)
            ):
                return

        if not self.hub.can_send_user(sender):
            return
        self.hub.record_user_send(sender)

        loc = self._zip_cache.get(zipcode) or await resolve_us_zip(zipcode, self.user_agent)
        if not loc:
            err_msg = f"Could not resolve ZIP {zipcode}."
            if is_dm:
                await self.hub.tx_queue.send_dm(sender, err_msg, module="weather_bot", wait=False)
            else:
                target_ch = self.hub.resolve_channel_target(self.weather_channel, fallback=channel)
                await self.hub.tx_queue.send_channel(
                    target_ch, err_msg, priority=PRIORITY_REPLY, module="weather_bot", wait=False
                )
            return

        self._zip_cache[zipcode] = loc
        self._save_json_file(self._cache_path(), self._zip_cache)
        forecast_text = await self.fetch_forecast_text(
            zipcode=zipcode, lat=loc["lat"], lon=loc["lon"]
        )
        chunks = split_to_byte_chunks(forecast_text, 130)
        for chunk in chunks:
            if is_dm:
                await self.hub.tx_queue.send_dm(
                    sender,
                    chunk,
                    priority=PRIORITY_REPLY,
                    module="weather_bot",
                    min_spacing=2.5,
                    wait=False,
                )
            else:
                target_ch = self.hub.resolve_channel_target(self.weather_channel, fallback=channel)
                await self.hub.tx_queue.send_channel(
                    target_ch,
                    chunk,
                    priority=PRIORITY_REPLY,
                    module="weather_bot",
                    min_spacing=2.5,
                    wait=False,
                )
        self.hub.record_activity(
            module="weather_bot",
            event="wx_query",
            sender=sender,
            channel="DM" if is_dm else self.weather_channel,
            detail=f"ZIP {zipcode} -> {forecast_text.splitlines()[0] if forecast_text else ''}",
        )

    def get_runtime_state(self) -> dict[str, Any]:
        subs = self.read_subscriptions()
        active_alerts = [
            {"id": fid, **info}
            for fid, info in self._seen_alerts.items()
            if not info.get("cleared")
        ]
        return {
            "enabled": self.enabled,
            "zipCode": self.zip_code,
            "location": self.location_name or f"{self.latitude:.4f}, {self.longitude:.4f}",
            "latitude": self.latitude,
            "longitude": self.longitude,
            "timezone": self.nws_timezone or self.hub.timezone,
            "weatherChannel": self.weather_channel,
            "alertsChannel": self.alerts_channel,
            "weatherAlarm": self.weather_alarm,
            "dailyForecastEnabled": self.daily_forecast_enabled,
            "forecastStyle": self.forecast_style,
            "forecastTemplate": self.forecast_template,
            "nws_alerts": self.nws_alerts_enabled,
            "alertPollSeconds": self.alert_poll_seconds,
            "active_alerts": active_alerts,
            "subscribers": list(subs.values()),
            "subscriber_count": len(subs),
            "last_forecast_ts": self.last_forecast_ts,
            "last_alert_check_ts": self.last_alert_check_ts,
        }

    def get_help_segment(self) -> str:
        if not self.enabled or not self.daily_forecast_enabled:
            return ""
        return f"<ZIP>({self.weather_channel})"

    def get_channel_help(self) -> str:
        if not self.enabled or not self.daily_forecast_enabled:
            return ""
        return "Wx Help: <ZIP> or wx <ZIP> (3-day), !now [ZIP], !wind [ZIP], DM: subscribe <ZIP>/unsub."
