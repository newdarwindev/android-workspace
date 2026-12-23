"""A non-executable compressed helper for faster handoff on enrolled phones."""
import gzip
import hashlib
import secrets
import subprocess
from functools import lru_cache

from phones import ADB, DeviceError, adb_env


@lru_cache(maxsize=4)
def payload(binary, mtime):
    data = gzip.compress(binary.read_bytes(), compresslevel=6, mtime=0)
    digest = hashlib.sha256(data).hexdigest()
    return data, digest, f"/data/local/tmp/aw-transport-{digest}.gz"


def prepare(phone, binary):
    data, digest, path = payload(binary, binary.stat().st_mtime_ns)
    verify = (f'test -f {path} && test ! -L {path} && '
              f'test "$(sha256sum {path} | cut -d " " -f 1)" = "{digest}"')
    if phone.shell(verify, check=False).returncode == 0:
        return path
    temp = path + "." + secrets.token_hex(12)
    cmd = (
        "umask 077; set -C; "
        f"trap 'rm -f {temp}' EXIT; "
        f"cat > {temp} && chmod 600 {temp} && "
        f'test "$(sha256sum {temp} | cut -d " " -f 1)" = "{digest}" && '
        f"mv -n {temp} {path} && {verify}"
    )
    r = subprocess.run(
        [ADB, "-t", phone.tid, "shell", "-T", "-e", "none", cmd], env=adb_env(),
        input=data, capture_output=True, timeout=28,
    )
    if r.returncode:
        raise DeviceError("Cannot verify the compressed SSH helper on the phone.")
    return path


def stage(phone, binary, remote):
    path = prepare(phone, binary)
    # Reject a substituted archive. The caller checks the expanded bytes again
    # against the installed binary before enabling execution.
    _, digest, _ = payload(binary, binary.stat().st_mtime_ns)
    phone.shell(
        f'umask 077; set -C; test ! -L {path} && '
        f'test "$(sha256sum {path} | cut -d " " -f 1)" = "{digest}" && '
        f'gzip -dc {path} > {remote}', timeout=10,
    )
