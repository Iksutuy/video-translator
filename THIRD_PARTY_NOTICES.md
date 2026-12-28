# Third-Party Notices

Video Translator desktop release bundles third-party media binaries. They are
separate programs invoked by the backend; their licenses are not changed by the
project's own non-commercial license.

## FFmpeg / FFprobe

- **Use**: media probing, audio extraction, ASS subtitle rendering (libass),
  H.264 encoding (libx264) and MP4 muxing.
- **License**: The bundled builds are GPL builds (FFmpeg plus libx264/libass);
  see the FFmpeg license at <https://ffmpeg.org/legal.html> and the GNU GPL at
  <https://www.gnu.org/licenses/gpl-3.0.html>.
- **Source**: FFmpeg source is available at <https://git.ffmpeg.org/ffmpeg.git>
  and <https://github.com/FFmpeg/FFmpeg>; build configurations for the
  prebuilt binaries are published by their respective builders below.
- **ffmpeg (all platforms)**: [ffmpeg-static](https://github.com/eugeneware/ffmpeg-static)
  release `b6.1.1` (`ffmpeg-linux-x64`, `ffmpeg-win32-x64`,
  `ffmpeg-darwin-arm64`), static GPL builds with libass and libx264.
- **ffprobe (all platforms)**: the matching [ffmpeg-static](https://github.com/eugeneware/ffmpeg-static)
  release `b6.1.1` asset (`ffprobe-linux-x64`, `ffprobe-win32-x64`,
  `ffprobe-darwin-arm64`), so ffmpeg and ffprobe are the same FFmpeg version.
- **Windows / Linux / macOS**: the same pinned sources are used for every
  platform so the bundled ffmpeg feature set and license posture are uniform.
- **License texts**: the builder-supplied license/readme files are downloaded
  alongside the binaries by `scripts/fetch_ffmpeg.py`; release artifacts also
  include `ffmpeg/VERSION.txt` with the pinned source URLs and SHA-256 hashes.
  Distributors of GPL binaries must preserve the license and corresponding
  source offer required by the GPL. The project does not claim ownership of
  FFmpeg or its codecs.

## Local ASR models and runtime

Local ASR models are downloaded on demand into the user data directory and are
not part of the desktop installer. Their weights remain under their upstream
licenses; the downloader pins the archive URL, size and SHA-256 and stores the
model metadata alongside the installed files.

- **sherpa-onnx** (Python package and runtime): Apache-2.0,
  <https://github.com/k2-fsa/sherpa-onnx>.
- **X-ASR-zh-en** (`x-asr-zh-en`): Apache-2.0,
  <https://huggingface.co/GilgameshWind/X-ASR-zh-en>; converted archive:
  <https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models>.
- **SenseVoice-Small** (`sensevoice-small`): FunASR Model License v1.1
  (commercial use permitted under its conditions; retain attribution and the
  SenseVoiceSmall name),
  <https://github.com/QwenAudio/SenseVoice/blob/main/MODEL_LICENSE.md> and
  <https://huggingface.co/FunAudioLLM/SenseVoiceSmall>; sherpa-onnx archive at
  <https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models>.
- **Qwen3-ASR-0.6B** (`qwen3-asr-0.6b`): Apache-2.0,
  <https://huggingface.co/Qwen/Qwen3-ASR-0.6B>; sherpa-onnx archive at
  <https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models>.
- **faster-whisper** runtime: MIT; Whisper model weights and converted
  checkpoints are distributed under their upstream MIT licenses, including
  `Systran/faster-whisper-*` and `mobiuslabsgmbh/faster-whisper-large-v3-turbo`.
- **filelock**: MIT, used for cross-process model lock files.

## Managed CJK font

The optional "complete environment" repair downloads **Noto Sans CJK SC Regular**
on demand into the user data directory (not bundled in the installer) so hard
subtitle rendering has a CJK font even on minimal systems.

- **Source**: <https://github.com/notofonts/noto-cjk>, pinned commit
  `f8d157532fbfaeda587e826d4cd5b21a49186f7c`, file
  `Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf` (16,437,364 bytes,
  SHA-256 `2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b`).
- **License**: SIL Open Font License 1.1 (OFL-1.1),
  <https://openfontlicense.org/>; copyright and license remain with the Noto
  CJK authors. The font is downloaded only when the user explicitly repairs the
  font check.

```text
This Font Software is licensed under the SIL Open Font License,
Version 1.1.

This license is copied below, and is also available with a FAQ at:
http://scripts.sil.org/OFL

-----------------------------------------------------------
SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
-----------------------------------------------------------

PREAMBLE
The goals of the Open Font License (OFL) are to stimulate worldwide
development of collaborative font projects, to support the font
creation efforts of academic and linguistic communities, and to
provide a free and open framework in which fonts may be shared and
improved in partnership with others.

The OFL allows the licensed fonts to be used, studied, modified and
redistributed freely as long as they are not sold by themselves. The
fonts, including any derivative works, can be bundled, embedded,
redistributed and/or sold with any software provided that any reserved
names are not used by derivative works. The fonts and derivatives,
however, cannot be released under any other type of license. The
requirement for fonts to remain under this license does not apply to
any document created using the fonts or their derivatives.

DEFINITIONS
"Font Software" refers to the set of files released by the Copyright
Holder(s) under this license and clearly marked as such. This may
include source files, build scripts and documentation.

"Reserved Font Name" refers to any names specified as such after the
copyright statement(s).

"Original Version" refers to the collection of Font Software
components as distributed by the Copyright Holder(s).

"Modified Version" refers to any derivative made by adding to,
deleting, or substituting -- in part or in whole -- any of the
components of the Original Version, by changing formats or by porting
the Font Software to a new environment.

"Author" refers to any designer, engineer, programmer, technical
writer or other person who contributed to the Font Software.

PERMISSION & CONDITIONS
Permission is hereby granted, free of charge, to any person obtaining
a copy of the Font Software, to use, study, copy, merge, embed,
modify, redistribute, and sell modified and unmodified copies of the
Font Software, subject to the following conditions:

1) Neither the Font Software nor any of its individual components, in
Original or Modified Versions, may be sold by itself.

2) Original or Modified Versions of the Font Software may be bundled,
redistributed and/or sold with any software, provided that each copy
contains the above copyright notice and this license. These can be
included either as stand-alone text files, human-readable headers or
in the appropriate machine-readable metadata fields within text or
binary files as long as those fields can be easily viewed by the user.

3) No Modified Version of the Font Software may use the Reserved Font
Name(s) unless explicit written permission is granted by the
corresponding Copyright Holder. This restriction only applies to the
primary font name as presented to the users.

4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font
Software shall not be used to promote, endorse or advertise any
Modified Version, except to acknowledge the contribution(s) of the
Copyright Holder(s) and the Author(s) or with their explicit written
permission.

5) The Font Software, modified or unmodified, in part or in whole,
must be distributed entirely under this license, and must not be
distributed under any other license. The requirement for fonts to
remain under this license does not apply to any document created using
the Font Software.

TERMINATION
This license becomes null and void if any of the above conditions are
not met.

DISCLAIMER
THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
OTHER DEALINGS IN THE FONT SOFTWARE.
```

## Python and JavaScript dependencies

Python dependencies are declared in `pyproject.toml` / `uv.lock`; frontend and
desktop dependencies are declared in `web/package.json`,
`desktop/package.json` and their lockfiles. Their licenses remain with their
respective authors. Electron includes Chromium and Node.js under their own
licenses (see the `LICENSE` and `LICENSES.chromium.html` files shipped in the
Electron distribution and the packaged application).

## Fonts

The Pop Material UI uses Archivo Black and Space Grotesk (SIL Open Font
License 1.1) via Fontsource, with system CJK fallback fonts. The Docker image
and bundled subtitle rendering use the platform's installed CJK font.
