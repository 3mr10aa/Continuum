#!/bin/bash
# Measures word error for every rung of the local voice ladder on Amr's own clips,
# and writes models/measurements.json, which the Settings screen reads. A rung with
# no entry shows "not measured" in the app: nothing borrows another rung's number.
#
#   ./tools/measure-voice.sh <models dir> <clips dir> <references.json> [whisper-cli]
#
# references.json: {"<clip name>": "<the words that were said>"}
set -u
MODELS=${1:?models dir}
CLIPS=${2:?clips dir}
REFS=${3:?references json}
CLI=${4:-whisper-cli}
OUT="$MODELS/measurements.json"
echo "{" > "$OUT"
first=1
for m in "$MODELS"/ggml-large-v3-turbo-q*.bin; do
  [ -f "$m" ] || continue
  name=$(basename "$m")
  total_err=0; total_ref=0; secs=0
  for clip in "$CLIPS"/*.wav; do
    ref=$(python3 -c "import json,sys;d=json.load(open('$REFS'));print(d.get('$(basename "$clip" .wav)',''))")
    [ -n "$ref" ] || continue
    s=$(date +%s)
    hyp=$("$CLI" -m "$m" -l ar -nt -np -t 1 -f "$clip" 2>/dev/null | tr -d '\n')
    secs=$(( secs + $(date +%s) - s ))
    read -r e n <<<"$(python3 - "$ref" "$hyp" <<'PY'
import re,sys
def norm(t):
    t=re.sub(r'[^\u0600-\u06FF\s]',' ',t)
    for a,b in (('ئ','ي'),('ؤ','و'),('أ','ا'),('إ','ا'),('آ','ا'),('ى','ي'),('ة','ه')):
        t=t.replace(a,b)
    return [w for w in t.split() if w]
r,h=norm(sys.argv[1]),norm(sys.argv[2])
d=[[0]*(len(h)+1) for _ in range(len(r)+1)]
for i in range(len(r)+1): d[i][0]=i
for j in range(len(h)+1): d[0][j]=j
for i in range(1,len(r)+1):
    for j in range(1,len(h)+1):
        d[i][j]=min(d[i-1][j]+1,d[i][j-1]+1,d[i-1][j-1]+(r[i-1]!=h[j-1]))
print(d[len(r)][len(h)], len(r))
PY
)"
    total_err=$((total_err+e)); total_ref=$((total_ref+n))
  done
  if [ "$total_ref" -gt 0 ]; then
    wer=$(python3 -c "print(round(100*$total_err/$total_ref,1))")
  else
    wer=null
  fi
  [ $first -eq 1 ] || echo "," >> "$OUT"
  first=0
  printf '  "%s": {"wer": %s, "errors": %s, "ref_words": %s, "seconds": %s}' "$name" "$wer" "$total_err" "$total_ref" "$secs" >> "$OUT"
done
echo "" >> "$OUT"
echo "}" >> "$OUT"
cat "$OUT"
