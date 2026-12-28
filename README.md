# Services

**See what runs in the background on your Ubuntu, and why something does not run.** Services shows everything
systemd starts: what it is, whether it runs, its log and its unit file, without having to remember commands.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="pictures/dark.png">
  <img src="pictures/light.png" alt="The Services window: a list of services with a failed one on top, and next to it what went wrong">
</picture>

*The services in this picture are made up.*

- **Failed services come first**, with what went wrong in plain words and the last warnings from the log.
- **The log is live.** Search in it, show only warnings or errors, and copy it.
- **The computer's services and your own**, each with memory, processor use, processes, the next time a timer
  starts it, and what it needs or is needed by.
- **The unit file with every change to it**, in the order systemd reads them.
- **It only looks.** Services never starts, stops or changes anything, and never asks for your password. To do that
  yourself, the ⋮ menu copies the right command, such as `sudo systemctl restart cron.service`.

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
| Alt+1, Alt+2, Alt+3 | Overview, log, unit file |
| Ctrl+1, Ctrl+2 | The computer's services, your own |
| Ctrl+Shift+C | Copy the service's name |
| Ctrl+R | Look again now; it also keeps itself up to date |

Not in the list: templates such as `getty@.service`, which only become a service once something starts one, and
services that others mention but that are not installed.

An account that is not an administrator may not see every log message. Services says so when that is the case.

## Uninstall

```bash
sudo apt remove krisppy-services
```

## Working on it

The window is `app/services.py`, its right side `app/detail.py`. What it asks systemd is in `app/systemd.py`, the log
in `app/journal.py`, and every state and error in words in `app/wording.py`. The version is in `VERSION`.

To try a change without installing it: `python3 app/services.py`. To test: `python3 -m unittest discover tests`. To make
the package: `./build.sh`; `./install.sh` makes and installs it.

It uses only what comes with Ubuntu Desktop: Python with its standard library, GTK 4 and libadwaita. Keep it that way.
