# snapshot_campaign.sh - source from a host launcher (repo = $HOME/fly-dvfs-grokbot, mounted at /code).
# Copies a campaign script to a per-run, read-only file under campaign_snapshots/<container>/ and prints the
# container path of the copy. The running campaign then reads only its own copy, so later edits or commits to the
# original script in the shared NFS home cannot change what it executes (bash reads scripts incrementally).
# usage: CAM=$(snapshot_campaign scripts/gs/campaign_gs.sh "$NAME")   -> /code/campaign_snapshots/<NAME>/<ts>_campaign_gs.sh
snapshot_campaign() {
  local src="$1" tag="${2:-run}" repo="$HOME/fly-dvfs-grokbot" rel dst
  rel="${src#/code/}"; rel="${rel#$repo/}"
  [ -f "$repo/$rel" ] || { echo "snapshot_campaign: no $repo/$rel" >&2; return 1; }
  dst="campaign_snapshots/$tag/$(date +%Y%m%dT%H%M%S)_$(basename "$rel")"
  mkdir -p "$repo/$(dirname "$dst")" || return 1
  cp "$repo/$rel" "$repo/$dst" && chmod a-w "$repo/$dst" || return 1
  ( cd "$repo" && git log -1 --format='%h %cI %s' > "campaign_snapshots/$tag/repo_commit.txt" 2>/dev/null; sha256sum "$rel" "$dst" > "campaign_snapshots/$tag/sha256.txt" 2>/dev/null )
  echo "/code/$dst"
}

# snapshot_code (code review #1): copy a Python package directory (e.g. snap_gs) to a per-run, read-only tree next to the
# campaign script snapshot and write CODE_VERSION.json (git commit, dirty flag, time) into it. The campaign imports only
# that copy, so edits or commits to the live tree during a campaign cannot change the controller mid-campaign, and every
# gs_summary.json records which code ran (flydvfs_gs.__main__.code_version reads CODE_VERSION.json).
# usage: CODE=$(snapshot_code snap_gs "$NAME")   -> /code/campaign_snapshots/<NAME>/<ts>_snap_gs
snapshot_code() {
  local src="$1" tag="${2:-run}" repo="$HOME/fly-dvfs-grokbot" rel dst rev dirty
  rel="${src#/code/}"; rel="${rel#$repo/}"; rel="${rel%/}"
  [ -d "$repo/$rel" ] || { echo "snapshot_code: no $repo/$rel" >&2; return 1; }
  dst="campaign_snapshots/$tag/$(date +%Y%m%dT%H%M%S)_$(basename "$rel")"
  mkdir -p "$repo/$dst" || return 1
  ( cd "$repo/$rel" && tar --exclude=__pycache__ --exclude=tests -cf - . ) | ( cd "$repo/$dst" && tar -xf - ) || return 1
  rev=$(cd "$repo" && git rev-parse HEAD 2>/dev/null)
  dirty=$(cd "$repo" && [ -n "$(git status --porcelain -- "$rel" 2>/dev/null)" ] && echo true || echo false)
  printf '{"rev": "%s", "dirty": %s, "source_dir": "%s", "snapshot": "%s", "time": "%s"}\n' \
    "$rev" "$dirty" "$rel" "$dst" "$(date -Is)" > "$repo/$dst/CODE_VERSION.json" || return 1
  chmod -R a-w "$repo/$dst" || return 1
  echo "/code/$dst"
}
