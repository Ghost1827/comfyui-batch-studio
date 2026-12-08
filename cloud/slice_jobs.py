"""Slice a package's jobs.json into deterministic per-block files.

run_jobs.py resumes only by checking whether out_dir/<prefix>.png already
exists. Because the working method deletes cloud PNGs after every download,
that check cannot advance the cursor on its own: with a full jobs.json each
block would restart at job 1 and redraw the same 40 images.

So each block runs its own slice file: jobs_part000_040.json, etc. The slice
is derived from the index range, independent of any cloud state.
"""
import json
import os
import sys

pkg_dir = sys.argv[1]
start = int(sys.argv[2])      # 0-based inclusive
count = int(sys.argv[3])
out_dir = sys.argv[4] if len(sys.argv) > 4 else os.path.join(os.path.dirname(pkg_dir), "..")

with open(os.path.join(pkg_dir, "jobs.json"), "r", encoding="utf-8-sig") as f:
    jobs = json.load(f)

end = min(start + count, len(jobs))
sl = jobs[start:end]
name = "jobs_part%03d_%03d.json" % (start + 1, end)
path = os.path.join(pkg_dir, name)
with open(path, "w", encoding="utf-8") as f:
    json.dump(sl, f, ensure_ascii=False)

print("%s jobs=%d range=%d-%d first=%s last=%s" % (
    path, len(sl), start + 1, end, sl[0]["prefix"] if sl else "-",
    sl[-1]["prefix"] if sl else "-"))
