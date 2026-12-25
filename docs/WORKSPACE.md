# Android Workspace on XFCE

Open **Android Workspace** from the application menu or run `android-workspace`. The XFCE autostart entry can launch it at login. The selected phone workspace shows `📱 📴` while waiting and one saved emoji per connected phone. Both desktops share the same phone sessions.

The model names are examples. The icons below are fictional.

| Phone | Open saved panels | New SSH shell |
| --- | --- | --- |
| 🌻 Pixel 3a | `android-tmux 🌻` | `android-ssh -e 🌻` |
| 🪐 Samsung SM-G991U1 | `android-tmux 🪐` | `android-ssh -e 🪐` |
| 🎈 Moto g 5G (2024) | `android-tmux 🎈` | `android-ssh -e 🎈` |
| 🐬 Redmi Note 9 Pro | `android-tmux 🐬` | `android-ssh -e 🐬` |

## Use either desktop

Open the phone workspace on either desktop or press the **play** icon in a terminal to move the mirrors there. Only one desktop streams at a time. The other gives the full workspace to the terminals. When both desktops leave the phone workspace, the app stops all its screen streams. Reopen the phone workspace to restart them. The SSH, system and log panes stay connected in the meantime.

The windows tile edge to edge below the XFCE panel. On a 1920-pixel-wide display, four landscape phones form four columns, each with its mirror above its terminal. Portrait mirrors usually sit beside the terminal. A rotated phone can stay above its terminal in a narrow column. Video keeps its aspect ratio inside the frame. Pausing a mirror gives its space to its terminal until you resume it. Maximizing a mirror or using fullscreen suspends placement for that window until you restore it.

The mirrors use color H.264 at up to 24 frames per second. The long edge is capped at 1024 pixels on USB and 960 pixels on Wi-Fi. The target bit rates are 2.4 and 1.1 Mbit/s respectively. Audio and automatic clipboard copying are off.

## Terminal controls

Match each mirror to its terminal by the emoji in the title. Hover over the icons in the single row above the terminal for their names and status.

| Icon | Use |
| --- | --- |
| USB or Wi-Fi | Check the connection, Android version, model and tmux session. Green means tmux is attached. |
| Monitor | Check the mirror status. Green means live. |
| Terminal | Expand or restore the shell. Click here to reattach after detaching. |
| Pulse or list | Expand or restore System or Logcat. |
| Keyboard | Switch between Android key events and a virtual HID keyboard where available. Green means HID keyboard mode. |
| Circular arrow | Restart just this mirror. |
| Pause or play | Pause, resume or show the mirrors on this desktop. |

Click a pane icon to expand it. **Shift-click** another icon to show both panes. For example, click Shell and Shift-click Logcat to watch logs while you type. Shift-click any icon to add or remove that pane. Click a single expanded icon again or deselect the last pane to restore the default three-pane view.

A **mint background** marks each pane you picked. A **blue underline** shows which pane has focus. The icons also follow focus and zoom changes made in tmux. Each phone remembers its own selection across terminal reattachments. Hidden panes keep running.

All mirrors use absolute mouse input. Move directly from one phone to another without a release key. Click and drag on the mirror to send touch input. Changing keyboard mode leaves the mouse free.

Narrow terminals stack the visible panes. Wide, short terminals show two panes side by side. With all three visible, the shell occupies the left side and System sits above Logcat on the right.

1. **SSH** runs an interactive Android shell. Click this pane before typing. Exiting it starts a fresh shell.
2. **System** refreshes CPU, RAM, swap, load, network and uptime roughly every 2.5 seconds. Storage capacity, battery and temperature refresh about every 10 seconds. Larger panes show per-core and clock readings, disk activity, system versions and trends where available.
3. **Logcat** follows Android’s system and crash buffers, starting with up to 30 recent records at info level or above. The viewer does not clear Android’s logs.

Click a pane, press **Ctrl+B**, then **z** to expand it. Repeat to restore the split. **Ctrl+B**, then **d** detaches that view. Use the terminal icon or `android-tmux` to return. **Ctrl+Shift+C** and **Ctrl+Shift+V** copy and paste.

Terminals use 8.5, 9 or 10 pt DejaVu Sans Mono according to the space available. Hold **Ctrl+Shift** and press **−** or **+** to change the size in one terminal. **Ctrl+Shift+0** resets it. Zoom survives layout changes in the same window.

## XFCE hover focus

Focus and raise on hover are desktop-wide XFWM preferences. To enable them immediately on a desktop, run these commands once in that XFCE session. The phone launcher respects later changes to your preferences.

```sh
xfconf-query -c xfwm4 -p /general/click_to_focus -s false
xfconf-query -c xfwm4 -p /general/raise_on_focus -s true
xfconf-query -c xfwm4 -p /general/focus_delay -s 0
xfconf-query -c xfwm4 -p /general/raise_delay -s 0
```

## USB and wireless debugging

For a new phone, connect a USB data cable, enable USB debugging and approve this computer on the unlocked phone. The device gets an emoji and named tmux session. XFCE announces connections with device information and sends a reminder if approval is still pending.

A paired phone can use Wi-Fi fallback on its enrolled network. USB has priority. When a cable is unplugged, the workspace selects a verified standby connection or retries discovery of the same phone’s Android wireless debugging service. It follows a changed port automatically. It only uses enrolled services on the saved NetworkManager profile. No legacy ADB port is opened. If Android switches wireless debugging off or asks to trust the network again, enable it or approve the network on the phone.

- `android-tmux --list` shows registered phones, session names and the preferred connection. A name such as `android-tmux pixel-3a` also works.
- `android-wireless --list` shows enrolled phones. **Standby** means USB is in use and wireless is ready. **Active** means Wi-Fi is in use. **Unavailable** means an approved wireless connection has yet to be verified.
- `android-ssh --list` shows selected transports. `android-ssh --wifi -e 🎈` specifically uses the verified Wi-Fi connection, even with the cable plugged in. With one phone, `ssh android` opens a new shell.
- To enroll another supported phone, keep its approved USB connection, join the same Wi-Fi, enable **Wireless debugging** and check that this computer is paired. Run `android-wireless --enroll` followed by the phone’s emoji. If Android requires pairing, use **Pair device with pairing code**, then `adb pair IP:PAIRING_PORT`. Enter the code only at the prompt. The connection port can differ from the pairing port.
- `~/.config/android-workspace/devices.json` maps stable device serials to emoji, models and tmux names. Change just the `emoji` value to another unique symbol to customize a phone. `~/.config/android-workspace/wireless.json` holds enrolled service names and the Wi-Fi profile ID. Neither file contains the Wi-Fi password.

The computer’s dedicated `tmux -L android` server preserves local scrollback and panes through desktop moves or cable changes. A broken SSH connection opens a new shell and can interrupt a running phone command. An existing working wireless shell can keep running after USB returns. Login recreates the setup after restart, without the previous processes or scrollback.

## Sound, vibration and power

Phones keep their sound and vibration settings. The workspace does not change them automatically.

The original sound and vibration choices are saved in private `sound-before-*.json` files under `~/.local/share/android-workspace/`. Run `android-restore-sound --all --dry-run` to verify them without changing anything. To undo muting, run `android-restore-sound 🎈` for one phone or `android-restore-sound --all` for all connected phones with saved settings.

To change charging or animation preferences, open Developer options on the phone.

## Maintenance

- `android-workspace --status` checks this display. `android-workspace --restart` reloads its windows. `android-workspace --stop` stops those windows until the next launch or login.
- `systemctl --user status android-workspace-hub.service android-workspace-tmux.service` checks the shared services. Use `systemctl --user status android-workspace@0.service` for display 0, or substitute the RDP display number.
- `tmux -L android ls` lists sessions. `journalctl --user -u android-workspace-hub.service -n 20` shows recent notification delivery results.
- The app uses XFCE autostart, systemd user services, ADB, scrcpy, NetworkManager, Avahi, OpenSSH, tmux, GTK/VTE, Python Xlib and libnotify. Kali’s scrcpy package manages the corresponding server component.
- OpenSSH uses the local `android` alias for the current account. The helper runs as Android’s `shell` user over the approved ADB stream. It checks the staged program, removes its temporary executable at startup and opens no network SSH listener. OpenSSH verifies a connection-specific host key obtained over that same stream. Its private client key stays on the computer.
- Each enrolled phone keeps two checksum-verified, non-executable archives under `/data/local/tmp/aw-transport-*.gz` to speed wireless startup. They contain the SSH helper and scrcpy server, with no credentials. Re-enrolling over USB refreshes the archives after software updates.
- `/usr/local/lib/android-workspace` contains the programs and tests. The `src` subdirectory holds the SSH helper source, build script and package hashes. Rebuilding uses the listed Kali Go packages, `GO111MODULE=off`, `GOPATH` set to the packaged `usr/share/gocode` tree, and `GOCACHE` and `OUTDIR` on `/srv/builds`. Run `sh src/build.sh` from the installation directory with those variables set and Go on PATH. It builds into `OUTDIR` without changing the installation.
