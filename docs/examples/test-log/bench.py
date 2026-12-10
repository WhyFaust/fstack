import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

root = Path(sys.argv[1]).resolve()
binary = root / 'tools/fstack/target/release/fstack'
scenarios = [
    ('nightly-pass', 'import pytest\n@pytest.mark.parametrize("order_id", range(700))\ndef test_order(order_id):\n    assert order_id >= 0\n', ['-vv'], 0, '700 passed'),
    ('batch-failure', 'import pytest\n@pytest.mark.parametrize("parcel", range(500))\ndef test_delivery(parcel):\n    assert parcel != 179, "wrong parcel selected"\n', ['-vv', '--tb=short'], 1, '499 passed'),
    ('setup-error', 'import pytest\n@pytest.fixture\ndef station():\n    raise RuntimeError("station initialization failed")\ndef test_station(station):\n    assert station\n', ['-q'], 1, '1 error'),
    ('quiet-pass', 'def test_status():\n    assert True\n', ['-q'], 0, '1 passed'),
]
def normalized(data):
    return re.sub(rb' in \d+\.\d+s', b' in <time>', data)

results = []
with tempfile.TemporaryDirectory(prefix='test-log-bench-') as name:
    temp = Path(name)
    package = temp / 'installed package'
    package.mkdir()
    for folder in ('launchers', 'skills/test', '.codex-plugin'):
        destination = package / folder
        destination.parent.mkdir(exist_ok=True, parents=True)
        shutil.copytree(root / folder, destination)
    (package / 'bin').mkdir()
    shutil.copy2(binary, package / 'bin/fstack')
    launcher = package / 'skills/test/scripts/test-log.sh'
    for label, source, flags, expected_code, marker in scenarios:
        cwd = temp / label
        cwd.mkdir()
        (cwd / 'test_flow.py').write_text(source)
        command = [sys.executable, '-m', 'pytest', '-p', 'no:cacheprovider', '--color=no', *flags]
        env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', COLUMNS='100')
        rows = []
        for i in range(5):
            log = cwd / f'log sample {i}.txt'
            runs = {}
            for arm in (('direct', 'fstack') if i % 2 == 0 else ('fstack', 'direct')):
                start = time.perf_counter()
                cmd = command if arm == 'direct' else ['/bin/sh', str(launcher), str(log), *command]
                run = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=cwd, env=env, check=False)
                runs[arm] = (run, time.perf_counter() - start)
            plain, baseline_time = runs['direct']
            stack, stack_time = runs['fstack']
            raw = log.read_bytes()
            assert plain.returncode == stack.returncode == expected_code, label
            assert normalized(plain.stdout) == normalized(raw), label
            assert marker.encode() in raw
            if expected_code:
                assert marker.encode() in stack.stdout
            assert f'exit={expected_code}; bytes={len(raw)}'.encode() in stack.stdout
            rows.append(dict(direct=len(plain.stdout), fstack=len(stack.stdout), seconds_direct=baseline_time, seconds_fstack=stack_time))
        results.append(dict(case=label, exit=expected_code, pairs=rows, medians={k: statistics.median(x[k] for x in rows) for k in rows[0]}))
    absent = subprocess.run(['/bin/sh', str(launcher), str(temp / 'absent.log'), str(temp / 'missing')], capture_output=True)
    assert absent.returncode and b'exit=0' not in absent.stdout
    (temp / 'empty').mkdir()
    empty = subprocess.run(['/bin/sh', str(launcher), str(temp / 'zero-input.log'), sys.executable, '-m', 'pytest', '-q'], cwd=temp / 'empty', capture_output=True)
    assert empty.returncode == 5
    signaled = subprocess.run(['/bin/sh', str(launcher), str(temp / 'signal.log'), '/bin/sh', '-c', 'kill -TERM $$'], capture_output=True)
    assert signaled.returncode == 143
print(json.dumps(dict(runs=results, controls={'missing_executable':absent.returncode, 'no_tests':empty.returncode,'signal':signaled.returncode}), indent=2))
