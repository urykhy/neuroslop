export const beforeMidnight = Date.parse('2026-12-19T12:55:00Z');
export const afterMidnight = Date.parse('2026-12-19T13:05:00Z');

export function fixture() {
  const first = Date.parse('2026-12-18T13:00:00Z') / 1000;
  const dailyTimes = Array.from({ length: 11 }, (_, index) => first + index * 86400);
  const hourlyTimes = Array.from({ length: 24 * 11 }, (_, index) => first + index * 3600);
  const daily = {
    time: dailyTimes, weather_code: dailyTimes.map(() => 2),
    temperature_2m_min: dailyTimes.map((_, index) => 12 + index), temperature_2m_max: dailyTimes.map(() => 27),
    apparent_temperature_min: dailyTimes.map(() => 11), apparent_temperature_max: dailyTimes.map(() => 25),
    wind_speed_10m_max: dailyTimes.map(() => 6), precipitation_sum: dailyTimes.map(() => 0),
    sunrise: dailyTimes.map(time => time + 5.5 * 3600), sunset: dailyTimes.map(time => time + 20 * 3600),
  };
  const hourly = {
    time: hourlyTimes, temperature_2m: hourlyTimes.map((_, index) => index < 24 ? 22 : 17),
    is_day: hourlyTimes.map((_, index) => index % 24 >= 6 && index % 24 < 20 ? 1 : 0),
    apparent_temperature: hourlyTimes.map(() => 18), weather_code: hourlyTimes.map(() => 2),
    rain: hourlyTimes.map(() => 0), showers: hourlyTimes.map(() => 0), snowfall: hourlyTimes.map(() => 0),
    wind_speed_10m: hourlyTimes.map(() => 3), precipitation: hourlyTimes.map(() => 0),
  };
  const current = { time: beforeMidnight / 1000, temperature_2m: 22, apparent_temperature: 21,
    is_day: 0, weather_code: 0, wind_speed_10m: 4, precipitation: 0 };
  return { savedAt: beforeMidnight, data: { timezone: 'Australia/Sydney', utc_offset_seconds: 39600, daily, hourly, current } };
}
