import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from videolib.catalog import Catalog
from videolib.compatibility import DEFAULT_CAPS, compatibility, quality
from videolib.config import Config
from videolib.names import parse


FIXTURES = [
    ('X-Files.s01e00_rip by_Aleksan55.mkv', 'X-Files.s01e01_rip by_Aleksan55.mkv', 'X-Files', None, [0, 1]),
    ('The Sarah Connor Chronicles S01E01 Pilot (1080p x265 10bit Joy).mkv', 'The Sarah Connor Chronicles S01E02 Gnothi Seauton (1080p x265 10bit Joy).mkv', 'The Sarah Connor Chronicles', None, [1, 2]),
    ('Terminator.TSCC.1x01.Pilot.BDRemux.1080p.AC3.mkv', 'Terminator.TSCC.1x02.Gnothi.Seauton.BDRemux.1080p.AC3.mkv', 'Terminator TSCC', None, [1, 2]),
    ('Devon Ke Dev Mahadev.e001.HD.mp4', 'Devon Ke Dev Mahadev.e002.HD.mp4', 'Devon Ke Dev Mahadev', None, [1, 2]),
    ('Firefly 2002 S01E01 Serenity 1&2 BDRip 576p Rus Eng Subs.mkv', 'Firefly 2002 S01E02 The Train Job BDRip 576p Rus Eng Subs.mkv', 'Firefly', 2002, [1, 2]),
    ('s01e01_Out.Of.The.Hive.avi', 's01e02_Assassins.Inc.avi', 'Fixture Series', None, [1, 2]),
    ('Бой после победы.1972.1 серия.mkv', 'Бой после победы.1972.2 серия.mkv', 'Бой после победы', 1972, [1, 2]),
    ('1серия.avi', '2серия.avi', 'Fixture Series', None, [1, 2]),
    ('Glavnij.konstruktor(01.seria.iz.02).1980.XviD.DVDRip.avi', 'Glavnij.konstruktor(02.seria.iz.02).1980.XviD.DVDRip.avi', 'Glavnij konstruktor', 1980, [1, 2]),
    ('Алиса-1.mkv', 'Алиса-2.mkv', 'Алиса', None, [1, 2]),
]


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.root = folder / 'media'
        self.other = folder / 'more'
        self.root.mkdir()
        self.other.mkdir()
        self.config = Config((self.root, self.other), folder / 'data')
        self.catalog = Catalog(self.config)

    def test_existing_fts_index_is_reused_and_an_old_index_is_rebuilt(self):
        (self.root / 'Indexed clip.mp4').touch()
        self.catalog.scan()
        video_id = self.catalog.list('index cli')[0]['id']
        self.catalog.favorite(video_id, True)
        self.catalog.progress(video_id, 12, False, '2026-01-01T00:00:00Z')
        self.catalog.cache('test', 'key', {'keep': True})

        # Locasticsearch produced this same schema, so opening the catalog needs no rebuild.
        with patch.object(Catalog, 'reindex', side_effect=AssertionError('unexpected rebuild')):
            reopened = Catalog(self.config)
        self.assertEqual(reopened.list('index cli')[0]['id'], video_id)

        with reopened.connect() as db:
            db.execute('DROP TABLE video_search')
            db.execute('CREATE VIRTUAL TABLE video_search USING fts5(video_id, title)')
        reopened = Catalog(self.config)
        row = reopened.list('index cli', view='resume')[0]
        self.assertEqual((row['id'], row['favorite'], row['position']), (video_id, 1, 12))
        self.assertEqual(reopened.cached('test', 'key'), {'keep': True})

    def test_all_supplied_names_parse_and_queue(self):
        for a, b, title, year, episodes in FIXTURES:
            with self.subTest(filename=a):
                directory = self.root / 'Fixture Series'
                directory.mkdir(exist_ok=True)
                for name in (b, a):
                    file = (directory / name)
                    file.touch()
                    parsed = parse(file)
                    self.assertEqual((parsed['title'], parsed['year']), (title, year))
                self.catalog.scan()
                rows = self.catalog.list(view='movies')
                self.assertEqual([r['episode'] for r in rows], episodes)
                self.assertEqual({r['series'] for r in rows}, {title})
                playback = self.catalog.playback_group(self.catalog.get(rows[1]['id']))
                self.assertEqual([r['filename'] for r in playback['queue']], [a, b])
                for name in (a, b):
                    (directory / name).unlink()

    def test_dedup_search_order_resume_and_missing_root(self):
        self.assertEqual(self.catalog.list(), [])
        for episode in (10, 9, 1, 2):
            (self.root / f'X-Files.S02E{episode:02d}.mkv').write_bytes(b'no content comparison')
        source = self.root / 'X-Files.S02E01.mkv'
        alias = self.other / 'Alias copy.mkv'
        alias.symlink_to(source)
        os.link(source, self.other / 'Hard link.mkv')
        outside = self.root.parent / 'outside.mp4'
        outside.touch()
        (self.other / 'escape.mp4').symlink_to(outside)
        (self.root / 'cycle').symlink_to(self.root, target_is_directory=True)
        self.catalog.scan()
        self.assertEqual([r['episode'] for r in self.catalog.list(view='series')], [1, 2, 9, 10])
        self.assertEqual(self.catalog.list(view='movies'), [])
        video = self.catalog.list('alias copy')[0]
        self.assertEqual(self.catalog.list('hard link')[0]['id'], video['id'])
        self.assertEqual(self.catalog.list('escape'), [])
        self.assertEqual(self.catalog.list('" OR !'), [])
        original = source.stat().st_mtime_ns
        self.catalog.favorite(video['id'], True)
        self.catalog.progress(video['id'], 12.5, False, '2026-03-02T13:15:30+00:00')
        second = self.catalog.list(view='series')[1]
        self.catalog.progress(second['id'], 4, False, '2026-03-03T03:15:30+00:00')
        alias.unlink()
        self.catalog.scan()
        saved = Catalog(self.config)
        self.assertEqual(saved.list('alias copy'), [])
        self.assertEqual(saved.list(view='favorites')[0]['id'], video['id'])
        self.assertEqual([r['id'] for r in saved.list(view='resume')], [second['id'], video['id']])
        self.assertEqual(saved.get(video['id'])['position'], 12.5)
        saved.progress(video['id'], 0, True, '2026-03-04T03:15:30+00:00')
        self.assertEqual([r['id'] for r in saved.list(view='resume')], [second['id']])
        self.assertEqual(saved.get(video['id'])['watched'], '2026-03-04T03:15:30+00:00')
        self.assertEqual(source.stat().st_mtime_ns, original)
        self.root.rename(self.root.with_name('offline'))
        saved.scan()
        self.assertEqual(len(saved.list()), 4)

    def test_episode_variants_share_a_catalog_slot_but_keep_file_state(self):
        title = 'The Sarah Connor Chronicles'
        aliases = {'Terminator The Sarah Connor Chronicles': title, 'Terminator TSCC': title}
        catalog = Catalog(Config(self.config.roots, self.config.data, aliases=aliases))
        releases = [
            'Terminator - The Sarah Connor Chronicles S01 (1080p x265 10bit)/The Sarah Connor Chronicles S01E01 Pilot (1080p x265 10bit Joy).mkv',
            'TSCC1/Terminator.The.Sarah.Connor.Chronicles.S01E01.DUAL.720p.Bluray.x264-ESiR.mkv',
            'Terminator TSCC SEASON 1 BDRemux/Terminator.TSCC.1x01.Pilot.BDRemux.1080p.AC3.mkv',
        ]
        for root, filename in zip([self.root, self.other, self.root], releases):
            path = root / filename
            path.parent.mkdir()
            path.touch()
            (path.parent / path.name.replace('E01', 'E02').replace('1x01', '1x02')).touch()
        catalog.scan()
        rows = catalog.list(view='movies')
        self.assertEqual([(r['title'], r['episode'], r['group_size'], r['variant_count']) for r in rows],
                         [(title, 1, 2, 3), (title, 2, 2, 3)])
        self.assertEqual(catalog.list(view='series'), [])
        picked = catalog.list('esir S01E01')[0]
        self.assertEqual(picked['filename'], Path(releases[1]).name)
        playback = catalog.playback_group(catalog.get(picked['id']))
        self.assertEqual({r['filename'] for r in playback['variants']}, {Path(r).name for r in releases})
        self.assertEqual([r['episode'] for r in playback['queue']], [1, 2])
        self.assertEqual(playback['queue'][0]['id'], picked['id'])
        self.assertIn('ESiR', catalog.get(playback['next_id'])['path'])
        catalog.favorite(picked['id'], True)
        catalog.progress(picked['id'], 12.5, False, '2026-03-02T13:15:30+00:00')
        self.assertEqual(catalog.list(view='favorites')[0]['id'], picked['id'])
        self.assertEqual(catalog.list(view='resume')[0]['id'], picked['id'])
        other_id = next(r['id'] for r in playback['variants'] if r['id'] != picked['id'])
        self.assertEqual(catalog.get(other_id)['position'], 0)

    def test_catalog_prefers_progress_and_auto_next_prefers_matching_resolution_and_codec(self):
        for episode in (1, 2, 3):
            (self.root / f'Quality Show S01E{episode:02d} Alpha.mp4').write_bytes(b'fixture')
            (self.other / f'Quality Show S01E{episode:02d} Zulu.mp4').write_bytes(b'fixture')
        (self.root / 'Quality Show S01E01 Unknown.mp4').write_bytes(b'fixture')
        (self.root / 'Quality Show S01E02 Different Codec.mp4').write_bytes(b'fixture')

        def probe(row):
            if 'Unknown' in row['path']:
                return {'video': None}
            width, height = (1920, 1080) if 'Zulu' in row['path'] else (1600, 900) if 'S01E03' in row['path'] else (1280, 720)
            codec = 'hevc' if 'Different Codec' in row['path'] else 'h264'
            return {'mime': 'video/mp4', 'video': {'codec': codec, 'width': width, 'height': height}, 'audio': []}

        with patch('videolib.catalog.Media.probe', side_effect=probe):
            self.catalog.scan()

        rows = self.catalog.list(view='movies')
        self.assertEqual([(row['episode'], row['quality']) for row in rows], [(n, '1080p · H.264') for n in (1, 2, 3)])
        lower = self.catalog.list('alpha S01E01')[0]
        self.assertEqual(self.catalog.list('720p S01E01')[0]['id'], lower['id'])
        lower_next = self.catalog.list('alpha S01E02')[0]
        other_codec = self.catalog.list('different codec')[0]
        self.catalog.progress(other_codec['id'], 60, False, '2026-03-02T13:15:30+00:00')
        playback = self.catalog.playback_group(self.catalog.get(lower['id']))
        self.assertEqual([entry['id'] for entry in playback['queue']], [lower['id'], lower_next['id'], rows[2]['id']])
        self.assertEqual(playback['next_id'], lower_next['id'])
        self.assertEqual(self.catalog.playback_group(self.catalog.get(rows[0]['id']))['next_id'], rows[1]['id'])
        self.assertEqual([entry['quality'] for entry in playback['variants']], ['1080p · H.264', '720p · H.264', None])
        lower_third = self.catalog.list('alpha S01E03')[0]
        self.catalog.progress(lower_third['id'], 30, False, '2026-03-02T13:15:30+00:00')
        self.assertEqual(self.catalog.playback_group(self.catalog.get(lower_next['id']))['next_id'], lower_third['id'])

        self.catalog.favorite(lower['id'], True)
        self.catalog.progress(rows[0]['id'], 10, False, '2026-03-02T13:15:40+00:00')
        self.catalog.progress(lower['id'], 20, False, '2026-03-02T13:15:30+00:00')
        self.assertEqual(self.catalog.list(view='favorites')[0]['id'], lower['id'])
        self.assertIn(lower['id'], [row['id'] for row in self.catalog.list(view='resume')])
        self.assertEqual(self.catalog.list()[0]['id'], lower['id'])
        self.assertEqual(self.catalog.list('zulu S01E01')[0]['id'], rows[0]['id'])
        self.catalog.progress(lower['id'], 100, True, '2026-03-02T13:16:30+00:00')
        self.assertEqual(self.catalog.list()[0]['id'], rows[0]['id'])

    def test_episode_spans_keep_numbering_and_skip_overlaps(self):
        names = [
            'LunnyiSvet.001-002.(1x01-02).-.Pilot.(rus,DVD-rip).[by.DW].avi',
            'LunnyiSvet.003.(1x03).-.Gunfight_At_The_So_So_Corral.(rus,DVD-rip).[by.Berg].avi',
            'LunnyiSvet.S01E02.Standalone.avi',
        ]
        for filename in names:
            (self.root / filename).touch()
        self.catalog.scan()
        rows = self.catalog.list()
        self.assertEqual({r['series'] for r in rows}, {'LunnyiSvet'})
        self.assertEqual([(r['season'], r['episode'], r['episode_end']) for r in rows],
                         [(1, 1, 2), (1, 2, None), (1, 3, None)])
        playback = self.catalog.playback_group(self.catalog.get(rows[0]['id']))
        self.assertEqual(playback['next_id'], rows[2]['id'])
        self.assertEqual(parse('Show.S01E04-E06.mkv')['episode_end'], 6)
        self.assertIsNone(parse('Show.S01E04-1080p.mkv')['episode_end'])

    def test_existing_catalog_migrates_without_losing_resume(self):
        folder = self.root / 'Older Collection'
        folder.mkdir()
        (folder / 'Show.S01E04-E06.mkv').touch()
        self.catalog.scan()
        video = self.catalog.list()[0]
        self.catalog.progress(video['id'], 12, False, '2026-03-02T13:15:30+00:00')
        with self.catalog.connect() as db:
            db.execute('ALTER TABLE videos DROP COLUMN episode_end')
            db.execute('ALTER TABLE videos DROP COLUMN media_info')
            db.execute('ALTER TABLE videos DROP COLUMN disk_size')
            db.execute('UPDATE videos SET size=123')
            db.execute('DROP TABLE video_search')
            db.execute('CREATE VIRTUAL TABLE video_search USING fts5(video_id,filenames,title,year,genre,series)')
        migrated = Catalog(self.config)
        self.assertIsNone(migrated.get(video['id'])['episode_end'])
        legacy = migrated.list('Older/Collection')[0]
        self.assertEqual((legacy['id'], legacy['disk_size'], legacy['duration']), (video['id'], 123, None))
        self.assertEqual(migrated.list('-transcoding'), [])
        migrated.scan()
        stored = migrated.list(view='resume')[0]
        self.assertEqual((stored['id'], stored['position'], stored['episode_end']), (video['id'], 12, 6))

    def test_title_overrides_transliteration_and_parent_names(self):
        config = self.root.parent / 'names.yaml'
        config.write_text(f'media_roots: [{self.root}]\n'
                          'title_overrides:\n'
                          '  LunnyiSvet: Детективное агенство Лунный Свет\n'
                          '  Moonlighting: Детективное агенство Лунный Свет\n'
                          '  Glavnij konstruktor: Главный Конструктор\n'
                          "  Glavnij konstruktor.cut.mp4: Director's Cut\n", encoding='utf-8')
        catalog = Catalog(Config.load(config))
        paths = ('LunnyiSvet.S01E01.avi', 'Moonlighting.S01E01.avi', 'Glavnij konstruktor.mp4',
                 'Glavnij konstruktor.cut.mp4', 'Istorija rycarja.avi', 'Named Film (1985)/Part 1.avi',
                 'Named Film (1985)/Part 2.avi', 'Old Feature (1990)/DVD_1/VIDEO_TS/VTS_01_0.VOB',
                 'VIDEO_TS/VTS_02_0.VOB', 'Ordinary English.avi')
        for name in paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        catalog.scan()
        renamed = catalog.list('лунный')[0]
        self.assertEqual(renamed['title'], 'Детективное агенство Лунный Свет')
        self.assertEqual(renamed['variant_count'], 2)
        self.assertEqual(catalog.list('Moonlighting')[0]['title'], renamed['title'])
        self.assertEqual(catalog.list('главный')[0]['title'], 'Главный Конструктор')
        self.assertEqual(catalog.list('director')[0]['title'], "Director's Cut")
        self.assertEqual(catalog.list('рыцаря')[0]['title'], 'История рыцаря')
        self.assertEqual(catalog.list('English')[0]['title'], 'Ordinary English')
        parts = catalog.list('Named Film')
        self.assertEqual([(p['title'], p['year'], p['episode']) for p in parts], [('Named Film', 1985, 1), ('Named Film', 1985, 2)])
        self.assertEqual(catalog.list('vts 01')[0]['title'], 'Old Feature')
        self.assertEqual(catalog.list('vts 02')[0]['title'], 'VTS 02 0')
        self.assertEqual(catalog.list('vts -feature')[0]['filename'], 'VTS_02_0.VOB')
        self.assertEqual({row['filename'] for row in catalog.list('-vts -english')},
                         {renamed['filename'], *(Path(name).name for name in paths[2:7])})

    def test_moonligthing_is_a_series_episode_and_cyrillic_titles_split(self):
        overrides = dict.fromkeys(('LunnyiSvet', 'Moonligthing', 'Moonlighting'), 'Детективное агенство Лунный Свет')
        catalog = Catalog(Config(self.config.roots, self.config.data, title_overrides=overrides))
        filename = 'Moonligthing s5e13 Lunar Eclipse.rus.berg..avi'
        for name in (filename, 'Moonlighting.S05E12.avi', 'LunnyiSvet.S05E11.avi',
                     'LunnyiSvet.S05E10.avi', 'ИмПокоряетсяНебо (1963).avi'):
            (self.root / name).touch()
        catalog.scan()
        series = catalog.list(view='series')
        self.assertEqual(len(series), 4)
        self.assertEqual({row['series'] for row in series}, {'Детективное агенство Лунный Свет'})
        self.assertEqual((series[-1]['filename'], series[-1]['season'], series[-1]['episode']), (filename, 5, 13))
        self.assertEqual([row['title'] for row in catalog.list(view='movies')], ['Им покоряется небо'])
        self.assertEqual(catalog.list('покоряется небо')[0]['year'], 1963)
        self.assertEqual(catalog.list('ИмПокоряетсяНебо')[0]['title'], 'Им покоряется небо')

    def test_numbered_transliterated_episodes_use_matching_cyrillic_folder(self):
        folder = self.root / 'rus' / 'НеудобныйЧеловек'
        folder.mkdir(parents=True)
        for name in ('Neudobnyi.chelovek.2.avi', 'Neudobnyi.chelovek.1.avi', 'Another.Film.3.avi'):
            (folder / name).touch()
        self.catalog.scan()
        rows = self.catalog.list('Неудобный человек')
        episodes = [row for row in rows if row['episode'] is not None]
        self.assertEqual([(row['title'], row['episode']) for row in episodes],
                         [('Неудобный человек', 1), ('Неудобный человек', 2)])
        self.assertEqual(self.catalog.playback_group(self.catalog.get(episodes[0]['id']))['next_id'], episodes[1]['id'])
        unrelated = self.catalog.list('Another Film')[0]
        self.assertEqual(unrelated['title'], 'Another Film 3')
        self.assertIsNone(unrelated['episode'])
        self.assertIsNone(parse('rus/Neudobnyi.chelovek.1.avi')['episode'])

    def test_number_only_episodes_in_named_cyrillic_folder(self):
        folder = self.root / 'ЭскадронГусарЛетучих'
        folder.mkdir()
        for name in ('02.avi', '01.avi'):
            (folder / name).touch()
        self.catalog.scan()
        rows = self.catalog.list('эскадрон гусар летучих')
        self.assertEqual([(row['title'], row['episode']) for row in rows],
                         [('Эскадрон гусар летучих', 1), ('Эскадрон гусар летучих', 2)])
        self.assertEqual(self.catalog.playback_group(self.catalog.get(rows[0]['id']))['next_id'], rows[1]['id'])
        for path in ('Сезон 1/01.avi', 'Unrelated/01.avi', 'ЭскадронГусарЛетучих/2024.avi', 'ЭскадронГусарЛетучих/00.avi'):
            with self.subTest(path=path):
                self.assertIsNone(parse(path)['episode'])

    def test_numbered_films_and_lectures_keep_their_playback_order(self):
        cases = (
            ('Back to the Future', (
                'Back to the Future Part I.1985.BDRip.x264.960x.rip by Frost O.S.mp4',
                'Back to the Future Part II.1989.BDRip.x264.960x.rip by Frost O.S.mp4'), (1985, 1989)),
            ('Приключения Электроника', (
                'ПриключенияЭлектроника/Elektronik.01.avi',
                'ПриключенияЭлектроника/Elektronik.02.avi'), (None, None)),
            ('The Lord of the Rings', (
                'Lord_of_the_Rings_Fellowship_of_the_Ring_Ext_2001_1080p_BluRay_QEBS5_AAC51_PS3_MP4-FASM.mp4',
                'Lord_of_the_Rings_Two_towers_Ext_2002_1080p_BluRay_QEBS5_AAC51_PS3_MP4-FASM.mp4'), (2001, 2002)),
            ('Planet Earth II', (
                'Planet.Earth.II.Episode1.720p.BDRip.JimmyJ.mkv',
                'Planet.Earth.II.Episode2.720p.BDRip.JimmyJ.mkv'), (None, None)),
            ('Star Wars', (
                'Star Wars Episode I - The Phantom Menace (1999) BDRip.mkv',
                'Star Wars Episode II - Attack of the Clones (2002) BDRip.mkv'), (1999, 2002)),
            ('Анатолий Тимофеевич Фоменко Лекция 17 05 14', (
                'Анатолий Тимофеевич Фоменко Лекция 17 05 14 часть 1-Lrr1pPlgMOg.mp4',
                'Анатолий Тимофеевич Фоменко Лекция 17 05 14 часть 2-4704C7LM2mo.mp4'), (None, None)),
            ('МашинноеОбучение.Яндекс', (
                'МашинноеОбучение.Яндекс/Лекция 1.mp4',
                'МашинноеОбучение.Яндекс/Лекция 2.mp4'), (None, None)),
        )
        for series, names, _ in cases:
            for index, name in enumerate(names):
                root = self.other if series == 'Back to the Future' and index else self.root
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        self.catalog.scan()
        for series, names, years in cases:
            with self.subTest(series=series):
                rows = [row for row in self.catalog.list(view='movies') if row['series'] == series]
                self.assertEqual([(r['filename'], r['episode'], r['year']) for r in rows],
                                 [(Path(name).name, i, year) for i, (name, year) in enumerate(zip(names, years), 1)])
                group = self.catalog.playback_group(self.catalog.get(rows[0]['id']))
                self.assertEqual([entry['id'] for entry in group['queue']], [row['id'] for row in rows])
                self.assertEqual(group['next_id'], rows[1]['id'])
        self.assertEqual(self.catalog.list('Elektronik')[0]['title'], 'Приключения Электроника')
        self.assertEqual(self.catalog.list('Яндекс')[0]['title'], 'МашинноеОбучение.Яндекс, Лекция 1')
        self.assertEqual(self.catalog.list('Phantom Menace')[0]['title'], 'Star Wars: The Phantom Menace')
        self.assertEqual(parse('The Part I Played.mkv')['title'], 'The Part I Played')
        self.assertIsNone(parse('Lord of the Rings The Two Towers Behind the Scenes.mkv')['episode'])
        self.assertIsNone(parse('ПриключенияЭлектроника/Another.01.avi')['episode'])

    def test_dvd_vobs_follow_disc_order_and_preserve_numbered_titles(self):
        cases = (
            ('Приглашение в музей', 'Приглашение_в_музей/Video_ts', 'VTS_01_1.VOB'),
            ('Тегеран-43', 'Тегеран-43/VIDEO_TS', 'VTS_01_0.VOB'),
        )
        for _, folder, segment in cases:
            disc = self.root / folder
            disc.mkdir(parents=True)
            for filename in (segment, 'VIDEO_TS.VOB'):
                (disc / filename).touch()
        self.catalog.scan()
        for title, _, segment in cases:
            with self.subTest(title=title):
                rows = self.catalog.list(title, view='movies')
                self.assertEqual([(r['title'], r['episode'], r['filename']) for r in rows],
                                 [(title, 1, 'VIDEO_TS.VOB'), (title, 2, segment)])
                playback = self.catalog.playback_group(self.catalog.get(rows[0]['id']))
                self.assertEqual([item['id'] for item in playback['queue']], [r['id'] for r in rows])
                self.assertEqual(playback['next_id'], rows[1]['id'])

    def test_always_series_includes_short_groups_without_changing_others(self):
        history = self.root / 'История'
        history.mkdir()
        filename = 'Война миров 1812. Часть 2--B4gMRlr7xU.mkv'
        (history / filename).touch()
        (self.root / 'Unrelated Documentary.mkv').touch()
        self.catalog.scan()
        self.assertEqual(self.catalog.list(view='series'), [])
        self.assertEqual(len(self.catalog.list(view='movies')), 2)

        config = self.root.parent / 'series.yaml'
        config.write_text(f'media_roots: [{self.root}]\ndata_dir: {self.config.data}\n'
                          'always_series: [Война миров 1812]\n', encoding='utf-8')
        configured = Catalog(Config.load(config))
        rows = configured.list('история', view='series')
        self.assertEqual([(r['filename'], r['series'], r['episode']) for r in rows], [(filename, 'Война миров 1812', 2)])
        self.assertEqual([r['title'] for r in configured.list(view='movies')], ['Unrelated Documentary'])

    def test_infer_numbered_siblings_and_language_independent_folder_matches(self):
        files = (
            'Documentaries/Deep.Space.03.mkv', 'Documentaries/Deep.Space.02.mkv', 'Documentaries/Deep.Space.01.mkv',
            'Ocean Life/Ocean.Life.03.mkv', 'Training Videos/02.mkv', 'Training Videos/01.mkv',
            'The Sequel 2.mkv', 'Other/Deep.Space.04.mkv', 'Different Folder/01.mkv', '01.mkv',
        )
        for name in files:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.catalog.scan()
        rows = self.catalog.list()
        for series, numbers in (('Deep Space', [1, 2, 3]), ('Ocean Life', [3]), ('Training Videos', [1, 2])):
            with self.subTest(series=series):
                group = [r for r in rows if r['series'] == series]
                self.assertEqual([r['episode'] for r in group], numbers)
                playback = self.catalog.playback_group(self.catalog.get(group[0]['id']))
                self.assertEqual([entry['id'] for entry in playback['queue']], [r['id'] for r in group])
        standalone = [r for r in rows if r['episode'] is None]
        self.assertEqual({r['title'] for r in standalone}, {'The Sequel 2', 'Deep Space 04', 'Different Folder', '01'})
        self.assertEqual(self.catalog.list(view='series'), [])

    def test_named_group_and_yaml_override(self):
        files = ['The Show - Third.mkv', 'The Show - Pilot.mkv', 'Unrelated Show.mkv']
        for filename in files:
            (self.root / filename).touch()
        self.catalog.scan()
        rows = self.catalog.list()
        self.assertEqual([r['series'] for r in rows], ['The Show', 'The Show', None])
        configured = Catalog(Config(self.config.roots, self.config.data, orders={'My Collection': files[::-1]}))
        configured.scan()
        rows = configured.list()
        self.assertEqual([r['filename'] for r in rows], files[::-1])
        self.assertEqual({r['series'] for r in rows}, {'My Collection'})

    def test_catalog_lists_scanned_disk_size_and_duration_once_per_file(self):
        video = self.root / 'Movie.2020.mp4'
        video.write_bytes(b'fixture')
        os.link(video, self.other / 'Movie Alias.mp4')
        (self.root / 'Unknown Runtime.mp4').touch()
        probe = {'mime': 'video/mp4', 'video': {'codec': 'h264', 'width': 640, 'height': 360},
                 'audio': [], 'duration': 90.75}
        with patch('videolib.catalog.Media.probe', return_value=probe) as inspect:
            self.catalog.scan()
            self.assertEqual(inspect.call_count, 1)
        movie, unknown = self.catalog.list()
        info = video.stat()
        size = info.st_blocks * 512 if hasattr(info, 'st_blocks') else info.st_size
        self.assertEqual((movie['disk_size'], movie['duration'], movie['year']), (size, 90.75, 2020))
        self.assertEqual((unknown['disk_size'], unknown['duration']), (0, None))
        self.assertEqual(self.catalog.list('Movie Alias')[0]['id'], movie['id'])


class NamingTests(unittest.TestCase):
    def test_alphanumeric_video_id_is_not_an_episode_marker(self):
        parsed = parse('тартария/Last pages of Great Tartaria-e5MfD3tbHwI.mkv')
        self.assertIsNone(parsed['episode'])
        self.assertIsNone(parsed['kind'])
        self.assertEqual(parse('Show.E05.mkv')['episode'], 5)
        span = parse('Show.E05-E06.mkv')
        self.assertEqual((span['episode'], span['episode_end']), (5, 6))

    def test_balanced_title_parentheses_survive_metadata_stripping(self):
        for filename in ('Нити(Threads).mkv', 'Нити(Threads) (1984).mkv',
                         'Нити(Threads) [1080p].mkv', 'Нити(Threads) (S01E01).mkv'):
            with self.subTest(filename=filename):
                self.assertEqual(parse(filename)['title'], 'Нити(Threads)')
        self.assertEqual(parse('(Threads).mkv')['title'], '(Threads)')

    def test_year_inside_descriptive_brackets_is_extracted_without_truncation(self):
        cases = (
            ('Зов космической эволюции (МЦР, 2013).avi', 'Зов космической эволюции (МЦР, 2013)'),
            ('Documentary [Publisher, 2013] 1080p.mkv', 'Documentary [Publisher, 2013]'),
            ('Documentary (Publisher (2013)).avi', 'Documentary (Publisher (2013))'),
            ('Documentary (2013).avi', 'Documentary'),
        )
        for filename, title in cases:
            with self.subTest(filename=filename):
                parsed = parse(filename)
                self.assertEqual((parsed['title'], parsed['year']), (title, 2013))

    def test_automatic_russian_transliteration_is_conservative(self):
        self.assertEqual(parse('Istorija rycarja.avi')['title'], 'История рыцаря')
        self.assertEqual(parse('Novyj russkij.avi')['title'], 'Новый русский')
        for title in ('Moonlighting', 'The Tchaikovskij Story', 'Glavnij konstruktor', 'Рыцарь Moonlighting'):
            with self.subTest(title=title):
                self.assertEqual(parse(title + '.avi')['title'], title)
        self.assertEqual(parse('Istorija rycarja.avi', overrides={'istorija rycarja': 'Custom title'})['title'],
                         'Custom title')


class PlaybackTests(unittest.TestCase):
    def test_unknown_legacy_and_browser_specific_playback(self):
        vc1 = {'mime': 'video/x-matroska', 'codec': 'vc1', 'width': 1920, 'height': 1080, 'audio': ['ac3']}
        self.assertEqual(quality(vc1)['label'], '1080p · VC-1')
        self.assertEqual(compatibility(vc1, set())[0], 'transcoding')
        self.assertEqual(compatibility(dict(vc1, codec='h264'), DEFAULT_CAPS)[0], 'check')
        mp4 = dict(vc1, mime='video/mp4', codec='h264', audio=['aac'])
        self.assertEqual(compatibility(mp4, DEFAULT_CAPS)[0], 'direct')
        self.assertEqual(compatibility(mp4, {'mp4:aac'})[0], 'transcoding')
        self.assertEqual(compatibility(mp4, {'mp4:h264'})[0], 'transcoding')
        self.assertEqual(compatibility(dict(mp4, audio=['aac', 'ac3']), DEFAULT_CAPS)[0], 'check')
        self.assertEqual(compatibility(None, DEFAULT_CAPS)[0], 'check')

    def test_firefox_ac3_on_primary_track_overrides_container_hints(self):
        firefox = DEFAULT_CAPS | {'firefox', 'mp4:ac3'}
        info = {'mime': 'video/x-matroska', 'codec': 'h264', 'width': 1920, 'height': 1080, 'audio': ['ac3']}
        self.assertEqual(compatibility(info, firefox)[0], 'transcoding')
        self.assertIn('AC-3', compatibility(info, firefox)[1])
        self.assertEqual(compatibility(info, DEFAULT_CAPS)[0], 'check')
        mp4 = dict(info, mime='video/mp4', audio=['ac3', 'aac'], default_audio='ac3')
        self.assertEqual(compatibility(mp4, firefox)[0], 'transcoding')
        self.assertEqual(compatibility(dict(mp4, default_audio='aac'), firefox)[0], 'check')


class ConfigTests(unittest.TestCase):
    def test_example_configurations_load(self):
        project = Path(__file__).resolve().parents[1]
        self.assertEqual(Config.load(project / 'config.example.yaml').host, '127.0.0.1')
        container = Config.load(project / 'config.docker.yaml')
        self.assertEqual((container.roots, container.data, container.host), ((Path('/media'),), Path('/data'), '0.0.0.0'))

    def test_load_and_reject_overlap(self):
        with TemporaryDirectory() as tmp:
            config = Path(tmp) / 'config.yaml'
            config.write_text('media_roots: [./media, ./more]\ndata_dir: state\nport: 8765\nenrichment:\n  enabled: true\n')
            settings = Config.load(config)
            self.assertEqual(settings.port, 8765)
            self.assertEqual(settings.roots, (config.parent / 'media', config.parent / 'more'))
            self.assertFalse(hasattr(settings, 'enrich'))
            config.write_text('media_roots: [./media]\ndata_dir: ./media/state\n')
            with self.assertRaises(ValueError):
                Config.load(config)
