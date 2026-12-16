#!/usr/bin/env python3
"""Console weather agent: Open-Meteo -> Groq -> Gmail, at exact scheduled times."""
import getpass
import html
import json
import os
import smtplib
import ssl
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo
import requests

# ---------------- EDIT THESE ----------------
LATITUDE = 11.0168
LONGITUDE = 76.9616
LOCATION_NAME = "Coimbatore, Tamil Nadu, India"

# Time zone used for the schedule (IANA name)
LOCAL_TIMEZONE = "Asia/Kolkata"

# Daily trigger times, HH:MM or HH:MM:SS (24h, in LOCAL_TIMEZONE)
SCHEDULE = ["07:00", "17:00"]

PREPARE_SECONDS = 90        # fetch this early, send on the dot
LATE_LIMIT_SECONDS = 600    # skip a slot if later than this
MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
# --------------------------------------------

HERE = Path(__file__).resolve().parent
LOG_FILE = HERE / "weather_agent.log"

if (HERE / ".env").exists():
    for line in (HERE / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

TZ = ZoneInfo(LOCAL_TIMEZONE)
GROQ = "https://api.groq.com/openai/v1"


def _parse_receivers(raw):
    return [addr.strip() for addr in raw.split(",") if addr.strip()]


RUNTIME = {
    "gmail_address": os.environ.get("GMAIL_ADDRESS", "").strip(),
    "gmail_app_password": os.environ.get("GMAIL_APP_PASSWORD", "").strip(),
    "receivers": _parse_receivers(
        os.environ.get("RECEIVER_EMAILS") or os.environ.get("RECEIVER_EMAIL", "")
    ),
    "groq_api_key": os.environ.get("GROQ_API_KEY", "").strip(),
}


def log(msg):
    line = f"[{datetime.now(TZ):%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def retry(fn, tries=3):
    for i in range(tries):
        try:

            
            return fn()
        except Exception as e:
            if i == tries - 1:
                raise
            log(f"Retry {i + 1}: {e}")
            time.sleep(3 * (i + 1))


def ensure_gmail_creds(need_receivers=False):
    if not RUNTIME["gmail_address"]:
        RUNTIME["gmail_address"] = input("  Sender Gmail address: ").strip()
    if not RUNTIME["gmail_address"]:
        raise RuntimeError("Sender Gmail address is required.")

    if not RUNTIME["gmail_app_password"]:
        RUNTIME["gmail_app_password"] = getpass.getpass("  Gmail App Password (hidden): ").strip()
    if not RUNTIME["gmail_app_password"]:
        raise RuntimeError("Gmail App Password is required.")

    if need_receivers and not RUNTIME["receivers"]:
        raw = input("  Receiver e-mail(s), comma separated: ").strip()
        RUNTIME["receivers"] = _parse_receivers(raw)
    if need_receivers and not RUNTIME["receivers"]:
        raise RuntimeError("At least one receiver e-mail is required.")


def ensure_groq_key(prompt_if_missing=True):
    if not RUNTIME["groq_api_key"] and prompt_if_missing:
        RUNTIME["groq_api_key"] = getpass.getpass("  Groq API key (hidden): ").strip()
    if not RUNTIME["groq_api_key"]:
        raise RuntimeError("GROQ_API_KEY is not set.")
    return RUNTIME["groq_api_key"]


def place_name():
    if LOCATION_NAME.strip():
        return LOCATION_NAME.strip()
    try:
        r = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"lat": LATITUDE, "lon": LONGITUDE, "format": "json", "zoom": 16},
            headers={"User-Agent": "personal-weather-agent/1.0"},
            timeout=15,
        )
        r.raise_for_status()
        return r.json().get("display_name", f"{LATITUDE}, {LONGITUDE}")
    except Exception as e:
        log(f"Place lookup failed: {e}")
        return f"{LATITUDE}, {LONGITUDE}"


def fetch_weather():
    def call():
        r = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            timeout=20,
            params={
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
                "timezone": LOCAL_TIMEZONE,
                "forecast_hours": 12,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                           "precipitation,weather_code,wind_speed_10m",
                "hourly": "temperature_2m,precipitation_probability,precipitation,"
                          "wind_gusts_10m,uv_index,visibility,weather_code",
            },
        )
        r.raise_for_status()
        return r.json()

    return retry(call)


def summarise(w):
    c, h = w["current"], w["hourly"]
    peak = lambda key: max((x for x in h[key] if x is not None), default=0)
    vis = [x for x in h["visibility"] if x is not None]
    return {
        "Temperature": f"{c['temperature_2m']} °C (feels {c['apparent_temperature']} °C)",
        "Humidity": f"{c['relative_humidity_2m']} %",
        "Rain now": f"{c['precipitation']} mm",
        "Wind": f"{c['wind_speed_10m']} km/h",
        "Rain chance, next 12 h": f"{peak('precipitation_probability')} %",
        "Rain total, next 12 h": f"{sum(x or 0 for x in h['precipitation']):.1f} mm",
        "Strongest gust": f"{peak('wind_gusts_10m')} km/h",
        "Highest UV index": f"{peak('uv_index')}",
        "Lowest visibility": f"{min(vis) / 1000:.1f} km" if vis else "n/a",
    }


def base_advice(w):
    """Fixed safety rules, so the key decisions never depend on the model."""
    h = w["hourly"]
    chance = max((x or 0 for x in h["precipitation_probability"]), default=0)
    rain = sum(x or 0 for x in h["precipitation"])
    gust = max((x or 0 for x in h["wind_gusts_10m"]), default=0)
    storm = any((x or 0) >= 95 for x in h["weather_code"])
    wet = chance >= 50 or rain >= 1
    car = storm or rain >= 5 or gust >= 40
    return {
        "Umbrella": "Carry one" if wet else "Not needed",
        "Vehicle": "Car" if car else ("Bike with rain gear" if wet else "Bike is fine"),
        "Travel caution": "Thunderstorm likely, delay if possible" if storm else "No storm signal",
    }


def groq_chat(model, messages, **extra):
    key = ensure_groq_key(prompt_if_missing=False)
    body = {"model": model, "messages": messages, "max_completion_tokens": 1500, **extra}
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"
    r = requests.post(
        f"{GROQ}/chat/completions",
        json=body,
        timeout=40,
        headers={"Authorization": f"Bearer {key}"},
    )
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()["choices"][0]["message"]["content"]


def working_models(test_all=False, prompt_key=False):
    key = ensure_groq_key(prompt_if_missing=prompt_key)
    r = requests.get(
        f"{GROQ}/models",
        timeout=20,
        headers={"Authorization": f"Bearer {key}"},
    )
    r.raise_for_status()
    listed = {m["id"] for m in r.json()["data"]}
    good = []
    for model in MODELS:
        if model not in listed:
            log(f"  {model}: not available")
            continue
        try:
            groq_chat(model, [{"role": "user", "content": "Reply OK"}])
            log(f"  {model}: working")
            good.append(model)
            if not test_all:
                break
        except Exception as e:
            log(f"  {model}: failed ({e})")
    return good


def llm_tips(facts, advice):
    prompt = (
        "You are a travel assistant. Using only this data, reply as JSON with keys "
        '"summary" (one sentence) and "tips" (3 to 5 short strings). '
        "No emojis. Do not contradict the decisions.\n"
        + json.dumps({"weather": facts, "decisions": advice})
    )
    try:
        for model in working_models(prompt_key=False):
            out = json.loads(
                groq_chat(
                    model,
                    [{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                )
            )
            clean = lambda s: str(s).encode("cp1252", "ignore").decode("cp1252").strip()
            return clean(out["summary"]), [clean(t) for t in out["tips"]][:5], model
    except Exception as e:
        log(f"LLM unavailable ({e}); using rules only.")
    return "Weather report based on forecast data.", ["Check the sky before leaving."], "rules only"


def table(title, rows):
    cell = "padding:8px 12px;border:1px solid #d9dde1;font-size:14px;"
    body = "".join(
        f'<tr><td style="{cell}width:40%;background:#f6f7f8">{html.escape(k)}</td>'
        f'<td style="{cell}">{html.escape(v)}</td></tr>'
        for k, v in rows
    )
    return (
        f'<h3 style="font-size:15px;margin:20px 0 8px">{title}</h3>'
        f'<table style="border-collapse:collapse;width:100%">{body}</table>'
    )


def build_report():
    w = fetch_weather()
    facts, advice = summarise(w), base_advice(w)
    summary, tips, model = llm_tips(facts, advice)
    place = place_name()
    now = datetime.now(TZ)
    subject = f"Travel weather brief, {now:%d %b %Y %H:%M}"
    numbered = [(str(i), t) for i, t in enumerate(tips, 1)]
    page = (
        '<div style="font-family:Arial,sans-serif;color:#333;max-width:620px">'
        f'<h2 style="font-size:18px">{subject}</h2><p>{html.escape(summary)}</p>'
        + table(
            "Location",
            [
                ("Place", place),
                ("Coordinates", f"{LATITUDE}, {LONGITUDE}"),
                ("Observed at", w["current"]["time"].replace("T", " ")),
            ],
        )
        + table("Travel decision", list(advice.items()))
        + table("Weather", list(facts.items()))
        + table("Guidance", numbered)
        + f'<p style="font-size:12px;color:#777">Source: Open-Meteo. Place: OpenStreetMap. '
        f"Guidance: {html.escape(model)}.</p></div>"
    )
    text = "\n".join(
        [subject, summary, place, ""]
        + [f"{k}: {v}" for k, v in {**advice, **facts}.items()]
        + [""]
        + tips
    )
    return subject, text, page


def smtp_login():
    ensure_gmail_creds(need_receivers=False)
    s = smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30)
    s.login(RUNTIME["gmail_address"], RUNTIME["gmail_app_password"].replace(" ", ""))
    return s


def send(report):
    ensure_gmail_creds(need_receivers=True)
    subject, text, page = report
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = RUNTIME["gmail_address"]
    msg["To"] = ", ".join(RUNTIME["receivers"])
    msg.set_content(text)
    msg.add_alternative(page, subtype="html")
    with smtp_login() as s:
        s.send_message(msg)
    log(f"Mail sent to {msg['To']}")


def send_now():
    ensure_gmail_creds(need_receivers=True)
    send(build_report())


def preview_report():
    path = HERE / "preview.html"
    subject, text, page = build_report()
    path.write_text('<meta charset="utf-8">' + page, encoding="utf-8")
    print("\n" + text)
    log(f"Preview saved: {path}")


def _parse_time_str(raw):
    text = raw.strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.strftime(fmt)
        except ValueError:
            continue
    raise ValueError(f"Invalid time '{text}'. Expected HH:MM or HH:MM:SS.")


def next_run(after):
    slots = []
    for t in SCHEDULE:
        parts = [int(p) for p in t.split(":")]
        hh, mm = parts[0], parts[1]
        ss = parts[2] if len(parts) == 3 else 0
        slot = after.replace(hour=hh, minute=mm, second=ss, microsecond=0)
        slots.append(slot if slot > after else slot + timedelta(days=1))
    return min(slots)


def wait_until(target):
    """Re-reads the clock in short steps, so clock changes and laptop sleep are noticed."""
    while (left := (target - datetime.now(TZ)).total_seconds()) > 0:
        print(f"\r  Next action in {timedelta(seconds=int(left))}   ", end="", flush=True)
        time.sleep(min(left, 1 if left > 2 else 0.05))
    print()


def run_scheduler():
    ensure_gmail_creds(need_receivers=True)
    log(f"Scheduler started for {', '.join(SCHEDULE)} ({LOCAL_TIMEZONE}). Ctrl+C returns to menu.")
    last = datetime.now(TZ)
    while True:
        target = next_run(last)
        log(f"Next mail at {target:%d %b %H:%M:%S}")
        wait_until(target - timedelta(seconds=PREPARE_SECONDS))
        try:
            report = None
            if (datetime.now(TZ) - target).total_seconds() <= LATE_LIMIT_SECONDS:
                report = build_report()
            wait_until(target)
            if report and (datetime.now(TZ) - target).total_seconds() <= LATE_LIMIT_SECONDS:
                retry(lambda: send(report))
            else:
                log("Slot missed (computer asleep or too slow), skipped")
        except Exception as e:
            log(f"Run failed: {e}")
        last = target


def check_groq_models():
    log("Testing Groq models...")
    good = working_models(test_all=True, prompt_key=True)
    if not good:
        log("No working model. Update MODELS or check GROQ_API_KEY.")
    else:
        log(f"Working model(s): {', '.join(good)}")


def test_gmail_login():
    with smtp_login():
        pass
    log(f"Gmail login OK ({RUNTIME['gmail_address']})")


def edit_schedule_times():
    raw = input("  Schedule times, comma separated (HH:MM or HH:MM:SS): ").strip()
    if not raw:
        print("  Schedule unchanged.")
        return
    SCHEDULE[:] = [_parse_time_str(t) for t in raw.split(",") if t.strip()]
    log(f"Schedule updated: {', '.join(SCHEDULE)}")


def edit_receivers():
    raw = input("  Receiver e-mail(s), comma separated: ").strip()
    if not raw:
        print("  Receivers unchanged.")
        return
    RUNTIME["receivers"] = _parse_receivers(raw)
    log(f"Receivers updated: {', '.join(RUNTIME['receivers'])}")


def show_settings():
    print("\n  Current settings:")
    print(f"    Location       : {LOCATION_NAME} ({LATITUDE}, {LONGITUDE})")
    print(f"    Timezone       : {LOCAL_TIMEZONE}")
    print(f"    Schedule       : {', '.join(SCHEDULE)}")
    print(f"    Prepare / Late : {PREPARE_SECONDS}s / {LATE_LIMIT_SECONDS}s")
    print(f"    Groq models    : {', '.join(MODELS)}")
    print(f"    Groq API key   : {'set' if RUNTIME['groq_api_key'] else 'not set'}")
    print(f"    Sender Gmail   : {RUNTIME['gmail_address'] or 'not set'}")
    print(f"    Gmail password : {'set' if RUNTIME['gmail_app_password'] else 'not set'}")
    print(f"    Receivers      : {', '.join(RUNTIME['receivers']) or 'not set'}")
    print(f"    Log file       : {LOG_FILE}")


def main():
    print(f"  Log file      : {LOG_FILE}")
    actions = {
        "1": ("Send weather report now", send_now),
        "2": ("Preview report (no e-mail)", preview_report),
        "3": ("Start scheduler", run_scheduler),
        "4": ("Check Groq models", check_groq_models),
        "5": ("Test Gmail login", test_gmail_login),
        "6": ("Edit schedule times", edit_schedule_times),
        "7": ("Edit receivers", edit_receivers),
        "8": ("Show settings", show_settings),
    }
    while True:
        print()
        for key, (label, _) in actions.items():
            print(f"  {key}  {label}")
        print("  0  Exit")
        print()
        try:
            choice = input("  Select option: ").strip()
            if choice == "0":
                break
            if choice in actions:
                actions[choice][1]()
            else:
                print("  Invalid option.")
        except KeyboardInterrupt:
            print("\n  Stopped.")
        except EOFError:
            break
        except Exception as e:
            log(f"Error: {e}")


if __name__ == "__main__":
    main()
