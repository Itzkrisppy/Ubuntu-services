<img src="pictures/banner.png" alt="Services: see what runs on your Ubuntu, and why something doesn't">

# Services

![Ubuntu 26.04](https://img.shields.io/badge/Ubuntu%2026.04-E95420?style=flat-square) ![GNOME 50](https://img.shields.io/badge/GNOME%2050-4A86CF?style=flat-square) ![Python and GTK 4](https://img.shields.io/badge/Python%20and%20GTK%204-3776AB?style=flat-square) [![Download](https://img.shields.io/badge/Download-.deb-2ea44f?style=flat-square)](https://github.com/Itzkrisppy/Ubuntu-services/releases/latest/download/krisppy-services.deb)

**See what runs in the background on your Ubuntu, and why something does not run.** Services shows everything
systemd starts: what it is, whether it runs, its log, its unit file and its scripts. Start, stop and fix it right there,
without having to remember commands.

## From "it failed" to "it works"

<img src="pictures/services.gif" alt="A photo backup has failed. The log shows that the backup disk is not plugged in. Once it is, Start makes it run. Then a search for a game server shows its live log.">

A backup failed. The log says why, one click runs it again, and then a look at the game server's live log.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="pictures/dark.png">
  <img src="pictures/light.png" alt="The Services window: a list of services with a failed one on top, and next to it what went wrong">
</picture>

*The services in these pictures are made up.*

- **Failed services come first**, with what went wrong in plain words and the last warnings from the log.
- **The log is live.** Search in it, show only warnings or errors, and copy it.
- **The computer's services and your own**, each with memory, processor use, processes, the next time a timer
  starts it, and what it needs or is needed by.
- **Start, stop and restart** with one click. If that can close your desktop or cut off the network, Services asks first.
- **The unit file and the scripts it runs**, together in one place, with every change to the unit file.
- **Quick edits.** systemd checks a unit file before it is saved. The original of a package is never touched: your
  version is used instead of it, and *Use Original* brings the original back.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="pictures/files-dark.png">
  <img src="pictures/files-light.png" alt="The Files tab: the script that a service runs, with a button to edit it">
</picture>

Made for Ubuntu 26.04 with its standard desktop (GNOME).

## Install

**[Download krisppy-services.deb](https://github.com/Itzkrisppy/Ubuntu-services/releases/latest/download/krisppy-services.deb)**,
double-click it and choose Install. Or in a terminal:

```bash
sudo apt install ~/Downloads/krisppy-services.deb
```

That is all: everything it uses is already on a fresh Ubuntu, so nothing else is downloaded. **Services** is then in
your apps.

## Use

| Command | |
|---|---|
| `krisppy-services` | open the window |
| `krisppy-services cron` | open it at that service |
| `krisppy-services --user pipewire` | the same, for a service of your own account |

| Key | |
|---|---|
| Just type, or Ctrl+F | Search by name, other name or description |
| Alt+1, Alt+2, Alt+3 | Overview, log, files |
| Ctrl+S | Save, while you edit a file |
| Ctrl+1, Ctrl+2 | The computer's services, your own |
| Ctrl+Shift+C | Copy the service's name |
| Ctrl+R | Look again now; it also keeps itself up to date |

Not in the list: templates such as `getty@.service`, which only become a service once something starts one, and
services that others mention but that are not installed.

**Passwords.** Services runs as you. Ubuntu asks for an administrator's password when you start or stop a service of the
computer, or save a file that is not yours. Your own services need no password. The only part that ever runs as
administrator is [app/save.py](app/save.py), which saves that one file.

**Scripts** are saved in place. If one came with a package, an update of the package can undo your change; Services says
so before you edit it. Programs that are not text are not shown.

An account that is not an administrator may not see every log message. Services says so when that is the case.

## Uninstall

```bash
sudo apt remove krisppy-services
```

## How it is made

The window is `app/services.py`, its right side `app/detail.py`, and looking at and editing files `app/editor.py`. What it
asks systemd is in `app/systemd.py`, the log in `app/journal.py`, which files belong to a service in `app/files.py`, and
every state and error in words in `app/wording.py`. The version is in `VERSION`.

`python3 app/services.py` runs it without installing, `python3 -m unittest discover tests` tests it, `./build.sh` makes
the package, and `./install.sh` makes and installs it.

It uses only what comes with Ubuntu Desktop: Python with its standard library, GTK 4, libadwaita and polkit.

## More for your Ubuntu

- [**Paint**](https://github.com/Itzkrisppy/Ubuntu-paint): mark up a screenshot and paste it
- [**Liquid Glass**](https://github.com/Itzkrisppy/Ubuntu-liquid-glass): a glass dock and top bar

## License

© 2026 Itzkrisppy. All rights reserved. You may download and use Services for free, as it is. You may not change it, sell
it, or share copies of it without written permission. The full text is in [LICENSE](LICENSE).
