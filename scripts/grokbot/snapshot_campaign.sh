# snapshot_campaign.sh - source from a host launcher (repo = $REPO if the launcher sets it, else $HOME/fly-dvfs-grokbot; mounted at /code).
# Copies a campaign script to a per-run, read-only file under campaign_snapshots/<container>/ and prints the
# container path of the copy. The running campaign then reads only its own copy, so later edits or commits to the
# original script in the shared NFS home cannot change what it executes (bash reads scripts incrementally).
# usage: CAM=$(snapshot_campaign scripts/gs/campaign_gs.sh "$NAME")   -> /code/campaign_snapshots/<NAME>/<ts>_campaign_gs.sh
snapshot_campaign() {
  local src="$1" tag="${2:-run}" repo="${REPO:-$HOME/fly-dvfs-grokbot}" rel dst
  rel="${src#/code/}"; rel="${rel#$repo/}"
  [ -f "$repo/$rel" ] || { echo "snapshot_campaign: no $repo/$rel" >&2; return 1; }
  dst="campaign_snapshots/$tag/$(date +%Y%m%dT%H%M%S)_$(basename "$rel")"
  mkdir -p "$repo/$(dirname "$dst")" || return 1
  cp "$repo/$rel" "$repo/$dst" && chmod a-w "$repo/$dst" || return 1
  ( cd "$repo" && git log -1 --format='%h %cI %s' > "campaign_snapshots/$tag/repo_commit.txt" 2>/dev/null; sha256sum "$rel" "$dst" > "campaign_snapshots/$tag/sha256.txt" 2>/dev/null )
  echo "/code/$dst"
}
