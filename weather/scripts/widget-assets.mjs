import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { condition, weatherCodes } from '../src/weather.js';
import { translator } from '../src/i18n.js';
import { widgetArt } from '../src/weather-art.js';
import { landmarks, landmarkStrokes } from '../src/landmarks.js';

const ru = translator('ru');
const dir = `${process.argv[2]}/drawable-nodpi`;
mkdirSync(dir, { recursive: true });
const vectors = `${process.argv[2]}/drawable`;
mkdirSync(vectors, { recursive: true });
for (const [id, landmark] of Object.entries(landmarks)) {
  const [x, y, width, height] = landmark.viewBox;
  const strokes = landmarkStrokes(landmark, 'widget').map(({ path, width, opacity }) =>
    width ? `<path android:pathData="${path}" android:strokeColor="#FFFFFFFF" android:strokeWidth="${width}" android:strokeAlpha="${opacity}" android:strokeLineCap="round" android:strokeLineJoin="round"/>`
      : `<path android:pathData="${path}" android:fillColor="#FFFFFFFF" android:fillAlpha="${opacity}"/>`).join('');
  writeFileSync(`${vectors}/widget_landmark_${id}.xml`, `<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="${width}dp" android:height="${height}dp" android:viewportWidth="${width}" android:viewportHeight="${height}"><group android:translateX="${-x}" android:translateY="${-y}">${strokes}</group></vector>`);
}
const scratch = mkdtempSync(join(tmpdir(), 'daybreak-art-'));
const svg = join(scratch, 'art.svg');
function render(file, code, kind, daylight) {
  writeFileSync(svg, widgetArt(code, kind, daylight));
  execFileSync('ffmpeg', ['-y', '-hide_banner', '-loglevel', 'error', '-c:v', 'librsvg', '-i', svg,
    '-frames:v', '1', '-pix_fmt', 'rgb24', '-update', '1', `${dir}/widget_art_${file}.png`]);
}
try {
  render('default', null, 'cloud', true);
  const catalog = Object.fromEntries(weatherCodes.map(code => {
    const day = condition(code);
    const night = condition(code, 0);
    render(`${code}_day`, code, day.kind, true);
    render(`${code}_night`, code, night.kind, false);
    return [code, { day: day.kind, night: night.kind, en: day.label, ru: ru(day.label) }];
  }));
  writeFileSync('dist/widget-conditions.json', JSON.stringify(catalog));
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
