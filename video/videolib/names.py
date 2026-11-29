import re
import unicodedata
from pathlib import Path


PATTERNS = (
    (re.compile(r'(?<!\w)s(\d{1,3})[ ._-]*e(\d{1,4})(?!\d)(?:(?:[ .]*[-–][ .]*e?|e)(\d{1,4})(?!\w))?', re.I), 'season'),
    (re.compile(r'(?<!\w)(\d{1,3})x(\d{1,4})(?:[-–](\d{1,4}))?(?!\w)', re.I), 'season'),
    (re.compile(r'(?<!\w)e(\d{1,4})(?!\w)(?:[-–]e?(\d{1,4})(?!\w))?', re.I), 'absolute'),
    (re.compile(r'(?<!\d)(\d{1,3})[ ._-]*(?:серия|seria)\b', re.I), 'part'),
    (re.compile(r'(?<!\w)(episode|part|часть)[ ._-]*(\d{1,4}|[IVX]{1,8})(?!\w)', re.I), 'marker'),
    (re.compile(r'\s*[-–]\s*(\d{1,2})$', re.I), 'suffix'),
)
YEAR = re.compile(r'(?<!\w)((?:19|20)\d{2})(?!\w)')
RELEASE = re.compile(r'\b(?:\d{3,4}[pi]|x26[45]|[hx][ .]?26[45]|web[ .-]?dl|webrip|bluray|'
                     r'bdrip|bdremux|dvdrip|hdtv|xvid|hevc|ac3)\b', re.I)
ROMAN = re.compile(r'X{0,3}(?:IX|IV|V?I{0,3})')
ROMAN_VALUES = {'I': 1, 'V': 5, 'X': 10}
RING_FILMS = {'fellowship of the ring': (1, 'The Fellowship of the Ring'),
              'two towers': (2, 'The Two Towers'), 'return of the king': (3, 'The Return of the King')}


def words(value):
    return re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', value).casefold(), re.UNICODE)


def key(value):
    return ' '.join(words(value))


def trim_title(value):
    brackets = {'(': ')', ')': '(', '[': ']', ']': '['}
    value = value.strip(' -–')
    while value:
        first, last = value[0], value[-1]
        if first in brackets and value.count(first) > value.count(brackets[first]):
            value = value[1:].lstrip(' -–')
        elif last in brackets and value.count(last) > value.count(brackets[last]):
            value = value[:-1].rstrip(' -–')
        else:
            break
    return value


def clean(value):
    return trim_title(' '.join(re.sub(r'[._]+', ' ', value).split()))


def trim_year_suffix(title, year):
    # A year by itself is release metadata. Keep descriptive brackets intact
    # when they contain a year alongside a publisher or other title text.
    end = year.start()
    openings = []
    closing = {')': '(', ']': '['}
    for index, char in enumerate(title):
        if char in '([':
            openings.append((char, index))
        elif char in closing and openings and openings[-1][0] == closing[char]:
            _, start = openings.pop()
            if start < year.start() and year.end() <= index:
                rest = title[start + 1:year.start()] + title[year.end():index]
                if any(ch.isalnum() for ch in rest):
                    end = index + 1
    return trim_title(title[:end])


PART = re.compile(r'(?:part|pt|disc|disk|cd|часть)\s*[-–]?\s*(\d{1,4})', re.I)
LECTURE = re.compile(r'лекция\s*(\d{1,4})', re.I)
NUMBERED_STEM = re.compile(r'(?:(.+?)[ ._-]+)?([0-9]{1,3})')
DVD_SEGMENT = re.compile(r'vts_(\d{2})_(\d+)', re.I)
GENERIC = re.compile(r'(?:vts\s*\d+\s+\d+|video\s*ts|audio\s*ts|bdmv|stream|'
                     r'dvd(?:\s*video)?|(?:season|s|сезон)\s*\d+|\d+)', re.I)
RUSSIAN_LETTERS = str.maketrans('abcdefghijklmnopqrstuvwxyz', 'абцдефгхийклмнопкрстуввхыз')
RUSSIAN_SEQUENCES = {'shch': 'щ', 'sch': 'щ', 'zh': 'ж', 'kh': 'х', 'ts': 'ц', 'ch': 'ч', 'sh': 'ш',
                     'yo': 'ё', 'jo': 'ё', 'yu': 'ю', 'ju': 'ю', 'ya': 'я', 'ja': 'я', 'ye': 'е', 'je': 'е',
                     'eh': 'э'}
RUSSIAN_ENDINGS = {'yj': 'ый', 'yy': 'ый', 'yi': 'ый', 'ij': 'ый', 'iy': 'ий'}
RUSSIAN_PATTERN = re.compile('|'.join(RUSSIAN_SEQUENCES) + '|(?:' + '|'.join(RUSSIAN_ENDINGS) + r")\b|[a-z']", re.I | re.ASCII)
# Distinctive spellings across multiple words are stronger evidence than a
# single spelling (e.g. an English title containing a transliterated name).
RUSSIAN_HINT = re.compile(r'shch|(?:ij|yj|yy|ija|iya|nye|skaya|skaja|[bvgdzklmnprstf]j[aeou])$')


def looks_transliterated_russian(title):
    if any(ch.isalpha() and not ch.isascii() for ch in title):
        return False
    return sum(bool(RUSSIAN_HINT.search(word)) for word in set(words(title))) >= 2


def decode_russian(title):
    # Reverse transliteration is ambiguous even when the source is Russian.
    def replace(match):
        original = match[0]
        letters = original.lower()
        if letters == 'ij' and re.search(r'(?:[kgh]|ch|sh|shch|zh)$', match.string[:match.start()].lower()):
            return 'ий'
        decoded = RUSSIAN_SEQUENCES.get(letters) or RUSSIAN_ENDINGS.get(letters) or (
            'ь' if letters == "'" else letters.translate(RUSSIAN_LETTERS))
        return decoded.upper() if original[0].isupper() else decoded

    decoded = RUSSIAN_PATTERN.sub(replace, title)
    return decoded[:1].upper() + decoded[1:]


def looks_named(name):
    return (any(ch.isalpha() for ch in name) and not GENERIC.fullmatch(name)
            and not PART.fullmatch(name) and not re.fullmatch(r'dvd\s*\d+', name, re.I))


def marker_number(label, raw, tail):
    if raw.isdecimal():
        return int(raw) or None, 'numbered' if label.casefold() == 'episode' else 'installment'
    roman = raw.upper()
    after = tail.lstrip()
    # Do not read the pronoun in a title such as “The Part I Played” as a number.
    if not ROMAN.fullmatch(roman):
        return None, None
    if after and after[0] not in '.-_–([])' and not after[0].isdigit() and not RELEASE.match(after):
        return None, None
    values = [ROMAN_VALUES[ch] for ch in roman]
    return sum(-value if value < following else value for value, following in zip(values, values[1:] + [0])), 'installment'


def parse_stem(stem, *, allow_suffix=True):
    match_stem = stem.replace('_', ' ')
    season = episode = episode_end = kind = None
    prefix, tail = stem, ''
    episode_marker = False
    for pattern, candidate in PATTERNS:
        if candidate == 'suffix' and not allow_suffix:
            continue
        if match := pattern.search(match_stem):
            if candidate == 'marker':
                number, candidate = marker_number(match[1], match[2], match_stem[match.end():])
                if number is None or not looks_named(clean(stem[:match.start()])):
                    continue
                episode_marker = match[1].casefold() == 'episode'
            kind = candidate
            prefix, tail = stem[:match.start()], stem[match.end():]
            if kind == 'season':
                season, episode = int(match[1]), int(match[2])
                last = match[3]
                # Releases may prefix a season marker with a redundant absolute number/range.
                absolute = re.search(r'[ ._](\d{3,4})([-–]\d{2,4})?[ ._(]*$', prefix)
                if absolute and (absolute[2] or not YEAR.fullmatch(absolute[1])):
                    prefix = prefix[:absolute.start()]
            elif kind in ('numbered', 'installment'):
                episode, last = number, None
            else:
                episode = int(match[1])
                last = match[2] if kind == 'absolute' else None
            if last and episode < int(last) <= episode + 100:
                episode_end = int(last)
            break
    prefix = clean(prefix)
    prefix = trim_title(RELEASE.split(prefix, maxsplit=1)[0])
    year_match = next((m for m in YEAR.finditer(prefix) if m.start() > 0), None)
    if year_match:
        prefix = trim_year_suffix(prefix, year_match)
    elif kind in ('part', 'numbered', 'installment'):
        year_match = YEAR.search(tail.replace('_', ' '))
    year = int(year_match[1]) if year_match else None
    result = {'title': prefix, 'year': year, 'season': season, 'episode': episode,
              'episode_end': episode_end, 'kind': kind}
    if episode_marker and (subtitle := re.match(r'[ ._]*[-–][ ._]*(.+)', tail)):
        name = parse_stem(subtitle[1])['title']
        if looks_named(name):
            result.update(title=f'{prefix}: {name}', _series_title=prefix)
    return result


def split_cyrillic_title(title):
    def split(match):
        parts = re.split(r'(?<=[а-яё])(?=[А-ЯЁ])|(?<=[А-ЯЁ])(?=[А-ЯЁ][а-яё])', match[0])
        return ' '.join([parts[0], *(part if part.isupper() else part.lower() for part in parts[1:])])

    return re.sub(r'[А-Яа-яЁё]+', split, title)


def numbered_folder_episode(path, match):
    cyrillic = re.search(r'[А-Яа-яЁё]', path.parent.name)
    if not match[1] and not cyrillic:
        return None
    folder = parse_stem(path.parent.name)
    if not looks_named(folder['title']):
        return None
    folder_title = folder['title']
    if match[1]:
        # Match the full folder title, or a single transliterated name that
        # matches its final word (allowing the Russian genitive ending -а).
        title = clean(match[1])
        decoded = decode_russian(title) if cyrillic else title
        folder_words = words(split_cyrillic_title(folder_title))
        if ''.join(folder_words) not in (''.join(words(title)), ''.join(words(decoded))):
            if not cyrillic or not re.fullmatch(r'[a-zA-Z]{5,}', title) or len(folder_words) < 2:
                return None
            final_word = folder_words[-1]
            short_name = decoded.casefold()
            if short_name.startswith('е') and final_word.startswith('э'):
                short_name = 'э' + short_name[1:]
            if final_word not in (short_name, short_name + 'а'):
                return None
            title_cased = folder_title.endswith(final_word.capitalize())
            folder_title = split_cyrillic_title(folder_title)
            if title_cased and folder_title.endswith(final_word):
                folder_title = folder_title[:-len(final_word)] + final_word.capitalize()
    return {'title': folder_title, 'year': folder['year'], 'season': None,
            'episode': int(match[2]), 'episode_end': None, 'kind': 'folder-part'}


def numbered_sibling_candidate(path, match, roots):
    if not match[1] and path.parent in roots:
        return None
    base = parse_stem(match[1] or path.parent.name, allow_suffix=False)
    title = base['title']
    if base['kind'] or not looks_named(title) or key(title) in {'part', 'pt', 'episode', 'lecture', 'лекция', 'часть'}:
        return None
    normalized = decode_russian(title) if looks_transliterated_russian(title) else split_cyrillic_title(title)
    return normalized, base['year'], int(match[2])


def named_installment(title):
    # Subtitles give a stable order even when only part of the trilogy is present.
    match = re.fullmatch(r'(?:the )?lord of the rings (?:the )?(.+?)(?: ext(?:ended)?(?: (?:edition|cut))?)?', key(title))
    if match and match[1] in RING_FILMS:
        episode, subtitle = RING_FILMS[match[1]]
        series = 'The Lord of the Rings'
        return {'title': f'{series}: {subtitle}', '_series_title': series, 'episode': episode, 'kind': 'installment'}
    return {}


def dvd_segment(path):
    if path.suffix.lower() != '.vob' or key(path.parent.name).replace(' ', '') != 'videots':
        return None
    if path.stem.lower() == 'video_ts':
        return (-1, -1)
    if match := DVD_SEGMENT.fullmatch(path.stem):
        return int(match[1]), int(match[2])
    return None


def parse(filename, roots=(), overrides=None):
    path = Path(filename)
    dvd = dvd_segment(path)
    result = parse_stem(path.stem)
    stem = clean(path.stem)
    numbered = NUMBERED_STEM.fullmatch(path.stem)
    if numbered and not int(numbered[2]):
        numbered = None
    if result['kind'] in (None, 'suffix'):
        if (lecture := LECTURE.fullmatch(stem)) and (episode := int(lecture[1])) and looks_named(clean(path.parent.name)):
            folder = path.parent.name
            result.update(title=f'{folder}, Лекция {episode}', _series_title=folder, episode=episode, kind='folder-part')
        elif numbered:
            result = numbered_folder_episode(path, numbered) or result
    if result['kind'] is None:
        result.update(named_installment(result['title']))
    part = PART.fullmatch(stem)
    generic = result['kind'] != 'folder-part' and (
        part or not looks_named(stem) or not looks_named(result['title']))
    if generic:
        for parent in path.parents:
            if parent in roots or parent == Path(parent.anchor):
                break
            if not looks_named(clean(parent.name)):
                continue
            folder = parse_stem(parent.name, allow_suffix=dvd is None)
            if looks_named(folder['title']):
                result['title'] = folder['title']
                result['year'] = result['year'] or folder['year']
                if part:
                    result.update(episode=int(part[1]), kind='folder-part')
                if dvd is not None:
                    result.update(_dvd_folder=str(path.parent), _dvd_segment=dvd)
                break
        if not result['title'] or (part and result['kind'] != 'folder-part'):
            result['title'] = clean(path.stem) or path.stem
    title = result['title']
    overrides = overrides or {}
    override = next((overrides[k] for k in map(key, (path.name, path.stem, title)) if k in overrides), None)
    if override or looks_transliterated_russian(title):
        result['title'] = override or decode_russian(title)
        result['_renamed'] = True
    elif '_series_title' not in result:
        result['title'] = split_cyrillic_title(title)
    if numbered and not override and result['kind'] in (None, 'suffix'):
        if candidate := numbered_sibling_candidate(path, numbered, roots):
            result['_numbered_sibling'] = candidate
    return result


def number_dvd_segments(items):
    discs = {}
    for item in items:
        if '_dvd_folder' in item:
            discs.setdefault(item['_dvd_folder'], []).append(item)
    for disc in discs.values():
        positions = sorted({item['_dvd_segment'] for item in disc})
        if len(positions) < 2:
            continue
        episodes = {position: number for number, position in enumerate(positions, 1)}
        for item in disc:
            item.update(kind='dvd', episode=episodes[item['_dvd_segment']])


def group_numbered_siblings(items):
    groups = {}
    for item in items:
        if candidate := item.pop('_numbered_sibling', None):
            title, year, number = candidate
            group = (Path(item['path']).parent, key(title), year)
            groups.setdefault(group, []).append((item, title, year, number))
    for entries in groups.values():
        # Two starting numbers are stronger evidence than an arbitrary suffix.
        if not {1, 2}.issubset(number for _, _, _, number in entries):
            continue
        for item, title, year, number in entries:
            item.update(title=title, year=year, episode=number, kind='folder-part')


def group_catalog(items, aliases, orders=None):
    """Group explicit episodes and corroborated local sequences."""
    number_dvd_segments(items)
    group_numbered_siblings(items)
    aliases = {key(name): value for name, value in (aliases or {}).items()}
    for name, value in (aliases or {}).items():
        aliases.setdefault(key(split_cyrillic_title(name)), value)
    ordered = {filename: group for group, filenames in (orders or {}).items() for filename in filenames}
    prefixes = {}
    for item in items:
        if item['kind']:
            continue
        if match := re.fullmatch(r'(.+?)\s+[-–]\s+(.+)', item['title']):
            name = match[1].strip()
            group = str(Path(item['path']).parent), key(name)
            item['_prefix'] = group, name
            prefixes.setdefault(group, set()).add(key(match[2]))
    local_counts = {}
    for item in items:
        if item['kind']:
            group = (str(Path(item['path']).parent), key(item['title']), item['year'])
            item['_local'] = group
            local_counts.setdefault(group, set()).add((item['season'], item['episode']))
    known_years = {}
    for item in items:
        if item['kind'] and item['kind'] != 'installment' and item['year']:
            base = item.get('_series_title', item['title'])
            name = aliases.get(key(base), base)
            known_years.setdefault(key(name), set()).add(item['year'])
    group_names = {}
    for item in items:
        item['series'] = item['group_id'] = None
        local = item.pop('_local', None)
        explicit = item['kind'] not in (None, 'suffix')
        folder_part = item['kind'] == 'folder-part'
        prefix = item.pop('_prefix', None)
        local_name = prefix[1] if prefix and len(prefixes[prefix[0]]) > 1 else None
        forced = ordered.get(Path(item['path']).name)
        is_group = forced or local_name or explicit or local and len(local_counts[local]) > 1
        if not is_group:
            if item['kind'] == 'suffix':
                if not item.get('_renamed'):
                    item['title'] = split_cyrillic_title(clean(Path(item['path']).stem))
                item['kind'] = item['episode'] = None
            continue
        base = item.get('_series_title', item['title'])
        alias = aliases.get(key(base))
        name = forced or local_name or alias or base
        installment = item['kind'] == 'installment'
        years = known_years.get(key(name), set())
        year = None if forced or local_name or installment else item['year'] or (next(iter(years)) if len(years) == 1 else None)
        if forced:
            scope = 'yaml'
        elif installment:
            scope = 'collection'
        elif item['kind'] == 'dvd':
            scope = item['_dvd_folder']
        elif (explicit and not folder_part) or alias:
            scope = 'tv'
        else:
            scope = str(Path(item['path']).parent)
        group_id = f'{scope}|{key(name)}|{year or ""}'
        item['series'] = group_names.setdefault(group_id, name)
        item['group_id'] = group_id
        if alias and not forced and '_series_title' not in item:
            item['title'] = alias
    return items
