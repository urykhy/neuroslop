const currentFields = 'temperature_2m,apparent_temperature,is_day,precipitation,weather_code,wind_speed_10m';
const hourlyFields = `${currentFields},rain,showers,snowfall`;
const dailyFields = 'weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,apparent_temperature_min,wind_speed_10m_max,precipitation_sum,sunrise,sunset';

export const MAX_AGE = 30 * 60 * 1000;
export const AUTO_REFRESH_INTERVAL = 60 * 60 * 1000;
export const WIDGET_CACHE_NOTICE_AGE = 24 * AUTO_REFRESH_INTERVAL;
const HOUR = 3600;
const dateFormats = new Map();

async function getJSON(url, params, signal = new AbortController().signal) {
  const timeout = new AbortController();
  const timer = setTimeout(() => timeout.abort(), 12000);
  const abort = () => timeout.abort();
  if (signal.aborted) abort();
  signal.addEventListener('abort', abort, { once: true });
  try {
    const reply = await fetch(`${url}?${new URLSearchParams(params)}`, { signal: timeout.signal });
    if (!reply.ok) throw new Error(`Open-Meteo returned ${reply.status}`);
    return await reply.json();
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', abort);
  }
}

export async function searchPlaces(name, signal, language = 'en') {
  const data = await getJSON('https://geocoding-api.open-meteo.com/v1/search', {
    name, count: 10, language, format: 'json',
  }, signal);
  return (data.results ?? []).map(city => ({
    id: `city:${city.id}`, language, countryCode: city.country_code, ...cityLabel(city),
    lat: city.latitude, lon: city.longitude,
  }));
}

function cityLabel(city) {
  return { name: city.name, detail: [...new Set([city.admin1, city.country].filter(Boolean))].join(', ') };
}

export async function loadPlaceLabel(placeId, language) {
  const id = /^city:(\d+)$/.exec(placeId)?.[1];
  if (!id) throw new Error('Invalid city ID');
  const city = await getJSON('https://geocoding-api.open-meteo.com/v1/get', { id, language });
  if (String(city.id) !== id || !city.name) throw new Error('City label unavailable');
  return cityLabel(city);
}

export async function loadForecast(place) {
  const data = await getJSON('https://api.open-meteo.com/v1/forecast', {
    latitude: place.lat, longitude: place.lon, current: currentFields, hourly: hourlyFields,
    daily: dailyFields, timezone: 'auto', timeformat: 'unixtime', wind_speed_unit: 'ms', forecast_days: 11,
  });
  if (!Number.isFinite(data.current?.time) || !data.hourly?.time?.length || !data.daily?.time?.length || !data.timezone) {
    throw new Error('Forecast is incomplete');
  }
  return { data, savedAt: Date.now() };
}

export function dayKey(seconds, zone) {
  if (!dateFormats.has(zone)) {
    dateFormats.set(zone, new Intl.DateTimeFormat('en-CA', {
      timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
    }));
  }
  const parts = Object.fromEntries(dateFormats.get(zone).formatToParts(seconds * 1000).map(p => [p.type, p.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

export function shiftDay(key, days) {
  return new Date(Date.parse(`${key}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);
}

function rows(series) {
  return series.time.map((time, index) => Object.fromEntries(Object.entries(series).map(([field, values]) => [field, values[index]])));
}

export function isStale(record, now) {
  return !record || now - record.savedAt >= MAX_AGE ||
    dayKey(record.data.current.time, record.data.timezone) !== dayKey(now / 1000, record.data.timezone);
}

export function shouldAutoRefresh(record, attemptedAt, now) {
  return ![attemptedAt, record?.data?.daily?.time?.length ? record.savedAt : 0]
    .some(timestamp => timestamp > 0 && timestamp <= now && now - timestamp < AUTO_REFRESH_INTERVAL);
}

export function forecastView(record, now) {
  const { data } = record;
  const seconds = now / 1000;
  const zone = data.timezone;
  const todayKey = dayKey(seconds, zone);
  const tomorrowKey = shiftDay(todayKey, 1);
  const hourly = rows(data.hourly);
  const daily = (data.daily?.time?.length ? rows(data.daily) : []).map(row => ({
    ...row,
    // Open-Meteo encodes its daily dates as UTC seconds with this offset subtracted.
    key: new Date((row.time + (data.utc_offset_seconds ?? 0)) * 1000).toISOString().slice(0, 10),
  })).filter(row => row.key >= todayKey && row.key <= shiftDay(todayKey, 10));
  const today = daily.find(row => row.key === todayKey);
  const stale = isStale(record, now);
  const hour = hourly.find(row => row.time <= seconds && seconds < row.time + HOUR);
  const current = !stale ? data.current : hour && dayKey(hour.time, zone) === todayKey ? hour : null;
  let notice = null;
  if (current && !wetType(current)) {
    for (const row of hourly) {
      // Hourly precipitation is the total for the preceding hour, not the following one.
      const start = row.time - HOUR;
      if (row.time <= seconds || start >= seconds + 6 * HOUR) continue;
      const type = wetType(row);
      if (type) {
        notice = { type, time: Math.max(seconds, start), soon: start <= seconds };
        break;
      }
    }
  }
  return {
    zone, todayKey, tomorrowKey, daily, today, current, stale, notice,
    todayHours: hourly.filter(row => row.time + HOUR > seconds && dayKey(row.time, zone) === todayKey),
    tomorrowHours: hourly.filter(row => dayKey(row.time, zone) === tomorrowKey),
  };
}

export function wetType(row) {
  const code = row.weather_code;
  const snow = row.snowfall > 0 || [71, 73, 75, 77, 85, 86].includes(code);
  const rain = row.rain > 0 || row.showers > 0 || (row.precipitation > 0 && !snow) ||
    [51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82].includes(code);
  return snow && rain ? 'Rain and snow' : snow ? 'Snow' : rain ? 'Rain' : null;
}

const conditions = {
  0: ['Clear', 'clear'], 1: ['Mostly clear', 'partly'], 2: ['Partly cloudy', 'partly'], 3: ['Overcast', 'cloud'],
  45: ['Fog', 'fog'], 48: ['Icy fog', 'fog'],
  51: ['Light drizzle', 'rain'], 53: ['Drizzle', 'rain'], 55: ['Heavy drizzle', 'rain'],
  56: ['Freezing drizzle', 'rain'], 57: ['Heavy freezing drizzle', 'rain'],
  61: ['Light rain', 'rain'], 63: ['Rain', 'rain'], 65: ['Heavy rain', 'rain'],
  66: ['Freezing rain', 'rain'], 67: ['Heavy freezing rain', 'rain'],
  71: ['Light snow', 'snow'], 73: ['Snow', 'snow'], 75: ['Heavy snow', 'snow'], 77: ['Snow grains', 'snow'],
  80: ['Light showers', 'rain'], 81: ['Showers', 'rain'], 82: ['Heavy showers', 'rain'],
  85: ['Snow showers', 'snow'], 86: ['Heavy snow showers', 'snow'],
  95: ['Thunderstorm', 'storm'], 96: ['Thunderstorm with hail', 'storm'], 99: ['Heavy thunderstorm with hail', 'storm'],
};

export const weatherCodes = Object.keys(conditions).map(Number);

export function condition(code, daylight = 1) {
  const [label, kind] = conditions[code] ?? ['Unavailable', 'cloud'];
  return { label, kind: !daylight && ['clear', 'partly'].includes(kind) ? 'night' : kind };
}
