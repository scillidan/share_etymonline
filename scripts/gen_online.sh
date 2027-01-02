#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"

# Independent online-build pipeline; never reuses FireDict tags or legacy data/description.md.
bookname=etymonline-online
mode=all
formats=()
manifest=""
version=""
pyglossary_cmd=()

usage() {
	cat <<'EOF'
Usage: just gen-online [--manifest PATH | --version VER] [--data] [--format FORMAT]...
Build local dictionary packages from an etymonline-online export (version comes from
the export manifest, e.g. w4-f5da0cbd1a9b). Packages are named etymonline-online-<version>-*
so they never collide with FireDict packages. For local personal use and review only.
Formats: stardict, sdcv, dictd, yomichan, aard2 (aard2 not supported on Windows).
EOF
}

PY=python3
command -v "$PY" >/dev/null 2>&1 || PY=python

pyglossary() {
	if ((${#pyglossary_cmd[@]} == 0)); then
		if [[ "${OS:-}" == Windows_NT ]]; then
			# PyGlossary cannot locate package data in uv's ephemeral Windows environments.
			uv venv --allow-existing "$ROOT/.venv" >&2
			uv pip install --python "$ROOT/.venv" -r "$ROOT/requirements.txt" >&2
			pyglossary_cmd=("$ROOT/.venv/Scripts/pyglossary.exe" --ui=cmd)
		else
			pyglossary_cmd=(uv run --no-project --with-requirements "$ROOT/requirements.txt" pyglossary --ui=cmd)
		fi
	fi
	"${pyglossary_cmd[@]}" "$@"
}

zip_stardict() {
	local stem=$1 zip_name=$2
	local files=("$stem.ifo" "$stem.idx")
	local file
	for file in "${files[@]}"; do
		[[ -f "$file" ]] || {
			echo "packaging stardict: missing $file" >&2
			return 1
		}
	done
	if [[ -f "$stem.dict.dz" ]]; then
		files+=("$stem.dict.dz")
	elif [[ -f "$stem.dict" ]]; then
		files+=("$stem.dict")
	else
		echo "packaging stardict: missing $stem.dict or $stem.dict.dz" >&2
		return 1
	fi
	[[ ! -f "$stem.syn" ]] || files+=("$stem.syn")
	rm -f "$zip_name"
	zip -q -j "$zip_name" "${files[@]}"
}

zip_dictd() {
	local stem=$1 zip_name=$2
	[[ -f "$stem.index" ]] || {
		echo "packaging dictd: missing $stem.index" >&2
		return 1
	}
	[[ -f "$stem.dict.dz" ]] || {
		echo "packaging dictd: missing $stem.dict.dz" >&2
		return 1
	}
	rm -f "$zip_name"
	zip -q -j "$zip_name" "$stem.index" "$stem.dict.dz"
}

while (($#)); do
	case "$1" in
	--manifest)
		(($# >= 2)) || {
			echo "--manifest requires a path" >&2
			exit 2
		}
		manifest=$2
		shift 2
		;;
	--version)
		(($# >= 2)) || {
			echo "--version requires a value" >&2
			exit 2
		}
		version=$2
		shift 2
		;;
	--data)
		[[ "$mode" == all ]] || {
			echo "choose only one mode" >&2
			exit 2
		}
		mode=data
		shift
		;;
	--format)
		(($# >= 2)) || {
			echo "--format requires a value" >&2
			exit 2
		}
		case "$2" in
		stardict | sdcv | dictd | yomichan | aard2) formats+=("$2") ;;
		*)
			echo "unsupported format: $2" >&2
			exit 2
			;;
		esac
		shift 2
		;;
	-h | --help)
		usage
		exit 0
		;;
	*)
		echo "unknown argument: $1" >&2
		usage >&2
		exit 2
		;;
	esac
done

[[ -z "$manifest" || -z "$version" ]] || {
	echo "use only one of --manifest or --version" >&2
	exit 2
}
if [[ -z "$manifest" ]]; then
	[[ -n "$version" ]] || {
		echo "provide --manifest PATH or --version VER (from sync_online.py export)" >&2
		exit 2
	}
	manifest="download/etymonline-online-$version.manifest.json"
fi
[[ -s "$manifest" ]] || {
	echo "manifest not found: $manifest" >&2
	exit 1
}

meta=$(MANIFEST="$manifest" "$PY" -c '
import hashlib, json, os, re, sys
from pathlib import Path
mp = Path(os.environ["MANIFEST"])
m = json.loads(mp.read_text(encoding="utf-8"))
v = m.get("version", "")
if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", v) or ".." in v:
    sys.exit(f"invalid version in manifest: {v!r}")
raw = mp.with_name(mp.name[: -len(".manifest.json")] + ".raw.txt") if mp.name.endswith(".manifest.json") else Path("")
if not raw.is_file():
    sys.exit(f"raw export missing next to manifest: {raw}")
digest = hashlib.sha256(raw.read_bytes()).hexdigest()
if digest != m.get("raw_tabfile_sha256"):
    sys.exit(f"raw sha256 mismatch for {raw}")
print(v)
print(raw.resolve().as_posix())
src = m.get("source_base_url", "")
if src != "https://www.etymonline.com":
    print(f"WARNING: source_base_url is {src} (not live etymonline.com); keep local for review only", file=sys.stderr)
')
mapfile -t meta_lines <<<"$meta"
version=$(printf '%s' "${meta_lines[0]}" | tr -d '\r')
raw=$(printf '%s' "${meta_lines[1]}" | tr -d '\r')

is_windows=false
[[ "${OS:-}" == Windows_NT ]] && is_windows=true
has_format() {
	local requested=$1 f
	for f in "${formats[@]}"; do
		[[ "$f" == "$requested" ]] && return 0
	done
	return 1
}
if ((${#formats[@]} == 0)); then
	formats=(stardict sdcv dictd yomichan)
	[[ "$is_windows" == false ]] && formats+=(aard2)
fi
if [[ "$is_windows" == true ]] && has_format aard2; then
	echo "aard2 is not supported on Windows (requires PyICU)" >&2
	exit 2
fi

prefix="$bookname-$version"
html="data/$prefix.txt"
ansi="data/$prefix-ansi.txt"
audit="download/$prefix-rules-audit.md"
mkdir -p data download dist

uv run scripts/gen_tabfile_online.py "$raw" "$html" --audit "$audit"
uv run scripts/check_tabfile.py "$html"
if [[ "$mode" == data ]]; then
	exit 0
fi

if has_format sdcv || has_format dictd; then
	uv run scripts/gen_tabfile_ansi.py "$html" "$ansi"
	uv run scripts/check_tabfile_ansi.py "$ansi" "$html"
fi

tmp=$(mktemp -d "$ROOT/dist/.build-online.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
artifacts=()
if has_format stardict; then
	stem="$tmp/$prefix-stardict"
	pyglossary "$html" "$stem" --read-format=Tabfile --write-format=StardictMergeSyns --name="$bookname"
	uv run scripts/gen_patch.py "$stem.ifo" "$version" --bookname "$bookname" --description-md data/description_online.md
	zip_stardict "$stem" "dist/$prefix-stardict.zip"
	artifacts+=("dist/$prefix-stardict.zip")
fi
if has_format sdcv; then
	stem="$tmp/$prefix-sdcv"
	pyglossary "$ansi" "$stem" --read-format=Tabfile --write-format=StardictMergeSyns --name="$bookname"
	uv run scripts/gen_patch.py "$stem.ifo" "$version" --bookname "$bookname" --description-md data/description_online.md
	zip_stardict "$stem" "dist/$prefix-sdcv.zip"
	artifacts+=("dist/$prefix-sdcv.zip")
fi
if has_format dictd; then
	stem="$tmp/$prefix-dictd"
	pyglossary "$ansi" "$stem" --read-format=Tabfile --write-format=DictOrg --write-options=dictzip=true --name="$bookname"
	zip_dictd "$stem" "dist/$prefix-dictd.zip"
	artifacts+=("dist/$prefix-dictd.zip")
fi
if has_format yomichan; then
	pyglossary "$html" "dist/$prefix-yomichan.zip" --read-format=Tabfile --write-format=Yomichan --name="$bookname"
	[[ -s "dist/$prefix-yomichan.zip" ]] || {
		echo "missing output: dist/$prefix-yomichan.zip" >&2
		exit 1
	}
	artifacts+=("dist/$prefix-yomichan.zip")
fi
if has_format aard2; then
	pyglossary "$html" "dist/$prefix-aard2.slob" --read-format=Tabfile --write-format=Aard2Slob --name="$bookname"
	[[ -s "dist/$prefix-aard2.slob" ]] || {
		echo "missing output: dist/$prefix-aard2.slob" >&2
		exit 1
	}
	artifacts+=("dist/$prefix-aard2.slob")
fi

(
	cd dist
	names=()
	for file in "${artifacts[@]}"; do
		names+=("$(basename "$file")")
	done
	sha256sum "${names[@]}" >SHA256SUMS.online.tmp
	mv -f SHA256SUMS.online.tmp SHA256SUMS.online
)
