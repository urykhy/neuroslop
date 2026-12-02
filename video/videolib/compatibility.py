"""Probe summaries and browser capability tests used by the catalog."""


MP4 = 'video/mp4'
WEBM = 'video/webm'
OGG = 'video/ogg'
QUICKTIME = 'video/quicktime'

VIDEO = {
    MP4: {'h264': 'avc1.42E01E', 'hevc': 'hvc1.1.6.L93.B0', 'av1': 'av01.0.04M.08', 'vp9': 'vp09.00.10.08'},
    WEBM: {'vp8': 'vp8', 'vp9': 'vp9', 'av1': 'av01.0.04M.08'},
    OGG: {'theora': 'theora'},
    QUICKTIME: {'h264': 'avc1.42E01E', 'hevc': 'hvc1.1.6.L93.B0'},
}
AUDIO = {
    MP4: {'aac': 'mp4a.40.2', 'ac3': 'ac-3', 'eac3': 'ec-3', 'mp3': 'mp4a.6B', 'opus': 'opus', 'alac': 'alac'},
    WEBM: {'opus': 'opus', 'vorbis': 'vorbis'},
    OGG: {'opus': 'opus', 'vorbis': 'vorbis', 'flac': 'flac'},
    QUICKTIME: {'aac': 'mp4a.40.2', 'ac3': 'ac-3', 'eac3': 'ec-3', 'alac': 'alac'},
}
KNOWN_LEGACY_CONTAINERS = {'video/x-msvideo', 'video/mpeg', 'video/mp2t', 'video/x-ms-asf', 'video/x-flv'}
KNOWN_LEGACY_CODECS = {'vc1', 'wmv1', 'wmv2', 'wmv3', 'mpeg1video', 'mpeg2video', 'mpeg4', 'dvvideo',
                       'msmpeg4v1', 'msmpeg4v2', 'msmpeg4v3', 'ffv1', 'huffyuv', 'indeo3', 'indeo5'}


def flag(mime, codec):
    return f'{mime.split("/")[1]}:{codec}'


PLAYBACK_TESTS = {
    flag(mime, codec): f'{kind}/{mime.split("/")[1]}; codecs="{tag}"'
    for kind, table in (('video', VIDEO), ('audio', AUDIO))
    for mime, codecs in table.items() for codec, tag in codecs.items()
}
DEFAULT_CAPS = frozenset({'mp4:h264', 'mp4:aac', 'webm:vp8', 'webm:vp9', 'webm:opus',
                          'webm:vorbis', 'ogg:theora', 'ogg:vorbis', 'ogg:opus'})

CODEC_NAMES = {'h264': ('H.264', 'h264 avc x264'), 'hevc': ('HEVC', 'hevc h265 x265 h.265'),
               'av1': ('AV1', 'av1 av01'), 'vp8': ('VP8', 'vp8'), 'vp9': ('VP9', 'vp9'),
               'vc1': ('VC-1', 'vc1 vc-1'), 'mpeg4': ('MPEG-4', 'mpeg4 xvid divx')}


def summarize(probe):
    if not probe.get('video'):
        return None
    video, audio = probe['video'], probe['audio']
    primary = next((track for track in audio if track.get('default')), audio[0] if audio else None)
    return {'mime': probe['mime'], 'codec': video['codec'], 'width': video.get('width'),
            'height': video.get('height'), 'duration': probe.get('duration'), 'audio': sorted({track['codec'] for track in audio}),
            'default_audio': primary['codec'] if primary else None}


def quality(info):
    if not info:
        return {'label': None, 'tooltip': None, 'terms': ''}
    codec = info['codec']
    label, terms = CODEC_NAMES.get(codec, (codec.upper(), codec))
    width, height = info['width'], info['height']
    if width and height:
        resolution = f'{height}p'
        dimensions = f'{width}x{height}'
        aliases = {2160: '4k uhd ultra hd', 1440: 'qhd 2k', 1080: 'fhd full hd', 720: 'hd'}.get(height, '')
        return {'label': f'{resolution} · {label}', 'tooltip': f'{width} × {height} · {label}',
                'terms': f'{resolution} {dimensions} {label} {terms} {aliases}'}
    return {'label': label, 'tooltip': label, 'terms': f'{label} {terms}'}


def compatibility(info, caps):
    if not info:
        return 'check', 'Video details are not available. Scan the library to inspect this file.'
    mime, codec = info['mime'], info['codec']
    firefox_ac3 = 'firefox' in caps and 'ac3' in info['audio']
    if firefox_ac3 and info.get('default_audio') in (None, 'ac3'):
        return 'transcoding', 'AC-3 audio requires transcoding in Firefox.'
    if mime in KNOWN_LEGACY_CONTAINERS or codec in KNOWN_LEGACY_CODECS:
        return 'transcoding', f'Firefox and Opera generally cannot directly play {codec} in {mime}.'
    if codec not in VIDEO.get(mime, {}):
        reason = f'Direct playback of {codec} in {mime} varies by browser and codec profile.'
        if firefox_ac3:
            reason += ' Alternate AC-3 audio tracks require transcoding in Firefox.'
        return 'check', reason
    if flag(mime, codec) not in caps:
        return 'transcoding', f'This browser does not advertise support for {codec} in {mime}.'
    audio = [False if firefox_ac3 and stream == 'ac3'
             else flag(mime, stream) in caps if stream in AUDIO.get(mime, {}) else None for stream in info['audio']]
    if audio and all(supported is False for supported in audio):
        return 'transcoding', f'This browser does not advertise support for any audio track ({", ".join(info["audio"])}).'
    if firefox_ac3:
        return 'check', 'Alternate AC-3 audio tracks require transcoding in Firefox.'
    if any(supported is not True for supported in audio):
        return 'check', 'Some audio tracks may not play directly in this browser.'
    return 'direct', 'This browser advertises support for the container and codecs. Individual files can still fail.'
