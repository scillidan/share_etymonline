#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DOWNLOAD="$ROOT/download"
mkdir -p "$DOWNLOAD"
cd "$ROOT"

PY=python3
command -v "$PY" >/dev/null 2>&1 || PY=python

usage() {
	cat <<'EOF'
Usage: just sync
Version is always w<wordcount> from the upstream stardict.ifo (e.g. w46133);
tag and env version overrides are intentionally not supported.
If the same-name remote tag already exists, new_release is set to false
(skip dictionary build and release). Delete the remote tag/release first to rebuild.
EOF
}

while (($#)); do
	case "$1" in
	-h | --help)
		usage
		exit 0
		;;
	*)
		echo "unknown argument: $1 (sync accepts no arguments)" >&2
		exit 2
		;;
	esac
done

url="https://tovotu.de/data/stardict/etymonline.zip"
archive="$DOWNLOAD/etymonline.zip"
source_dir="$DOWNLOAD/etymonline"
archive_tmp="$DOWNLOAD/.etymonline.zip.$$.tmp"
extract_tmp="$DOWNLOAD/.extract.$$.tmp"
api_tmp="$DOWNLOAD/.tag-ref.$$.json"
version_tmp="$DOWNLOAD/.version.$$.tmp"
release_tmp="$DOWNLOAD/.new-release.$$.tmp"
trap 'rm -f "$archive_tmp" "$api_tmp" "$version_tmp" "$release_tmp"; rm -rf "$extract_tmp"' EXIT

source_wordcount() {
	local ifo=$1 wordcount
	[[ -s "$ifo" ]] || return 1
	wordcount=$(sed -n 's/^wordcount=\([0-9][0-9]*\)\r\?$/\1/p' "$ifo" | head -n 1)
	[[ -n "$wordcount" ]] || return 1
	printf '%s' "$wordcount"
}

valid_source() {
	local dir=$1 wc
	[[ -s "$dir/etymonline/stardict.idx" ]] || return 1
	if [[ ! -s "$dir/etymonline/stardict.dict.dz" && ! -s "$dir/etymonline/stardict.dict" ]]; then
		return 1
	fi
	wc=$(source_wordcount "$dir/etymonline/stardict.ifo") || return 1
	[[ "$wc" =~ ^[0-9]+$ ]]
}

if valid_source "$DOWNLOAD"; then
	echo "already downloaded and verified: ${source_dir#"$ROOT/"}" >&2
else
	mkdir -p "$extract_tmp"
	if [[ -s "$archive" ]] && unzip -q "$archive" -d "$extract_tmp" 2>/dev/null && valid_source "$extract_tmp"; then
		echo "re-extracting from cached archive" >&2
	else
		rm -rf "$extract_tmp"
		mkdir -p "$extract_tmp"
		curl -fL --retry 3 "$url" -o "$archive_tmp"
		unzip -q "$archive_tmp" -d "$extract_tmp"
		valid_source "$extract_tmp" || {
			echo "downloaded etymonline.zip is missing valid stardict files or wordcount" >&2
			exit 1
		}
		mv -f "$archive_tmp" "$archive"
	fi
	rm -rf "$source_dir"
	mv "$extract_tmp/etymonline" "$source_dir"
fi

wc=$(source_wordcount "$source_dir/stardict.ifo")
[[ "$wc" =~ ^[0-9]+$ ]] || {
	echo "could not read numeric wordcount from ${source_dir#"$ROOT/"}stardict.ifo" >&2
	exit 1
}
version="w$wc"

repo=${GITHUB_REPOSITORY:-}
if [[ -z "$repo" ]]; then
	remote=$(git -C "$ROOT" remote get-url origin 2>/dev/null || true)
	repo=$(printf '%s\n' "$remote" | sed -E 's#.*github\.com[:/]##; s#\.git$##')
fi
[[ -n "$repo" ]] || {
	echo "cannot determine GitHub repository for tag check" >&2
	exit 1
}

api=(curl -sS -L --retry 3 -H 'Accept: application/vnd.github+json')
if [[ -n "${GH_TOKEN:-}" ]]; then
	api+=(-H "Authorization: Bearer $GH_TOKEN")
fi
if ! http_code=$("${api[@]}" -o "$api_tmp" -w '%{http_code}' "https://api.github.com/repos/$repo/git/ref/tags/$version"); then
	echo "GitHub tag query failed (network/timeout error)" >&2
	exit 1
fi

new_release=false
if [[ "$http_code" == "404" ]]; then
	new_release=true
	echo "Remote tag $version does not exist (HTTP 404): build and release are allowed." >&2
elif [[ "$http_code" == "200" ]]; then
	"$PY" -c 'import json,sys
with open(sys.argv[1], encoding="utf-8") as f:
    data = json.load(f)
ref = data.get("ref") if isinstance(data, dict) else None
if not (isinstance(ref, str) and ref.startswith("refs/tags/") and len(ref) > len("refs/tags/")):
    sys.exit(1)' "$api_tmp" 2>/dev/null || {
		echo "invalid GitHub tag ref JSON (HTTP 200) for $version" >&2
		exit 1
	}
	echo "Remote tag $version already exists: skipping dictionary build and release (delete remote tag/release first to rebuild)." >&2
else
	echo "GitHub tag query failed with HTTP $http_code" >&2
	exit 1
fi

printf '%s\n' "$version" >"$version_tmp"
mv -f "$version_tmp" "$DOWNLOAD/.version"
printf '%s\n' "$new_release" >"$release_tmp"
mv -f "$release_tmp" "$DOWNLOAD/.new-release"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
	{
		printf 'version=%s\n' "$version"
		printf 'new_release=%s\n' "$new_release"
	} >>"$GITHUB_OUTPUT"
fi
printf '%s\n' "$version"
