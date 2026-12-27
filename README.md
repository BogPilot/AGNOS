# AGNOS 12.8 rollback for comma 3 (tici)

Branch: `OP-AGNOS-rollback-c3-12.8`

This branch is a standalone, directly installable rollback tool for **comma 3 (`tici`)** devices.
Install it the same way you install a custom fork. On a comma 3 it writes the official comma
**AGNOS 12.8** release to the inactive A/B slot, switches to that slot and reboots. After the
reboot it shows an "AGNOS 12.8 installed" screen with a button that returns the device to comma
setup, so you can install your own fork, including forks pinned to AGNOS 12.8, without SSH.

On any other device (comma 3X `tizi`, comma 4 `mici`, or anything else) it refuses to run, shows
"This rollback branch is for comma 3 (tici) hardware only", and writes nothing.

It contains no openpilot code, builds nothing (it ships a `prebuilt` file), and uses only the Python
standard library plus the `abctl` tool that every AGNOS release includes.

## Contents

| Path | Purpose |
|---|---|
| `launch_openpilot.sh` | Started by `/data/continue.sh`; runs `launch_chffrplus.sh`. |
| `launch_chffrplus.sh` | Hardware guard, rollback decision, flashing with progress, reboot, completion screen and handoff to setup. |
| `launch_env.sh` | Sets `AGNOS_VERSION="12.8"`, the target of this branch. |
| `agnos.json` | Official comma AGNOS 12.8 manifest (from openpilot v0.10.0), unchanged. Every image is downloaded from comma's official AGNOS download host. |
| `rollback/agnos_flash.py` | Standard-library AGNOS flasher with the same partition, hash and slot logic as comma's `agnos.py` (`--verify`, `--swap`, `--check`, `--dry-run`). |
| `rollback/flow.py` | Device-type and version detection, the setup handoff, and the tap fallback. |
| `rollback/screen.py` | Progress, completion and "tici only" screens. |
| `rollback/road_logo.png` | Placeholder road logo shown on the screens. |
| `prebuilt` | Tells launchers and tools that nothing needs to be compiled. |
| `tests/test_rollback.py` | Unit tests. |

## 1. Use this branch to roll back a comma 3

### Install it

1. On the comma 3, open comma setup. If a fork is already installed, uninstall it first
   (Settings > Software > Uninstall) or, over SSH, remove `/data/continue.sh` and reboot.
2. Connect to Wi-Fi.
3. Choose **Custom Software** and enter the installer URL for this branch. The recommended way is a
   self-hosted (or locally hosted) custom installer, for example
   `installer.yourdomain.tld/OP-AGNOS-rollback-c3-12.8`. See section 2 for hosting it and for the
   `installer.comma.ai` fallback.
4. The installer clones this branch to `/data/openpilot` and reboots.

You can also install it over SSH by replacing `/data/openpilot` with a clone of this branch. Keep
`/data/continue.sh` as comma's installer writes it:

```bash
cd /data/openpilot && exec ./launch_openpilot.sh
```

### What happens on boot

1. **Hardware check.** The device type is read from the device tree
   (`/sys/firmware/devicetree/base/model`, for example `comma tici`), the same way openpilot reads it.
   Only exactly `tici` continues. Anything else shows the "comma 3 (tici) hardware only" screen and
   stops. Nothing is written. The screen has a **Return to comma setup** button.
2. **Already on AGNOS 12.8?** If `/VERSION` is not `12.8`, the branch flashes. If the other
   slot already holds AGNOS 12.8, it only switches to that slot. Otherwise it downloads each
   partition image from the manifest, checks its hashes, writes the inactive slot, verifies it,
   switches the boot slot and reboots. A progress screen shows the overall percentage. If a download
   fails, it retries. If the flash fails, it tries again after a pause. It never continues into
   anything else on the wrong AGNOS.
3. **After the reboot**, `/VERSION` is `12.8`, so the branch does not flash again. It shows:

   > **AGNOS 12.8 installed**
   > Ready for your custom fork.
   > Tap the button to return to comma setup, then choose Custom Software and enter your fork's installer URL.

   - **Install my fork (return to setup)** removes `/data/continue.sh` and reboots. With no
     `/data/continue.sh`, AGNOS 12.8 starts `/usr/comma/setup`. Choose **Custom Software** and
     enter your fork's installer URL. The installer replaces `/data/openpilot` with your fork.
   - **Reboot and keep this screen** reboots back to the same screen, for example if you want to
     install the fork later.

   Nothing is removed until you tap the button, so the device never loops and never leaves setup
   without you choosing it.

### Without SSH

All of the above works from the touchscreen. Uninstalling the current fork, entering this branch's
URL, confirming the rollback result and entering your fork's URL are all done on the screen. SSH is
only an alternative: `rm -f /data/continue.sh && sudo reboot` returns to comma setup.

### Notes

- Keep the device powered and on Wi-Fi while it flashes.
- The rollback writes the official AGNOS 12.8 bootloader partitions (`abl`, `xbl`, `xbl_config`)
  exactly as comma's own updater does when a fork pinned to AGNOS 12.8 is installed. Whether a
  given comma 3 bootloader accepts going back from a much newer AGNOS depends on the device. This has
  not been verified on every hardware revision.
- To leave this branch without installing a fork, tap **Install my fork (return to setup)** and then
  install openpilot from setup.

## 2. Web-server side rollout

### Why host your own installer

comma's installer service only supports two path segments: `installer.comma.ai/<org>/<branch>`.
It always clones `https://github.com/<org>/openpilot.git`, so it can only install branches from a
repository named `openpilot`. A three-segment URL such as
`installer.comma.ai/YOUR_GITHUB_ORG/YOUR_REPO/OP-AGNOS-rollback-c3-12.8` still returns HTTP 200,
but the installer it serves clones `https://github.com/YOUR_GITHUB_ORG/openpilot.git` at the branch
`YOUR_REPO/OP-AGNOS-rollback-c3-12.8`, and that clone fails.

**Primary option: self-hosted or locally hosted custom installer.** The `site/` template and
`patch_installer.py` on the `OP-AGNOS-rollback` branch serve installer binaries whose clone URL and
branch you choose yourself. That lets you serve this rollback branch, and several custom forks, from
any repository name, for example `YOUR_GITHUB_ORG/AGNOS`, or from several repositories under one
GitHub org. This works around the `installer.comma.ai` limitation. The steps are below.

**Fallback: `installer.comma.ai` without your own server.** To use
`installer.comma.ai/YOUR_GITHUB_ORG/OP-AGNOS-rollback-c3-12.8` directly, push this rollback branch
into your `YOUR_GITHUB_ORG/openpilot` repository, because that service always clones
`https://github.com/YOUR_GITHUB_ORG/openpilot.git`. Use only the two-segment form
`installer.comma.ai/<org>/<branch>`.

### Host your own installer site

The installer site template is on the `OP-AGNOS-rollback` branch of this repository (`site/`,
`openpilot-rollback/installer/`). Check that branch out separately to get those files. The steps are
repeated here for this branch.

A comma device on the custom software screen downloads `https://<what you typed>`. Setup sends the
User-Agent `AGNOSSetup-<contents of /VERSION>`, for example `AGNOSSetup-19.9` or `AGNOSSetup-10.1`.
Devices on AGNOS 13 and older use the Weston display and need the Weston installer build. Devices on
AGNOS 14 and newer use the DRM installer build. A comma 3 that needs this rollback can be on either
side, so serve both builds.

1. **DNS and Apache.** Point `installer.yourdomain.tld` at an Apache host with `AllowOverride All`
   (or at least `FileInfo Options Indexes`), `mod_rewrite`, `mod_headers` and `mod_env`.
2. **Site files.** Copy `site/` from `OP-AGNOS-rollback` into the document root.
3. **Add this branch to `.htaccess`.** In `site/.htaccess`, add `OP-AGNOS-rollback-c3-12.8` to
   each list of branch paths, and escape the dots as `\.`:
   - the trailing-slash redirect:
     `RewriteRule ^(YOUR_DEFAULT_BRANCH|...|OP-AGNOS-rollback-c3-12.8)/$ /$1 [R=301,L]`
   - the AGNOS 13-and-older rewrite, which sends `AGNOSSetup-` versions 0 to 13 to `weston/`:
     `RewriteRule ^(YOUR_DEFAULT_BRANCH|...|OP-AGNOS-rollback-c3-12.8)$ /weston/$1 [L]`
   - the `<FilesMatch>` download headers:
     `<FilesMatch "^(YOUR_DEFAULT_BRANCH|...|OP-AGNOS-rollback-c3-12.8)$">`

   Keep the existing User-Agent rule as it is:
   `RewriteCond %{HTTP_USER_AGENT} ^AGNOSSetup-($|[0-9]($|[^0-9])|1[0-3]($|[^0-9]))  [NC]`.
   Branch paths stay case-sensitive.
4. **Installer binaries.** Each path needs two files named exactly like the path, with no extension:
   - `OP-AGNOS-rollback-c3-12.8`: the DRM installer, for AGNOS 14 and newer.
   - `weston/OP-AGNOS-rollback-c3-12.8`: the Weston installer, for AGNOS 13 and older.

   Repoint an installer you already built with `patch_installer.py` from `OP-AGNOS-rollback`:

   ```bash
   python3 openpilot-rollback/installer/patch_installer.py show DRM_INSTALLER
   python3 openpilot-rollback/installer/patch_installer.py patch DRM_INSTALLER OP-AGNOS-rollback-c3-12.8 \
     --url https://github.com/YOUR_GITHUB_ORG/YOUR_REPO.git --branch OP-AGNOS-rollback-c3-12.8
   python3 openpilot-rollback/installer/patch_installer.py patch WESTON_INSTALLER weston/OP-AGNOS-rollback-c3-12.8 \
     --url https://github.com/YOUR_GITHUB_ORG/YOUR_REPO.git --branch OP-AGNOS-rollback-c3-12.8
   python3 openpilot-rollback/installer/patch_installer.py show OP-AGNOS-rollback-c3-12.8
   ```

   Or build the DRM installer from `openpilot-rollback/installer/source/` with
   `-DBRANCH="OP-AGNOS-rollback-c3-12.8"` and `GIT_URL` set to your repository, as described in
   that branch's README. `YOUR_REPO` is the repository that holds this branch.
5. **Check** over HTTPS and HTTP:

   ```bash
   curl -sI -A "AGNOSSetup-19.9" https://installer.yourdomain.tld/OP-AGNOS-rollback-c3-12.8   # DRM installer
   curl -sI -A "AGNOSSetup-10.1" https://installer.yourdomain.tld/OP-AGNOS-rollback-c3-12.8   # Weston installer
   curl -sI https://installer.yourdomain.tld/OP-AGNOS-rollback-c3-12.8/                       # 301 without slash
   ```

   Both installer responses should be `application/octet-stream` with
   `Content-Disposition: attachment; filename="installer"`.
6. **Publish the branch** to the repository baked into the installer binaries (for example
   `YOUR_GITHUB_ORG/AGNOS`, or `YOUR_GITHUB_ORG/YOUR_REPO`) so the installer can clone it. Until then the
   branch can be tested over SSH by copying it to `/data/openpilot`.

## 3. For fork maintainers: integrated rollback inside your own fork

This branch is the standalone tool. For a smoother experience, a fork that needs AGNOS 12.8 can
carry the rollback itself, so installing the fork on a newer AGNOS moves the device to AGNOS 12.8
automatically and then starts the fork. The rollback code for that is on the `OP-AGNOS-rollback`
branch.

Pick the layout that matches your fork:

- **openpilot 0.9.7 layout** (`system/hardware/tici/`, `launch_chffrplus.sh` at the root): use
  `openpilot-rollback/openpilot-0.9.7/files/`.
- **openpilot 0.11.2 layout** (`openpilot/common/hardware/comma/`): use
  `openpilot-rollback/openpilot-0.11.2/files/`.

Steps:

1. **Manifest.** Replace your fork's AGNOS manifest with the `agnos.json` from this branch:
   - 0.9.7 layout: `system/hardware/tici/agnos.json`
   - 0.11.2 layout: `openpilot/system/hardware/comma/agnos.json` (and `openpilot/common/hardware/comma/agnos.json` if your fork has it)

   ```bash
   git show OP-AGNOS-rollback-c3-12.8:agnos.json > system/hardware/tici/agnos.json
   ```

   On the 0.11.2 layout, also make sure `agnos.py` is present next to the progress screens
   (`openpilot/common/hardware/comma/agnos.py`).
2. **Target version.** Set `AGNOS_VERSION="12.8"` in `launch_env.sh`. On boot,
   `launch_chffrplus.sh` compares `/VERSION` with it and runs the AGNOS update when they differ.
3. **Progress screens and status screen.** Copy, keeping paths:
   - 0.9.7 layout: `system/ui/fork_status.py`, `system/hardware/tici/fork_agnos_progress.py`,
     `selfdrive/assets/fork/road_logo.png`
   - 0.11.2 layout: `openpilot/common/hardware/comma/agnos_raylib_progress.py`,
     `openpilot/common/hardware/comma/agnos_progress.py`, `openpilot/system/ui/fork_status.py`,
     `openpilot/selfdrive/assets/fork/road_logo.png`, and the tests in
     `openpilot/common/hardware/comma/tests/`
4. **Launcher.** Merge `launch_chffrplus.sh` from the matching layout. If your fork has not changed
   its launcher, you can replace the file. Otherwise copy in:
   - the `fork_status`, `fork_status_start` and `fork_status_stop` functions;
   - the whole `agnos_init` function, which picks a progress screen that works on the AGNOS the
     device is running (stock updater, pure-pyray screen, Qt screen, or headless `agnos.py --swap`),
     with a fast-crash fallback and pauses between retries;
   - the `fork_status_start` / `fork_status_stop` calls around the build and manager start.

   Keep your branch's own PYTHONPATH line if your fork adds a third-party directory.
5. **Hardware guard (comma 3 forks).** If your fork is only for comma 3, add the same `tici` check
   before `agnos_init`: read `/sys/firmware/devicetree/base/model` and stop with a message if it is
   not `comma tici`. `rollback/flow.py` in this branch shows the check.
6. **Boot splash (optional).** Copy `openpilot-rollback/boot-splash/` files
   (`boot_logo.py`, `boot_bg_2160x1080.png`, `boot_bg_portrait_1080x2160.png`) into
   `openpilot/system/fork/` and `openpilot/selfdrive/assets/images/`.
7. **Logo.** Replace `road_logo.png` with your own square transparent PNG if you want your branding.
8. **Test.** Run the tests, then boot a device that is on a newer AGNOS and confirm it moves to
   AGNOS 12.8 and starts your fork:

   ```bash
   python3 -m unittest openpilot.common.hardware.comma.tests.test_agnos_rollback_20x   # 0.11.2 layout
   bash -n launch_chffrplus.sh
   ```

## Tests

```bash
python3 -m unittest discover -s tests -v
ROLLBACK_LIVE_URLS=1 python3 -m unittest discover -s tests -v   # also checks that every manifest URL answers HTTP 200
```

The tests cover the `tici` / `tizi` / `mici` guard, version handling (other versions flash, the
target version shows the completion screen), the manifest format, a mock flash into files standing in
for the A/B partitions (including a sparse system image and a corrupt download), progress parsing,
launcher decisions with stubbed flasher and screen, and `bash -n` / `py_compile` on every script.
