# Start at power-on

**Not released yet, and never run on a Raspberry Pi.** The files were checked with `systemd-analyze verify` and the programs with stand-ins.

Two services run beside each other:

- **`yard-chorus`** sets the box up and listens. It starts at power-on, before anyone logs in. It needs no screen and no display software.
- **`yard-chorus-screen`** shows the station on an attached screen. Without a screen it starts no browser. It can fail, stop or be missing without any effect on listening.

The microphone opens only when [setup](setup.md) was finished with the household's consent, nobody paused the station, and the clock is right. This holds after every power cut too.

## Install

Nothing here runs by itself. Install the listening packages from the [README](../README.md#listen-on-a-pi) first. Then, as the user who will own the station and from the checkout, with its virtual environment active:

```sh
python -m backyard.service station | sudo tee /etc/systemd/system/yard-chorus.service
sudo systemctl daemon-reload
sudo systemctl enable --now yard-chorus
```

Read the printed file before you go on. Then open the setup page as described in [Setting up a box](setup.md).

**With a screen on Raspberry Pi OS Lite,** which has no desktop, also install the two display programs and the second service. It takes over the first console. A login stays available with Alt+F2.

```sh
sudo apt install cage chromium
python -m backyard.service screen | sudo tee /etc/systemd/system/yard-chorus-screen.service
sudo systemctl daemon-reload
sudo systemctl enable --now yard-chorus-screen
```

**With a screen on Raspberry Pi OS with a desktop,** use an autostart entry instead of the second service. It starts with the next login.

```sh
mkdir -p ~/.config/autostart
python -m backyard.service desktop > ~/.config/autostart/yard-chorus-screen.desktop
```

## With or without a screen

There is nothing to switch. Plug in a screen and it shows the station within a few seconds. Unplug it and the browser ends. Listening goes on either way. For a box that never has a screen, leave out the second service, `cage` and `chromium`.

The screen shows a message when the box is starting, checking the time, paused, or missing its microphone.

### What the screen's browser may reach

The browser gets no way out of the box. It runs without its own updates, sync, reports and background requests. What it still tries goes to a proxy that is not there, and it can look up no names. **So links to other websites do not open on the attached screen,** such as those in the bird guide. Open them on another device.

What remains:

- It tries to reach `www.google.com`, and no connection leaves the box. This was measured for 50 seconds with Chromium on a desktop computer. A Raspberry Pi's own Chromium was not measured, and its package may add other options.
- The rest of Raspberry Pi OS is not covered. It asks for the time and may look for its own updates.

### To check on a Raspberry Pi

The screen's service is not in the `input` group, because that group can read every keyboard. A keyboard and a touchscreen should reach `cage` through `systemd-logind`. **Check on a Pi 4 and a Pi 5, without a desktop, that the screen starts and that a touch, a mouse and a keyboard work.** If they do not, find out why before you add the group again.

## Pause, stop and remove

| To do this | Do that |
| --- | --- |
| Pause listening | **Pause listening** in Settings on any connected phone. No card code is needed. The box's own screen can do it too, after it was connected once with the code. It stays paused after a restart. |
| Listen again | **Turn listening on again** in Settings, with the code from the card |
| Pause from a terminal | `touch ~/.local/state/backyard-wildlife/PAUSE`, and remove that file to go on |
| Stop until the next start | `sudo systemctl stop yard-chorus` |
| Never start again | `sudo systemctl disable --now yard-chorus yard-chorus-screen` |
| Remove both | Disable them, delete the two files in `/etc/systemd/system`, then `sudo systemctl daemon-reload`. With a desktop, delete the autostart entry. |
| See what went wrong | `journalctl -u yard-chorus`. It contains no addresses, codes or birds. |

To delete the household's data as well, choose **Erase this box** in Settings before you remove the services.

## When something fails

- **The microphone is unplugged or fails.** The station tries again after 5, 10, 20 and 40 seconds. Then it stops trying, says so on the screen and in Settings, and goes on when the microphone is back or someone turns listening on again.
- **The program ends unexpectedly.** The system starts it again after 5 seconds. After five failures in ten minutes it stays off until the next power-on, and the screen says that the box is not running.
- **A file is damaged or the memory card is full.** The station goes on where it can. If it cannot start, it says why on the screen and in the log, and tries again every 10 seconds. The microphone is off in that time. [Setting up a box](setup.md#when-something-is-damaged-or-full) lists the cases.
- **The browser ends.** It starts again after 2 seconds, then waits up to 30 seconds between tries.
- **The time is unknown.** A Raspberry Pi learns the time from the internet after each start. Until then the station waits, records nothing and says so.
