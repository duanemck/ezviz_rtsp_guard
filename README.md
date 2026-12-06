# Ezviz RTSP Guard

A Home Assistant app (add-on) that keeps **RTSP switched on** for Ezviz cameras.

Some Ezviz cameras (tested on the **C3X / CS-CV310**) turn their local RTSP service **off** after a
power cycle, so Home Assistant, Frigate, Blue Iris and friends silently lose the stream until you
re-enable it in the Ezviz app. Ezviz RTSP Guard finds your cameras, watches their RTSP port, and
switches RTSP back on automatically when it goes down.

## Features

- Finds Ezviz/Hikvision-family cameras on your LAN, or add one by IP address
- Config screen in the Home Assistant sidebar - enter each camera's local password, nothing to edit in YAML
- Polls every camera and re-enables RTSP when it finds it off
- Master switch to pause monitoring for all cameras at once
- Optional Home Assistant notification each time it fixes a camera
- Test button that deliberately turns RTSP off, so you can watch it recover

## Install

1. **Add this repository to Home Assistant** (opens your own instance):

   [![Open your Home Assistant instance and show the add app repository dialog with this repository pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fduanemck%2Fezviz_rtsp_guard)

   Click **Add**, then **Close**.

2. **Open the app store**, find **Ezviz RTSP Guard** under this repository, and click **Install**:

   [![Open your Home Assistant instance and show the app store.](https://my.home-assistant.io/badges/supervisor_store.svg)](https://my.home-assistant.io/redirect/supervisor_store/)

3. **Add the Hikvision SDK** (one-off, see below), then **Start** the app and switch on **Show in sidebar**.

4. Open **Ezviz RTSP Guard** from the sidebar, click **Scan network for cameras**, enter each camera's
   password, and click **Save**. Full instructions are in the app's **Documentation** tab.

### The Hikvision SDK

The app talks to the camera through Hikvision's Device Network SDK. Its licence doesn't allow
redistribution, so you download it yourself (free; registration may be required):

1. Download **Device Network SDK (for Linux 64-bit)** from
   [Hikvision's support site](https://www.hikvision.com/en/support/tools/hitools/?type=IP).
   Use the **ARM64** build on a Raspberry Pi or Home Assistant Green/Yellow, and **x86-64** on a PC or NUC.
2. Unzip it and copy the whole **`lib`** folder into the app's config folder under `sdk/`
   (the `addon_configs/<id>_ezviz_rtsp_guard` share, reachable with the Samba, File editor or SSH apps).
3. Restart the app. The banner at the top of its page turns green when the SDK loads.

### Camera password

The camera's local password is the 6-letter **verification code** on its label, unless you changed
it in the Ezviz app. The user name is always `admin`.

## Requirements

- Home Assistant OS or Supervised (apps/add-ons are not available on Container or Core installs)
- Supervisor 2024.06 or newer
- amd64 or aarch64 host on the same network as the cameras (host networking is used for discovery;
  for other subnets use **Add by IP**, and make sure TCP ports 8000 and 554 are reachable)

## Updating

Home Assistant shows an **Update** button on the app's page when a new version is published.
If it doesn't appear: app store -> menu (three dots) -> **Check for updates**.

## Troubleshooting

- **No update shows up, and the Supervisor log has `BadName: Ref 'main' did not resolve to an object`.**
  Supervisor's cached copy of the repository is broken. Remove the repository and add it again
  with the branch named explicitly (this does not touch installed apps' data):

  ```
  ha store delete <repository-slug>      # find it with: ha store repositories
  ha store add "https://github.com/duanemck/ezviz_rtsp_guard#main"
  ha store reload
  ```

- **"Hikvision SDK needed" banner won't go green.** Check that `libhcnetsdk.so` sits somewhere under
  the app's `sdk/` folder and that you copied the whole `lib` folder, and that the SDK matches your CPU.
- **"wrong user name or password".** Re-enter the verification code from the camera's label. The app
  stops retrying after a wrong password so it can't lock the camera's account.

## Notes

- This is an independent project. It is not affiliated with or endorsed by Ezviz or Hikvision.
- The app never stores or sends your camera passwords anywhere except to the camera itself, on your LAN.
  They are kept in the app's private data and are not shown again after saving.
- The icon is the `cctv` glyph from [Material Design Icons](https://pictogrammers.com/library/mdi/)
  (Apache-2.0).
