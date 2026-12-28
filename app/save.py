#!/usr/bin/python3 -I
"""Saves one file of a service. For files that belong to the computer, Services runs this with pkexec, so Ubuntu asks for a
password first. That is the only part of Services that runs as root, and it does nothing else than what is in this file.

save.py PATH   reads a line of JSON, {"old": SHA-256 of the file as it was, or null for a new file, "remove": bool,
               "reload": bool}, and after it the new text
"""
import hashlib, json, os, secrets, stat, subprocess, sys

OWN = "/etc/systemd/system/"  # where the administrator's unit files go: they count instead of the ones from packages
LIMIT = 2 * 1024 * 1024


class Refused(Exception):
    """Nothing was changed. The text says why, for the person who wanted to save."""


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def opened(path):
    """The folder of the file, held open, so that nobody can put another folder in its place while this runs."""
    folder = os.path.dirname(path)
    try:
        handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise Refused("The folder of this file is gone.")
    if os.readlink(f"/proc/self/fd/{handle}") != folder:
        os.close(handle)
        raise Refused("The path of this file goes through a link.")
    return handle


def current(name, folder, old):
    """The file as it is now, open, if it is still the one that was edited."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        raise Refused("The file is gone.")
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise Refused("This is not a normal file.")
        with os.fdopen(os.dup(handle), "rb") as file:
            if fingerprint(file.read()) != old:
                raise Refused("Something else has changed this file in the meantime.")
    except BaseException:
        os.close(handle)
        raise
    return handle


def write(path, data, old):
    """Replaces the file in one step, so there is never half a file. Owner and permissions stay as they were."""
    if old is None:
        os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
    folder = opened(path)
    name = os.path.basename(path)
    draft = f".{name[:100]}.{secrets.token_hex(6)}"
    before = None
    try:
        if old is not None:
            before = current(name, folder, old)
        handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(data)
                file.flush()
                if before is None:
                    os.fchmod(handle, 0o644)
                else:
                    was = os.fstat(before)
                    os.fchown(handle, was.st_uid, was.st_gid)
                    for key in os.listxattr(before):
                        if key.startswith(("user.", "system.posix_acl_")):
                            os.setxattr(handle, key, os.getxattr(before, key))
                    os.fchmod(handle, was.st_mode & 0o777)
                os.fsync(handle)
            if before is None:
                try:
                    os.link(draft, name, src_dir_fd=folder, dst_dir_fd=folder)  # unlike a rename, never over another file
                except FileExistsError:
                    raise Refused("There is already a file with this name.")
                os.unlink(draft, dir_fd=folder)
            else:
                os.rename(draft, name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            try:
                os.unlink(draft, dir_fd=folder)
            except FileNotFoundError:
                pass
            raise
        os.fsync(folder)
    finally:
        if before is not None:
            os.close(before)
        os.close(folder)


def remove(path, old):
    folder = opened(path)
    try:
        os.close(current(os.path.basename(path), folder, old))
        os.unlink(os.path.basename(path), dir_fd=folder)
    finally:
        os.close(folder)


def main(path, stream, own=OWN):
    try:
        order = json.loads(stream.readline(4096))
        data = stream.read(LIMIT + 1)
        if path != os.path.realpath(path) or not os.path.isabs(path):
            raise Refused("The path of this file goes through a link.")
        if len(data) > LIMIT:
            raise Refused("This is too large.")
        if (order["old"] is None or order["remove"]) and not path.startswith(own):
            raise Refused(f"New files can only be made in {own}, and only files there can be deleted.")
        if order["remove"]:
            remove(path, order["old"])
        else:
            write(path, data, order["old"])
    except Refused as why:
        print(why)
        return 3
    except OSError as error:
        print(error.strerror or error)
        return 3
    if order["reload"] and subprocess.run(["/usr/bin/systemctl", "daemon-reload"]).returncode:
        return 4  # saved, but systemd has not read it
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.stdin.buffer))
