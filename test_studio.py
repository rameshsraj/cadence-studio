import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import App, LOCAL, WEB
from downloader import AAC, ANDROID, CHAT, CHAT_LIMIT, MUSIC, VIDEO, Clip, convert, encoding, imageio_ffmpeg, seconds


class Studio(unittest.TestCase):
    def test_cutter(self):
        self.assertEqual(seconds('10:00'), 600)
        self.assertEqual(seconds('01:02:03'), 3723)
        with self.assertRaises(ValueError):
            seconds('1:60')
        with self.assertRaises(ValueError):
            Clip(10, 5)
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'original.mp4'
            subprocess.run([ff, '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=s=160x90:d=5',
                            '-f', 'lavfi', '-i', 'sine=duration=5', '-c:v', 'libx264', '-c:a', 'aac', source], check=True)
            for preset in (MUSIC, VIDEO, ANDROID, CHAT, AAC):
                out = convert(source, root, preset, lambda *_: None, clip=Clip(1, 3))
                self.assertTrue(out.name.startswith('00-01 '))
                self.assertLessEqual(len(out.name), 50)
                pcm = subprocess.check_output([ff, '-loglevel', 'error', '-i', out, '-ac', '1', '-ar', '8000',
                                               '-f', 's16le', 'pipe:1'])
                self.assertAlmostEqual(len(pcm) / 16000, 2, delta=.08)
            with self.assertRaises(ValueError):
                convert(source, root, MUSIC, lambda *_: None, clip=Clip(9))
            self.assertTrue(source.is_file())

    def test_mobile_exports(self):
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'Tall clip.mkv'
            subprocess.run([ff, '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=900x1600:rate=40:d=1',
                            '-f', 'lavfi', '-i', 'sine=duration=1', '-c:v', 'libx264', '-preset', 'ultrafast',
                            '-c:a', 'pcm_s16le', source], check=True)
            for preset in (ANDROID, CHAT, VIDEO, AAC):
                with self.subTest(preset=preset):
                    out = convert(source, root, preset, lambda *_: None)
                    check = subprocess.run([ff, '-i', out, '-f', 'null', '-'], capture_output=True, check=True)
                    streams = check.stderr.decode(errors='replace').split('Stream mapping:')[0]
                    self.assertIn('Audio: aac', streams)
                    if preset == AAC:
                        self.assertNotIn('Video:', streams)
                        with self.assertRaises(ValueError):
                            convert(out, root, ANDROID, lambda *_: None)
                        continue
                    self.assertIn('Video: h264', streams)
                    self.assertIn('yuv420p', streams)
                    if preset in (ANDROID, CHAT):
                        self.assertIn('30 fps', streams)
                        self.assertIn('720x1280' if preset == ANDROID else '480x854', streams)
                    if preset == CHAT:
                        self.assertLessEqual(out.stat().st_size, CHAT_LIMIT)
            with self.assertRaises(ValueError):
                encoding(CHAT, 7200, True)

    def test_queue(self):
        app = App()
        self.addCleanup(app.destroy)
        # Bounded wait: wait_visibility() blocks forever if the event has already fired.
        app.after(500, app.quit)
        app.mainloop()
        calls = []
        with TemporaryDirectory() as tmp:
            app.folder = Path(tmp)
            source = app.folder / 'Local audio sample.mp3'
            source.write_bytes(b'local')

            def fake_download(url, folder, audio, report, profile, clip=None):
                calls.append((url[-1], profile, folder))
                if len(calls) == 1:
                    raise ValueError('unavailable')
                return source

            with patch('app.download', fake_download), patch('app.convert', return_value=source) as local:
                app.toggle()
                app.url.insert('1.0', 'youtu.be/abcdefghij1\nyoutu.be/abcdefghij2\ninvalid\n'
                                      'https://youtube.com/watch?v=abcdefghij1&list=test')
                app.start()
                self.assertEqual(len(app.pending), 2)
                self.assertEqual(app.url.get('1.0', 'end-1c'), 'invalid')
                app.toggle()
                app.select(CHAT)
                app.update_idletasks()
                self.assertTrue(app.running.winfo_ismapped())
                self.assertEqual(app.running_source.cget('text'), 'https://youtu.be/abcdefghij1')
                self.assertEqual(app.stats[0].cget('text'), '2')
                self.assertEqual(app.range.cget('text'), '1 running · 1 waiting')
                waiting = app.history.winfo_children()[0]
                self.assertIn('https://youtu.be/abcdefghij2', [w.cget('text') for w in waiting.winfo_children()
                                                             if hasattr(w, '_label')])
                app.folder = Path(tmp) / 'new'
                app.url.insert('end', '\nyoutu.be/abcdefghij3')
                app.start()
                app.switch(LOCAL)
                app.select(MUSIC)
                app.url.insert('1.0', str(source))
                app.start()
                app.switch(WEB)
                self.assertEqual(app.url.get('1.0', 'end-1c'), 'invalid')

                def finished():
                    if app.active:
                        app.after(50, finished)
                    else:
                        app.quit()

                app.after(50, finished)
                app.after(8000, app.quit)
                app.mainloop()
                self.assertEqual(calls, [('1', VIDEO, Path(tmp)), ('2', VIDEO, Path(tmp)), ('3', CHAT, app.folder)])
                self.assertEqual(local.call_args.args[:3], (source.resolve(), app.folder, MUSIC))
                self.assertEqual((app.failed, app.count, len(app.pending)), (1, 3, 0))
                self.assertEqual(app.view.get(), 'History')
                self.assertFalse(app.running.winfo_ismapped())
                self.assertEqual(app.stats[0].cget('text'), '0')
                app.auto_clear.toggle()
                self.assertEqual(len(app.recent), 1)
                app.toggle()
                app.retry()
                self.assertEqual(app.pending[0].source[-1], '1')
                self.assertFalse(app.recent)
                app.toggle()
                app.update_idletasks()
                self.assertEqual(app.stats[0].cget('text'), '1')
                self.assertEqual(app.range.cget('text'), '1 running')
                self.assertTrue(app.running.winfo_ismapped())
                self.assertFalse(app.history.winfo_children())
                self.assertEqual(app.running_source.cget('text'), 'https://youtu.be/abcdefghij1')
                app.view.set('History')
                app.navigate(0)
                app.update_idletasks()
                self.assertFalse(app.running.winfo_ismapped())
                app.view.set('Queue')
                app.navigate(0)
                app.update_idletasks()
                self.assertTrue(app.running.winfo_ismapped())
                app.after(50, finished)
                app.mainloop()
                self.assertEqual(app.count, 4)
                self.assertEqual(app.progress.cget('text'), 'Saved: ' + source.name)
                self.assertEqual(app.stats[0].cget('text'), '0')
                self.assertFalse(app.recent)
                app.auto_clear.toggle()
                app.recent.append((None, source, 'Saved'))
                with patch('app.messagebox.askyesno', return_value=True):
                    app.clear_history()
                self.assertFalse(app.recent)
                self.assertEqual(app.count, 0)
                self.assertTrue(source.exists())