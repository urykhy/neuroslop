import { shiftDay } from './weather.js';
import { bundled } from './workCalendar.js';

const fixedHolidays = {
  US: { '01-01': 'New Year’s Day', '06-19': 'Juneteenth', '07-04': 'Independence Day', '11-11': 'Veterans Day', '12-25': 'Christmas Day' },
  GB: { '01-01': 'New Year’s Day', '12-25': 'Christmas Day', '12-26': 'Boxing Day' },
  BY: {
    '01-01': 'New Year’s Day', '01-02': 'New Year holidays', '01-07': 'Orthodox Christmas',
    '03-08': 'International Women’s Day', '05-01': 'Labor Day', '05-09': 'Victory Day',
    '07-03': 'Independence Day', '11-07': 'October Revolution Day', '12-25': 'Christmas Day',
  },
  RU: {
    '01-01': 'New Year’s Day', '01-02': 'New Year holidays', '01-03': 'New Year holidays',
    '01-04': 'New Year holidays', '01-05': 'New Year holidays', '01-06': 'New Year holidays',
    '01-07': 'Orthodox Christmas', '01-08': 'New Year holidays', '02-23': 'Defender of the Fatherland Day',
    '03-08': 'International Women’s Day', '05-01': 'Spring and Labour Day', '05-09': 'Victory Day',
    '06-12': 'Russia Day', '11-04': 'Unity Day',
  },
};

// GPS forecasts and places saved before country codes were stored have only a zone.
const regionByZone = new Map();
function registerZones(region, area, cities) {
  for (const city of cities.split(' ')) regionByZone.set(`${area}/${city}`, region);
}
registerZones('BY', 'Europe', 'Minsk');
registerZones('GB', 'Europe', 'London');
registerZones('RU', 'Europe', 'Kaliningrad Moscow Kirov Volgograd Astrakhan Saratov Ulyanovsk Samara');
registerZones('RU', 'Asia', 'Yekaterinburg Omsk Novosibirsk Barnaul Tomsk Novokuznetsk Krasnoyarsk Irkutsk Chita Yakutsk Khandyga Vladivostok Ust-Nera Magadan Sakhalin Srednekolymsk Kamchatka Anadyr');
registerZones('US', 'America', 'New_York Detroit Chicago Denver Phoenix Los_Angeles Anchorage Juneau Sitka Metlakatla Yakutat Nome Adak Boise Menominee');
registerZones('US', 'America/Indiana', 'Indianapolis Vincennes Winamac Marengo Petersburg Vevay Knox Tell_City');
registerZones('US', 'America/Kentucky', 'Louisville Monticello');
registerZones('US', 'America/North_Dakota', 'Center New_Salem Beulah');
registerZones('US', 'Pacific', 'Honolulu');

export function holidayRegion(countryCode, zone) {
  if (!countryCode) return regionByZone.get(zone);
  return Object.hasOwn(fixedHolidays, countryCode) ? countryCode : undefined;
}

// Gregorian Easter Sunday, as a date rather than a local instant.
function easterSunday(year) {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const l = (32 + 2 * (b % 4) + 2 * Math.floor(c / 4) - h - c % 4) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const n = h + l - 7 * m + 114;
  return `${year}-${String(Math.floor(n / 31)).padStart(2, '0')}-${String(n % 31 + 1).padStart(2, '0')}`;
}

export function calendarDay(key, region, years) {
  const date = new Date(`${key}T00:00:00Z`);
  const weekday = date.getUTCDay();
  const year = date.getUTCFullYear();
  const month = date.getUTCMonth() + 1;
  const day = date.getUTCDate();
  const weekend = weekday === 6 || weekday === 0;
  const week = Math.ceil(day / 7);
  const last = day + 7 > new Date(Date.UTC(year, month, 0)).getUTCDate();
  let holiday = fixedHolidays[region]?.[key.slice(5)];
  const schedule = years?.[year] ?? bundled[region]?.[year];
  if (schedule) {
    const md = key.slice(5);
    if (schedule.short.includes(md)) return { weekend: false, work: 'Shortened workday' };
    if (schedule.work.includes(md)) return { weekend: false, work: 'Working weekend' };
    if (schedule.off.includes(md)) {
      const radonitsa = region === 'BY' && (key === '2026-04-21' || key === '2027-05-11');
      holiday ??= radonitsa ? 'Radonitsa' : 'Day off';
    }
  }

  if (!holiday && region === 'US') {
    if (weekday === 1) {
      if (month === 1 && week === 3) holiday = 'Martin Luther King Jr. Day';
      if (month === 2 && week === 3) holiday = 'Presidents’ Day';
      if (month === 5 && last) holiday = 'Memorial Day';
      if (month === 9 && week === 1) holiday = 'Labor Day';
      if (month === 10 && week === 2) holiday = 'Columbus Day';
    }
    if (month === 11 && weekday === 4 && week === 4) holiday = 'Thanksgiving';
  }
  if (!holiday && region === 'GB') {
    if (month === 3 || month === 4) {
      const easter = easterSunday(year);
      if (key === shiftDay(easter, -2)) holiday = 'Good Friday';
      if (key === easter) holiday = 'Easter Sunday';
      if (key === shiftDay(easter, 1)) holiday = 'Easter Monday';
    }
    if (weekday === 1) {
      if (month === 5 && week === 1) holiday = 'Early May bank holiday';
      if (month === 5 && last) holiday = 'Spring bank holiday';
      if (month === 8 && last) holiday = 'Summer bank holiday';
    }
  }
  return { weekend, holiday };
}
