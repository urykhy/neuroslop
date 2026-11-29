import email.utils
import json
import logging
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .names import key


LOG = logging.getLogger(__name__)


class Job:
    def __init__(self, run):
        self.run = run
        self.lock = threading.Lock()
        self.state = {'status': 'idle'}

    def update(self, **state):
        with self.lock:
            self.state.update(state)

    def get(self):
        with self.lock:
            return dict(self.state)

    def start(self):
        with self.lock:
            if self.state['status'] == 'running':
                return False
            self.state = {'status': 'running'}
        threading.Thread(target=self._work, daemon=True).start()
        return True

    def _work(self):
        try:
            self.run(self.update)
        except Exception:
            LOG.exception('Background job failed')
            self.update(status='failed', error='Background job failed; see the server log.')
        else:
            self.update(status='done')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Enrichment:
    def __init__(self, catalog, request=None, clock=time.monotonic, sleep=time.sleep):
        self.catalog = catalog
        self.request = request or build_opener(NoRedirect()).open
        self.clock, self.sleep = clock, sleep
        self.not_before = 0

    def get(self, url, params):
        request = Request(f'{url}?{urlencode(params)}', headers={
            'User-Agent': self.catalog.config.user_agent, 'Accept': 'application/json'})
        for attempt in range(2):
            delay = self.not_before - self.clock()
            if delay > 0:
                self.sleep(delay)
            self.not_before = self.clock() + 5
            try:
                with self.request(request, timeout=20) as response:
                    return json.loads(response.read(2_000_000))
            except HTTPError as exc:
                raw = exc.headers.get('Retry-After')
                seconds = 60 if exc.code == 429 else 0
                if raw:
                    try:
                        seconds = max(0, int(raw)) if raw.isdecimal() else max(0, email.utils.parsedate_to_datetime(raw).timestamp() - time.time())
                    except (ValueError, TypeError, OverflowError):
                        pass
                self.not_before = max(self.not_before, self.clock() + seconds)
                exc.close()
                if attempt or exc.code not in (429, 502, 503, 504) or self.not_before - self.clock() > 60:
                    raise
        raise RuntimeError('Unreachable')

    def tv(self, title, year):
        results = self.get('https://api.tvmaze.com/search/shows', {'q': title})
        candidates = [result['show'] for result in results if key(result['show']['name']) == key(title)]
        if year:
            candidates = [show for show in candidates if (show.get('premiered') or '')[:4] == str(year)]
        if len(candidates) != 1:
            return {}
        show = candidates[0]
        date = (show.get('premiered') or '')[:4]
        return {'year': int(date) if date.isdecimal() else None, 'genre': ', '.join(show.get('genres', [])) or None}

    def movie(self, title, year):
        # JSON string quoting for the SPARQL string literal; strip control characters first.
        literal = json.dumps(''.join(c for c in title if c.isprintable()), ensure_ascii=False)
        labels = ' '.join(f'{literal}@{lang}' for lang in ('mul', 'en', 'en-gb', 'ru', 'uk'))
        date_filter = f'FILTER(YEAR(?released) = {int(year)})' if year else ''
        query = f'''SELECT ?film (MAX(?primary) AS ?exact) (MIN(?released) AS ?date)
                          (GROUP_CONCAT(DISTINCT ?genreName; separator=", ") AS ?genres) WHERE {{
          VALUES ?name {{ {labels} }}
          {{ ?film rdfs:label ?name . BIND(1 AS ?primary) }}
          UNION {{ ?film skos:altLabel ?name . BIND(0 AS ?primary) }}
          ?film wdt:P31/wdt:P279* wd:Q11424 .
          OPTIONAL {{ ?film wdt:P577 ?released . }} {date_filter}
          OPTIONAL {{ ?film wdt:P136/rdfs:label ?genreName . FILTER(LANG(?genreName) = "en") }}
        }} GROUP BY ?film ORDER BY DESC(?exact) LIMIT 2'''
        results = self.get('https://query.wikidata.org/sparql', {'format': 'json', 'query': query})['results']['bindings']
        primary = [result for result in results if result.get('exact', {}).get('value') == '1']
        results = primary or results
        if len(results) != 1:
            return {}
        result = results[0]
        date = result.get('date', {}).get('value', '')[:4]
        return {'year': int(date) if date.isdecimal() else None, 'genre': result.get('genres', {}).get('value') or None}

    def run(self, report):
        targets = self.catalog.targets()
        errors = done = 0
        report(total=len(targets), processed=0, errors=0)
        for target in targets:
            is_series, _, source_year = json.loads(target['lookup_key'])
            try:
                cache_key = target['lookup_key']
                result = self.catalog.cached('metadata-v1', cache_key)
                if result is None:
                    if self.not_before - self.clock() > 60:
                        report(warning='Provider asked to retry later. Start enrichment again after the cooldown.')
                        break
                    lookup = self.tv if is_series else self.movie
                    result = lookup(target['series'] or target['title'], source_year)
                    self.catalog.cache('metadata-v1', cache_key, result)
                if result:
                    self.catalog.enrich(cache_key, result.get('year'), result.get('genre'))
            except (OSError, ValueError, KeyError, TypeError):
                LOG.warning('Metadata lookup failed', exc_info=True)
                errors += 1
            done += 1
            report(processed=done, errors=errors)
