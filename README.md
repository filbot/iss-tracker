# ISS Tracker Display

A Raspberry Pi display that tracks the International Space Station in real time. It shows a rotating 3D globe with the ISS position and live telemetry on a 3.5" screen, and can switch to a list of everyone currently in space.

![The ISS Tracker running in its case, showing the globe over Australia with latitude, longitude, altitude, and speed readouts](docs/iss-tracker.jpg)

**How hard is it?** You'll type a few commands into a terminal and wait for some installs. The screen plugs straight onto the Pi, so there's no wiring unless you add the optional toggle switch. No API keys or accounts are needed. If you've never used a terminal before, read [New to the command line?](#new-to-the-command-line) first.

## Features

- A spinning 3D globe with a marker that follows the ISS
- Live latitude, longitude, altitude, speed, and the continent, ocean, or sea below
- A countdown to the next time the ISS passes over your home
- The position is calculated on the Pi itself, so it keeps tracking through internet outages
- A People in Space view listing every astronaut in orbit and their spacecraft
- An optional toggle switch to flip between the two views
- Runs 24/7: starts on boot and restarts itself if anything goes wrong

---

## What you'll need

| Part | Notes |
|------|-------|
| **Raspberry Pi** | Model 3B or newer |
| **microSD card** | 8 GB or larger, with Raspberry Pi OS **Bookworm or newer** installed using [Raspberry Pi Imager](https://www.raspberrypi.com/software/). Older versions don't have the Python 3.11 this app needs. |
| **Display** | [Waveshare 3.5" RPi LCD **(F)**](https://www.waveshare.com/3.5inch-rpi-lcd-f.htm), 320x480. Get the (F) specifically: other models, such as the (A), use a different display chip and won't work. |
| **Power supply** | The **official Raspberry Pi supply** for your model (5.1 V). Generic phone chargers make the globe stutter; see [Power supply](#power-supply) for why. |
| **Heatsink or fan** *(optional)* | Helps if `vcgencmd get_throttled` shows the Pi slowing itself down from heat. |
| **Toggle switch** *(optional)* | A latching (on/off) switch wired between GPIO 17 and GND to switch views |

---

## New to the command line?

Everything in Setup happens by typing commands into a terminal on the Pi. If that's new to you, the basics below will get you past the problems people most often hit.

### Opening a terminal

On the Pi's desktop, click the terminal icon in the top bar, or press `Ctrl+Alt+T`. To work from another computer instead, connect over SSH with the username and hostname you chose in Raspberry Pi Imager, for example `ssh pi@raspberrypi.local`.

### Running the commands

Copy one line at a time from the grey boxes, paste it into the terminal, and press Enter. In a terminal, paste is right-click and **Paste**, or `Ctrl+Shift+V`; plain `Ctrl+V` won't work. Wait for the prompt to come back before you run the next line, because some steps take a few minutes.

Commands that start with `sudo` may ask for your password. If one does, nothing shows on screen while you type it, which is normal. Type it and press Enter.

### Knowing where you are

The prompt shows which folder you're in. In `pi@raspberrypi:~/iss-tracker $`, the part after the colon is the folder, and `~` means your home folder. Most commands in this guide only work inside the project folder, so if you're not sure where you are, run:

```bash
cd ~/iss-tracker
```

The app runs inside its own Python environment (the `.venv` folder). When it's switched on, the prompt starts with `(.venv)`. If you don't see that, switch it on from inside the project folder:

```bash
source .venv/bin/activate
```

### The program is called `iss-display`

The project folder is `iss-tracker`, but the program you run is `iss-display`. Typing `iss-tracker` gives "command not found".

### When a command fails

Read the last screenful of output. A line containing `ERROR`, or one saying something `failed`, means that step didn't finish, and the steps after it won't work until it does. For example, if `pip install -e .` fails, the `iss-display` command never gets created.

### Updating to the latest version

If you downloaded the project a while ago, update it before you try again. Many install problems have already been fixed:

```bash
cd ~/iss-tracker
git pull
source .venv/bin/activate
pip install -e .
```

The `pip install -e .` line matters even if the app was already installed, because an update can need a library the old version didn't. If the app runs as a service (setup step 8), reload and restart it so it picks up the new version:

```bash
systemctl --user daemon-reload
systemctl --user restart iss-display.service
```

### Starting over

If an install went wrong and you're not sure what state things are in, delete the project folder and download it again. This only removes the app. Your Raspberry Pi OS install and setup steps 1, 2, 3, and 6 stay as they are.

```bash
cd ~
rm -rf ~/iss-tracker
```

Then follow [Setup](#setup) again from [step 4](#4-download-and-install-the-app).

### Looking up an error

This project doesn't offer individual support, but most setup errors have been hit by someone before, and a search or an AI assistant can usually explain them.

In a search engine, search for the most specific error line in quotes, plus a few words about what you were doing. Leave out anything particular to your Pi, like your username or folder path. For example:

```text
raspberry pi pip install "meson.build" "import numpy as np; print(np.__version__)" failed
```

To ask an AI assistant such as ChatGPT, Claude, or Gemini, first print your Pi model, operating system, and Python version:

```bash
cat /proc/device-tree/model; echo; grep PRETTY_NAME /etc/os-release; python3 --version
```

Then copy the message below, replace each part in square brackets, and paste it into the assistant:

```text
I'm setting up the ISS Tracker Display from https://github.com/filbot/iss-tracker on a Raspberry Pi. I'm new to Linux and the command line, so please give me exact commands to copy and explain what each one does.

My system:
[paste the output of the command above]

I was following this step of the README:
[for example: step 4, Download and install the app]

I ran this command:
[paste the command]

And got this output:
[paste the complete output, not just the last line]

What went wrong, and how do I fix it?
```

---

## Setup

Run the commands below in a terminal on the Pi, either directly with a keyboard and monitor or over SSH from another computer.

### 1. Turn on SPI

SPI is the connection the Pi uses to talk to the display. Open the configuration tool:

```bash
sudo raspi-config
```

Go to **Interface Options**, then **SPI**, and choose **Yes** to enable it.

### 2. Install system packages

```bash
sudo apt install python3-dev swig liblgpio-dev fonts-b612
```

### 3. Increase the SPI buffer size

Each frame sent to the display is 307 KB, but the Pi's default SPI buffer only holds 4 KB. This step is required, and it reboots the Pi:

```bash
echo 'options spidev bufsiz=307200' | sudo tee /etc/modprobe.d/spidev.conf
sudo reboot
```

### 4. Download and install the app

Run these from your home folder. The boot service in step 8 expects the project at `~/iss-tracker`.

```bash
cd ~
git clone https://github.com/filbot/iss-tracker.git
cd iss-tracker
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

The `source .venv/bin/activate` line turns on the app's private Python environment (a "venv"), and it only lasts for the current terminal session. If you open a new terminal later, run `cd ~/iss-tracker && source .venv/bin/activate` again before using `iss-display`.

### 5. Create the settings file

```bash
cp .env.example .env
```

The defaults work as-is. The one setting worth adding is where you live, so the display can count down to the next pass over your home. One command sets it from a city, a zip code or coordinates, for example `iss-set-location "Portland, OR"`; see [Setting your home location](#setting-your-home-location). Everything else, such as pin numbers, is covered in [Configuration](#configuration).

### 6. Give your user access to the pins

GPIO is the row of pins on the Pi that the display and switch connect to.

```bash
sudo usermod -a -G gpio,spi $USER
```

Log out and back in for this to take effect.

### 7. Run it

```bash
iss-display
```

The screen flashes red for a second, and the globe appears a few seconds later. Press `Ctrl+C` to stop.

To try it without the display attached, generate preview images in `var/previews/` instead (it keeps the latest 100):

```bash
iss-display --preview-only
```

### 8. Start automatically on boot

This sets the app up as a background service (using systemd, the Pi's built-in service manager) so it starts whenever the Pi powers on:

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/iss-tracker/deploy/iss-display.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable iss-display.service
sudo loginctl enable-linger $USER
systemctl --user start iss-display.service
```

The service restarts the app if it crashes or stops responding, and turns the backlight off cleanly when stopped. Useful commands:

```bash
systemctl --user status iss-display       # Is it running?
journalctl --user -u iss-display -f       # Watch the live log (Ctrl+C to exit)
systemctl --user restart iss-display      # Restart, e.g. after editing .env
systemctl --user stop iss-display         # Stop
```

### 9. Optional: automatic Wi-Fi recovery

If the display runs unattended, this script installs safeguards that bring the Pi back online on its own when Wi-Fi drops, rebooting as a last resort:

```bash
cd ~/iss-tracker/deploy
sudo ./install-system.sh
```

See [System resilience](#system-resilience) for what it installs.

---

## Using the display

### ISS Tracker view

The default view is a rotating globe with a glowing marker at the ISS position. Bars at the top and bottom show:

| Label | Meaning |
|-------|---------|
| **LAT / LON** | Latitude and longitude below the ISS |
| **OVER** | The continent, ocean, or sea below the ISS |
| **ALT** | Altitude in km |
| **VEL** | Speed in km/h |
| **NEXT PASS** | Time until the ISS next rises over your home, like `5h07m` or `12m34s`, and `IN VIEW` while it's up. Needs your [home location](#setting-your-home-location). |
| **UTC** | Shown in place of NEXT PASS when no home location is set: the time in UTC, the time zone the ISS runs on |

The app doesn't ask the internet where the ISS is. Every two hours it downloads the station's orbit data, a few lines of numbers describing its path, and from those and the Pi's clock it calculates the position itself, many times a second.

If the internet connection drops, the marker keeps tracking from the orbit data it already has, which is saved on the SD card and survives restarts. After a full day without a refresh, **OVER** changes to an amber **NO LINK** warning: the position is still a good estimate, but it slowly drifts from the truth, by up to a couple of degrees a day if the station has fired its engines since.

The calculation needs the right time, and the Pi has no clock battery, so after a power cut it relies on the internet to set its clock. Until it has both the orbit data and the right time, the globe turns with no marker, the readings show `--`, and **OVER** shows **NO LINK**. With a working connection that takes a few seconds after boot.

### Setting your home location

Tell the app where you are and the bottom-right corner counts down to the station's next pass over you. With the venv active, run `iss-set-location` with a city and state, a zip or postal code, or a latitude and longitude:

```bash
iss-set-location "Portland, OR"
```

```bash
iss-set-location 97201 --country us
```

```bash
iss-set-location 45.52 -122.68
```

Keep the quotes around a place name. Run it with nothing after it and it asks where you are. The command saves the location in `.env` and prints what it chose, so you can check it found the right place. Then restart the app to use it:

```bash
systemctl --user restart iss-display
```

If more than one place matches, such as the many Springfields or a postal code used in several countries, it lists them and asks which you meant. Adding the state or `--country` followed by a two-letter country code narrows the list. `iss-set-location --show` prints the current location and `iss-set-location --clear` removes it.

A place name or postal code is sent to [OpenStreetMap](https://nominatim.openstreetmap.org) to be looked up, and the result is rounded to about a kilometre. If you'd rather not send anything, give a latitude and longitude: those are saved as typed and nothing leaves the Pi. North and east are positive, south and west are negative, or use letters, as in `45.52N 122.68W`. To find yours, right-click your location in Google Maps or OpenStreetMap and copy the two numbers shown. Two decimal places is plenty.

The command only edits two lines in `.env`, which you can also set by hand:

```bash
HOME_LAT=45.52
HOME_LON=-122.68
```

The app itself never sends your location anywhere. It is only used for the pass calculation on the Pi.

A pass starts when the station climbs 10° above your horizon, about the width of a fist held at arm's length, and ends when it drops back below. A pass lasts up to seven minutes. Passes come a few at a time, about 90 minutes apart, and then there can be a wait of 15 hours or more before the next run. While one is under way the countdown reads `IN VIEW`, and on the globe the marker is close to your part of the world.

`IN VIEW` means the station is above your horizon, not that you can see it. It's only visible to the naked eye near dawn or dusk, when your sky is dark but the station, 400 km up, is still in sunlight. The countdown includes every pass, day or night.

North of about 64° or south of about −64° the station never climbs that high, so the corner shows the UTC clock instead.

### People in Space view

A list of everyone currently in orbit, grouped by where they are: the ISS first, then Tiangong, then any spacecraft flying by itself. Each group shows its head count, and each row shows a name and the spacecraft that person launched on. The bar at the top shows how many people and spacecraft are in orbit and the current ISS expedition number.

The list refreshes every 5 minutes, and the bottom line shows how old it is. Rows get tighter as the list grows, so a busy day still fits, and long names are shortened with `…`. If the list hasn't refreshed for 15 minutes, the bottom line turns amber and starts with **NO LINK**. Before the first list arrives, the view shows **NO DATA**.

### Switching views

With a latching switch wired between **GPIO 17** and **GND**, opening the switch shows the ISS Tracker and closing it shows People in Space. Without a switch, the ISS Tracker is always shown. You can change the pin with `GPIO_TOGGLE` in `.env`.

If your switch is already mounted and you'd rather the closed position showed the ISS Tracker, set `TOGGLE_INVERT=true` in `.env` and restart the app. That swaps the two positions.

### Turning it off

The display is meant to stay on, and it has no power button. Pulling the plug usually does no harm, but if the Pi happens to be writing to the SD card at that moment the card can be damaged. When you can, shut it down first:

```bash
sudo shutdown -h now
```

The screen goes dark straight away. Wait about 20 seconds, or until the green light on the Pi stops blinking, then unplug it. Plug it back in to start it again.

To shut down without logging in, you can add a push button. Wire a momentary button (one that only connects while you hold it) between **GPIO 3** (pin 5) and **GND** (pin 6), then turn on the Pi's built-in shutdown button support and reboot:

```bash
echo 'dtoverlay=gpio-shutdown' | sudo tee -a /boot/firmware/config.txt
sudo reboot
```

Pressing the button now shuts the Pi down safely. Pressing it again while the Pi is off but still plugged in starts it back up.

---

## Troubleshooting

**`pip install -e .` says the folder "does not appear to be a Python project"**
You're not inside the project folder. Run `cd ~/iss-tracker` first; `ls` there should list `pyproject.toml`.

**`pip install -e .` fails with an error mentioning `meson.build` or `numpy`**
Your copy is out of date. Older versions also installed the mapping libraries Cartopy and matplotlib, and building those on the Pi fails on some systems. Current versions don't need them. [Update to the latest version](#updating-to-the-latest-version), and if the error comes back, [start over](#starting-over).

**`iss-display: command not found`**
The venv isn't active in this terminal. Run `cd ~/iss-tracker && source .venv/bin/activate`, then try again. If it still isn't found, `pip install -e .` probably didn't finish; run it again and check the end of its output.

**`iss-set-location: command not found`**
Activate the venv as above. If the app was installed before this command existed, run `pip install -e .` once more to create it.

**`iss-set-location` says the place lookup failed**
It couldn't reach OpenStreetMap, which looks up place names and postal codes. Check the Pi's connection and try again, or give a latitude and longitude, which needs no lookup: `iss-set-location 45.52 -122.68`.

**`iss-tracker: command not found`**
The program is called `iss-display`. `iss-tracker` is only the folder name.

**Display doesn't work with a different Waveshare model**
This code only supports the Waveshare 3.5" RPi LCD (F). Other models, such as the (A), use a different display controller (this code drives the ST7796S on the (F)).

**Display is blank or freezes after a few seconds**
The SPI buffer is probably still at the 4 KB default. Redo [step 3](#3-increase-the-spi-buffer-size) and reboot.

**Globe rotation is slow or jittery**
Almost always the power supply or heat. Run `vcgencmd get_throttled`. Anything other than `throttled=0x0` means the Pi has slowed itself down: bit 0 or 16 set (like `0x50005`) means it's short on power, so use the official 5.1 V supply with a short, thick cable. Bit 1 or 17 set (like `0x20002`) usually means it's running too hot, so add a heatsink or fan. See [Power supply](#power-supply) for more.

**OVER shows NO LINK**
Either the app hasn't been able to refresh the orbit data for a day, or it has just started and is still waiting for the orbit data or for the Pi's clock to be set. It clears by itself once the Pi is back online. To check the connection, run `curl 'https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE'`, which should print three lines starting with `ISS (ZARYA)`. To check the clock, run `timedatectl`, which should say `System clock synchronized: yes`. If both are fine and NO LINK stays, look for the reason in the log with `journalctl --user -u iss-display -n 50`. If the `curl` command fails or hangs, the Pi has lost its connection. Check your Wi-Fi, then run [step 9](#9-optional-automatic-wi-fi-recovery) so the Pi recovers from dropouts without being unplugged. A weak power supply can also knock Wi-Fi out, so run `vcgencmd get_throttled` and see [Power supply](#power-supply) if it shows anything other than `throttled=0x0`.

**App exits with `No module named 'sgp4'`**
You updated with `git pull` but didn't reinstall. Run `cd ~/iss-tracker && source .venv/bin/activate && pip install -e .`, then start the app again.

**Permission denied on SPI or GPIO**
Redo [step 6](#6-give-your-user-access-to-the-pins), then log out and back in.

**App exits with "rendered for different [globe] settings"**
The globe frames don't match `theme.toml`, usually after a `[globe]` edit. Render them again as described in [Globe frames](#globe-frames).

**App exits with a `ThemeError`**
`theme.toml` has a mistake in it. The last line of the error names the file and the setting, for example `ocean_color in [globe] must be a color like [255, 128, 0]`. Fix that line and start the app again. A misspelled setting name isn't an error: the app logs `Unknown theme setting` and carries on with the default.

**Service won't start or keeps restarting**
Check the log: `journalctl --user -u iss-display -f`. If the display can't be initialized, the app exits so systemd can retry; look for the error just before each restart.

---

## Configuration

### Settings (`.env`)

| Variable | Default | Description |
|----------|---------|-------------|
| `ISS_TLE_URL` | `https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE` | Where the ISS orbit data is downloaded from. It can return plain two-line elements or JSON with `line1` and `line2` fields. |
| `ISS_STATE_DIR` | `var` | Where the downloaded orbit data is kept between restarts |
| `HOME_LAT` | *(unset)* | Your latitude in decimal degrees, north positive. Set it together with `HOME_LON` to get the NEXT PASS countdown. `iss-set-location` writes both for you. |
| `HOME_LON` | *(unset)* | Your longitude in decimal degrees, east positive |
| `GPIO_DC` | `22` | LCD data/command pin |
| `GPIO_RST` | `27` | LCD reset pin |
| `GPIO_BL` | `18` | LCD backlight pin |
| `GPIO_TOGGLE` | `17` | View toggle switch pin |
| `TOGGLE_INVERT` | `false` | Set to `true` to swap the switch positions, so closed shows the ISS Tracker and open shows People in Space. Leave it `false` if you have no switch. |
| `SPI_BUS` | `0` | SPI bus the display is on |
| `SPI_DEVICE` | `0` | SPI chip select the display is on |
| `SPI_SPEED_HZ` | `48000000` | SPI clock speed. 66.7 MHz is verified on the author's unit with a pinned 400 MHz core clock, but it varies by panel; validate with `bench/display_bench.py` before raising it. See [SPI bandwidth](#spi-bandwidth). |
| `PREVIEW_ONLY` | `false` | Set to `true` to generate PNGs instead of driving the LCD |
| `ISS_PREVIEW_DIR` | `var/previews` | Where preview PNGs go |
| `ISS_LOG_LEVEL` | `INFO` | Log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `ISS_PERF_LOG` | *(off)* | Set to `1` to record frame render times. Send the process `SIGUSR1` (`kill -USR1 <pid>`) to log p50/p95/p99/max. |

`ISS_API_URL` and `N2YO_API_KEY` from earlier versions are no longer used. You can delete them from `.env`, or leave them; they're ignored.

### Look and feel (`theme.toml`)

Colors, fonts, and layout all live in `theme.toml` in the project folder, so you can restyle the display without touching code.

Colors are `[R, G, B]` values from 0 to 255. The default theme follows Boeing Primary Flight Display conventions: green labels, white values, magenta markers.

```toml
# Example: change the ocean color
[globe]
ocean_color = [62, 160, 206]

# Example: make all HUD labels cyan
[hud.label]
color = [0, 255, 255]
```

Styles cascade from the HUD base, to each bar, to individual elements, so you can set a style broadly and override it where needed. Delete any line to fall back to the built-in default.

If you customised `theme.toml` in an earlier version, two names have changed. The bottom-right cell is now `[hud.bottom.next_pass]`, not `[hud.bottom.age]`, and the amber of the NO LINK warning is `caution_color` under `[hud]`. The old names are ignored with a warning in the log.

The globe is rendered ahead of time, so after changing any `[globe]` setting you need to render it again on a computer with Cartopy installed. See [Globe frames](#globe-frames). `map_resolution` sets the coastline detail from Natural Earth: `110m` (the default), `50m`, or `10m`. On the 3.5" panel, `50m` coastlines look noisier than `110m`.

### Data sources

The app uses free, public sources. No registration or API key is needed.

| Source | Purpose | How often |
|--------|---------|-----------|
| [CelesTrak](https://celestrak.org) | ISS orbit data | Every 2 hours |
| [Where the ISS at?](https://wheretheiss.at) | ISS orbit data, if CelesTrak can't be reached | Only as a fallback |
| [International Space Station APIs](https://github.com/corquaid/international-space-station-APIs) | People in Space | Every 5 minutes |
| [OpenStreetMap Nominatim](https://nominatim.openstreetmap.org) | Finding a place name or postal code for `iss-set-location` | Only when you run that command with one |

If a download fails, the app retries after 30 seconds and then at growing intervals, up to 15 minutes apart, while it carries on with the orbit data it has.

---

## Technical notes

### How the position is calculated

The orbit data is a two-line element set (TLE): the standard, published description of a satellite's orbit at one moment. The app runs SGP4 on it, the model TLEs are made for, using the [sgp4](https://pypi.org/project/sgp4/) library. That gives the station's position and speed in space at any time, which the app turns into latitude, longitude, and altitude above the WGS84 ellipsoid. The position services do the same calculation on their servers; the tests check the app's results against one of them to within 0.001°.

One calculation takes about 50 microseconds on a Pi 3, so the position is always current and there is nothing to interpolate. A fresh element set is accurate to a kilometre or so. The error grows by a few kilometres a day, and faster after a reboost, when the station raises its orbit and the old elements no longer describe it. That's why the app refreshes every two hours and flags data older than a day.

The elements are saved to `var/iss_elements.json` after each download, so a restart doesn't need the network, and a restart within two hours of the last download doesn't make another one.

The same calculation runs forward in time for the NEXT PASS countdown. The app works out how high the station will stand in your sky every 20 seconds over the next three days, takes the first moment it is more than 10° up, and narrows the rise and set times down to the second. That search takes about 25 ms and is repeated only when a pass ends or new elements arrive.

A position is only shown once the clock can be trusted: either systemd reports the clock synchronised, or the clock agrees to within 15 seconds with the server the elements came from. A Pi that has just booted without internet still shows the time of its last shutdown, and a clock three hours out would put the marker two orbits from the truth.

### Power supply

The Pi throttles whenever its 5 V rail dips below 4.63 V. The CPU is capped at half speed (600 MHz), and the core clock drops from 400 to 250 MHz. The SPI display bus is derived from the core clock, so the result is a slow, jittery display with no error message anywhere. A generic "5 V" phone charger typically sits just above the trip point and sags below it under load, and a thin micro-USB cable can ruin even a good adapter. The official supply is 5.1 V so it holds voltage at the connector under full load.

Check yours with `vcgencmd get_throttled`. Anything other than `throttled=0x0` means power problems: bit 0 means under-voltage right now, and bit 16 means it has happened since boot. During development this exact issue silently halved the frame rate for months.

To keep the SPI clock from wandering with system load, also pin the core clock by adding `core_freq=400` and `core_freq_min=400` to `/boot/firmware/config.txt`. `bench/display_bench.py` measures the SPI throughput and frame rates your hardware actually achieves.

### SPI bandwidth

A full 320x480 RGB565 frame is 307 KB. The SPI clock is derived from the Pi's core clock (SCLK = core / even divisor), so the requested `SPI_SPEED_HZ` only means what it says when the core clock is pinned and the power supply is healthy. An under-volted or scaling core silently ran this bus at 25 MHz for months.

At the measured 66.7 MHz (verified artifact-free on this panel; see `bench/RESULTS.md`), a full frame takes about 38 ms and a globe-disc region about 13 ms, supporting the 34 FPS rotation (480 frames in 14 s). Full-screen 60 FPS is physically impossible (it would need about 148 Mbit/s), but disc-region updates have headroom to about 76 FPS.

### Globe frames

The globe is 480 frames (`num_frames` in `theme.toml`) drawn with [Cartopy](https://scitools.org.uk/cartopy) and committed to the repo as `src/iss_display/assets/globe_frames.npz`. Each frame holds only the 224x224 globe disc, already in the display's RGB565 format, and the app fills the rest of the screen with the background color. The Pi loads them in about a second and never renders the globe itself.

The file stores a hash of every `[globe]` setting and the globe's size on screen. If that doesn't match the current `theme.toml`, the app exits with an error instead of showing stale frames, and the tests fail the same way.

To change the globe, edit `theme.toml` on a computer that can run Cartopy, render the frames, and commit both files:

```bash
pip install -e '.[render]'
python tools/render_globe.py
git add theme.toml src/iss_display/assets/globe_frames.npz
```

Rendering takes about 20 seconds at `110m` on a 12-core Mac, and about 2 minutes at `50m`.

Earlier versions rendered the globe on the Pi and cached it in `var/frame_cache/`. Nothing uses that folder now, so you can delete it after updating.

### Region names

The **OVER** label comes from `src/iss_display/assets/regions.npz`, a grid that names the continent, ocean, or sea in every half-degree cell of the globe. Land is taken from the same Natural Earth data as the globe, so the label changes where the drawn coastline does. Islands too small for that data, such as Bermuda, read as the ocean around them.

The grid is committed to the repo. `tools/build_regions.py` rebuilds it, which you only need after changing `map_resolution` or editing the continent and ocean outlines in that script:

```bash
pip install -e '.[render]'
python tools/build_regions.py
git add src/iss_display/assets/regions.npz
```

### The systemd service

`deploy/iss-display.service` runs the app as a systemd user service. A watchdog restarts the process if it stops responding for 60 seconds, and crashes are retried with a backoff from 5 to 60 seconds. On stop, the app turns off the backlight and releases GPIO.

The app exits on purpose, so systemd can retry, when the display can't be initialized at startup or when SPI writes fail 20 times in a row.

The app uses about 90 MB. Memory is capped at 450 MB, but systemd only enforces the cap if `cgroup_enable=memory` is in `/boot/firmware/cmdline.txt`.

### System resilience

The app keeps tracking through network outages from the orbit data it already has, and raises the amber **NO LINK** flag after a day without a refresh. Some failures can only be fixed below the application, though. In August 2026 the Pi's `brcmfmac` Wi-Fi driver hung at the kernel level, leaving NetworkManager and wpa_supplicant in unkillable D-state for 47 hours until a manual power cycle. `deploy/install-system.sh` (setup step 9) installs three system-level safeguards against that class of failure:

- **Connectivity watchdog** (`net-watchdog.timer`, every 2 minutes). On an outage it escalates through recovery stages: restart NetworkManager, then cycle the Wi-Fi radio (after 10 minutes), reload the `brcmfmac` driver (after 20 minutes), and finally force a reboot (after 45 minutes, at most once every 2 hours). Every action runs in a detached transient unit so a hung stage can't wedge the watchdog itself. If the gateway is reachable but DNS is dead (an upstream or ISP outage a reboot can't fix), escalation stops after the NetworkManager restart.
- **Hardware watchdog.** Raspberry Pi OS already arms the BCM2835 runtime watchdog (1 minute). The drop-in adds `RebootWatchdogSec=2min` so even a reboot wedged on hung kernel tasks completes via hardware reset.
- **Wi-Fi power save off.** Power save is a known trigger for `brcmfmac` SDIO firmware hangs, and pointless on a mains-powered appliance.

Watch the watchdog's decisions with:

```bash
journalctl -u net-watchdog -f
```

### Project structure

```
iss-tracker/
├── theme.toml                          # Display theme (colors, fonts, layout)
├── .env.example                        # Environment variable template
├── pyproject.toml                      # Package metadata and dependencies
├── bench/                              # Display benchmark harness and results
├── deploy/
│   ├── iss-display.service             # systemd user service
│   ├── install-system.sh               # installs the system resilience safeguards
│   ├── net-watchdog.sh                 # staged network recovery script
│   ├── net-watchdog.service            # oneshot unit running the script
│   ├── net-watchdog.timer              # fires the check every 2 minutes
│   ├── 10-hardware-watchdog.conf       # systemd hardware-watchdog drop-in
│   └── wifi-powersave-off.conf         # NetworkManager Wi-Fi powersave drop-in
├── docs/                               # README images
├── src/iss_display/
│   ├── app/main.py                     # Entry point, main loop, view toggling
│   ├── assets/globe_frames.npz         # Pre-rendered globe frames
│   ├── assets/regions.npz              # Region grid behind the OVER label
│   ├── display/lcd_driver.py           # ST7796S SPI driver, rendering engine
│   ├── display/globe_frames.py         # Loads and checks the globe frames
│   ├── data/orbit.py                   # ISS position from orbital elements (SGP4)
│   ├── data/iss_client.py              # Downloads the orbital elements, with a fallback
│   ├── data/iss_tracker.py             # Keeps the elements fresh, guards the clock
│   ├── data/astros_client.py           # People in Space API client
│   ├── data/geography.py               # Looks up the region under a coordinate
│   ├── config.py                       # Settings from environment variables
│   ├── set_location.py                 # iss-set-location: writes your home location to .env
│   ├── systemd.py                      # sd_notify (ready, watchdog, stopping), clock sync check
│   └── theme.py                        # Theme TOML loader, cascade resolution
├── tests/                              # pytest unit tests
├── tools/render_globe.py               # Renders the globe frames with Cartopy
├── tools/build_regions.py              # Builds the region grid with Cartopy
├── var/iss_elements.json               # Last downloaded orbital elements
├── var/previews/                       # Preview PNGs (--preview-only mode)
├── start.sh                            # Manual start script
└── stop.sh                             # Manual stop script
```

### Running the tests

```bash
pip install -e '.[dev]'
pytest
```

The tests cover the orbit calculation (against positions from an independent service), pass prediction, downloading and caching the orbital elements, the clock check, the region lookup, the view switch, both views' rendering, the theme loader, the `iss-set-location` command, and whether the committed globe frames match `theme.toml`. They don't need the display or a network connection.

---

## License

[MIT](LICENSE)
