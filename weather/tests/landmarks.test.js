import assert from 'node:assert/strict';
import test from 'node:test';
import { landmarkArt, landmarkStrokes, placeLandmark } from '../src/landmarks.js';

test('city IDs resolve to landmark sketches regardless of localized name', () => {
  const expected = {
    'city:625144': 'National Library of Belarus',
    'city:524901': 'Spasskaya Tower, Moscow Kremlin',
    'city:498817': 'St. Isaac’s Cathedral',
  };
  for (const [id, name] of Object.entries(expected)) {
    const landmark = placeLandmark(id);
    assert.equal(landmark.name, name);
    assert.match(landmarkArt(landmark), /<path d="M/);
    const strokes = landmarkStrokes(landmark);
    assert.ok(strokes.some(stroke => stroke.width >= 1.65 && stroke.opacity === 1));
    assert.ok(strokes.some(stroke => stroke.width < 1.5 && stroke.opacity < 1));
    const widget = landmarkStrokes(landmark, 'widget');
    assert.ok(widget.length < strokes.length);
    assert.ok(widget.every(stroke => stroke.opacity >= .85));
    assert.ok(widget.some(stroke => !stroke.width));
    assert.match(landmarkArt(landmark, 'widget'), /fill="currentColor" fill-opacity="0\.9" stroke="none"/);
    assert.match(landmarkArt(landmark, 'widget'), /preserveAspectRatio="xMidYMid meet"/);
  }
});

test('Moscow uses finer outlines and extra architectural detail on the weather card', () => {
  const moscow = placeLandmark('city:524901');
  const card = landmarkStrokes(moscow);
  const widget = landmarkStrokes(moscow, 'widget');
  assert.ok(Math.max(...card.map(stroke => stroke.width ?? 0)) < Math.max(...widget.map(stroke => stroke.width ?? 0)));
  assert.ok(card.filter(stroke => stroke.opacity === .63).length >= 4);
  assert.ok(moscow.viewBox[3] > moscow.viewBox[2]);
});

test('unlisted cities and device locations do not get a landmark', () => {
  for (const id of ['city:1', 'geo:53.9,27.57', undefined]) assert.equal(placeLandmark(id), null);
});
