import hashlib
import io
import json
import socket
from email.message import Message
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/src/main/python'))
import tube
import ipv4_dns
import player_cache

ARCHIVE = Path('app/build/runtime/assets/yt_dlp.zip')
if ARCHIVE.exists():
    sys.path.insert(0, str(ARCHIVE.resolve()))


def stream(height, width, **extras):
    return {'url': 'https://test.googlevideo.com/videoplayback', 'protocol': 'https',
            'height': height, 'width': width, 'vcodec': 'avc1.42001E', 'acodec': 'mp4a.40.2', **extras}


class Links(TestCase):
    def test_extracts_shared_youtube_video(self):
        self.assertEqual(tube.youtube_id('Check this out https://youtu.be/JMI_jWFLET0?si=123'), 'JMI_jWFLET0')

    def test_does_not_interpret_foreign_links_as_video_ids(self):
        for link in ('https://youtube.com.test/watch?v=JMI_jWFLET0',
                     'https://username@youtube.com/watch?v=JMI_jWFLET0',
                     'https://www.youtube.com/playlist?list=JMI_jWFLET0'):
            with self.subTest(link=link):
                self.assertIsNone(tube.youtube_id(link))


class VideoCards(TestCase):
    def test_normalizes_russian_relative_upload_ages(self):
        for label, expected in [('6 л. назад', '6 years ago'), ('2 мес. назад', '2 months ago'),
                                ('1 г. назад', '1 year ago'), ('3 дня назад', '3 days ago'),
                                ('Трансляция состоялась 5\u00a0ч. назад', '5 hours ago'),
                                ('12 тыс. просмотров', '12 тыс. просмотров'), ('Live', 'Live')]:
            with self.subTest(label=label):
                self.assertEqual(tube.normalize_age(label), expected)

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_bundled_russian_search_parser_returns_a_timestamp(self):
        with tube.downloader(language='ru', approximate_dates=True, extract_flat=True) as tool:
            for key in ('YoutubeSearch', 'YoutubeTab'):
                self.assertIsInstance(tool.get_info_extractor(key)._parse_time_text('2 мес. назад'), int)

    def test_flat_search_requests_estimated_upload_dates_and_marks_them(self):
        with patch.object(tube, 'downloader') as opener:
            tool = opener.return_value.__enter__.return_value
            tool.extract_info.return_value = {'entries': [{'id': 'JMI_jWFLET0', 'timestamp': 1718668800}]}
            video, = tube.search('nature', '', 'ru')
            self.assertTrue(opener.call_args.kwargs['approximate_dates'])
            self.assertTrue(opener.call_args.kwargs['extract_flat'])
            self.assertEqual(video['published'], 1718668800)
            self.assertTrue(video['publishedEstimated'])

    def test_detects_labeled_shorts_not_merely_short_videos(self):
        entry = {'id': 'JMI_jWFLET0', 'duration': 35}
        self.assertTrue(tube.card({**entry, 'url': 'https://www.youtube.com/shorts/JMI_jWFLET0'})['isShort'])
        self.assertFalse(tube.card({**entry, 'url': 'https://www.youtube.com/watch?v=JMI_jWFLET0'})['isShort'])
        self.assertFalse(tube.card({**entry, 'url': 'https://example.com/shorts/JMI_jWFLET0'})['isShort'])

    def test_keeps_duration_and_normalizes_upload_date(self):
        card = tube.card({'id': 'JMI_jWFLET0', 'duration': 3723, 'upload_date': '20240618'})
        self.assertEqual(card['duration'], 3723)
        self.assertEqual(card['published'], 1718668800)

    def test_leaves_unknown_date_and_duration_unset(self):
        card = tube.card({'id': 'JMI_jWFLET0', 'upload_date': '20240230'})
        self.assertEqual(card['published'], 0)
        self.assertEqual(card['duration'], 0)


class LatestFeed(TestCase):
    channel = 'UCQtW2oz8ec8pHjjxawujNjg'
    rss = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
        <entry><yt:videoId>JMI_jWFLET0</yt:videoId><title>Island</title></entry>
        <entry><yt:videoId>AAAAAAAAAAA</yt:videoId><title>Coast</title></entry></feed>'''

    def test_latest_joins_upload_durations_by_id_without_resolving_each_video(self):
        with patch.object(tube, 'get', return_value=self.rss), patch.object(tube, 'downloader') as opener:
            tool = opener.return_value.__enter__.return_value
            tool.extract_info.return_value = {'entries': [{'id': 'AAAAAAAAAAA', 'duration': 3723},
                                                        {'id': 'JMI_jWFLET0', 'duration': 108}]}
            cards = json.loads(tube.dispatch('feed', json.dumps({'channelId': self.channel}), ''))
            self.assertEqual([v['duration'] for v in cards], [108, 3723])
            self.assertTrue(opener.call_args.kwargs['extract_flat'])
            tool.extract_info.assert_called_once_with('https://www.youtube.com/playlist?list=UU' + self.channel[2:], download=False)

    def test_fully_cached_feed_skips_playlist_and_failed_lookup_keeps_rss(self):
        with patch.object(tube, 'get', return_value=self.rss), patch.object(tube, 'downloader', side_effect=TimeoutError) as opener:
            tube.feed(self.channel, known_durations=['JMI_jWFLET0', 'AAAAAAAAAAA'])
            opener.assert_not_called()
            self.assertEqual([v['title'] for v in tube.feed(self.channel)], ['Island', 'Coast'])
            opener.assert_called_once()


class Discovery(TestCase):
    @skipUnless(ARCHIVE.exists(), 'requires the prepared yt-dlp archive')
    def test_bundled_runtime_follows_both_feed_redirects_without_resolving_videos(self):
        from yt_dlp import YoutubeDL
        from yt_dlp.extractor.youtube import YoutubeTabIE

        channel = 'UCQtW2oz8ec8pHjjxawujNjg'
        byline = {'text': 'Sample', 'navigationEndpoint': {'browseEndpoint': {'browseId': channel}}}
        video = {'videoId': 'JMI_jWFLET0', 'title': {'simpleText': 'Episode'}, 'shortBylineText': {'runs': [byline]}}
        entry = {'richItemRenderer': {'content': {'videoRenderer': video}}}
        tab = {'tabRenderer': {'selected': True, 'content': {'richGridRenderer': {'contents': [entry]}}}}
        data = {'responseContext': {'mainAppWebResponseContext': {'loggedOut': False}},
                'contents': {'twoColumnBrowseResultsRenderer': {'tabs': [tab]}}}
        cookies = 'SAPISID=mock; LOGIN_INFO=mock'
        with patch.object(YoutubeDL, 'urlopen', side_effect=AssertionError('unexpected network request')) as network, \
                patch.object(YoutubeTabIE, '_extract_webpage', return_value=('', data)) as page:
            home = tube.discover(cookies, 'ru')
            subscriptions = tube.subscriptions(cookies, 'ru')
        network.assert_not_called()
        self.assertEqual([call.args[0] for call in page.call_args_list], [
            'https://www.youtube.com/feed/recommended', 'https://www.youtube.com/feed/subscriptions'])
        self.assertEqual((home['source'], home['login'], home['homeResult']), ('recommended', 'signed_in', 'ok'))
        self.assertEqual([v['id'] for v in home['videos']], ['JMI_jWFLET0'])
        self.assertEqual([v['channelId'] for v in subscriptions], [channel])

    def test_prefers_youtubes_recommendation_feed(self):
        with patch.object(tube, 'downloader') as opener:
            tool = opener.return_value.__enter__.return_value
            tool.extract_info.return_value = {'entries': [{'id': 'JMI_jWFLET0'}]}
            result = tube.discover('session', 'en')
            tool.extract_info.assert_called_once_with(':ytrec', download=False)
            self.assertEqual(result['source'], 'recommended')
            self.assertEqual([video['id'] for video in result['videos']], ['JMI_jWFLET0'])

    def test_uses_a_public_search_when_the_home_feed_is_empty(self):
        with patch.object(tube, 'downloader') as opener:
            tool = opener.return_value.__enter__.return_value
            tool.extract_info.side_effect = [{'entries': []}, {'entries': [{'id': 'JMI_jWFLET0'}]}]
            result = tube.discover('session', 'en')
            self.assertEqual(opener.call_args.args, ('', 'en'))
            tool.extract_info.assert_called_with('ytsearch18:popular videos this week', download=False)
            self.assertEqual(result['source'], 'explore')
            self.assertEqual(result['homeResult'], 'empty')


class WatchNext(TestCase):
    def test_subscriptions_require_session_and_return_only_video_cards(self):
        with patch.object(tube, 'downloader') as opener:
            self.assertEqual(tube.subscriptions('', 'en'), [])
            opener.assert_not_called()
            tool = opener.return_value.__enter__.return_value
            tool.extract_info.return_value = {'entries': [None, {'id': 'playlist'}, {
                'id': 'AAAAAAAAAAA', 'channel_id': 'UCQtW2oz8ec8pHjjxawujNjg', 'title': 'New episode',
                'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA&secret=private'}]}
            result = json.loads(tube.dispatch('subscriptions', '{"language":"ru"}', 'SAPISID=mock'))
            self.assertEqual(opener.call_args.args, ('SAPISID=mock', 'ru'))
            tool.extract_info.assert_called_once_with(':ytsubs', download=False)
            self.assertEqual([v['title'] for v in result], ['New episode'])
            self.assertNotIn('private', str(result))
            self.assertNotIn('SAPISID', str(result))

    def test_watch_page_login_is_not_inferred_from_cookies(self):
        for html, expected in [('var ytInitialData = {};', 'unknown'),
                               ('ytcfg.set({"LOGGED_IN":true});var ytInitialData = {};', 'signed_in'),
                               ('var ytInitialData = {"responseContext":{"mainAppWebResponseContext":{"loggedOut":true}}};', 'signed_out')]:
            self.assertEqual(tube.watch_next_cards(html, 'JMI_jWFLET0', '', report_login=True)['login'], expected)

    def test_watch_next_dispatch_uses_session_for_personalized_autoplay(self):
        payload = json.dumps({'id': 'JMI_jWFLET0', 'channelId': '', 'language': 'ru'})
        overlay = {'videoId': 'AAAAAAAAAAA', 'videoTitle': {'simpleText': 'Personal pick'}}
        data = {'playerOverlays': {'playerOverlayRenderer': {'autoplay': {'playerOverlayAutoplayRenderer': overlay}}}}
        with patch.object(tube, 'downloader') as opener:
            response = opener.return_value.__enter__.return_value.urlopen.return_value.__enter__.return_value
            response.read.return_value = ('var ytInitialData = ' + json.dumps(data)).encode()
            result = json.loads(tube.dispatch('watchNext', payload, 'SAPISID=mock'))
        opener.assert_called_once_with('SAPISID=mock', 'ru', socket_timeout=5)
        self.assertEqual(result['autoplay']['title'], 'Personal pick')
        self.assertEqual(result['source'], 'session')
        self.assertNotIn('SAPISID', str(result))

    def test_watch_next_retries_publicly_on_error_or_empty_session_page(self):
        for unavailable in (OSError('unavailable'), b'No suggestions'):
            with self.subTest(unavailable=unavailable), patch.object(tube, 'downloader') as opener:
                response = opener.return_value.__enter__.return_value.urlopen.return_value.__enter__.return_value
                response.read.side_effect = [unavailable, b'No public suggestions']
                result = tube.watch_next('JMI_jWFLET0', '', 'en', 'SAPISID=mock')
                self.assertEqual([call.args[0] for call in opener.call_args_list], ['SAPISID=mock', ''])
                self.assertEqual(result, {'sameChannel': [], 'otherChannels': [], 'autoplay': None, 'source': 'public', 'login': 'unknown'})

    def test_watch_next_uses_signed_out_transport_and_byline_channel(self):
        channel = 'UCQtW2oz8ec8pHjjxawujNjg'
        command = {'onTap': {'innertubeCommand': {'browseEndpoint': {'browseId': channel}}}}
        row = {'metadataParts': [{'text': {'content': 'Nature', 'commandRuns': [command]}}]}
        meta = {'title': {'content': 'Hills'}, 'metadata': {'contentMetadataViewModel': {'metadataRows': [row]}}}
        item = {'lockupViewModel': {'contentType': 'LOCKUP_CONTENT_TYPE_VIDEO', 'contentId': 'AAAAAAAAAAA',
                                  'metadata': {'lockupMetadataViewModel': meta}}}
        watch = {'secondaryResults': {'secondaryResults': {'results': [item]}}}
        data = {'contents': {'twoColumnWatchNextResults': watch}}
        with patch.object(tube, 'downloader') as opener:
            response = opener.return_value.__enter__.return_value.urlopen.return_value.__enter__.return_value
            response.read.return_value = ('var ytInitialData = ' + json.dumps(data)).encode()
            result = tube.watch_next('JMI_jWFLET0', channel, 'ru')
        opener.assert_called_once_with('', 'ru', socket_timeout=5)
        self.assertEqual([(v['title'], v['channelId']) for v in result['sameChannel']], [('Hills', channel)])

    def test_reads_public_watch_next_cards_in_youtube_order_for_the_same_channel(self):
        channel = 'UCQtW2oz8ec8pHjjxawujNjg'
        other = 'UCorfZSjFWKau7PRc3RDC9Sg'
        current = 'JMI_jWFLET0'

        def compact(video_id, channel_id):
            return {'compactVideoRenderer': {'videoId': video_id, 'title': {'simpleText': 'Compact video'},
                    'shortBylineText': {'runs': [{'text': 'Channel', 'navigationEndpoint': {
                        'browseEndpoint': {'browseId': channel_id}}}]}, 'lengthText': {'simpleText': '4:03'}}}

        command = {'commandContext': {'onTap': {'innertubeCommand': {'browseEndpoint': {'browseId': channel}}}}}
        lockup = {'lockupViewModel': {'contentType': 'LOCKUP_CONTENT_TYPE_VIDEO', 'contentId': 'AAAAAAAAAAA',
                   'metadata': {'lockupMetadataViewModel': {'title': {'content': 'Lockup video'},
                                'image': {'decoratedAvatarViewModel': {'rendererContext': command}}}},
                   'contentImage': {'thumbnailViewModel': {'overlays': [{'thumbnailBottomOverlayViewModel': {
                                    'badges': [{'thumbnailBadgeViewModel': {'text': '11:20'}}]}}]}}}}
        entries = [compact(current, channel), lockup, compact('BBBBBBBBBBB', other),
                   compact('AAAAAAAAAAA', channel), compact('CCCCCCCCCCC', channel)]
        watch = {'secondaryResults': {'secondaryResults': {'results': [{'itemSectionRenderer': {'contents': entries}}]}},
                 'autoplay': {'autoplay': {'sets': [{'mode': 'NORMAL', 'autoplayVideo': {
                     'watchEndpoint': {'videoId': 'BBBBBBBBBBB'}}}]}}}
        data = {'contents': {'twoColumnWatchNextResults': watch}}
        page = '<script>var ytInitialData = ' + json.dumps(data) + ';</script>'

        picks = tube.watch_next_cards(page, current, channel)
        self.assertEqual([(v['id'], v['title'], v['duration']) for v in picks['sameChannel']],
                         [('AAAAAAAAAAA', 'Lockup video', 680), ('CCCCCCCCCCC', 'Compact video', 243)])
        self.assertEqual((picks['autoplay']['id'], picks['autoplay']['channelId']), ('BBBBBBBBBBB', other))
        self.assertEqual([v['id'] for v in picks['otherChannels']], ['BBBBBBBBBBB'])

    def test_autoplay_can_use_the_countdown_overlay_when_the_video_is_not_in_the_sidebar(self):
        data = {'playerOverlays': {'playerOverlayRenderer': {'autoplay': {'playerOverlayAutoplayRenderer': {
            'videoId': 'AAAAAAAAAAA', 'videoTitle': {'simpleText': 'Countdown pick'}}}}}}
        page = '<script>var ytInitialData = ' + json.dumps(data) + ';</script>'
        picks = tube.watch_next_cards(page, 'JMI_jWFLET0', '')
        self.assertEqual(picks['autoplay']['title'], 'Countdown pick')
        self.assertEqual(picks['sameChannel'], [])

    def test_missing_or_unrecognized_watch_data_returns_no_recommendations(self):
        for html in ('<html>Unavailable</html>', '<script>var ytInitialData = {bad};</script>',
                     '<script>window["ytInitialData"] = {"contents":[]};</script>'):
            with self.subTest(html=html):
                self.assertEqual(tube.watch_next_cards(html, 'JMI_jWFLET0', 'UCQtW2oz8ec8pHjjxawujNjg'),
                                 {'sameChannel': [], 'otherChannels': [], 'autoplay': None})


@skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
class PlayerScripts(TestCase):
    tcl = 'https://www.youtube.com/s/player/1234abcd/player_ias_tcl.vflset/en_US/base.js'
    tv = 'https://www.youtube.com/s/player/1234abcd/tv-player-ias.vflset/tv-player-ias.js'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.cache = player_cache.PlayerCache(self.directory)
        self.lines = []

    def response(self, url, **headers):
        from yt_dlp.networking.common import Response
        return Response(io.BytesIO(b'function player() {}'), url, {'Content-Type': 'text/javascript', **headers})

    def test_persistent_downloads_per_variant_version_and_clear(self):
        from yt_dlp import YoutubeDL
        from network_timing import time_body

        def fetch(request):
            response = self.response(request.url)
            time_body(response, 1, self.lines.append)
            return response

        def play(url):
            with patch.object(tube, 'player_cache', player_cache.PlayerCache(self.directory)), \
                    tube.downloader(cache_players=True, request_timing=tube.RequestTiming(self.lines.append)) as tool:
                self.assertEqual(tool.get_info_extractor('Youtube')._load_player('JMI_jWFLET0', url), 'function player() {}')

        with patch.object(YoutubeDL, 'urlopen', side_effect=fetch) as transport:
            for url in (self.tcl, self.tv, self.tcl, self.tv, self.tv.replace('1234abcd', '1234abce')):
                play(url)
            self.assertEqual(transport.call_count, 3)
            self.assertEqual(sum('event=http_start' in line for line in self.lines), 3)
            self.assertEqual(sum('result=hit' in line for line in self.lines), 2)
            self.assertNotIn('1234abcd', str(self.lines))
            with patch.object(tube, 'player_cache', self.cache):
                tube.dispatch('clearPlayerCache', '{}', '')
            play(self.tv)
            self.assertEqual(transport.call_count, 4)

    def test_nonstatic_or_private_responses_never_cached(self):
        for url in (self.tv + '?token=secret', self.tv.replace('www.youtube.com', 'other.test'),
                    self.tv.replace('1234abcd', 'current'), 'https://www.youtube.com/youtubei/v1/player'):
            self.cache.wrap(self.response, self.lines.append)(url).read()
        self.assertEqual(self.lines, [])
        for headers in ({'Cache-Control': 'private'}, {'Cache-Control': 'no-store'}, {'Set-Cookie': 'secret'},
                        {'Content-Type': 'text/html'}, {'Content-Range': 'bytes 0-19/42'}):
            self.cache.wrap(lambda url: self.response(url, **headers), self.lines.append)(self.tv).read()
        self.cache.wrap(self.response, self.lines.append)(self.tv).read(2)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_expiry_corruption_and_size_limit_fall_back_to_download(self):
        fetch = Mock(side_effect=lambda url: self.response(url, **{'Cache-Control': 'public, max-age=60'}))
        get = self.cache.wrap(fetch, self.lines.append)
        with patch.object(player_cache, 'time', return_value=100) as now, patch.object(player_cache, 'MAX_CACHE', 90):
            get(self.tv).read()
            now.return_value = 160
            get(self.tv).read()
            path = next(self.directory.glob('*.player'))
            path.write_bytes(path.read_bytes()[:-1])
            get(self.tv).read()
            get(self.tcl).read()
            self.assertEqual(fetch.call_count, 4)
            self.assertFalse(path.exists())
            self.assertEqual(len(list(self.directory.iterdir())), 1)


class DenoProfiling(TestCase):
    url = 'https://www.youtube.com/s/player/1234abcd/player_ias_tcl.vflset/en_US/base.js'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.scripts = player_cache.PlayerCache(Path(directory.name))
        self.scripts.store(self.scripts.path(self.url), b'original', 60)
        self.lines = []
        self.clock = 0

    def test_upgrade_clears_only_retired_scripts(self):
        legacy = self.scripts.directory / 'prepared'
        legacy.mkdir()
        (legacy / 'old.player').write_bytes(b'old')
        (legacy / 'pending').write_bytes(b'partial')
        scripts = player_cache.PlayerCache(self.scripts.directory)
        self.assertFalse(legacy.exists())
        self.assertEqual(scripts.load(scripts.path(self.url)), b'original')

    def test_timing_passes_through_every_run(self):
        def execute(script):
            self.clock += 100_000_000
            return script

        def solve(requests):
            for request in requests:
                yield provider._run_js_runtime(provider._construct_stdin(request))

        provider = SimpleNamespace(_construct_stdin=lambda value: value, _run_js_runtime=execute, _real_bulk_solve=solve)
        with patch.object(tube.deno_profile, 'monotonic_ns', side_effect=lambda: self.clock):
            tube.deno_profile.instrument(provider, self.lines.append)
            self.assertEqual(list(provider._real_bulk_solve([self.url] * 2)), [self.url] * 2)
        self.assertIn('event=deno_run call=2 duration_ms=100 outcome=ok', self.lines)
        self.assertNotIn(self.url, str(self.lines))
        self.assertFalse((self.scripts.directory / 'prepared').exists())

    def test_failure_is_not_retried_or_logged_verbatim(self):
        run = Mock(side_effect=ValueError('secret'))
        provider = SimpleNamespace(_construct_stdin=str, _run_js_runtime=run, _real_bulk_solve=iter)
        tube.deno_profile.instrument(provider, self.lines.append)
        with self.assertRaises(ValueError):
            provider._run_js_runtime(provider._construct_stdin(self.url))
        run.assert_called_once_with(self.url)
        self.assertNotIn('secret', str(self.lines))
        self.assertIn('outcome=failed', self.lines[-1])


class IPv4Lookups(TestCase):
    def test_only_successes_cached_until_expiry_or_network_change(self):
        cache = ipv4_dns.IPv4Cache()
        cache.network_epoch = Mock()
        cache.network_epoch.get.return_value = 1
        address = ('example.test', 443)
        with patch.object(socket, 'getaddrinfo', side_effect=[socket.gaierror(), [], [1], [2], [3]]) as lookup, \
                patch.object(ipv4_dns, 'monotonic', return_value=100) as now:
            for _ in range(2):
                with self.assertRaises(socket.gaierror):
                    cache.lookup(address)
            self.assertEqual(cache.lookup(address), [1])
            now.return_value = 159
            self.assertEqual(cache.lookup(address), [1])
            now.return_value = 160
            self.assertEqual(cache.lookup(address), [2])
            cache.network_epoch.get.return_value = 2
            self.assertEqual(cache.lookup(address), [3])
            self.assertEqual(lookup.call_count, 5)
            for call in lookup.call_args_list:
                self.assertEqual(call.args, (*address, socket.AF_INET, socket.SOCK_STREAM))

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_connector_keeps_address_fallback_and_automatic_mode(self):
        from yt_dlp.networking import _urllib
        ipv4_dns.install()
        address = ('example.test', 443)
        source = ('0.0.0.0', 0)
        factory = Mock(side_effect=[OSError(), 'success', 'cached', 'automatic'])
        with patch.object(ipv4_dns, 'cache', ipv4_dns.IPv4Cache()), \
                patch.object(socket, 'getaddrinfo', return_value=[1, 2]) as lookup:
            for expected in ('success', 'cached'):
                with tube.NetworkTiming() as phases:
                    result = _urllib.create_connection(address, 12, source, _create_socket_func=factory)
                self.assertEqual(result, expected)
                self.assertEqual(phases.lookups['hits'], int(expected == 'cached'))
            self.assertEqual(factory.call_args_list[1].args, (2, 12, source))
            lookup.assert_called_once_with(*address, socket.AF_INET, socket.SOCK_STREAM)
            self.assertEqual(_urllib.create_connection(address, 12, None, _create_socket_func=factory), 'automatic')
            lookup.assert_called_with(*address, socket.AF_UNSPEC, socket.SOCK_STREAM)


class RequestLogs(TestCase):
    def test_playback_failures_return_only_safe_categories_without_debug(self):
        for error, reason in [(RuntimeError('Sign in to confirm you’re not a bot'), 'verification'),
                              (RuntimeError('Sign in to confirm your age'), 'sign_in'),
                              (RuntimeError('No compatible video and audio streams were returned.'), 'no_streams'),
                              (RuntimeError('Video unavailable'), 'unavailable'),
                              (TimeoutError('private URL'), 'network'),
                              (RuntimeError('secret'), 'unknown')]:
            with self.subTest(reason=reason), patch.object(tube, 'resolve', side_effect=error):
                result = tube.dispatch('resolve', '{"id":"JMI_jWFLET0","quality":360}', 'SAPISID=mock')
                self.assertEqual(json.loads(result), {'resolveFailure': reason})

    def test_format_notices_do_not_crowd_out_selection(self):
        lines = []
        progress = SimpleNamespace(emit=lines.append, trace=lines.append, isCancelled=lambda: False)

        def noisy_resolver(video_id, quality, cookies, language, dubbed, debug, *rest):
            log = tube.RuntimeLog(debug)
            log.debug('PO Token Providers: none')
            for _ in range(50):
                log.debug('Format requires a PO Token: secret')
                log.debug('Format is missing a URL: secret')
            debug('Selected 360p.')
            return {}

        with patch.object(tube, 'resolve', side_effect=noisy_resolver):
            tube.dispatch('resolve', '{"id":"JMI_jWFLET0","quality":360,"debug":true}', '', progress)
        self.assertIn('Selected 360p.', lines)
        self.assertIn('Stream resolution complete.', lines)
        self.assertEqual(sum('(×50)' in line for line in lines), 2)
        self.assertNotIn('secret', str(lines))

    def test_selected_format_excludes_free_text_and_urls(self):
        result = tube.format_summary(stream(360, 640, format_id='18', vcodec='avc1.42001E', acodec='mp4a.40.2'))
        self.assertEqual(result, 'format=18 protocol=https video=avc1.42001E audio=mp4a.40.2')
        result = tube.format_summary(stream(360, 640, format_id='secret', vcodec='https://secret', acodec='secret'))
        self.assertEqual(result, 'format=unknown protocol=https video=unknown audio=unknown')

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_transport_profiling_on_loopback_preserves_reads_and_hides_secrets(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Set-Cookie', 'secret=value')
                self.end_headers()
                self.wfile.write(b'secret')

            def log_message(self, *_):
                pass

        lines = []
        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            server.timeout = 3
            worker = Thread(target=server.handle_request)
            worker.start()
            with tube.downloader(request_timing=tube.RequestTiming(lines.append), proxy='',
                                 compat_opts={'prefer-legacy-http-handler'}) as tool:
                with tool.urlopen(f'http://127.0.0.1:{server.server_port}/secret') as response:
                    self.assertEqual(response.read(2), b'se')
                    self.assertEqual(response.read(), b'cret')
            worker.join()
        self.assertIsNone(sys.getprofile())
        log = '\n'.join(lines)
        self.assertIn('backend=urllib attempts=1 reused=0/1', log)
        for field in ('dns_ms', 'tcp_ms', 'send_ms', 'headers_ms', 'other_ms', 'read_ms'):
            self.assertRegex(log, rf'{field}=\d+')
        self.assertIn('bytes=6', log)
        self.assertNotIn('secret', log)
        self.assertNotIn('127.0.0.1', log)

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_benchmark_uses_only_empty_204_responses_and_keeps_ipv4_scoped(self):
        from yt_dlp import YoutubeDL
        from yt_dlp.networking.common import Response
        from yt_dlp.networking.exceptions import TransportError
        url = 'https://www.youtube.com/generate_204'
        responses = [Response(io.BytesIO(b''), url, {}, status=204), TransportError('secret'),
                     Response(io.BytesIO(b'login page'), url, {}, status=200)]
        with patch.object(YoutubeDL, 'urlopen', side_effect=responses) as open_request:
            with patch.object(socket, 'getaddrinfo', side_effect=[[1], socket.gaierror('secret')]) as lookup:
                result = json.loads(tube.dispatch('networkBenchmark', '{"forceIpv4":true,"compareDns":true}', 'secret=value'))
                self.assertEqual([call.args[2] for call in lookup.call_args_list], [socket.AF_INET, socket.AF_UNSPEC])
        self.assertIn('mode=automatic', result['events'][-1][1])
        self.assertIn('success=0', result['events'][-1][1])
        self.assertEqual([call.args for call in open_request.call_args_list], [(url,)] * 3)
        self.assertTrue(result['ipv4'])
        self.assertFalse(tube.yt_dlp_ipv4.get())
        self.assertEqual(result['successes'], 1)
        self.assertEqual(result['median'], result['slowest'])
        self.assertIn('outcome=request_error', str(result))
        self.assertNotIn('secret', str(result))

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_force_ipv4_only_applies_to_the_current_yt_dlp_request(self):
        def resolver(*args):
            with tube.downloader() as tool:
                return tool.params.get('source_address')

        payload = {'id': 'JMI_jWFLET0', 'quality': 480}
        with patch.object(tube, 'resolve', side_effect=resolver):
            self.assertEqual(json.loads(tube.dispatch('resolve', json.dumps({**payload, 'forceIpv4': True}), '')), '0.0.0.0')
            self.assertIsNone(json.loads(tube.dispatch('resolve', json.dumps(payload), '')))
        self.assertFalse(tube.yt_dlp_ipv4.get())

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_downloader_attaches_timing_to_its_transport(self):
        from yt_dlp import YoutubeDL
        lines = []
        response = SimpleNamespace(status=200)
        with patch.object(YoutubeDL, 'urlopen', return_value=response):
            with tube.downloader(request_timing=tube.RequestTiming(lines.append)) as tool:
                self.assertIs(tool.urlopen('https://www.youtube.com/'), response)
        self.assertEqual(lines[0], 'event=http_start http=1 site=youtube')

    def test_times_to_response_headers_without_logging_url(self):
        lines = []
        timing = tube.RequestTiming(lines.append)
        response = SimpleNamespace(status=200)
        request = SimpleNamespace(url='https://www.youtube.com/watch?credential=secret')
        with patch.object(tube, 'monotonic_ns', side_effect=[1_000_000, 28_000_000]):
            self.assertIs(timing.wrap(lambda _: response)(request), response)
        timing.summary(40_000_000)
        self.assertEqual(lines, [
            'event=http_start http=1 site=youtube',
            'event=http_end http=1 open_ms=27 outcome=headers status=200',
            'event=extract_end duration_ms=40 requests=1 request_errors=0 timeouts=0 retries=0 omitted_requests=0',
        ])

    def test_counts_retry_notices_even_when_http_error_takes_priority(self):
        lines = []
        timing = tube.RequestTiming(lines.append)
        log = tube.RuntimeLog(lines.append, timing=timing)
        for _ in range(2):
            log.warning('HTTP Error 503: Retrying https://example.com/secret')
        timing.summary(0)
        self.assertIn('retries=2', lines[-1])
        self.assertNotIn('secret', '\n'.join(lines))

    @skipUnless(ARCHIVE.exists(), 'requires bundled yt-dlp')
    def test_reports_timeout_without_logging_exception_details_or_changing_the_error(self):
        from yt_dlp.networking.exceptions import TransportError
        error = TransportError(cause=TimeoutError('secret token'))
        lines = []
        timing = tube.RequestTiming(lines.append)

        def fail(_):
            raise error

        with self.assertRaises(TransportError) as caught:
            timing.wrap(fail)('https://example.com/secret')
        self.assertIs(caught.exception, error)
        self.assertTrue(lines[1].endswith(' outcome=timeout'))
        self.assertNotIn('secret', '\n'.join(lines))
        self.assertEqual((timing.errors, timing.timeouts), (1, 1))


class Quality(TestCase):
    def test_preview_only_session_retries_publicly_once(self):
        preview = {'protocol': 'mhtml', 'url': 'https://example.com/private'}
        lines = []
        with patch.object(tube, 'downloader') as opener:
            tool = opener.return_value.__enter__.return_value
            tool.extract_info.side_effect = [
                {'id': 'JMI_jWFLET0', 'formats': [preview] * 4},
                {'id': 'JMI_jWFLET0', 'formats': [stream(360, 640)]}]
            result = tube.resolve('JMI_jWFLET0', 360, 'mock', debug=lines.append)
        self.assertEqual([call.args[0] for call in opener.call_args_list], ['mock', ''])
        self.assertEqual(result['height'], 360)
        self.assertTrue(any('event=format_counts previews=4' in line for line in lines))
        self.assertNotIn('private', str(lines))

    def test_no_public_retry_for_restricted_videos_explicit_errors_or_guest(self):
        for cookies, info in [('mock', {'availability': 'needs_auth', 'formats': []}),
                              ('mock', RuntimeError('Sign in to confirm your age')), ('', {'formats': []})]:
            with self.subTest(info=info), patch.object(tube, 'downloader') as opener:
                tool = opener.return_value.__enter__.return_value
                tool.extract_info.side_effect = [info]
                with self.assertRaises(RuntimeError):
                    tube.resolve('JMI_jWFLET0', 360, cookies)
                opener.assert_called_once()

    def test_explicit_modes_select_the_requested_source_layout_at_the_same_resolution(self):
        single = stream(480, 854)
        picture = stream(480, 854, acodec='none', tbr=5000)
        audio = stream(None, None, vcodec='none')
        formats = [single, picture, audio]
        self.assertEqual(tube.choose(formats, 480, stream_mode='single'), (480, single, None))
        self.assertEqual(tube.choose(formats, 480, stream_mode='separate'), (480, picture, audio))

    def test_explicit_modes_do_not_fall_back_to_another_resolution_or_layout(self):
        single = stream(360, 640)
        playlist = stream(480, 854, protocol='m3u8_native')
        picture = stream(480, 854, acodec='none')
        audio = stream(None, None, vcodec='none')
        for formats, quality, mode in [([single, playlist, picture, audio], 480, 'single'),
                                       ([single, picture], 480, 'separate'),
                                       ([picture, audio], 0, 'single')]:
            with self.subTest(mode=mode, quality=quality), self.assertRaises(tube.StreamModeUnavailable):
                tube.choose(formats, quality, stream_mode=mode)
        self.assertEqual(tube.choose([single, picture, audio], 0, stream_mode='single'), (360, single, None))

    def test_split_delivery_modes_switch_video_transport_but_keep_the_same_direct_audio(self):
        direct_video = stream(720, 1280, acodec='none')
        hls_video = stream(720, 1280, acodec='none', protocol='m3u8_native', tbr=6000)
        direct_audio = stream(None, None, vcodec='none', abr=128)
        hls_audio = stream(None, None, vcodec='none', protocol='m3u8_native', abr=256)
        candidates = [direct_video, hls_video, direct_audio, hls_audio]
        self.assertEqual(tube.choose(candidates, 720, stream_mode='separateDirect'), (720, direct_video, direct_audio))
        self.assertEqual(tube.choose(candidates, 720, stream_mode='separateHls'), (720, hls_video, direct_audio))

    def test_split_delivery_modes_reject_unavailable_transport_and_quality(self):
        video = stream(720, 1280, acodec='none')
        audio = stream(None, None, vcodec='none')
        hls_audio = stream(None, None, vcodec='none', protocol='m3u8_native')
        for candidates, quality, mode in [([video, audio], 720, 'separateHls'),
                                          ([video, hls_audio], 720, 'separateDirect'),
                                          ([video, audio], 480, 'separateDirect')]:
            with self.subTest(mode=mode, quality=quality), self.assertRaises(tube.StreamModeUnavailable):
                tube.choose(candidates, quality, stream_mode=mode)

    def test_unavailable_stream_mode_returns_a_structured_result(self):
        with patch.object(tube, 'resolve', side_effect=tube.StreamModeUnavailable):
            payload = json.dumps({'id': 'JMI_jWFLET0', 'quality': 480, 'streamMode': 'single'})
            self.assertEqual(json.loads(tube.dispatch('resolve', payload, '')), {'streamModeUnavailable': True})

    def test_buffer_bitrate_combines_separate_tracks(self):
        self.assertEqual(tube.stream_bitrate({'tbr': 1200}, {'abr': 96}), 1296)
        self.assertEqual(tube.stream_bitrate({'tbr': 1200}, {}), 0)
        self.assertEqual(tube.stream_bitrate({'vbr': 1200}, None), 0)
        self.assertEqual(tube.stream_bitrate({'tbr': 1200}, None), 1200)

    def test_prefers_original_audio_over_higher_bitrate_dub_by_default(self):
        video = {**stream(720, 1280), 'acodec': 'none'}
        original = {**stream(None, None), 'vcodec': 'none', 'language': 'en', 'language_preference': 10, 'abr': 96}
        dub = {**stream(None, None), 'vcodec': 'none', 'language': 'ru', 'format_note': 'Dubbed', 'abr': 128}
        self.assertEqual(tube.choose([video, original, dub], 720, language='ru')[2], original)
        self.assertEqual(tube.choose([video, original, dub], 720, dubbed=True, language='ru')[2], dub)

    def test_accepts_raw_progressive_format_when_extractor_omits_protocol(self):
        raw = stream(720, 1280)
        del raw['protocol']
        self.assertEqual(tube.choose([raw], 720)[0], 720)

    def test_falls_back_to_highest_resolution_under_preference(self):
        self.assertEqual(tube.choose([stream(480, 854), stream(1080, 1920)], 720)[0], 480)

    def test_uses_lowest_above_preference_if_no_lower_resolution_exists(self):
        self.assertEqual(tube.choose([stream(1080, 1920), stream(720, 1280)], 480)[0], 720)

    def test_counts_short_edge_for_portrait_video(self):
        self.assertEqual(tube.choose([stream(1280, 720), stream(480, 854)], 720)[0], 720)

    def test_separate_video_requires_compatible_audio(self):
        video = {**stream(720, 1280), 'acodec': 'none'}
        audio = {**stream(None, None), 'vcodec': 'none'}
        self.assertEqual(tube.choose([video, audio], 720), (720, video, audio))
        with self.assertRaisesRegex(RuntimeError, 'No compatible video and audio'):
            tube.choose([video], 720)

    def test_rejects_drm_and_non_googlevideo_streams(self):
        foreign = {**stream(2160, 3840), 'url': 'https://test.googlevideo.com.example/videoplayback'}
        selected = tube.choose([foreign, stream(1080, 1920, has_drm=True), stream(480, 854)], 0)
        self.assertEqual(selected[0], 480)


class CaptionsAndDiagnostics(TestCase):
    def test_captions_prefer_requested_language_and_do_not_list_auto_translations(self):
        vtt = {'ext': 'vtt', 'url': 'https://www.youtube.com/api/timedtext?fmt=vtt'}
        translated = {**vtt, 'url': vtt['url'] + '&tlang=fr'}
        info = {'subtitles': {'en': [vtt], 'ru': [vtt]}, 'automatic_captions': {'fr': [translated]}}
        self.assertEqual([track['language'] for track in tube.captions(info, 'ru')], ['ru', 'en'])

    def test_debug_messages_do_not_return_raw_urls_or_credentials(self):
        lines = []
        log = tube.RuntimeLog(lines.append)
        log.debug('Downloading webpage https://www.youtube.com/watch?credential=private')
        log.warning('HTTP Error 403 Authorization=private')
        self.assertEqual(lines, ['Fetching the YouTube page.', 'YouTube request returned HTTP 403.'])

    def test_cancelled_resolver_cannot_return_a_playable_result(self):
        class CancelledRequest:
            def isCancelled(self):
                return True

        payload = json.dumps({'id': 'JMI_jWFLET0', 'quality': 720})
        with patch.object(tube, 'downloader') as downloader:
            self.assertEqual(json.loads(tube.dispatch('resolve', payload, '', CancelledRequest())), None)
            downloader.assert_not_called()


class ChannelPreviews(TestCase):
    def test_prefers_cropped_banner_near_row_width(self):
        banner = 'https://yt3.googleusercontent.com/banner=w960'
        self.assertEqual(tube.channel_artwork({'thumbnails': [
            {'id': 'banner_uncropped', 'url': 'https://yt3.googleusercontent.com/banner=s0'},
            {'preference': -10, 'width': 2048, 'url': 'https://yt3.googleusercontent.com/banner=w2048'},
            {'preference': -10, 'width': 960, 'url': banner},
        ]}), banner)

    def test_ignores_avatars_and_unsafe_banner_urls(self):
        self.assertEqual(tube.channel_artwork({'thumbnails': [
            {'id': 'avatar_uncropped', 'url': 'https://yt3.ggpht.com/avatar'},
            {'id': 'banner_uncropped', 'url': 'https://yt3.ggpht.com.example.org/banner'},
            {'preference': -10, 'url': 'http://yt3.ggpht.com/banner'},
        ]}), '')


@skipUnless(ARCHIVE.exists(), 'requires the prepared yt-dlp archive')
class Runtime(TestCase):
    def test_only_scoped_https_youtube_responses_update_import(self):
        session = ('# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\told\n'
                   'www.youtube.com\tFALSE\t/\tTRUE\t0\tREMOVE\told\n')
        updates = Mock()

        def receive(jar, url, *values):
            headers = Message()
            for value in values:
                headers.add_header('Set-Cookie', value)
            jar.extract_cookies(SimpleNamespace(info=lambda: headers), tube.Request(url))

        def operation(*args):
            for source in (session, '', 'PREF=webview'):
                with tube.downloader(source) as dl:
                    jar = dl.cookiejar
                    if not source.startswith('#'):
                        receive(jar, 'https://www.youtube.com/', 'PUBLIC=skip; Path=/')
                        continue
                    receive(jar, 'http://www.youtube.com/', 'INSECURE=skip; Path=/')
                    receive(jar, 'https://www.google.com/', 'OTHER=skip; Path=/')
                    receive(jar, 'https://www.youtube.com/',
                            'LOGIN_INFO=new; Domain=youtube.com; Path=/; Secure; HttpOnly',
                            'REMOVE=gone; Path=/; Max-Age=0', 'WATCH=ok; Path=/watch; Secure')
            return 'result'

        with patch.object(tube, 'dispatch_request', side_effect=operation):
            self.assertEqual(tube.dispatch('discover', '{}', session, None, updates), 'result')
        updates.set.assert_called_once()
        self.assertEqual(set(updates.set.call_args.args[0].splitlines()), {
            '#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tnew',
            'www.youtube.com\tFALSE\t/\tFALSE\t0\tREMOVE\t',
            'www.youtube.com\tFALSE\t/watch\tTRUE\t0\tWATCH\tok'})
        self.assertIsNone(tube.session_changes.get())

    def test_scoped_youtube_import_uses_native_reader_and_preserves_cookie_boundaries(self):
        session = ('# Netscape HTTP Cookie File\n'
                   '#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tmock=value\n'
                   'www.youtube.com\tFALSE\t/\tFALSE\t0\tLOGIN_INFO\tmock\n'
                   '.youtube.com\tTRUE\t/watch\tTRUE\t0\tEXTRA\tclip\n'
                   '.youtube.com\tTRUE\t/\tTRUE\t1\tSTALE\texpired\n')
        with tube.downloader(session) as dl:
            header = dl.cookiejar.get_cookie_header
            self.assertTrue(dl.get_info_extractor('YoutubeTab').is_authenticated)
            self.assertEqual(set(header('https://www.youtube.com/').split('; ')), {'SAPISID=mock=value', 'LOGIN_INFO=mock'})
            self.assertIn('EXTRA=clip', header('https://www.youtube.com/watch?v=example'))
            self.assertEqual(header('https://m.youtube.com/'), 'SAPISID=mock=value')
            for url in ('http://www.youtube.com/', 'https://notyoutube.com/', 'https://www.google.com/',
                        'https://test.googlevideo.com/', 'https://youtube.com.example.org/'):
                self.assertFalse(header(url))
            self.assertIsNone(dl.cookiejar.filename)

    def test_cookies_stay_on_the_exact_https_youtube_host(self):
        with tube.downloader('SAPISID=mock=value; unusable=abc\nnext: value') as dl:
            self.assertEqual(dl.cookiejar.get_cookie_header('https://www.youtube.com/watch'), 'SAPISID=mock=value')
            for url in ('https://other.www.youtube.com/', 'https://youtube.com/',
                        'https://example.googlevideo.com/', 'http://www.youtube.com/'):
                with self.subTest(url=url):
                    self.assertFalse(dl.cookiejar.get_cookie_header(url))

    def test_update_stages_verified_archive_not_active_archive(self):
        self.check_update(valid=True)

    def test_failed_integrity_check_does_not_replace_active_archive(self):
        self.check_update(valid=False)

    def check_update(self, valid):
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w') as archive:
            for path in ('yt_dlp/__init__.py', 'yt_dlp/version.py', 'yt_dlp_ejs/__init__.py'):
                archive.writestr(path, '')
        data = buffer.getvalue()
        digest = hashlib.sha256(data).hexdigest() if valid else '0' * 64
        release = {'tag_name': '2099.12.31', 'assets': [{'name': 'yt-dlp', 'size': len(data),
                   'browser_download_url': tube.REPO + '2099.12.31/yt-dlp', 'digest': 'sha256:' + digest}]}
        with tempfile.TemporaryDirectory() as temporary, patch.object(tube, 'root', Path(temporary)), \
                patch.object(tube, 'get', side_effect=[json.dumps(release).encode(), data]):
            active = tube.root / 'active.zip'
            active.write_bytes(b'working version')
            if valid:
                self.assertIn('2099.12.31 is ready', tube.update())
                self.assertEqual((tube.root / 'pending.zip').read_bytes(), data)
            else:
                with self.assertRaisesRegex(ValueError, 'integrity check'):
                    tube.update()
                self.assertFalse((tube.root / 'pending.zip').exists())
            self.assertEqual(active.read_bytes(), b'working version')
            self.assertFalse((tube.root / 'download.zip').exists())
