# share_etymonline

[![Release](https://github.com/scillidan/share_etymonline/actions/workflows/release.yml/badge.svg)](https://github.com/scillidan/share_etymonline/actions/workflows/release.yml)

Data from `etymonline.zip` (StarDict) on [Free StarDict dictionaries](https://tuxor1337.frama.io/firedict/dictionaries.html) ([Online Etymology Dictionary](http://etymonline.com), © Douglas Harper).

## Usage

1. Download files from [Releases](https://github.com/scillidan/share_etymonline/releases).
2. Use them in GoldenDict (StarDict format), sdcv, dictd.
3. See preview screenshot [here](asset/).

### sdcv

```sh
export STARDICT_DATA_DIR="<path_to_dictionaries>"
chmod +x ./bin/sdcv-awk.sh
# Install
ln -sfn $(pwd)/bin/sdcv-awk.sh ~/.local/bin/sdcv-awk
# Usage
sdcv -0 -1 --color --use-dict etymonline -n <word> | sdcv-awk
# Uninstall
rm ~/.local/bin/sdcv-awk
```

### dictd

```sh
# Arch
unzip etymonline-<version>-dictd.zip
sudo cp etymonline-<version>-dictd.{index,dict.dz} /usr/share/dictd/
sudo vim /etc/dict/dictd.conf
```

```
# Add database
database etymonline {
	data /usr/share/dictd/etymonline-<version>-dictd.dict.dz
	index /usr/share/dictd/etymonline-<version>-dictd.index
}
```

```sh
sudo systemctl restart dictd.service
```

```sh
chmod +x ./bin/dictd-awk.sh
# Install
ln -sfn $(pwd)/bin/dictd-awk.sh ~/.local/bin/dictd-awk
# Usage
dict --host localhost --port 2528 --database etymonline -n <word> | dictd-awk
```

## Local build

Build dependencies: `uv`, `just`, `mise`, Bash, `curl`, `git`, `zip` and `unzip` (`shellcheck` is used by `just check`; `sha256sum` writes `SHA256SUMS`). Python build tools come from `requirements.txt`. And macOS is untested; `sha256sum` is usually provided by coreutils.

```sh
# Trust and install the mise-pinned check tools (hk, ruff, shfmt).
mise trust
mise install

# Run static checks and etymonline content checks.
just check

# Download and verify FireDict into download/ (GH_TOKEN avoids anonymous GitHub API rate limits).
# Version is always w<wordcount> from upstream stardict.ifo (e.g. w46133), with no custom version override.
just sync

# Sync and build the HTML Tabfile plus all formats supported on this platform (aard2 skipped on Windows).
just gen

# Sync and generate only the HTML Tabfile (no ANSI Tabfile, no dictionary packages).
just gen --data

# Build from the last sync cache (download/.version and data/); sync runs only if download/.version is missing.
just gen --dist

# Select formats with repeatable --format (stardict, sdcv, dictd, yomichan, aard2).
just gen --dist --format stardict --format sdcv

# Re-generate and check the HTML Tabfile from cached raw (catches tags missed by gen_tabfile.py).
V=$(cat download/.version); uv run scripts/gen_tabfile.py "download/etymonline-$V.raw.txt" "data/etymonline-$V.txt" && uv run scripts/check_tabfile.py "data/etymonline-$V.txt"

# Re-generate the ANSI Tabfile and check it plus source consistency against the HTML Tabfile.
uv run scripts/gen_tabfile_ansi.py "data/etymonline-$V.txt" "data/etymonline-$V-ansi.txt" && uv run scripts/check_tabfile_ansi.py "data/etymonline-$V-ansi.txt" "data/etymonline-$V.txt"
```

### Online prototype (parallel to FireDict, local use only)

`scripts/sync_online.py` scrapes `etymonline.com` via Playwright into SQLite `entry_html`, exports a deterministic versioned raw Tabfile (`w<count>-<hash12>`), and `scripts/gen_online.sh` packages it without touching `sync.sh`/`gen.sh` or publishing releases. Packages are named `etymonline-online-<version>-*` and use `data/description_online.md`. For local personal review only (Cloudflare blocks automated live HTML requests from unverified sessions; Wayback replay exports are marked with their `source_base_url` and are not live-latest data). See `uv run scripts/sync_online.py --help` and `just gen-online --help` for options, and pass `--audit` to `scripts/gen_tabfile_online.py` for the reviewed text-rule summary.

```sh
uv run scripts/sync_online.py import-sitemap
uv run scripts/sync_online.py fetch --words sample-words.txt --limit 50
uv run scripts/sync_online.py export
V=$(ls download/etymonline-online-*.manifest.json | head -1 | sed -E 's/.*etymonline-online-(.*)\.manifest\.json/\1/')
just gen-online --version "$V"
```
