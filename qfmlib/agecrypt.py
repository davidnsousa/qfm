"""Encrypting single files with a password, through age (https://age-encryption.org): the same
`age -p` / `age -d` you'd type in a terminal, so a file qfm encrypts opens wherever age runs.

age reads passphrases only from a terminal, never from a pipe, so it runs here on a pseudo-terminal
of its own (in a new session, so it can't reach a terminal qfm was started from) and the password
is typed into that when age asks. It never goes on a command line or into the environment."""

import os
import pty
import select
import shutil
import subprocess

SUFFIX = ".age"
HELP_INSTALL = "Encrypting needs age - install it (sudo pacman -S age) or run qfm's install.sh again"


class Error(Exception):
    pass


class WrongPassword(Error):
    pass


def program():
    """The age program, or None."""
    return shutil.which("age")


def is_encrypted(name):
    return name.lower().endswith(SUFFIX) and len(name) > len(SUFFIX)


def encrypt(source, target, password):
    """Encrypt the file source into target (which mustn't exist) with password."""
    _age(["--passphrase"], source, target, password)


def decrypt(source, target, password):
    """Decrypt the age file source into target (which mustn't exist). WrongPassword if it isn't
    the password."""
    _age(["--decrypt"], source, target, password)


def _age(options, source, target, password):
    age = program()
    if age is None:
        raise Error(HELP_INSTALL)
    part = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}.part")
    master, slave = pty.openpty()
    try:
        process = subprocess.Popen([age, *options, "--output", part, source], stdin=slave, stdout=slave,
                                   stderr=slave, start_new_session=True)
    except OSError as err:
        os.close(master)
        raise Error(f"Could not run age: {err.strerror or err}")
    finally:
        os.close(slave)
    output, typed = b"", 0
    try:
        while True:
            ready, _, _ = select.select([master], [], [], 0.2)
            if not ready:
                if process.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:         # (EIO: age has finished and closed its terminal)
                break
            if not chunk:
                break
            output += chunk
            # each "…passphrase…:" prompt (encrypting asks twice, to confirm) gets the password
            if output.rstrip().endswith(b":") and output.lower().count(b"passphrase") > typed:
                os.write(master, password.encode() + b"\n")
                typed += 1
        process.wait()
    except BaseException:
        process.kill()
        process.wait()
        _remove(part)
        raise
    finally:
        os.close(master)
    if process.returncode != 0:
        _remove(part)
        raise _error_of(output.decode(errors="replace"))
    try:
        shutil.copymode(source, part)
        if os.path.lexists(target):
            raise Error(f"{os.path.basename(target)} appeared meanwhile")
        os.rename(part, target)
    except BaseException:
        _remove(part)
        raise


def _error_of(output):
    """What went wrong, from age's output."""
    lines = [line.strip() for line in output.replace("\r", "").splitlines() if line.strip()]
    errors = [line.split("error:", 1)[1].strip() for line in lines if "error:" in line]
    text = errors[0] if errors else (lines[-1] if lines else "age failed")
    if "incorrect passphrase" in text or "no identity matched" in text:
        return WrongPassword("Wrong password")
    if "header" in text:
        return Error("It isn't an age file (or it's damaged)")
    if "identity" in text and "passphrase" not in text:
        return Error("It was encrypted with a key, not a password - decrypt it with age -d -i <key file>")
    return Error(text)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
