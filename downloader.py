import re
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

import imageio_ffmpeg
from yt_dlp import YoutubeDL
from titles import english_title

MAX_FILENAME = 50

MUSIC, VIDEO, ANDROID, CHAT, AAC = 'Music', 'Full video', 'Android', 'WhatsApp', 'AAC audio'
PROFILES = {
    VIDEO: ('mp4', 'Original video streams from YouTube · Local files use H.264 + AAC'),
    ANDROID: ('mp4', 'H.264 + AAC  ·  Up to 720p / 30 fps  ·  Stereo 128 kbps'),
    CHAT: ('mp4', 'H.264 + AAC  ·  Up to 480p / 30 fps  ·  15 MB maximum'),
    MUSIC: ('mp3', 'High quality MP3  ·  192 kbps  ·  Audio only'),
    AAC: ('m4a', 'AAC-LC  ·  192 kbps stereo  ·  Audio only'),
}
CHAT_LIMIT = 15_000_000
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def seconds(text):
    parts = text.strip().split(':')
    if not 1 <= len(parts) <= 3 or not all(re.fullmatch(r'[0-9]{1,6}', p) for p in parts):
        raise ValueError('Enter seconds, MM:SS or HH:MM:SS.')
    value = int(parts[0])
    for part in parts[1:]:
        if int(part) >= 60:
            raise ValueError('Minutes and seconds after a colon must be below 60.')
        value = value * 60 + int(part)
    return value


def clock(value):
    minutes, sec = divmod(value, 60)
    hours, minutes = divmod(minutes, 60)
    return (f'{hours}:' if hours else '') + f'{minutes:02}:{sec:02}'


@dataclass(frozen=True)
class Clip:
    start: int
    end: int | None = None

    def __post_init__(self):
        if self.start < 0 or (self.end is not None and self.end <= self.start):
            raise ValueError('End time must be after the start time.')

    def __str__(self):
        return f'{clock(self.start)} – {clock(self.end) if self.end is not None else "end"}'


def video_url(text):
    url = text.strip()
    if '://' not in url:
        url = 'https://' + url
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix('www.')
    path = parts.path.strip('/').split('/')
    key = ''
    if host == 'youtu.be' and len(path) == 1:
        key = path[0]
    elif host in ('youtube.com', 'm.youtube.com', 'music.youtube.com'):
        if path == ['watch']:
            key = parse_qs(parts.query).get('v', [''])[0]
        elif len(path) == 2 and path[0] in ('shorts', 'embed', 'live'):
            key = path[1]
    if parts.scheme not in ('http', 'https') or not re.fullmatch(r'[\w-]{11}', key, re.ASCII):
        raise ValueError('Paste a YouTube video, Shorts or YouTube Music link.')
    return 'https://www.youtube.com/watch?v=' + key


def encoding(profile, duration, local):
    if profile == MUSIC:
        return ['-map', '0:a:0', '-ac', '2', '-c:a', 'libmp3lame',
                '-b:a', '192k', '-compression_level', '5']
    if profile == AAC:
        return ['-map', '0:a:0', '-ac', '2', '-c:a', 'aac', '-b:a', '192k']
    args = ['-map', '0:V:0', '-map', '0:a:0?', '-movflags', '+faststart']
    if profile == VIDEO and not local:
        return args + ['-c', 'copy']
    args += ['-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
             '-c:a', 'aac', '-ar', '44100', '-ac', '2']
    if profile == VIDEO:
        return args + ['-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-crf', '21', '-b:a', '160k']
    width, height = (854, 480) if profile == CHAT else (1280, 720)
    # Swap the bounding box for portrait video and never upscale smaller clips.
    scale = (f"scale=w='min(iw,if(gte(iw,ih),{width},{height}))':"
             f"h='min(ih,if(gte(iw,ih),{height},{width}))':"
             'force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1')
    args += ['-vf', scale, '-fpsmax', '30', '-profile:v', 'baseline', '-level:v', '3.1',
             '-map_metadata', '-1', '-map_chapters', '-1']
    if profile == ANDROID:
        return args + ['-crf', '23', '-maxrate', '4M', '-bufsize', '8M', '-b:a', '128k']
    if not duration:
        raise ValueError('Cannot estimate the clip length for WhatsApp. Try Android instead.')
    # Reserve 10% for container overhead and bitrate variation. Never trim the clip.
    rate = min(1200, int(CHAT_LIMIT * 8 * .90 / duration / 1000) - 96)
    if rate < 160:
        raise ValueError('Clip too long for the 15 MB preset. Choose Android or a shorter clip.')
    return args + ['-crf', '25', '-maxrate', f'{rate}k', '-bufsize', f'{rate}k', '-b:a', '96k']


def export_media(source, folder, title, profile, report, *, local, clip=None):
    ext = PROFILES[profile][0]
    inputs = [imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-hide_banner',
              '-protocol_whitelist', 'file', '-i', str(source)]
    probe = subprocess.run(inputs, capture_output=True, creationflags=NO_WINDOW, timeout=30)
    details = probe.stderr.decode(errors='replace')
    match = re.search(r'Duration: (\d+):(\d+):([\d.]+)', details)
    duration = 0
    if match:
        h, m, s = map(float, match.groups())
        duration = h * 3600 + m * 60 + s
    if ext != 'mp4' and 'Audio:' not in details:
        raise ValueError('No audio track found. Choose a file with sound.')
    if ext == 'mp4' and not any('Video:' in line and 'attached pic' not in line for line in details.splitlines()):
        raise ValueError('No video track found. Choose Music or AAC audio instead.')
    if clip:
        if duration and clip.start >= duration:
            raise ValueError(f'Clip starts after the media ends ({clock(int(duration))}).')
        # Seek before input; transcoding discards frames before the exact start.
        inputs[-2:-2] = ['-ss', str(clip.start)]
        if duration:
            duration -= clip.start
        if clip.end is not None:
            length = clip.end - clip.start
            duration = min(duration, length) if duration else length
            inputs.extend(['-t', str(length)])
    args = encoding(profile, duration, local or clip is not None)
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp:
        output = Path(tmp) / f'export.{ext}'
        report(f'Exporting {profile}…', 0)
        cmd = inputs + ['-nostats', '-loglevel', 'error', '-progress', 'pipe:1', *args, str(output)]
        errors = deque(maxlen=5)
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors='replace', creationflags=NO_WINDOW) as process:
            for line in process.stdout:
                if duration and re.fullmatch(r'out_time_us=\d+', line.strip()):
                    progress = min(.99, int(line.split('=')[1]) / 1_000_000 / duration)
                    report(f'Exporting {profile}  ·  {progress:.0%}', progress)
                elif '=' not in line:
                    errors.append(line.strip())
        if process.returncode or not output.stat().st_size:
            raise RuntimeError('Export failed. ' + ' '.join(errors)[-350:])
        if profile == CHAT and output.stat().st_size > CHAT_LIMIT:
            raise ValueError('Output exceeds 15 MB. Use Android or a shorter clip.')
        report('Preparing English filename…', .99)
        prefix = clock(clip.start).replace(':', '-') + ' ' if clip else ''
        return output.rename(destination(folder, title, ext, prefix=prefix))


def convert(source, folder, profile, report, *, clip=None):
    source = Path(source).resolve()
    if not source.is_file():
        raise ValueError('Select an existing audio or video file.')
    return export_media(source, Path(folder), source.stem, profile, report, local=True, clip=clip)


def destination(folder, title, ext, *, prefix=''):
    name = prefix + english_title(title)
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]) *(\.|$)', name, re.I):
        name = '_' + name
    number = 1
    while True:
        suffix = f'.{ext}' if number == 1 else f' ({number}).{ext}'
        stem = name[:MAX_FILENAME - len(suffix)].rstrip(' .')
        target = folder / (stem + suffix)
        if not target.exists():
            return target
        number += 1


def download(link, folder, audio, report, *, profile=None, clip=None):
    profile = profile or (MUSIC if audio else VIDEO)
    audio = profile in (MUSIC, AAC)
    url = video_url(link)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    def progress(event):
        if event['status'] != 'downloading':
            return
        size = event.get('total_bytes') or event.get('total_bytes_estimate')
        done = event.get('downloaded_bytes', 0)
        ratio = min(done / size, 1) if size else 0
        label = f'{ratio:.0%}' if size else f'{done / 1048576:.1f} MB'
        speed = event.get('speed')
        rate = f'  ·  {speed / 1048576:.1f} MB/s' if speed else ''
        report(f'Downloading stream  ·  {label}{rate}', ratio)

    with TemporaryDirectory(dir=folder) as work:
        options = {
            'format': 'ba/b' if audio else 'bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]',
            'merge_output_format': 'mp4', 'ffmpeg_location': imageio_ffmpeg.get_ffmpeg_exe(),
            'paths': {'home': work}, 'outtmpl': 'source.%(ext)s', 'noplaylist': True,
            'js_runtimes': {'deno': {}, 'node': {}}, 'socket_timeout': 20,
            'quiet': True, 'no_warnings': True, 'nocolor': True,
            'progress_hooks': [progress],
            'match_filter': lambda info, **kw: 'Live streams are not supported.' if info.get('is_live') else None,
        }
        with YoutubeDL(options) as client:
            info = client.extract_info(url, download=True)
        if not info or not info.get('requested_downloads'):
            raise RuntimeError('No downloadable media found for this link.')
        source = Path(info['requested_downloads'][0]['filepath'])
        return export_media(source, folder, info['title'], profile, report, local=False, clip=clip)