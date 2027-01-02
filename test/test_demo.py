"""Exercise the demo with a non-UTF-8 locale, even on UTF-8 Linux runners."""

import os
import subprocess
import sys
from pathlib import Path


def test_snapshot_preserves_utf8_glyphs_in_c_locale(tmp_path: Path) -> None:
    demo = Path(__file__).resolve().parents[1] / 'ops' / 'demo.py'
    env = {
        **os.environ,
        'LC_ALL': 'C',
        'PYTHONCOERCECLOCALE': '0',
        'PYTHONUTF8': '0',
        'DEMO_ONLY': 'sonnet-thinking',
    }

    subprocess.run([sys.executable, str(demo), '--snapshots', str(tmp_path)], env=env, check=True)

    snapshot = (tmp_path / 'sonnet-thinking.txt').read_text(encoding='utf-8')
    assert not snapshot.isascii()
