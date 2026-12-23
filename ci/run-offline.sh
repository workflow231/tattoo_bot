#!/bin/sh
# Invoked only inside the reviewed read-only, no-network container.
set -eu
umask 077

[ "${DB_PATH+x}" != x ] || { echo "unexpected DB_PATH before CI preflight" >&2; exit 2; }
[ "$HOME" = /work/home ] && [ "$TMPDIR" = /work/tmp ]
/usr/local/bin/python -I -B - <<'PY'
import errno
import os
from pathlib import Path
import socket
import stat
import sys

def require(ok, message):
    if not ok:
        raise SystemExit(message)

require(sys.version_info[:3] == (3, 13, 14), "unexpected CPython")
require(os.geteuid() > 0 and os.getegid() > 0, "test container must not run as root")
status = dict(
    line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
    if ":" in line
)
for key in ("CapEff", "CapPrm", "CapBnd", "CapAmb", "CapInh"):
    require(int(status[key].strip(), 16) == 0, "unexpected container capabilities")
require(status["NoNewPrivs"].strip() == "1", "unexpected process privilege policy")
for mount in ("/", "/source", "/wheels"):
    require(os.statvfs(mount).f_flag & os.ST_RDONLY, "a read-only mount is writable")
require(not Path("/var/run/docker.sock").exists(), "Docker socket unexpectedly visible")
for directory in ("/work", "/work/home", "/work/tmp"):
    location = Path(directory)
    mode = location.lstat()
    require(
        location.resolve() == location and stat.S_ISDIR(mode.st_mode)
        and mode.st_uid == os.geteuid() and stat.S_IMODE(mode.st_mode) == 0o700,
        "unsafe CI scratch path",
    )
require(
    not any("TOKEN" in key or "PROXY" in key or "SECRET" in key or key == "REDIS_URL"
            for key in os.environ),
    "unexpected credential or network configuration in tests",
)
require(not Path("/source/.env").exists(), "an actual environment file is mounted")
require({iface for _, iface in socket.if_nameindex()} == {"lo"}, "unexpected network interface")
require(len(Path("/proc/self/net/route").read_text().splitlines()) == 1, "unexpected IPv4 route")
routes = Path("/proc/self/net/ipv6_route")
if routes.exists():
    require(all(line.split()[-1] == "lo" for line in routes.read_text().splitlines()),
            "unexpected IPv6 route")
# RFC5737 documentation address, only after proving interfaces/routes absent.
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.settimeout(0.5)
    result = sock.connect_ex(("192.0.2.1", 9))
require(result in {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EPERM, errno.EACCES},
        "numeric non-loopback transport was not rejected by the isolated kernel")
PY

cd /work
[ ! -e /work/test-receipt.json ] && [ ! -e /work/result.json ]
mkdir -m 700 /work/run /work/db
[ ! -e /work/db/runtime.sqlite3 ] && [ ! -L /work/db/runtime.sqlite3 ]
export DB_PATH=/work/db/runtime.sqlite3
export TATTOO_CI_SCRATCH=/work
export PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PYTHONPATH=/source

/usr/local/bin/python -I -B -m venv /work/venv
PATH=/work/venv/bin:/usr/local/bin:/usr/bin:/bin
export PATH
python -I -B -m pip --isolated --disable-pip-version-check install --no-deps --no-index \
  --find-links=/wheels --require-hashes --only-binary=:all: \
  -r /source/ci/requirements-linux-amd64-cp313.lock
python -I -B -m pip --isolated --disable-pip-version-check check
python -I -B - <<'PY'
from importlib.metadata import version
expected = {"ruff": "0.15.20", "black": "26.5.1", "pytest": "9.1.1", "anyio": "4.15.1"}
if {name: version(name) for name in expected} != expected:
    raise SystemExit("locked tool version mismatch")
PY

cd /source
ruff check --no-cache .
# Configured commands exclude the legacy migration directory; explicitly lint it.
ruff check --no-cache migrations/versions/*.py
black --no-cache --check .
# Older migration versions are excluded from baseline Black formatting;
# explicitly verify the current reviewed notice revision as well.
black --no-cache --force-exclude '(^$)' --check \
  migrations/versions/f1b6d3097e4c_add_booking_notices.py

cd /work/run
python -B -m pytest -c /source/pyproject.toml /source/tests \
  --basetemp=/work/pytest -p no:cacheprovider -p anyio.pytest_plugin \
  -p ci.pytest_backend --strict-markers --strict-config --ci-result=/work/test-receipt.json -q
python -B /source/ci/check_migration_recovery.py
python -I -B - <<'PY'
import json
from pathlib import Path

path = Path("/work/test-receipt.json")
if not path.is_file() or path.is_symlink() or path.stat().st_size > 512:
    raise SystemExit("missing validated test receipt")
with path.open(encoding="utf-8") as evidence:
    receipt = json.load(evidence)
if set(receipt) != {"backend", "count", "inventory_sha256", "pytest"}:
    raise SystemExit("invalid test receipt schema")
if receipt["count"] != 184 or receipt["backend"] != "asyncio" or receipt["pytest"] != "9.1.1":
    raise SystemExit("test receipt does not match the reviewed gate")
receipt.update(black="26.5.1", ruff="0.15.20", python="3.13.14", migration="exit79-restored")
with Path("/work/result.json").open("x", encoding="utf-8") as result:
    json.dump(receipt, result, sort_keys=True)
PY
