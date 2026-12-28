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
