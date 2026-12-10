#!/bin/zsh
# Re-downloads the gold-set recordings from Drive. The Drive file ids are private: put one "YYYY-MM-DD:<drive file id>"
# per line in ~/.scratch/steno-golden/drive-ids.txt.
ids=~/.scratch/steno-golden/drive-ids.txt
[ -r "$ids" ] || { echo "fetch.sh: put 'date:drive-file-id' lines in $ids" >&2; exit 1; }
cd ~/.scratch/steno-golden/meet
while IFS=: read -r d id; do
  [ -n "$d" ] || continue
  echo "START $d"
  rclone backend copyid gdrive: "$id" "./$d.mp4" 2>&1 | tail -3
  echo "END $d rc=$?"
done < "$ids"
echo ALLDONE
