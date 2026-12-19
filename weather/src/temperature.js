export function displayTemperature(value, units) {
  if (!Number.isFinite(value)) return { text: '—', tone: 'neutral' };
  const rounded = Math.round(units === 'imperial' ? value * 1.8 + 32 : value);
  const tone = rounded > 0 ? 'warm' : rounded < 0 ? 'cold' : 'neutral';
  return { text: `${rounded}°`, tone };
}
