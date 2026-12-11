"""Turn locust CSV output into a markdown table."""

import csv
import os
import sys

work = sys.argv[1]
levels = sorted(int(f[1:-10]) for f in os.listdir(work) if f.startswith("u") and f.endswith("_stats.csv"))
print("| Users | Requests | Req/s | Failures | Median ms | p95 ms | p99 ms | Max ms |")
print("|---:|---:|---:|---:|---:|---:|---:|---:|")
rows = {}
for u in levels:
    with open(os.path.join(work, f"u{u}_stats.csv")) as f:
        data = list(csv.DictReader(f))
    rows[u] = data
    agg = next(r for r in data if r["Name"] == "Aggregated")
    n, fails = int(agg["Request Count"]), int(agg["Failure Count"])
    print(
        f"| {u} | {n} | {float(agg['Requests/s']):.1f} | {fails} ({100 * fails / max(n, 1):.2f}%) | "
        f"{agg['50%']} | {agg['95%']} | {agg['99%']} | {float(agg['Max Response Time']):.0f} |"
    )
print()
for u in levels:
    print(f"\n**{u} users, per endpoint**\n")
    print("| Endpoint | Requests | Failures | Median ms | p95 ms | p99 ms |")
    print("|---|---:|---:|---:|---:|---:|")
    for r in rows[u]:
        if r["Name"] == "Aggregated":
            continue
        print(
            f"| {r['Type']} {r['Name'].split(' ', 1)[-1]} | {r['Request Count']} | {r['Failure Count']} | "
            f"{r['50%']} | {r['95%']} | {r['99%']} |"
        )
