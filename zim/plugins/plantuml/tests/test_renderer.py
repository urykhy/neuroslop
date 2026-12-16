from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from renderer import input_bytes, png_image, render_result
from storage import Diagram, PreviewCache


def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


PNG = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
       + chunk(b'IDAT', zlib.compress(b'\x00\xff\xff\xff')) + chunk(b'IEND', b''))


class PlantUMLRendererTest(unittest.TestCase):
    def test_self_contained_diagram_types_are_not_filtered(self):
        for source in ('@startuml\nAlice -> Bob: café\n@enduml\n',
                       '@startmindmap\n* Root\n@endmindmap\n',
                       '@startjson\n{"key": "value"}\n@endjson\n'):
            with self.subTest(source=source):
                self.assertEqual(input_bytes(source), source.encode('utf-8'))

    def test_external_resources_are_rejected_before_rendering(self):
        for line in ('!include settings.puml', '!includeurl https://example.invalid/config.puml',
                     '!import data.zip', 'title <img:badge.png>', '!inc\\\nlude settings.puml'):
            with self.subTest(line=line):
                with self.assertRaisesRegex(ValueError, 'self-contained'):
                    input_bytes(f'@startuml\n{line}\n@enduml\n')

    def test_cli_syntax_error_png_is_not_accepted(self):
        with self.assertRaisesRegex(ValueError, 'PlantUML line 1'):
            render_result(200, PNG, b'protocolVersion=1\nstatus=ERROR\nlineNumber=1\nlabel=Syntax Error?')
        self.assertEqual(render_result(0, PNG, b''), PNG)

    def test_cli_no_diagram_placeholder_is_not_accepted_even_on_success(self):
        with self.assertRaisesRegex(ValueError, 'No diagram found'):
            render_result(0, PNG, b'protocolVersion=1\nstatus=NO_DATA\n')

    def test_truncated_or_multiple_images_are_not_accepted(self):
        with self.assertRaisesRegex(ValueError, 'complete PNG'):
            png_image(PNG[:-2])
        with self.assertRaisesRegex(ValueError, 'one diagram'):
            png_image(PNG + PNG)

    def test_source_and_preview_are_saved_as_a_pair(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        diagram = Diagram.new(folder)
        diagram.save('source', PNG, new=True)
        self.assertEqual(diagram.source.name, 'plantuml-diagram.puml')
        self.assertEqual(diagram.source.read_text(encoding='utf-8'), 'source')
        self.assertEqual(diagram.preview.read_bytes(), PNG)
        self.assertNotEqual(Diagram.new(folder).preview, diagram.preview)

    def test_cache_depends_on_source_and_renderer(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cache = PreviewCache(folder, b'plantuml-v1')
        cache.write('source', PNG)
        self.assertEqual(cache.read('source'), PNG)
        self.assertIsNone(cache.read('changed'))
        self.assertIsNone(PreviewCache(folder, b'plantuml-v2').read('source'))
