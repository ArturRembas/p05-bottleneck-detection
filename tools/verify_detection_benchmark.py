"""Independent standard-library verification and summary of detector records."""
import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median, mean, quantiles

BASE_SHA = "43cebca9a64b5953197bfce5fe8405c3f0989679110ef25a612cedf5843459b2"
SIZES = (300, 3000, 12000, 30000)
PROFILES = ("P1","P2","P3")
FORMATS = ("csv","xes")
TIMINGS = ("ingestion_ms","mining_service_ms","mining_pipeline_ms","detection_ms","end_to_end_ms","serialization_ms","round_trip_validation_ms")
RSS = ("before_ingestion_kib","after_ingestion_kib","after_mining_kib","after_detection_kib","after_serialization_kib","after_round_trip_kib","final_peak_kib")
BASE_FIELDS = {"source_sha256":"source_sha256","source_bytes":"source_bytes",
               "mining_result_sha256":"result_sha256","mining_result_bytes":"mining_result_bytes",
               "mining_analytical_sha256":"analytical_sha256","metric_support":"metric_support","case_count":"case_count"}
STABLE = tuple(BASE_FIELDS) + ("policy","detection_result_sha256","detection_analytical_sha256","detection_result_bytes","counts","checks")

def require(ok, message):
    if not ok:
        raise ValueError(message)

def key(r):
    return r["profile"], r["source_format"], r["event_count"]

def load(path):
    def bad_constant(value):
        raise ValueError(f"Nonfinite JSON: {value}")
    return [json.loads(line, parse_constant=bad_constant) for line in path.read_text().splitlines() if line.strip()]

def group(rows, sizes, reps):
    g = defaultdict(list)
    for r in rows:
        g[key(r)].append(r)
    require(set(g) == {(p,f,n) for p in PROFILES for f in FORMATS for n in sizes}, "Wrong matrix")
    for k, rs in g.items():
        require(len(rs) == reps and {r["repetition"] for r in rs} == set(range(1,reps+1)), f"Wrong repetitions: {k}")
    return g

def is_digest(s):
    return isinstance(s,str) and len(s)==64 and all(c in "0123456789abcdef" for c in s)

def validate(r, historical):
    p,f,n = key(r)
    c = n // (30 if p=="P3" else 10)
    l1 = 10 if p=="P3" else 5
    require(r["case_count"] == c, "Wrong case count")
    require(r["counts"] == {"l1_targets":l1,"l2_targets":5,"l1_observations":n-c,
                            "l2_observations":0 if p=="P1" else (n//3 if p=="P3" else n),
                            "findings":l1+(0 if p=="P1" else 5),"reference_entries":l1}, f"Wrong signal population {key(r)}")
    require(r["policy"] == {"policy_version":"0.1.0","min_observations":3,"min_distinct_cases":3}, "Wrong policy")
    require(r["hash_seed"] == "0" and r["python_version"] == historical["python_version"]
            and r["machine"] == historical["machine"], "Runtime mismatch")
    for new, old in BASE_FIELDS.items():
        require(r[new] == historical[old], f"Historical WP-M2-05 mismatch: {key(r)} {new}")
    require(set(r["checks"]) == {"round_trip","warm_payload_identity","warm_source_immutability","arithmetic_oracle","provenance"}
            and all(x is True for x in r["checks"].values()), "Missing checks")
    t=r["timings_ms"]
    require(set(t)==set(TIMINGS) and all(math.isfinite(x) and x >= 0 for x in t.values()), "Invalid timings")
    require(t["detection_ms"] > 0 and t["ingestion_ms"]+t["mining_service_ms"] > 0, "Invalid timing denominator")
    require(t["mining_pipeline_ms"] >= t["ingestion_ms"]+t["mining_service_ms"], "Invalid mining time")
    require(t["end_to_end_ms"] >= t["mining_pipeline_ms"]+t["detection_ms"], "Invalid end-to-end time")
    require(math.isclose(r["detection_overhead_percent"],100*t["detection_ms"]/(t["ingestion_ms"]+t["mining_service_ms"]),rel_tol=1e-12), "Wrong overhead")
    require(len(r["warm_detection_ms"])==3 and all(math.isfinite(x) and x>0 for x in r["warm_detection_ms"]), "Invalid warm samples")
    require(set(r["rss"])==set(RSS), "Invalid RSS fields")
    v=[r["rss"][stage] for stage in RSS]
    require(all(isinstance(x,int) and x>0 for x in v) and v==sorted(v), "Invalid high-water marks")
    require(isinstance(r["detection_result_bytes"],int) and r["detection_result_bytes"]>0, "Invalid size")
    for field in ("source_sha256","mining_result_sha256","mining_analytical_sha256","detection_result_sha256","detection_analytical_sha256"):
        require(is_digest(r[field]), f"Invalid hash: {field}")

def stable(rs, ref):
    for r in rs:
        for field in STABLE:
            require(r[field]==ref[field], f"Payload instability {key(r)} {field}")

def summarize(g, old):
    summary=[]
    for k, rs in sorted(g.items()):
        p,f,n=k
        first=rs[0]
        row={"profile":p,"source_format":f,"event_count":n,"case_count":first["case_count"],
             "repetitions":len(rs),**first["counts"]}
        metrics={m:[r["timings_ms"][m] for r in rs] for m in TIMINGS}
        metrics["detection_overhead_percent"]=[r["detection_overhead_percent"] for r in rs]
        # Per-worker medians avoid treating dependent warm observations as independent runs.
        metrics["warm_detection_worker_median_ms"]=[median(r["warm_detection_ms"]) for r in rs]
        for m,vs in metrics.items():
            q1,_,q3=quantiles(vs,n=4,method="inclusive")
            for suffix,value in (("median",median(vs)),("min",min(vs)),("max",max(vs)),("mean",mean(vs)),("iqr",q3-q1)):
                row[f"{m}_{suffix}"]=value
        row.update({
            "historical_mining_pipeline_ms_median":median(r["timings_ms"]["end_to_end_ms"] for r in old[k]),
            "mining_result_bytes":first["mining_result_bytes"],
            "detection_result_bytes":first["detection_result_bytes"],
            "detection_to_mining_size_percent":100*first["detection_result_bytes"]/first["mining_result_bytes"],
            "peak_through_mining_mib":max(r["rss"]["after_mining_kib"] for r in rs)/1024,
            "peak_through_detection_mib":max(r["rss"]["after_detection_kib"] for r in rs)/1024,
            "highwater_increment_detection_mib_max":max(r["rss"]["after_detection_kib"]-r["rss"]["after_mining_kib"] for r in rs)/1024,
            "peak_through_detection_round_trip_mib":max(r["rss"]["after_round_trip_kib"] for r in rs)/1024,
            "final_peak_including_audit_mib":max(r["rss"]["final_peak_kib"] for r in rs)/1024,
        })
        summary.append(row)
    return summary

def verify(raw, baseline, summary, mode, smoke=None):
    require(hashlib.sha256(baseline.read_bytes()).hexdigest()==BASE_SHA, "Historical baseline checksum mismatch")
    old=group(load(baseline),SIZES,5)
    for k,rs in old.items():
        require(all(all(r[v]==rs[0][v] for v in BASE_FIELDS.values()) for r in rs),f"Unstable historical data: {k}")
    sizes,reps=((300,),2) if mode=="smoke" else (SIZES,5)
    g=group(load(raw),sizes,reps)
    for k,rs in g.items():
        for r in rs:
            validate(r,old[k][0])
        stable(rs,rs[0])
    for p in PROFILES:
        for n in sizes:
            a,b=g[p,"csv",n][0],g[p,"xes",n][0]
            require(a["detection_analytical_sha256"]==b["detection_analytical_sha256"] and a["counts"]==b["counts"],f"Cross-format analytical mismatch: {p}/{n}")
            require(a["detection_result_sha256"]!=b["detection_result_sha256"],"Format-specific provenance disappeared")
    if mode=="full":
        require(smoke is not None,"Full verification requires accepted smoke records")
        sg=group(load(smoke),(300,),2)
        for k,rs in sg.items():
            for r in rs:
                validate(r,old[k][0])
            stable(rs,g[k][0])
        print("PASS: smoke fingerprints preserved (12/12).")
    summary_rows=summarize(g,old)
    with summary.open("x",encoding="utf-8",newline="") as out:
        w=csv.DictWriter(out,fieldnames=tuple(summary_rows[0]))
        w.writeheader(); w.writerows(summary_rows)
    print(f"PASS: {len(g)*reps} workers; {len(g)} configurations; historical mining fingerprints preserved.")
    print(f"PASS: {len(sizes)*3} CSV/XES analytical comparisons; arithmetic oracle, round-trip and warm checks.")
    print(f"PASS: {len(summary_rows)} summary rows written to {summary}.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw",type=Path)
    parser.add_argument("baseline",type=Path)
    parser.add_argument("summary",type=Path)
    parser.add_argument("--mode",choices=("smoke","full"),required=True)
    parser.add_argument("--smoke",type=Path)
    args=parser.parse_args()
    verify(**vars(args))

if __name__=="__main__":
    main()
