"""Build a TapTap H5 ZIP with a required host bridge and no server files."""
import argparse
import html
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]


def build(output: Path, api: str):
    parts = urlsplit(api)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or not api.endswith('/') or '\\' in api):
        raise ValueError('Expected a public HTTPS API base ending in / without credentials or query')
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    marker = '<meta name="tap-api-base" content="' + html.escape(api, quote=True) + '">'
    if page.count('<head>') != 1 or 'name="tap-api-base" content=' in page:
        raise ValueError('Unexpected HTML head')
    page = page.replace('<head>', '<head>\n' + marker)
    with ZipFile(output, 'w', compression=ZIP_DEFLATED) as bundle:
        bundle.writestr('index.html', page.encode('utf-8'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--api', default='https://101.33.203.232/qiuzhao-30/analytics/')
    parser.add_argument('--output', type=Path, default=Path('qiuzhao10-taptap-rc8.zip'))
    args = parser.parse_args()
    build(args.output, args.api)
