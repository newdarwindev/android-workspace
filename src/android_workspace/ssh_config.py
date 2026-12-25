"""Create the per-user SSH identity on demand without changing SSH config."""

import fcntl
import os
import subprocess
from pathlib import Path


SSH_KEYGEN = "/usr/bin/ssh-keygen"


def ensure_client_key(path):
    """Return a valid Ed25519 private key path, generating it only if absent.

    Existing keys are retained. A public-only remnant is treated as an error
    rather than replacing the public identity with a new private key.
    """
    path = Path(path).expanduser()
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink() or path.is_symlink() or path.with_suffix(".pub").is_symlink():
        raise ValueError("SSH key paths must be regular user-owned files")
    lock_path = directory / (path.name + ".lock")
    flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        if hasattr(os, "getuid") and os.fstat(fd).st_uid != os.getuid():
            raise ValueError("SSH key directory is not owned by the current user")
        if hasattr(os, "getuid") and directory.stat().st_uid != os.getuid():
            raise ValueError("SSH key directory is not owned by the current user")
        public = path.with_suffix(".pub")
        if path.exists() and not path.is_file():
            raise ValueError("SSH private key path is not a regular file")
        if public.exists() and not public.is_file():
            raise ValueError("SSH public key path is not a regular file")
        if not path.exists():
            if public.exists():
                raise ValueError("SSH public key exists without its private key; refusing to replace it")
            try:
                subprocess.run(
                    [SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "android-workspace", "-f", str(path)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    check=True,
                    timeout=12,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                path.unlink(missing_ok=True)
                public.unlink(missing_ok=True)
                raise ValueError("Could not create the local Android Workspace SSH key") from exc
        os.chmod(path, 0o600)
        try:
            result = subprocess.run(
                [SSH_KEYGEN, "-y", "-f", str(path)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=True,
                timeout=12,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not verify the local Android Workspace SSH key") from exc
        derived = result.stdout.strip().split()
        if len(derived) < 2 or derived[0] != "ssh-ed25519":
            raise ValueError("The local Android Workspace SSH key is not Ed25519")
        line = "ssh-ed25519 " + derived[1] + " android-workspace\n"
        if public.exists():
            saved = public.read_text("ascii").split()
            if len(saved) < 2 or saved[:2] != derived[:2]:
                raise ValueError("SSH public and private keys do not match")
            os.chmod(public, 0o644)
        else:
            fd_pub = os.open(public, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
            try:
                with os.fdopen(fd_pub, "w", encoding="ascii") as target:
                    target.write(line)
            except Exception:
                public.unlink(missing_ok=True)
                raise
        return path
    finally:
        os.close(fd)
