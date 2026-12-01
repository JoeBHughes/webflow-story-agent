"""AI visibility snapshot: how often do Claude's answers to buyer questions name Webflow?

An automated script sends each question in questions.csv to each model a set number of times, saves every answer,
then counts which website platforms each answer names and which one it names first. None of the questions name a
vendor. Plain API answers use no web search, so this is a baseline, not what a chat app with search shows.

Independent interview project by Joe Hughes. Not affiliated with Webflow.

Usage (PowerShell, from this folder):
  py snapshot.py collect --dry-run          # lists the calls, no key needed
  $env:ANTHROPIC_API_KEY = Read-Host "Key"
  py snapshot.py collect                    # 20 questions x 2 models x 2 samples = 80 calls
  py snapshot.py score                      # prints the summary and writes scores.csv
"""
import argparse, csv, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = ["claude-sonnet-5-5", "claude-haiku-5-5"]
BRAND = "Webflow"
# Each vendor and the patterns that count as naming it.
VENDORS = {
    "Webflow": r"\bwebflow\b",
    "Framer": r"\bframer\b",
    "WordPress": r"\bwordpress\b",
    "Wix": r"\bwix\b",
    "Squarespace": r"\bsquarespace\b",
    "HubSpot": r"\bhubspot\b",
    "Contentful": r"\bcontentful\b",
    "Sanity": r"\bsanity(\.io)?\b(?! check)",
    "Storyblok": r"\bstoryblok\b",
    "Adobe Experience Manager": r"\badobe experience manager\b|\baem\b",
    "Duda": r"\bduda\b",
    "Builder.io": r"\bbuilder\.io\b",
    "Unbounce": r"\bunbounce\b",
}


def load_questions():
    with open(HERE / "questions.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def collect(args):
    jobs = [(q, m, s) for q in load_questions() for m in MODELS for s in range(1, args.samples + 1)]
    out = HERE / args.out
    done = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done.add((r["id"], r["model"], r["sample"]))
    jobs = [j for j in jobs if (j[0]["id"], j[1], j[2]) not in done]
    print(f"{len(jobs)} calls to make ({len(done)} already saved in {args.out}).")
    if args.dry_run:
        for q, m, s in jobs[:6]:
            print(f"  {q['id']} {m} sample {s}: {q['question']}")
        print("  ...")
        return
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit('Set your key first: $env:ANTHROPIC_API_KEY = Read-Host "Key"')
    import anthropic
    client = anthropic.Anthropic()

    def ask(job):
        q, m, s = job
        for tokens in (2000, 4000):            # a cut-off answer is re-asked once with more room
            r = client.messages.create(model=m, max_tokens=tokens,
                                       messages=[{"role": "user", "content": q["question"]}])
            if r.stop_reason != "max_tokens":
                break
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        return {"id": q["id"], "theme": q["theme"], "question": q["question"], "model": m, "sample": s,
                "stop_reason": r.stop_reason, "answer": text, "collected": time.strftime("%Y-%m-%d %H:%M")}

    with ThreadPoolExecutor(max_workers=4) as pool, open(out, "a", encoding="utf-8") as f:
        for i, row in enumerate(pool.map(ask, jobs), 1):
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(f"{i:3}/{len(jobs)} {row['id']} {row['model']:18} named Webflow: "
                  f"{bool(re.search(VENDORS[BRAND], row['answer'], flags=re.I))}")


def vendors_named(text):
    """Return vendors in the order they first appear in the answer."""
    hits = []
    for name, pat in VENDORS.items():
        m = re.search(pat, text, flags=re.I)
        if m:
            hits.append((m.start(), name))
    return [n for _, n in sorted(hits)]


def pct(a, b):
    return f"{a} of {b} ({round(100 * a / b) if b else 0}%)"


def score(args):
    rows = [json.loads(l) for l in (HERE / args.out).read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows:
        sys.exit("No answers yet. Run collect first.")
    for r in rows:
        r["named"] = vendors_named(r["answer"])
    n = len(rows)
    cut = sum(r["stop_reason"] == "max_tokens" for r in rows)
    print(f"{n} answers from {len({r['model'] for r in rows})} models. Cut off at the length limit: {cut}.\n")

    print("Named anywhere in the answer, and named first among these vendors:")
    totals = {v: sum(v in r["named"] for r in rows) for v in VENDORS}
    firsts = {v: sum(bool(r["named"]) and r["named"][0] == v for r in rows) for v in VENDORS}
    for v in sorted(VENDORS, key=lambda v: -totals[v]):
        if totals[v]:
            print(f"  {v:26} named {pct(totals[v], n):18} first {firsts[v]}")

    print("\nWebflow by model:")
    for m in MODELS:
        sub = [r for r in rows if r["model"] == m]
        if sub:
            print(f"  {m:18} {pct(sum(BRAND in r['named'] for r in sub), len(sub))}")

    print("\nWebflow by theme:")
    themes = {}
    for r in rows:
        themes.setdefault(r["theme"], []).append(r)
    for t, sub in sorted(themes.items(), key=lambda kv: sum(BRAND in r["named"] for r in kv[1]) / len(kv[1])):
        print(f"  {t:14} {pct(sum(BRAND in r['named'] for r in sub), len(sub))}")

    print("\nQuestions where no answer named Webflow:")
    by_q = {}
    for r in rows:
        by_q.setdefault(r["id"], []).append(r)
    gaps = [(q, sub) for q, sub in sorted(by_q.items()) if not any(BRAND in r["named"] for r in sub)]
    for q, sub in gaps:
        rivals = sorted({v for r in sub for v in r["named"]})
        print(f"  {q} ({len(sub)} answers): {sub[0]['question']}\n      named instead: {', '.join(rivals) or 'no vendor'}")
    if not gaps:
        print("  none")

    with open(HERE / "scores.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "theme", "model", "sample", "webflow_named", "first_named", "vendors_in_order", "question"])
        for r in rows:
            w.writerow([r["id"], r["theme"], r["model"], r["sample"], BRAND in r["named"],
                        r["named"][0] if r["named"] else "", "; ".join(r["named"]), r["question"]])
    print("\nSaved scores.csv. A human reviewer should read a sample of answers before trusting the counts.")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--samples", type=int, default=2)
    c.add_argument("--out", default="answers.jsonl")
    c.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("score")
    s.add_argument("--out", default="answers.jsonl")
    a = ap.parse_args()
    collect(a) if a.cmd == "collect" else score(a)


if __name__ == "__main__":
    main()
