import subprocess
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from downloader import YoutubeDL, destination, download, imageio_ffmpeg, video_url


class Downloads(unittest.TestCase):
    def test_english_names(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch('titles.translate', return_value='My beautiful song: ' + 'x' * 60) as translate:
                path = destination(folder, 'Mi hermosa canción', 'mp3', prefix='03-20 ')
                translate.assert_called_once_with('Mi hermosa canción')
                self.assertTrue(path.name.startswith('03-20 My beautiful song '))
                self.assertEqual(len(path.name), 50)
            with patch('titles.translate', side_effect=OSError('offline')):
                self.assertEqual(destination(folder, 'Café Noël', 'm4a').name, 'Cafe Noel.m4a')
                self.assertEqual(destination(folder, 'CON', 'mp4').name, '_CON.mp4')

    def test_short_names(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(destination(folder, 'My Song', 'mp3').name, 'My Song.mp3')
            for ext in ('mp3', 'mp4', 'm4a'):
                for number in range(1, 11):
                    path = destination(folder, 'A' * 80, ext)
                    self.assertEqual(len(path.name), 50)
                    if number > 1:
                        self.assertTrue(path.name.endswith(f' ({number}).{ext}'))
                    path.touch(exist_ok=False)

    def test_links(self):
        for link in ['youtu.be/abc12345678?t=5', 'https://youtube.com/shorts/abc12345678',
                     'https://music.youtube.com/watch?v=abc12345678&list=test']:
            self.assertEqual(video_url(link), 'https://www.youtube.com/watch?v=abc12345678')
        for link in ['', 'https://example.com/watch?v=abc12345678', 'youtube.com/playlist?list=test']:
            with self.assertRaises(ValueError):
                video_url(link)

    def test_local_streams(self):
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run([ff, '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=size=160x90:d=1',
                            '-f', 'lavfi', '-i', 'sine=duration=1', '-map', '0:v', '-c:v', 'libx264',
                            root / 'video.mp4', '-map', '1:a', '-c:a', 'aac', root / 'music.m4a'], check=True)
            handler = partial(SimpleHTTPRequestHandler, directory=tmp)
            with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
                Thread(target=server.serve_forever, daemon=True).start()
                base = f'http://127.0.0.1:{server.server_port}/'

                def local(client, url, download):
                    return client.process_ie_result({'id': 'abc12345678', 'title': 'Test',
                        'extractor': 'local', 'extractor_key': 'Local', 'webpage_url': url,
                        'formats': [dict(url=base+'music.m4a', vcodec='none', acodec='aac'),
                                    dict(url=base+'video.mp4', vcodec='h264', acodec='none')]}, download)

                try:
                    with patch.object(YoutubeDL, 'extract_info', local):
                        for audio in (True, False):
                            out = download('youtu.be/abc12345678', root, audio, lambda *_: None)
                            self.assertEqual(out.stem, 'Test')
                            self.assertEqual(out.suffix, '.mp3' if audio else '.mp4')
                            result = subprocess.run([ff, '-i', out, '-f', 'null', '-'], capture_output=True, check=True)
                            self.assertIn(b'Audio:', result.stderr)
                            self.assertEqual(b'Video:' in result.stderr, not audio)
                            if audio:
                                self.assertIn(b'192 kb/s', result.stderr)
                finally:
                    server.shutdown()