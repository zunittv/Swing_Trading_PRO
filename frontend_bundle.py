"""Check the versioned Android web assets at build and startup time."""
from pathlib import Path
import shutil

WEB = Path(__file__).resolve().parent / 'web'
ASSETS = ('index.html', 'service-worker.js', 'manifest.webmanifest', 'assets/app.js',
          'assets/perp-volume.js', 'assets/perp-volume.css',
          'assets/watch-opens.js', 'assets/charts.js', 'assets/opening.js', 'assets/opening.css',
          'assets/app.css', 'assets/desk.js', 'assets/desk.css', 'assets/icon-192.png',
          'assets/icon-512.png', 'assets/preview.json')


def ensure_frontend(web: Path) -> list[str]:
    """Maintain the original Docker entry point and support custom output folders."""
    created = []
    for relative in ASSETS:
        source, target = WEB / relative, web / relative
        if not source.is_file() or source.stat().st_size == 0:
            raise FileNotFoundError(f'Missing required asset {relative}')
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            created.append(relative)
    return created
