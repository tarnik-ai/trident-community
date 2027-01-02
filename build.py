"""Build a deterministic, offline Python download from a closed list of public files."""
import argparse
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from trident import CLIENT_REVISION

ROOT = Path(__file__).resolve().parent
FILES = (
    'LICENSE', 'NOTICE',
    'quick_v3/datasets/code.txt', 'quick_v3/datasets/workloads.json',
    'quick_v3/scripts/LICENSE', 'quick_v3/scripts/MIT-workloads',
    'quick_v3/scripts/cli_i18n.py', 'quick_v3/scripts/messages.json',
    'quick_v3/scripts/performance.py', 'quick_v3/scripts/version.py', 'quick_v3/scripts/workloads.py',
    'trident/__init__.py', 'trident/client.py', 'trident/messages.py', 'trident/privacy.py',
    'trident/probe.py', 'trident/public.py', 'trident/quick.py', 'trident/terminal.py', 'trident/vps.py',
)
LAUNCHER = '''#!/usr/bin/env python3
# Tarnik AI @VERSION@ | https://github.com/Tarnik-ai/trident-community
# Apache-2.0 and MIT. Inspect the sources and licenses with --install NEW_DIRECTORY.
import base64, hashlib, io, os, sys, tempfile, zipfile
from pathlib import Path

if sys.version_info < (3, 11):
    raise SystemExit('Python 3.11+ required')


def unpack(root):
    data = base64.b64decode(PAYLOAD, validate=True)
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise SystemExit('Tarnik AI: damaged download')
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(root)


def launch():
    os.umask(0o077)
    if sys.argv[1:2] == ['--install']:
        if len(sys.argv) != 3:
            raise SystemExit('Usage: python3 -I trident.py --install NEW_DIRECTORY')
        root = Path(sys.argv[2]).expanduser()
        root.mkdir(mode=0o700)
        unpack(root)
        sys.path.insert(0, str(root.resolve()))
        from quick_v3.scripts.cli_i18n import select_language, tr
        select_language()
        print(tr('已安装 Tarnik AI'), '@VERSION@', root.resolve())
        print(tr('运行 python3 -m trident.vps --help 查看用法。能力评测使用评分站的授权题源。'))
        return
    with tempfile.TemporaryDirectory() as tmp:
        unpack(tmp)
        sys.path.insert(0, tmp)
        from trident.vps import main
        main()

'''.replace('@VERSION@', CLIENT_REVISION)


def build():
    out = BytesIO()
    with ZipFile(out, 'w') as bundle:
        sums = []
        for name in FILES:
            path = ROOT / name
            if path.resolve() != path or not path.is_file():
                raise ValueError(name)
            body = path.read_bytes()
            info = ZipInfo(name)
            info.create_system = 3
            bundle.writestr(info, body)
            if name.startswith('quick_v3/'):
                sums.append(sha256(body).hexdigest() + '  ' + name.split('/', 1)[1])
        info = ZipInfo('quick_v3/SHA256SUMS')
        info.create_system = 3
        bundle.writestr(info, '\n'.join(sums) + '\n')
    body = out.getvalue()
    block = f'DIGEST = {sha256(body).hexdigest()!r}\nPAYLOAD = {b64encode(body)!r}\n'
    return (LAUNCHER + block + "if __name__ == '__main__':\n    launch()\n").encode()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    data = build()
    (args.out / 'trident.py').write_bytes(data)
    checksum = sha256(data).hexdigest() + '  trident.py\n'
    (args.out / 'SHA256SUMS').write_bytes(checksum.encode())
    print(checksum, end='')
