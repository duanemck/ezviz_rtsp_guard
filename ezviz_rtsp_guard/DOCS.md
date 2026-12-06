# Ezviz RTSP Guard

Some Ezviz cameras (tested: C3X / CS-CV310) switch their local RTSP service **off** after a
power cycle. This app finds your cameras, watches port 554, and when it stays closed it logs
in over the camera's SDK port (8000) and turns RTSP back on - the same call the Ezviz app makes.

## 1. Install the Hikvision SDK (one-off)

Hikvision's licence doesn't allow redistributing their SDK, so you add it yourself:

1. Download the **Device Network SDK (for Linux 64-bit)** from Hikvision's support site
   (Hikvision only publishes x86-64 builds, so this needs an x86-64 host such as a PC, NUC or VM.
   There is no ARM64 build, so Raspberry Pi / Home Assistant Green/Yellow can't use it yet).
    * [https://www.hikvision.com/en/support/tools/hitools/?type=IP](https://www.hikvision.com/en/support/tools/hitools/?type=IP)
2. Unzip it and copy the whole **`lib`** folder (all files, including `HCNetSDKCom`) into this app's
   config folder under `sdk/`. 
   * That folder is the `app_configs/<id>_ezviz_rtsp_guard` share
       (Samba / File editor / SSH add-ons can all reach it). 
   * Final result:
       `.../sdk/lib/libhcnetsdk.so`, `.../sdk/lib/libHCCore.so`, `.../sdk/lib/HCNetSDKCom/`, ...
3. Restart the app. The banner at the top of the page turns green when the SDK loads.

## 2. Add your cameras

1. Open **Ezviz RTSP Guard** from the sidebar and click **Scan network for cameras**.
2. Enter each camera's **local password**: the 6-letter *verification code* on the camera's label
   (unless you changed it in the Ezviz app). 
   * The user name is always `admin`.
3. Click **Test login** and **Save**. 
4. **Monitor** is ticked by default; a camera starts being watched as soon as it has a password.

Cameras are matched by serial number, so a camera that gets a new IP from DHCP is followed
automatically on the next scan.

## 3. What it does

* Every `poll_interval` seconds (default 60) it checks TCP port 554 on each monitored camera.
* After `misses_before_fix` consecutive misses (default 3) **and** once the camera's SDK port
  answers (so it isn't still booting), it switches RTSP on and verifies port 554 opens.
* It never retries after a *wrong password* (cameras can lock the account); re-enter the
  password to resume. Other failures back off from 4 minutes up to 30 minutes.
* With `notify: true` it raises a Home Assistant notification each time it fixes a camera.
* **Monitoring for all cameras** (top of the page, on by default) is a master switch. Turn it off
  to pause every fix at once, for example while you work on the cameras or the network. Statuses keep
  updating, each camera's own Monitor tick is remembered, and the setting survives restarts.
* **Turn RTSP off (test)** deliberately switches one camera's RTSP off (after a confirmation) so you
  can watch the guard bring it back. The stream stops until it is recovered.

## Options

| Option | Default | Meaning |
|---|---|---|
| `poll_interval` | 60 | Seconds between RTSP checks |
| `misses_before_fix` | 3 | Consecutive closed-port checks before acting |
| `notify` | true | Create a persistent notification on fix / failed fix |

## Notes

* Needs host networking: discovery uses UDP multicast (SADP, port 37020) and falls back to a
  port-8000 scan of the local /24. Cameras on other VLANs can't be discovered, so use
  **Add by IP** (type the address and press Enter). It fetches the model and serial when the
  camera is on the same subnet, and still adds a camera that is powered off or unreachable.
  Only private IPv4 addresses are accepted. The app must be able to route to the camera on
  TCP ports 8000 and 554.
* Passwords are stored in the app's private `/data` (mode 600) and never sent back to the browser.
