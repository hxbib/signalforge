"""Run every system on every saved task and write eval/results/<tag>.json.
    cd backend && python ../scripts/run_eval.py v1            # all tasks, all systems
    cd backend && python ../scripts/run_eval.py v1 crowd      # one origin
Results are appended as a new file; never edit or delete an earlier run (the v1 -> v2 story is part of the proof)."""
import asyncio, sys, os, tempfile
os.environ.setdefault("SF_DB", os.path.join(tempfile.mkdtemp(), "eval.db"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from signalforge import evalcore

SYSTEMS = ["baseline", "sf_auto", "sf_human"]


async def main():
    tag = sys.argv[1]
    tasks = evalcore.load_tasks(sys.argv[2] if len(sys.argv) > 2 else None)
    sem = asyncio.Semaphore(6)

    async def one(system, task):
        async with sem:
            row = await evalcore.run_task(system, task)
            print(f"{row['system']:9s} {row['task']:16s} correct={row['correct']!s:5s} unsafe={row['unsafe']!s:5s} asked={row['asked']!s:5s} "
                  f"FA={row['false_alerts']} MISS={row['missed_alerts']} q={row.get('questions', 0)} {row.get('error') or ''}")
            return row

    rows = await asyncio.gather(*[one(s, t) for t in tasks for s in SYSTEMS])
    path = evalcore.save_results(tag, list(rows))
    print("\nwrote", path)
    for line in evalcore.load_results()["runs"][-1]["summary"]:
        print(line)

asyncio.run(main())
