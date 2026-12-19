// Decorative SVG built entirely from local geometry and colors. No API text or URLs are interpolated.
export function weatherArt(code, kind) {
  let marks = '';
  if (kind === 'fog') {
    marks = Array.from({ length: 10 }, (_, index) => {
      const y = 18 + index * 19;
      return `<path d="M -20 ${y + 3} C 50 ${y - 11} 102 ${y + 19} 163 ${y + 1} S 238 ${y - 5} 285 ${y + 2}" fill="none" stroke="#d5e8ed" stroke-width="${3 + index % 4 * 3}" opacity="${[.13, .18, .08][index % 3]}"/>`;
    }).join('');
    if (code === 48) marks += '<path d="M 204 39 v 16 m -8 -8 h 16 M 165 147 v 12 m -6 -6 h 12" stroke="#e8fafa" opacity=".48"/>';
  } else if (['snow', 'rain', 'storm'].includes(kind)) {
    const density = [55, 65, 75, 82, 86, 99].includes(code) ? 76 : [51, 61, 71, 80].includes(code) ? 25 : 47;
    const snow = kind === 'snow';
    const hail = [96, 99].includes(code);
    const freezing = [56, 57, 66, 67].includes(code);
    marks = Array.from({ length: density }, (_, index) => {
      const x = (index * 91 + index * index * 7) % 251;
      const y = (index * 71 + index * index * 31) % 217;
      const opacity = [0.16, 0.30, 0.45, 0.24][index % 4];
      if (snow || (hail && index % 3 === 0)) {
        const radius = [1, 1.65, 2.45][index % 3];
        return index % 8 === 0 && code !== 77
          ? `<path d="M ${x - 3} ${y} h 6 m -3 -3 v 6 M ${x - 2} ${y - 2} l 4 4 m -4 0 l 4 -4" stroke="#edf9ff" opacity="${opacity}"/>`
          : `<circle cx="${x}" cy="${y}" r="${code === 77 ? 1 : radius}" fill="#edf9ff" opacity="${opacity}"/>`;
      }
      const length = code < 60 ? 4 : 9 + index % 8;
      return `<path d="M ${x} ${y} l ${-length / 3} ${length}" fill="none" stroke="${freezing ? '#dff7ff' : '#badcf6'}" stroke-linecap="round" stroke-width="${freezing ? 1.7 : 1.15}" opacity="${opacity}"/>`;
    }).join('');
  } else if (kind === 'night') {
    marks = '<g fill="#f0e2fc" opacity=".37"><circle cx="105" cy="30" r="1.7"/><circle cx="152" cy="37" r="1"/><circle cx="214" cy="26" r="1.8"/><circle cx="230" cy="93" r="1.3"/><circle cx="121" cy="118" r="1.5"/><circle cx="194" cy="145" r="1.6"/><path d="M 181 28 l 1.5 4 4 1.5 -4 1.5 -1.5 4 -1.5 -4 -4 -1.5 4 -1.5 z"/></g>';
  } else {
    if (kind !== 'cloud') {
      marks += `<g fill="none" stroke="#f8dd9e">${[33, 54, 77].map((r, i) => `<circle cx="194" cy="61" r="${r}" opacity="${[.29, .17, .08][i]}"/>`).join('')}</g>`;
    }
    if (kind !== 'clear') {
      marks += `<g fill="#d5e8e4" opacity="${code === 3 ? .22 : .14}"><path d="M 14 150 Q 29 124 59 130 Q 77 103 110 107 Q 136 107 148 126 Q 171 105 193 111 Q 215 107 230 126 Q 244 115 268 130 V 170 H 14 Z"/><path d="M 45 189 Q 71 158 101 170 Q 127 143 163 154 Q 186 147 207 162 Q 239 142 267 170 V 220 H 45 Z"/></g>`;
    }
  }
  const bolt = kind === 'storm' ? '<path d="M 206 13 l -25 44 14 -3 -21 38 38 -50 -17 3 z" fill="#ffd69b" opacity=".23"/>' : '';
  return `<svg class="weather-art" viewBox="0 0 250 215" preserveAspectRatio="xMaxYMid slice" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">${bolt}<g class="weather-art-motion">${marks}</g></svg>`;
}

const skies = {
  clear: ['#223b35', '#48675e'], partly: ['#223b35', '#48675e'],
  cloud: ['#192f32', '#385b60'], fog: ['#233947', '#536d79'],
  rain: ['#1d2c49', '#3d5976'], storm: ['#232640', '#565475'], snow: ['#23384e', '#4a6781'],
};

export function widgetArt(code, kind, daylight = true) {
  const [sky, glow] = daylight ? (skies[kind] ?? skies.cloud) : ['#20233c', '#454669'];
  const marks = weatherArt(code, kind).replace(/^<svg[^>]*>|<\/svg>$/g, '');
  return `<svg class="widget-art" xmlns="http://www.w3.org/2000/svg" width="360" height="144" viewBox="0 0 360 144" preserveAspectRatio="none" aria-hidden="true" focusable="false"><defs><radialGradient id="widget-sky" cx="86%" cy="12%" r="85%"><stop stop-color="${glow}"/><stop offset="1" stop-color="${sky}"/></radialGradient></defs><rect width="360" height="144" fill="url(#widget-sky)"/><g opacity=".55" transform="translate(175 -14) scale(.8)">${marks}</g></svg>`;
}
