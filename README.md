# AGNOS: custom openpilot AGNOS rollback installer

Generic template for hosting your own comma custom-software installer at
`installer.<domain>.<TLD>`, pointed at your own GitHub org, repo and branches, together with the
custom AGNOS rollback code that goes into those branches.

Branch: `OP-AGNOS-rollback`.

## Why host your own installer

comma's installer service only supports two path segments: `installer.comma.ai/<org>/<branch>`. It
always clones `https://github.com/<org>/openpilot.git`, so it cannot target a repository with any other
name, and it cannot serve several forks kept in different repositories under one GitHub org. A
three-segment URL such as `installer.comma.ai/<org>/<repo>/<branch>` still returns HTTP 200, but the
installer it serves clones `https://github.com/<org>/openpilot.git` at the branch `<repo>/<branch>`,
and that clone fails.

Self-hosting, or locally hosting, the installer in this branch (`site/` plus `patch_installer.py`)
solves that. Each installer binary carries the clone URL and branch you choose, so one site can serve
any GitHub org, repository and branch, for example `YOUR_GITHUB_ORG/AGNOS`, including the standalone
comma 3 rollback branches `OP-AGNOS-rollback-c3-12.8`, `OP-AGNOS-rollback-c3-10.1` and
`OP-AGNOS-rollback-c3-9.1`.

## What is inside

| Path | What it is |
|---|---|
| `site/.htaccess` | Apache rules: comma devices get an installer binary, browsers get the web page. |
| `site/index.html` | The human-reachable landing page, with placeholder branding. |
| `site/assets/` | Road-logo favicons, the road logo, and the placeholder webpage banner. |
| `openpilot-rollback/installer/source/` | Source of the comma setup installer (DRM build) that clones your repo and branch. |
| `openpilot-rollback/installer/patch_installer.py` | Rewrites the repo URL and branch inside an already built installer binary. |
| `openpilot-rollback/openpilot-0.11.2/files/` | AGNOS rollback code for openpilot 0.11.2 layout branches (`openpilot/common/hardware/comma/`). |
| `openpilot-rollback/openpilot-0.9.7/files/` | AGNOS rollback code for openpilot 0.9.7 layout branches (`system/hardware/tici/`). |
| `openpilot-rollback/boot-splash/` | Boot splash installer script and placeholder boot splash images. |
| `assets/` | Placeholder images and the road logo (road emblem only). |
| `mockups/` | Preview mockups of the comma boot splash and the installer webpage. |

Placeholders used throughout: `YOUR_GITHUB_ORG`, `YOUR_REPO`, `YOUR_FORK_NAME`,
`YOUR_DEFAULT_BRANCH`, `YOUR_ROLLBACK_BRANCH`, `YOUR_ALPHA_BRANCH`, `installer.yourdomain.tld`.

## How the installer site works

A comma device on the custom software screen downloads `https://<what you typed>`. Setup sends the
User-Agent `AGNOSSetup-<contents of /VERSION>`, for example `AGNOSSetup-19.9` or `AGNOSSetup-10.1`.
`.htaccess` uses that to choose the installer:

- **AGNOS 13 and older** (User-Agent `AGNOSSetup-` followed by nothing, a single digit 0-9, or 10-13):
  the Weston installer from `weston/<path>`. These releases use the Weston display and cannot run the
  DRM installer.
- **AGNOS 14 and newer** (any other `AGNOSSetup-` version): the DRM installer, the file named like the path.
- **A web browser** (no `AGNOSSetup-` User-Agent) opening `/`: `index.html`.
- A browser opening a branch path such as `/YOUR_DEFAULT_BRANCH` downloads that DRM installer file.
  That file is only useful on a comma device.

Other behavior kept from the working setup:

- `/` installs `YOUR_DEFAULT_BRANCH`.
- `/<branch>/` redirects (301) to `/<branch>`. Paths are case-sensitive.
- `/about` shows `index.html`.
- HTTP is served directly, with no redirect to HTTPS, so very old AGNOS devices without synced clocks
  or CA certificates still work.
- Installer files are sent as `application/octet-stream` with
  `Content-Disposition: attachment; filename="installer"`, no compression, `Cache-Control: no-transform, max-age=300`
  and `Vary: User-Agent`.
- A second pass after an internal rewrite stops immediately, so rules cannot loop.
- Directory listings are off. Missing pages return plain-text 404.

The installer binary itself clones `https://github.com/YOUR_GITHUB_ORG/YOUR_REPO.git` at the branch
baked into that binary, so each branch path needs its own pair of installer files (DRM and Weston).

## Host the site

1. Point DNS for `installer.yourdomain.tld` at an Apache host that allows `.htaccess` overrides
   (`AllowOverride All` or at least `FileInfo Options Indexes`) and has `mod_rewrite`, `mod_headers`
   and `mod_env` enabled.
2. Copy the contents of `site/` into the site's document root.
3. Edit `site/.htaccess`: replace `YOUR_DEFAULT_BRANCH`, `YOUR_ROLLBACK_BRANCH` and
   `YOUR_ALPHA_BRANCH` with your branch names or short paths. Each name is also the installer file name.
   Escape a dot in a path as `\.`. To add a branch, add its name to the trailing-slash rule, the
   AGNOS <= 13 rewrite, and the `FilesMatch` download headers.
4. Edit `site/index.html`: replace `installer.yourdomain.tld`, `YOUR_FORK_NAME`, the branch names and
   the GitHub link.
5. Build or patch the installer binaries (next section) and upload them:
   - `YOUR_DEFAULT_BRANCH` and `weston/YOUR_DEFAULT_BRANCH`
   - one DRM + Weston pair per extra branch path, named exactly like the path.
6. Check with curl, over both HTTPS and HTTP:

   ```bash
   curl -sI -A "AGNOSSetup-19.9" https://installer.yourdomain.tld/            # DRM default installer
   curl -sI -A "AGNOSSetup-10.1" https://installer.yourdomain.tld/            # Weston default installer
   curl -s  https://installer.yourdomain.tld/ | head -5                       # HTML page
   curl -sI -A "AGNOSSetup-10.1" https://installer.yourdomain.tld/YOUR_ROLLBACK_BRANCH
   curl -sI https://installer.yourdomain.tld/YOUR_ROLLBACK_BRANCH/            # 301 to the path without slash
   ```

## Build or patch the installer binaries

`openpilot-rollback/installer/source/` is the setup installer source for the 0.11.2 layout. It clones
the branch with retries, shows progress, logs to `/data/custom_installer.log`, and after install runs
`openpilot/system/fork/boot_logo.py install` when that file exists in the cloned branch.

Build it on a comma device or an aarch64 build environment that has the openpilot raylib build, from
the root of your openpilot checkout after copying the source into
`openpilot/selfdrive/ui/installer/`:

```bash
R=$(python3 -c 'import importlib.util,pathlib;print(pathlib.Path(importlib.util.find_spec("raylib").submodule_search_locations[0])/"install")')
ld -r -b binary -o continue_openpilot.o openpilot/selfdrive/ui/installer/continue_openpilot.sh
ld -r -b binary -o inter_ttf.o openpilot/selfdrive/ui/installer/inter-ascii.ttf
ld -r -b binary -o inter_bold.o openpilot/selfdrive/assets/fonts/Inter-Bold.ttf
ld -r -b binary -o inter_light.o openpilot/selfdrive/assets/fonts/Inter-Light.ttf
g++ -std=c++17 -O2 -Wall -Wextra -Werror -DBRANCH="YOUR_DEFAULT_BRANCH" -I$R/include \
  -c openpilot/selfdrive/ui/installer/installer.cc -o installer.o
g++ -o YOUR_DEFAULT_BRANCH installer.o continue_openpilot.o inter_ttf.o inter_bold.o inter_light.o \
  -L$R/lib -lraylib_comma -lGLESv2 -lEGL -lgbm -ldrm -lpthread
```

Before building, set the clone URL in `installer.cc` (`GIT_URL`) to
`https://github.com/YOUR_GITHUB_ORG/YOUR_REPO.git`, or patch it afterwards.

The URL and branch are stored in fixed-size fields, so one built binary can be repointed without
rebuilding:

```bash
python3 openpilot-rollback/installer/patch_installer.py show YOUR_DEFAULT_BRANCH
python3 openpilot-rollback/installer/patch_installer.py patch YOUR_DEFAULT_BRANCH YOUR_ROLLBACK_BRANCH \
  --url https://github.com/YOUR_GITHUB_ORG/YOUR_REPO.git --branch YOUR_ROLLBACK_BRANCH
```

`show` prints the current URL and branch and the maximum length each field holds. The DRM field holds
about 105 URL characters and 81 branch characters; the Weston field holds about 104 and 72. The tool
refuses values that do not fit.

The Weston installer (AGNOS 13 and older) is a separate, older build. This repository does not include
binaries. Start from a Weston installer you built for an older AGNOS, then repoint it with the same
`patch_installer.py` command, and check the result with `show`.

## Add the AGNOS rollback code to an openpilot branch

Each branch pins the AGNOS version it needs in `launch_env.sh` (`AGNOS_VERSION`). On boot,
`launch_chffrplus.sh` compares `/VERSION` with that value. When they differ, it runs `agnos.py`
against the branch manifest (`agnos.json`) and reboots into the AGNOS version in that manifest. That
works for an upgrade and for a rollback, because `agnos.py --swap` writes whatever the manifest names.

### openpilot 0.11.2 layout

Copy these files from `openpilot-rollback/openpilot-0.11.2/files/` into the branch, keeping paths:

- `openpilot/common/hardware/comma/agnos_raylib_progress.py`: progress screen for AGNOS 20.x, where
  pyray has no raygui and the stock updater crashes at import.
- `openpilot/common/hardware/comma/agnos_progress.py`: Qt progress screen for older AGNOS without pyray.
- `openpilot/system/ui/fork_status.py`: first-boot and build status screen.
- `openpilot/selfdrive/assets/fork/road_logo.png`: logo shown by those screens.
- `openpilot/common/hardware/comma/tests/test_agnos_rollback_20x.py` and `test_agnos_progress.py`.
- `openpilot/system/fork/boot_logo.py` plus the two boot splash images, if you want the custom boot splash.

Then merge `launch_chffrplus.sh`. If your branch has not changed its launcher, you can replace the
file. Otherwise copy these parts into yours:

- the `fork_status`, `fork_status_start` and `fork_status_stop` functions near the top;
- the whole `agnos_init` function, which chooses the stock updater when pyray has raygui, the
  pure-pyray screen on AGNOS 20.x, and the headless `agnos.py --swap` path otherwise, with a
  3-strikes fast-crash fallback and a pause between retries;
- the `fork_status_start` / `fork_status_stop` calls around the build and manager start.

`launch_env.sh` is included only as a reference for `AGNOS_VERSION="19.9"`. Keep your branch's own
`launch_env.sh`, and set `AGNOS_VERSION` to the AGNOS release your branch needs.

**AGNOS manifest:** keep your branch's own `openpilot/system/hardware/comma/agnos.json` (the manifest
`agnos_init` passes to `agnos.py`). `agnos.json.example` is only a reference copy of a manifest for
the AGNOS 19.9 generation. To roll back to a different AGNOS release, use the manifest from an
openpilot release that shipped that AGNOS version.

Run the tests from the branch root:

```bash
python3 -m unittest openpilot.common.hardware.comma.tests.test_agnos_rollback_20x
```

### openpilot 0.9.7 layout

Copy from `openpilot-rollback/openpilot-0.9.7/files/`:

- `system/ui/fork_status.py`
- `system/hardware/tici/fork_agnos_progress.py`
- `selfdrive/assets/fork/road_logo.png`

Merge `launch_chffrplus.sh` the same way: the `fork_*` functions and the `agnos_init` function.
On this layout the screen path moves a newer AGNOS (18.4, 19.9, 20.x) down to the pinned AGNOS, falls
back to the stock 0.9.7 Qt updater only when that is safe, and otherwise runs headless
`agnos.py --swap`, then reboots. Keep the branch's own `system/hardware/tici/agnos.json`;
`agnos.json.example` is a reference copy of the manifest from that rollback branch.

Keep your branch's own PYTHONPATH line if your fork adds a third-party directory.

## Customize the boot splash and the webpage images

Placeholder images all show the road emblem and the text "custom openpilot AGNOS rollback installer".

| File | Size | Used for |
|---|---|---|
| `assets/boot_splash_placeholder_2160x1080.png` | 2160x1080 grayscale | `/usr/comma/bg.png`, the boot screen AGNOS 19.x shows on comma 3, 3X and comma 4 (scaled down on comma 4). |
| `assets/boot_splash_placeholder_portrait_1080x2160.png` | 1080x2160 RGB | `/usr/comma/bg.jpg`, the older Weston boot splash on comma 3 and 3X. |
| `assets/webpage_hero_placeholder_1600x640.png` | 1600x640 | Banner at the top of `site/index.html`. |
| `assets/road_logo.png` | 318x318 RGBA | Road emblem alone, for screens and icons. |

To use your own logo:

1. Put your logo where the road emblem is, and replace the small caption under the title, or remove it.
2. Save the boot splash at exactly 2160x1080 (PNG) and, if you support older AGNOS, 1080x2160.
3. Copy them into your branch as
   `openpilot/selfdrive/assets/images/boot_bg_2160x1080.png` and
   `openpilot/selfdrive/assets/images/boot_bg_portrait_1080x2160.png`.
4. Replace `openpilot/selfdrive/assets/fork/road_logo.png` with a square transparent PNG of your logo.
   The AGNOS update screen and the status screen load that file.
5. Optional brand text under the logo on the AGNOS update screens: set `BRAND_NAME` in
   `agnos_raylib_progress.py` and `agnos_progress.py`, or set the environment variable
   `FORK_BRAND_NAME`. It is empty by default.
6. Replace `site/assets/webpage_hero_placeholder.png` and the favicons in `site/assets/`.

`boot_logo.py install` writes the packaged images to `/usr/comma/bg.png` and `/usr/comma/bg.jpg`.
It checks the copied file against the hash of the packaged image, so changing the artwork needs no
hash constant update. It only remounts the root filesystem read-write for the copy and restores the
previous mount options afterwards. It does not touch the bootloader splash partition.

## Mockups

- `mockups/mockup_comma_boot_splash.png`: the placeholder boot splash as shown on the comma screen.
- `mockups/mockup_installer_webpage.png`: the placeholder landing page in a browser.
