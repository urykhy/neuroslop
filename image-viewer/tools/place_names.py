"""Rebuild the bundled labels from local GeoNames and Natural Earth downloads.

Usage: python3 tools/place_names.py cities1000.zip alternateNamesV2.zip ne_10m_admin_0_countries.geojson
See README.md for data sources and attribution. Not needed to run the viewer.
"""

import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def build(cities, alternates, countries):
    primary = {}
    with ZipFile(cities) as source:
        for line in source.open('cities1000.txt'):
            fields = line.split(b'\t', 9)
            if fields[6] == b'P' and fields[7] not in (b'PPLX', b'PPLH', b'PPLQ'):
                primary[fields[0]] = fields[1]

    labels = {b'en': {}, b'ru': {}}
    with ZipFile(alternates) as source:
        for line in source.open('alternateNamesV2.txt'):
            _, key, lang, rest = line.split(b'\t', 3)
            if lang not in labels or key not in primary:
                continue
            name, preferred, short, colloquial, historic, *_ = rest.split(b'\t')
            if historic or colloquial or (short and not preferred) or not name:
                continue
            if preferred or key not in labels[lang]:
                labels[lang][key] = name
    for feature in json.loads(Path(countries).read_bytes())['features']:
        props = feature['properties']
        code = props['ISO_A2_EH']
        if code == '-99':
            code = props['ADM0_A3']
        if props.get('NAME_RU'):
            # Natural Earth lists the main country before dependent territories
            # that share its ISO code (e.g. France and Clipperton Island).
            labels[b'ru'].setdefault(code.encode(), props['NAME_RU'].encode())

    with ZipFile(Path(__file__).resolve().parents[1] / 'place-names.zip', 'w') as archive:
        for lang, names in labels.items():
            rows = [key + b'\t' + name for key, name in sorted(names.items())
                    if lang != b'en' or name != primary[key]]
            archive.writestr(ZipInfo(lang.decode()), b'\n'.join(rows), ZIP_DEFLATED, compresslevel=9)


if __name__ == '__main__':
    build(*sys.argv[1:])
