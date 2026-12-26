# Daybreak Weather

A personal Android weather app. The Android shell loads the bundled Svelte interface from local assets, so the app itself starts without an internet connection.

- **Forecast** opens the last place you viewed. Search Open-Meteo's city index or choose **Use my location** to request approximate location. The app does not track location in the background; choose the button again after moving.
- **Favorites** shows a quick comparison of saved places. Tap a row for the full forecast; Android Back returns to the favorites list. Drag a row’s handle to reorder it; the order saves on drop. Keyboard users can tab to the move buttons. Favorites are also available in **Find a place**, including offline. Use the refresh button or pull down from the top of the list to refresh favorites.
- The app checks all favorites and the current selection while open. Automatic downloads run at most once an hour per place; manual refresh remains available. After 30 minutes or local midnight, the app uses the saved estimate for the current hour rather than the old current reading. Failed downloads leave the last successful forecast intact. The app itself doesn’t schedule background refreshes or notifications.
- Open **Hourly forecast** for one continuous list from the current hour through tomorrow, with a divider at midnight. Each row shows temperature, feels-like temperature, wind, and precipitation. Offline, the last update appears below the weather card, and dates still follow the selected place’s time zone. New city searches and forecasts require internet access.
- Daily rows use the same layout, with the day’s low and high and feels-like range. No row needs to be expanded. Sunrise and sunset are shown separately in today’s overview.
- Default measurements are °C, m/s, and mm. Use **Settings** in the bottom bar to switch to imperial units. The change applies immediately and is saved. Precipitation timing is an hourly model estimate, not a severe-weather alert.
- Choose **English** or **Русский** in **Settings → Language**. The app localizes forecast labels, conditions, dates, and place names. It saves both available versions of the names and regions for your selected and favorite places. If a translation hasn’t been downloaded or the provider doesn’t have one, the app shows the name it has.
- The forecast tints displayed temperatures above zero red and below zero blue. It highlights weekends and common holidays for the forecast location, independent of interface language. For My location and older saved places, the app uses the forecast time zone when recognized. The US and UK (England and Wales) use common holiday dates without substitute days. Unsupported countries show weekends only.
- For [Russia](https://www.calend.ru/work/) and [Belarus](https://www.calend.ru/work/belorus/), daily and hourly forecasts mark days off in red and shortened days or working weekends in green. The 2026 and 2027 Calend.ru work calendars are bundled. While viewing a forecast online, the app refreshes that country's calendar weekly and at the start of a new year. Only the country determines the page requested, not city or coordinates. Failed updates retry after 24 hours; saved years remain available offline. Years without a schedule use fixed holidays and ordinary weekends.
- Weather artwork is bundled and works offline. Fog, snow, and rain move briefly when the current-conditions card appears, then settle. The artwork is always static with reduced motion enabled.

## Install on Android

Android builds use `.dev/android-user/debug.keystore` unless you explicitly set `DAYBREAK_DEBUG_KEYSTORE`. Keep a secure backup: updates require the same signing key. If the file is missing, the build stops rather than generating a different key. For a new installation only, you can create a debug key with:

```sh
mkdir -p .dev/android-user
keytool -genkeypair -keystore .dev/android-user/debug.keystore -storepass android -keypass android \
  -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 -dname 'CN=Android Debug,O=Android,C=US'
```

The build uses [Go Task](https://taskfile.dev/), a JDK (17 or later), Node.js (20.19+ or 22.12+), Android SDK platform 35, build tools 35.0.0, and FFmpeg with the `librsvg` decoder to render the bundled widget artwork. In this workspace it uses the tools under `.dev/`. Elsewhere, install `task`, run `task setup`, and set `ANDROID_HOME` to your SDK directory. Keep Android System WebView up to date.

```sh
.dev/task android  # Build and verify only
.dev/task install  # Build, verify, and install via ADB (keeps app data)
```

The output is a debug-signed APK for Android 8 (API 26) or later. You can also transfer the APK to your phone and open it there to install it. `npm run android` is an alias for the Taskfile build.

## Home screen widget

Open your Android launcher’s **Widgets** picker and add **Daybreak Weather** (4×2). Pick a location, a background (transparent, light shade at 10% opacity, or gray at 25%), and white or black text. Tap the widget’s settings icon to make changes later. Each widget keeps its own location and appearance.

Scenic’s **Location sketch** background adds a bundled line drawing over the weather artwork: the National Library in Minsk, the Kremlin’s Spasskaya Tower in Moscow, or St. Isaac’s Cathedral in St. Petersburg. The app’s weather card also shows the sketch for those cities. Unlisted locations keep the weather artwork, and Transparent always stays transparent.

Both styles put the date, clock, and next alarm on the left and weather on the right. **Scenic** borrows the forecast card’s artwork and pairs the temperature and condition with a larger icon, with wind and precipitation below a thin divider. Its background changes with conditions and works offline. Tap the weather to open the full forecast, or the clock to open Clock (the alarms screen when supported). Alarm times use the phone’s time zone; widget settings show the time Android reports and let you hide it. The widget checks while the phone is awake and downloads at most once every 24 hours per location. Android can delay those checks. **From cache** appears only after the saved forecast is more than 24 hours old. Daybreak does not send weather notifications or use exact or wake-up alarms.

## Development and tests

```sh
task setup
task test
task browser:setup  # once
task test:browser   # builds and starts its own temporary preview
task dev            # interactive development
```

Use `.dev/task build` to build just the frontend. The browser smoke test uses mocked weather responses and simulates offline mode; it is not an Android device test. `PLAYWRIGHT_MODULE` and `DAYBREAK_URL` can override its local defaults.

Weather data: [Open-Meteo](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). City data: [GeoNames](https://www.geonames.org/) via Open-Meteo geocoding.
