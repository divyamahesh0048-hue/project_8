# Weather Travel Assistant

A Python command-line app that fetches the latest weather forecast for Coimbatore and creates a practical travel brief. It can show a report preview, email the report, or send it automatically at scheduled times.

The report includes current conditions, a 12-hour forecast summary, and simple guidance about carrying an umbrella, choosing a vehicle, and travel cautions. It can use Groq to write a short summary and tips; if the AI service is unavailable, it falls back to a basic rules-based message.

## Features

- Gets current and hourly forecast data from [Open-Meteo](https://open-meteo.com/).
- Summarizes temperature, humidity, rain, wind, UV index, and visibility.
- Creates travel suggestions from forecast conditions.
- Generates optional AI-written tips through Groq.
- Prints a report preview and saves an HTML copy as `preview.html`.
- Sends the report as a formatted email through Gmail.
- Runs on a daily schedule (default: 07:00 and 17:00, Asia/Kolkata).
- Retries temporary network errors and writes activity to `weather_agent.log`.

## Requirements

- Python 3.9 or newer
- A Gmail account with 2-Step Verification and a Gmail App Password (for email features)
- A Groq API key (optional; without it, the app uses rules-based guidance)
- Internet connection

## Setup

1. Clone this repository and open a terminal in the project folder.
2. Install the dependency:

   ```bash
   python -m pip install requests
   ```

3. Create a `.env` file in the project folder. Add the settings you need:

   ```env
   GMAIL_ADDRESS=your-gmail@gmail.com
   GMAIL_APP_PASSWORD=your-gmail-app-password
   RECEIVER_EMAILS=recipient@example.com
   GROQ_API_KEY=your-groq-api-key
   ```

   `RECEIVER_EMAILS` accepts multiple comma-separated addresses. The app also accepts `RECEIVER_EMAIL` for one recipient. If credentials are omitted, the app prompts for them when needed. Groq is optional.

4. Start the app:

   ```bash
   python day8.py
   ```

Keep `.env` private. Do not commit API keys, Gmail App Passwords, or other credentials to GitHub.

## Menu

```text
1  Send weather report now
2  Preview report (no e-mail)
3  Start scheduler
4  Check Groq models
5  Test Gmail login
6  Edit schedule times
7  Edit receivers
8  Show settings
0  Exit
```

Choose **2** to print a report and save its HTML version without sending an email. Choose **3** to keep the scheduler running. The computer must remain awake and the program must stay open for scheduled emails to be sent.

## Example report output

The values below are an example from a saved preview; weather values change with each forecast.

```text
Travel weather brief, 16 Dec 2026 15:42
Weather report based on forecast data.
Coimbatore, Tamil Nadu, India

Umbrella: Not needed
Vehicle: Bike is fine
Travel caution: No storm signal
Temperature: 30.3 °C (feels 31.0 °C)
Humidity: 44 %
Rain now: 0.0 mm
Wind: 11.4 km/h
Rain chance, next 12 h: 0 %
Rain total, next 12 h: 0.0 mm
Strongest gust: 31.3 km/h
Highest UV index: 4.2
Lowest visibility: 11.8 km

Check the sky before leaving.
```

The same report is also formatted as an HTML email and saved to `preview.html` when preview mode is selected.

## Configuration

Edit the configuration section near the top of `day8.py` to change the latitude, longitude, location name, timezone, scheduled send times, or Groq model preferences. Schedule values use 24-hour time, such as `07:00` or `17:30`.

## Data sources

- Weather forecast: [Open-Meteo](https://open-meteo.com/)
- Place lookup (used when no location name is configured): [OpenStreetMap Nominatim](https://nominatim.openstreetmap.org/)
- Optional generated summary and tips: [Groq API](https://console.groq.com/)
