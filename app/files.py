"""The files of a service: its unit file, the changes to it, and the scripts it runs. Finds them, reads them, and knows
where a changed one has to go. Nothing here writes: that is app/save.py."""
import os, re, stat

ETC = "/etc/systemd/system"
PACKAGES = ("/usr/", "/lib/", "/bin/", "/sbin/", "/snap/")
LIMIT = 1024 * 1024  # more than this is not a script somebody wrote
EXECS = ("ExecCondition", "ExecStartPre", "ExecStart", "ExecStartPost", "ExecReload", "ExecStop", "ExecStopPost")
SCRIPTS = (".sh", ".bash", ".py", ".pl", ".rb", ".js", ".mjs", ".cjs", ".ts", ".php", ".lua", ".fish", ".zsh")


def user_folder():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "systemd", "user")


def own_folder(user):
    """Unit files in here count instead of the ones with the same name that packages bring."""
    return user_folder() if user else ETC


def package_folders(user):
    if user:
        data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        return ["/etc/systemd/user", os.path.join(data, "systemd/user"), "/usr/local/lib/systemd/user",
                "/usr/lib/systemd/user"]
    return ["/usr/local/lib/systemd/system", "/usr/lib/systemd/system"]


def read(path, cache={}):
    """(bytes, text, why): the text is None when it can't be shown, and then `why` says why."""
    try:
        about = os.stat(path)
        stamp = about.st_mtime_ns, about.st_ctime_ns, about.st_size, about.st_ino
        if path in cache and cache[path][0] == stamp:
            return cache[path][1]
        if not stat.S_ISREG(about.st_mode):
            blocked = os.path.realpath(path) == "/dev/null"
            return None, None, "This file points to nothing, which blocks the service." if blocked else "This is not a normal file."
        if about.st_size > LIMIT:
            return None, None, "This file is too large to show here."
        with open(path, "rb") as file:
            data = file.read()
    except OSError:
        return None, None, "Your account can't read this file."
    found = (None, None, "This is a program, not text.") if b"\0" in data else (data, data.decode("utf-8", "replace"), "")
    if len(cache) > 100:
        cache.clear()
    cache[path] = stamp, found
    return found


def mentioned(props):
    """Paths in the commands of a service, in order: programs, and files given to them."""
    if props.get("RootDirectory") or props.get("RootImage"):
        return []  # the paths are inside another folder or a disk image
    folder = props.get("WorkingDirectory", "").lstrip("!-")
    paths = []
    for key in EXECS:
        for entry in props.get(key) or []:
            program, words = entry[0], entry[1]
            paths.append(program)
            for word in words[1:]:
                if re.search(r"\s", word):  # sh -c "cd /srv && ./run.sh"
                    paths += re.findall(r"(?<![\w.$}-])/[\w./+@:%-]+", word)
                    continue
                word = word.partition("=")[2] if word.startswith("-") and "=" in word else word
                if word.startswith("/"):
                    paths.append(word)
                elif folder.startswith("/") and word and word[0] not in "-$" and len(word) < 256:
                    paths.append(os.path.normpath(os.path.join(folder, word)))
    return list(dict.fromkeys(paths))


def scripts(props):
    """The text files among them, as (path, kind). Programs in machine code are left out."""
    found = []
    for path in mentioned(props):
        if path.startswith(("/dev/", "/proc/", "/sys/", "/run/", "/boot/", "/var/log/")) or not os.path.isfile(path):
            continue
        data, text, why = read(path)
        if text is None and "read" not in why:
            continue
        script = (text or "").startswith("#!") or path.endswith(SCRIPTS)
        found.append((path, "Script" if script else "Used by the command"))
    return found


def attached(props):
    """Everything to show: [{path, kind, data, text, why}], the unit file first, then in the order systemd reads them."""
    paths = [(path, "Change to the unit file" if index else "Unit file")
             for index, path in enumerate([props.get("FragmentPath", "")] + list(props.get("DropInPaths", []))) if path]
    entries = []
    for path, kind in paths + scripts(props):
        data, text, why = read(path)
        entries.append({"path": path, "kind": kind, "data": data, "text": text, "why": why})
    return entries


def is_unit(entry):
    return entry["kind"] in ("Unit file", "Change to the unit file")


def inside(entry):
    """The end of the path of a unit file, from the folder with unit files on: cron.service.d/override.conf."""
    folder, name = os.path.split(entry["path"])
    return name if entry["kind"] == "Unit file" else os.path.join(os.path.basename(folder), name)


def fixed(path):
    """On a disk that can't be written to, such as a snap."""
    try:
        return bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def place(entry, user):
    """(path, note): where a changed version is saved, and what is good to know about that. Without a path, the note says
    why this file can't be edited."""
    if entry["text"] is None:
        return None, entry["why"]
    if entry["data"] != entry["text"].encode():
        return None, "This file has bytes in it that are not text, and saving would damage them."
    real = os.path.realpath(entry["path"])
    if is_unit(entry):
        name = inside(entry)
        if real.startswith("/run/"):
            return None, "systemd made this file by itself and will make it again, so changes to it would be lost."
        if name.startswith("service.d/"):
            return None, "This file counts for all services, not only for this one."
        folder = own_folder(user)
        packaged = real.startswith(PACKAGES) or user and not os.access(real, os.W_OK)
        if packaged:
            return os.path.join(os.path.realpath(folder), name), \
                f"The original stays as it is. Your version goes in {folder} and is used instead, also after updates."
        many = "@." in name and "This is a template: a change counts for every service made from it."
        return real, many or ""
    if fixed(real):
        return None, "This file is on a disk that can't be written to."
    if real.startswith(PACKAGES) and not real.startswith("/usr/local/"):
        return real, "This file came with a package. An update of it can undo your changes."
    return real, ""


def original(entry, user):
    """The package's version of a unit file, if this one is used instead of it."""
    if not is_unit(entry) or os.path.dirname(entry["path"][:-len(inside(entry))]) != own_folder(user):
        return None
    if os.path.islink(entry["path"]) or entry["text"] is None:
        return None
    for folder in package_folders(user):
        path = os.path.join(folder, inside(entry))
        if os.path.isfile(path):
            return path
    return None


def mine(path):
    """Whether this account can save it by itself, without a password."""
    if os.path.lexists(path):
        return os.stat(path).st_uid == os.getuid() and os.access(os.path.dirname(path), os.W_OK)
    folder = os.path.dirname(path)
    while not os.path.isdir(folder):
        folder = os.path.dirname(folder)
    return os.access(folder, os.W_OK)


def rehearse(folder, entries, entry, text):
    """Puts the unit file and its changes in an empty folder, with the new text in it, for systemd to check. Returns the
    unit file's path there."""
    unit = os.path.basename(entries[0]["path"])
    for other in entries:
        if is_unit(other):
            name = os.path.basename(other["path"])
            path = os.path.join(folder, unit if other["kind"] == "Unit file" else os.path.join(unit + ".d", name))
            data = text.encode() if other["path"] == entry["path"] else other["data"]
            if data is not None:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as file:
                    file.write(data)
    return os.path.join(folder, unit)


def mistakes(output, folder, entry):
    """What `systemd-analyze verify` said, in lines to read."""
    found = []
    for line in output.splitlines():
        if match := re.match(re.escape(folder) + r"/([^:]+):(\d+): (.*)", line):
            here = os.path.basename(match[1]) == os.path.basename(entry["path"])
            found.append(f"{'Line' if here else os.path.basename(match[1]) + ', line'} {match[2]}: {match[3]}")
        elif line.strip():
            found.append(line.replace(folder + "/", ""))
    return list(dict.fromkeys(found))


def colors(text, unit):
    """[(start, end, color)] to make it easier to read. Scripts only get dim comments."""
    if len(text) > 200000:
        return []
    found, start = [], 0
    for line in text.split("\n"):
        end = start + len(line)
        if re.match(r"\s*[#;]" if unit else r"\s*#", line):
            found.append((start, end, "dim"))
        elif unit and re.match(r"\s*\[.*\]\s*$", line):
            found += [(start, end, "section"), (start, end, "bold")]
        elif unit and (match := re.match(r"([A-Za-z][\w-]*)(\s*=)", line)):
            found += [(start, start + match.end(1), "key"), (start + match.end(1), start + match.end(2), "dim")]
        start = end + 1
    return found
