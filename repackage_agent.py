"""Repackaging agent: turns one published story into a channel package, checks every piece, and stops for a person.

Independent interview project by Joe Hughes. Not affiliated with Webflow or Arkose Labs. Facts come from Webflow's
public customer story about Arkose Labs.

What makes it an agent: a writer model decides which tool to call next. It reads the approved facts and the voice
rules, writes one asset per channel, runs the checks, and revises until the checks pass. Code enforces the rules:
- The writer may state only facts from the fact sheet, each cited by its ID.
- An automated script checks voice and channel rules (length, hook, subject line, links, banned words).
- A second, smaller model checks every claim in every asset against the fact sheet. It never sees the writer's reasoning.
- finish_for_review is refused until every channel's latest version has passed through the claim check.
- A step limit, a full log, and no publish tool. The last step is a review packet for a human editor.

Usage:
  python repackage_agent.py --mock                     # dry run, no API key, no cost
  python repackage_agent.py --out runs/arkose          # real run with ANTHROPIC_API_KEY in your environment
Never paste the key into this file or into chat.
"""
import argparse, csv, json, os, re, sys, time
from pathlib import Path
from types import SimpleNamespace

CHANNELS = ["linkedin", "email", "newsletter", "social", "answer"]
BRAND_WORDS = ("Webflow", "Arkose Labs")
BANNED = ["delve", "navigate", "landscape", "tapestry", "realm", "journey", "crucial", "vital", "essential",
          "robust", "leverage", "unlock", "harness", "foster", "cultivate", "intricate", "nuanced", "multifaceted",
          "holistic", "seamless", "resonate", "testament", "underscore", "illuminate", "profound",
          "transformative", "spearhead", "elevate", "paramount", "overarching", "imperative", "pivotal",
          "furthermore", "additionally", "moreover", "significantly", "notably", "consequently", "importantly",
          "game-changer", "revolutionize", "supercharge"]
ANTITHESIS = r"\bnot just\b|\bnot only\b|\bnot merely\b|\bisn't just\b|\brather than\b"
TRICOLON = r"\b[\w'-]+(?: [\w'-]+){0,2}, [\w'-]+(?: [\w'-]+){0,2},? (?:and|or) [\w'-]+"
CITE = re.compile(r"\[[A-Z]{2}-\d{2}\]")
LINK = re.compile(r"https?://\S+")

SYSTEM = """You are a content repackaging agent for a marketing team. You turn one published customer story into a channel package.

Rules you must follow:
- State only facts returned by list_facts. Put the fact ID in square brackets after each factual sentence, for example [AR-07]. A person removes the IDs before publishing.
- If you need a fact that is not listed, write [VERIFY] instead of guessing.
- Follow every voice and channel rule from get_voice_rules.
- Link to the story with this URL: {story_url}

Write one asset for each channel: linkedin, email, newsletter, social, answer. For each one, call write_asset, then check_asset, then check_claims. If a check finds problems, write a new version and check it again. You may revise each channel at most 3 times. When every channel has a checked version, call finish_for_review with a short summary and any open questions for the editor. You cannot publish. A person reviews everything you produce."""

TOOLS = [
    {"name": "list_facts", "description": "Return the approved facts, each with an ID, the statement and its source URL.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_voice_rules", "description": "Return the voice, house style and channel rules.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "write_asset", "description": "Save a new version of one channel's asset. Returns the version number.",
     "input_schema": {"type": "object", "properties": {"channel": {"type": "string", "enum": CHANNELS},
                                                       "text": {"type": "string"}}, "required": ["channel", "text"]}},
    {"name": "check_asset", "description": "Run the automated voice and channel checks on a channel's latest version.",
     "input_schema": {"type": "object", "properties": {"channel": {"type": "string", "enum": CHANNELS}}, "required": ["channel"]}},
    {"name": "check_claims", "description": "A separate checker model lists every factual claim in a channel's latest version and matches it to a fact ID or UNSUPPORTED.",
     "input_schema": {"type": "object", "properties": {"channel": {"type": "string", "enum": CHANNELS}}, "required": ["channel"]}},
    {"name": "finish_for_review", "description": "End the run and write the review packet. Refused until every channel's latest version has had a claim check.",
     "input_schema": {"type": "object", "properties": {"summary": {"type": "string"},
                                                       "open_questions": {"type": "array", "items": {"type": "string"}}},
                      "required": ["summary"]}},
]


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def words(s):
    return len(re.findall(r"\b[\w'-]+\b", s))


def strip_cites(s):
    s = CITE.sub("", s)
    return re.sub(r"[ ]{2,}", " ", s).replace(" .", ".").replace(" ,", ",").replace(" :", ":")


def sentences(text):
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"([.!?])\s+(\[[A-Z]{2}-\d{2}\])", r" \2\1", text)   # "text. [ID]" belongs to that sentence
    out = []
    for line in text.splitlines():
        line = line.strip().lstrip("#*-0123456789. ").strip()
        if not line or line.lower().startswith(("subject:", "preview:")):
            continue
        out += [s for s in re.split(r"(?<=[.!?])\s+", line) if s]
    return out


def voice_check(text):
    """House style checks that apply to every channel."""
    issues = []
    if "—" in text:
        issues.append("Em dash found. Replace it with a period, comma, colon or parentheses.")
    low = LINK.sub(" ", text).lower()
    for w in BANNED:
        if re.search(rf"\b{re.escape(w)}\b", low):
            issues.append(f"Banned word '{w}'.")
    if ";" in re.sub(r"```.*?```", "", text, flags=re.S):
        issues.append("Semicolon found. Split into two sentences.")
    if "!" in LINK.sub(" ", re.sub(r"```.*?```", "", text, flags=re.S)):
        issues.append("Exclamation point found. The voice rules allow none.")
    for m in re.finditer(ANTITHESIS, low):
        issues.append(f"Antithesis pattern '{m.group(0)}'. State the point directly.")
    for s in sentences(text):
        bare = CITE.sub("", s)
        if re.search(r"\d\s?(%|percent)", bare) and len(re.findall(r"\d+", bare)) < 2:
            issues.append(f"Percentage without its count: '{s[:80]}'")
        m = re.search(TRICOLON, s)
        if m:
            issues.append(f"Possible three-item list: '{m.group(0)}'. Two items is enough.")
        if (re.search(r"\d", CITE.sub("", s)) or any(b in s for b in ("Claude", "MCP", "Lighthouse"))) \
                and not CITE.search(s) and not s.rstrip().endswith("?") and not LINK.search(s):
            issues.append(f"Factual sentence without a fact ID: '{s[:80]}'")
    if "[VERIFY]" in text:
        issues.append("Contains [VERIFY]. A person must confirm it before publication.")
    return issues


def channel_check(channel, text, story_url):
    """Channel rules from voice.md. Lengths are measured on the text a reader sees, with fact IDs removed."""
    issues = []
    clean = strip_cites(text).strip()
    links = LINK.findall(clean)
    if channel == "linkedin":
        first = clean.splitlines()[0] if clean else ""
        if len(first) > 140:
            issues.append(f"Hook is {len(first)} characters. Keep the first line to 140 or fewer.")
        if not 600 <= len(clean) <= 1300:
            issues.append(f"Post is {len(clean)} characters. Aim for 600 to 1,300.")
        if story_url not in clean:
            issues.append("No link to the story.")
    elif channel == "email":
        subj = re.search(r"^Subject:\s*(.+)$", clean, flags=re.M | re.I)
        prev = re.search(r"^Preview:\s*(.+)$", clean, flags=re.M | re.I)
        if not subj:
            issues.append("Missing 'Subject:' line.")
        elif len(subj.group(1).strip()) > 60:
            issues.append(f"Subject line is {len(subj.group(1).strip())} characters. Keep it to 60 or fewer.")
        if not prev:
            issues.append("Missing 'Preview:' line.")
        elif len(prev.group(1).strip()) > 90:
            issues.append(f"Preview text is {len(prev.group(1).strip())} characters. Keep it to 90 or fewer.")
        body = re.sub(r"^(Subject|Preview):.*$", "", clean, flags=re.M | re.I)
        n = words(LINK.sub("", body))
        if not 80 <= n <= 150:
            issues.append(f"Body is {n} words. Aim for 80 to 150.")
        if len(links) != 1:
            issues.append(f"Found {len(links)} links. Use exactly one call-to-action link.")
    elif channel == "newsletter":
        lines = [l for l in clean.splitlines() if l.strip()]
        if not lines or not re.match(r"^\*\*.+\*\*$", lines[0].strip()):
            issues.append("Start with a bold headline line, such as **Headline**.")
        n = words(LINK.sub("", "\n".join(lines[1:])))
        if not 40 <= n <= 80:
            issues.append(f"Blurb is {n} words. Aim for 40 to 80.")
        if len(links) != 1:
            issues.append(f"Found {len(links)} links. Use exactly one.")
    elif channel == "social":
        posts = re.findall(r"^\s*([1-3])[.)]\s+(.+?)(?=^\s*[1-3][.)]\s+|\Z)", clean, flags=re.M | re.S)
        if len(posts) != 3:
            issues.append(f"Found {len(posts)} numbered posts. Write exactly three, numbered 1 to 3.")
        for num, body in posts:
            if len(body.strip()) > 280:
                issues.append(f"Post {num} is {len(body.strip())} characters. Keep each to 280 or fewer.")
        used = [set(CITE.findall(b)) for _, b in re.findall(r"^\s*([1-3])[.)]\s+(.+?)(?=^\s*[1-3][.)]\s+|\Z)", text, flags=re.M | re.S)]
        if len(used) == 3 and any(not (a - b - c) for a, b, c in [(used[0], used[1], used[2]), (used[1], used[0], used[2]), (used[2], used[0], used[1])]):
            issues.append("Each post should use at least one fact the other posts don't.")
    elif channel == "answer":
        if not re.search(r"^#+\s+.+\?\s*$", clean, flags=re.M):
            issues.append("Start with one question as a heading.")
        prose = [p.strip() for p in re.split(r"\n\s*\n", re.sub(r"```.*?```", "", clean, flags=re.S))
                 if p.strip() and not p.strip().startswith("#")]
        if not prose:
            issues.append("No answer paragraph.")
        else:
            n = words(prose[0])
            if not 40 <= n <= 60:
                issues.append(f"Answer is {n} words. Aim for 40 to 60.")
            if not all(b in prose[0] for b in BRAND_WORDS):
                issues.append("The answer should name Webflow and Arkose Labs.")
            if re.match(r"(This|It|They|These|That|Those)\b", prose[0]):
                issues.append("The answer starts with a pronoun. Make it stand on its own.")
        m = re.search(r"```json\s*(.*?)```", text, flags=re.S)
        if not m or '"FAQPage"' not in m.group(1):
            issues.append("No JSON-LD FAQPage block.")
        else:
            try:
                json.loads(m.group(1))
            except Exception:
                issues.append("The FAQPage block is not valid JSON.")
    return issues


def parse_json_list(s):
    a, b = s.find("["), s.rfind("]")
    if a < 0 or b < 0:
        raise ValueError("no JSON list in checker output")
    return json.loads(s[a:b + 1])


class Agent:
    def __init__(self, args, client):
        self.a = args
        self.client = client
        self.out = Path(args.out)
        self.out.mkdir(parents=True, exist_ok=True)
        with open(args.facts, newline="", encoding="utf-8-sig") as f:
            self.facts = list(csv.DictReader(f))
        self.rules = Path(args.voice).read_text(encoding="utf-8")
        self.versions = {c: [] for c in CHANNELS}
        self.checks = {c: {} for c in CHANNELS}     # version -> issues
        self.claims = {c: {} for c in CHANNELS}     # version -> result
        self.finished = False
        self.logf = open(self.out / "log.jsonl", "a", encoding="utf-8")

    def log(self, kind, data):
        self.logf.write(json.dumps({"ts": now(), "kind": kind, **data}) + "\n")
        self.logf.flush()

    def ask(self, model, prompt, max_tokens):
        resp = self.client.messages.create(model=model, max_tokens=max_tokens,
                                           messages=[{"role": "user", "content": prompt}])
        if resp.stop_reason == "max_tokens":
            raise RuntimeError(f"{model} output was cut off at {max_tokens} tokens.")
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

    # ---- tools
    def list_facts(self):
        return [{"id": r["claim_id"], "statement": r["correct_statement"], "source": r["source_url"]} for r in self.facts]

    def get_voice_rules(self):
        return {"rules": self.rules}

    def _channel(self, channel):
        if channel not in CHANNELS:
            raise ValueError(f"Unknown channel {channel}. Use one of {CHANNELS}.")
        return channel

    def write_asset(self, channel, text):
        c = self._channel(channel)
        self.versions[c].append(text)
        v = len(self.versions[c])
        (self.out / f"{c}_v{v}.md").write_text(text, encoding="utf-8")
        return {"channel": c, "version": v, "characters": len(strip_cites(text))}

    def _latest(self, c):
        if not self.versions[c]:
            raise ValueError(f"No {c} asset yet. Call write_asset first.")
        return len(self.versions[c])

    def check_asset(self, channel):
        c = self._channel(channel)
        v = self._latest(c)
        text = self.versions[c][v - 1]
        issues = voice_check(text) + channel_check(c, text, self.a.story_url)
        self.checks[c][v] = issues
        return {"channel": c, "version": v, "pass": not issues, "issues": issues}

    def check_claims(self, channel):
        c = self._channel(channel)
        v = self._latest(c)
        facts = "\n".join(f"{r['claim_id']}: {r['correct_statement']}" for r in self.facts)
        prompt = ("You are a strict fact checker. You see only a piece of marketing copy and a list of approved facts.\n"
                  "List every factual claim in the copy. For each, give the ID of the approved fact that supports it, "
                  "or UNSUPPORTED if no listed fact supports it. Calls to action and opinions are not claims.\n"
                  'Return only a JSON list: [{"claim": "...", "support": "AR-07" or "UNSUPPORTED"}].\n\n'
                  f"APPROVED FACTS:\n{facts}\n\nCOPY:\n{self.versions[c][v - 1]}")
        rows = parse_json_list(self.ask(self.a.checker_model, prompt, 3000))
        bad = [r.get("claim", "") for r in rows if str(r.get("support", "")).strip().upper() == "UNSUPPORTED"]
        res = {"channel": c, "version": v, "checked": len(rows), "unsupported": bad, "pass": not bad,
               "checker_model": self.a.checker_model}
        self.claims[c][v] = res
        (self.out / f"{c}_v{v}_claims.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        return res

    def finish_for_review(self, summary, open_questions=None):
        missing = [c for c in CHANNELS if not self.versions[c] or len(self.versions[c]) not in self.claims[c]]
        if missing:
            raise ValueError(f"Run check_claims on the latest version of: {', '.join(missing)}.")
        self._write_packet(summary, open_questions or [], "NEEDS HUMAN REVIEW. Not approved for publication.")
        self.finished = True
        return {"status": "review packet written", "path": str(self.out / "review_packet.md")}

    def _write_packet(self, summary, open_questions, status):
        lines = ["# Review packet", "", f"**Status: {status}**", "",
                 f"Source story: {self.a.story_url}",
                 f"Writer model: {self.a.writer_model}. Checker model: {self.a.checker_model}.", "",
                 f"Agent summary: {summary}", "", "## Results by channel", "",
                 "| Channel | Versions | Claims checked | Unsupported | Style and channel issues left |",
                 "|---|---|---|---|---|"]
        package = ["# Channel package (fact IDs removed)", "", f"Source story: {self.a.story_url}", ""]
        for c in CHANNELS:
            v = len(self.versions[c])
            cl = self.claims[c].get(v, {})
            iss = self.checks[c].get(v)
            lines.append(f"| {c} | {v} | {cl.get('checked', 'not run')} | {len(cl.get('unsupported', [])) if cl else 'not run'} | "
                         f"{'not run' if iss is None else len(iss)} |")
            if v:
                package += [f"## {c}", "", strip_cites(self.versions[c][-1]).strip(), ""]
        lines.append("")
        for c in CHANNELS:
            v = len(self.versions[c])
            for u in self.claims[c].get(v, {}).get("unsupported", []):
                lines.append(f"- {c}: UNSUPPORTED claim: {u}")
            for i in self.checks[c].get(v, []) or []:
                lines.append(f"- {c}: {i}")
        if open_questions:
            lines += ["", "## Open questions for the editor"] + [f"- {q}" for q in open_questions]
        lines += ["", "## Editor checklist",
                  "- [ ] Every claim checked against the published story",
                  "- [ ] Customer approval for quotes and names, if the channel needs it",
                  "- [ ] Every [VERIFY] resolved", "- [ ] Issues above fixed or accepted",
                  "- [ ] Decision logged: approve, edit or reject, with the reason", "", "Full tool log: log.jsonl"]
        (self.out / "review_packet.md").write_text("\n".join(lines), encoding="utf-8")
        (self.out / "package.md").write_text("\n".join(package), encoding="utf-8")

    def dispatch(self, name, args):
        if name not in {"list_facts", "get_voice_rules", "write_asset", "check_asset", "check_claims", "finish_for_review"}:
            return {"error": f"Unknown tool {name}"}
        try:
            return getattr(self, name)(**(args or {}))
        except Exception as e:      # the error goes back to the model so it can recover
            return {"error": f"{type(e).__name__}: {e}"}

    def run(self):
        try:
            return self._run()
        finally:
            self.logf.close()

    def _run(self):
        system = SYSTEM.format(story_url=self.a.story_url)
        msgs = [{"role": "user", "content": f"Story: {self.a.story_url}\nRepackage it for every channel. Begin."}]
        for turn in range(self.a.max_turns):
            resp = self.client.messages.create(model=self.a.writer_model, max_tokens=8000, system=system,
                                               tools=TOOLS, messages=msgs)
            content = []
            for b in resp.content:
                if b.type == "text":
                    content.append({"type": "text", "text": b.text})
                elif b.type == "tool_use":
                    content.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
            msgs.append({"role": "assistant", "content": content})
            self.log("assistant", {"turn": turn, "stop": resp.stop_reason,
                                   "text": [c["text"][:300] for c in content if c["type"] == "text"]})
            if resp.stop_reason == "max_tokens":
                self.log("error", {"msg": "writer output cut off. Stopping."})
                break
            calls = [c for c in content if c["type"] == "tool_use"]
            if not calls:
                break
            results = []
            for c in calls:
                out = self.dispatch(c["name"], c["input"])
                self.log("tool", {"turn": turn, "name": c["name"], "channel": c["input"].get("channel", ""),
                                  "result": json.dumps(out)[:600]})
                print(f"turn {turn:2}: {c['name']:17} {c['input'].get('channel', ''):10} {json.dumps(out)[:90]}")
                results.append({"type": "tool_result", "tool_use_id": c["id"], "content": json.dumps(out)})
            msgs.append({"role": "user", "content": results})
            if self.finished:
                break
        if not self.finished:
            self.log("incomplete", {"turns": self.a.max_turns})
            self._write_packet("INCOMPLETE: the agent stopped before finishing.", ["The agent did not finish by itself."],
                               "INCOMPLETE. Do not use without a full review.")
        return self.finished


class MockClient:
    """A scripted stand-in for the model, so the loop runs offline with no key and no cost."""
    URL = "https://webflow.com/customers/arkose-labs"
    ASSETS = {
        "linkedin": ("Arkose Labs moved a 10-year-old website to Webflow in three and a half weeks. [AR-01]\n\n"
                     "In early 2026, Arkose Labs required every internal tool to connect to Claude, or it would be replaced. [AR-02] "
                     "The team gave Claude a full WordPress export, and the agent did the migration through Webflow MCP. [AR-06]\n\n"
                     "Creating a page went from three days to about 15 minutes. [AR-07] "
                     "The Lighthouse performance score rose from 27 to 81. [AR-08]\n\n"
                     "Content and brand reviews still gate publishing. [AR-13] The agent does the work, and people decide what ships.\n\n"
                     f"Read the story: {URL}"),
        "email": ("Subject: A 10-year-old site, moved in three and a half weeks\nPreview: How Arkose Labs used Claude and the Webflow MCP to migrate\n\n"
                  "Arkose Labs moved a 10-year-old website to Webflow in three and a half weeks, from contract signed to live site. [AR-01] "
                  "The team gave Claude a full WordPress export, and the agent did the migration through Webflow MCP. [AR-06] "
                  "The agent moved a decade of blog posts and tracked every redirect and SEO requirement. [AR-06]\n\n"
                  "The results came fast. Creating a page went from three days to about 15 minutes. [AR-07] "
                  "A product launch went live in half a day. [AR-10] Content and brand reviews still gate publishing. [AR-13]\n\n"
                  f"See how they did it: {URL}"),
        "newsletter": ("**How Arkose Labs moved a decade of content in three and a half weeks**\n\n"
                       "Arkose Labs gave Claude a full WordPress export and let the agent migrate the site through the Webflow MCP server. [AR-05] "
                       "Creating a page went from three days to about 15 minutes. [AR-07] People still approve what ships. [AR-13]\n\n"
                       f"Read the story: {URL}"),
        "social": ("1. Arkose Labs moved a 10-year-old website to Webflow in three and a half weeks. [AR-01] " + URL + "\n"
                   "2. Creating a page at Arkose Labs went from three days to about 15 minutes. [AR-07]\n"
                   "3. The Arkose Labs site's Lighthouse performance score rose from 27 to 81. [AR-08]"),
        "answer": ("## How did Arkose Labs migrate its website to Webflow?\n\n"
                   "Arkose Labs gave Claude a full WordPress export, and the agent moved the 10-year-old site to Webflow through the Webflow MCP server. [AR-05] "
                   "The move took three and a half weeks from contract to launch. [AR-01] Creating a page then went from three days to about 15 minutes. [AR-07]\n\n"
                   '```json\n{"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", '
                   '"name": "How did Arkose Labs migrate its website to Webflow?", "acceptedAnswer": {"@type": "Answer", '
                   '"text": "Arkose Labs gave Claude a WordPress export and the agent migrated the site through the Webflow MCP server."}}]}\n```'),
    }

    def __init__(self):
        self.step = 0
        self.script = [("list_facts", {}), ("get_voice_rules", {}),
                       ("write_asset", {"channel": "linkedin", "text": self.ASSETS["linkedin"].replace("days", "days — now", 1)}),
                       ("check_asset", {"channel": "linkedin"})]
        for c in CHANNELS:
            self.script += [("write_asset", {"channel": c, "text": self.ASSETS[c]}), ("check_asset", {"channel": c}),
                            ("check_claims", {"channel": c})]
        self.script.append(("finish_for_review", {"summary": "Mock run.", "open_questions": ["Confirm the quotes with the customer."]}))
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        if "tools" in kw:
            name, inp = self.script[self.step]
            self.step += 1
            return SimpleNamespace(stop_reason="tool_use",
                                   content=[SimpleNamespace(type="tool_use", id=f"t{self.step}", name=name, input=inp)])
        claims = [{"claim": "moved in three and a half weeks", "support": "AR-01"}]
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(claims))])


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--facts", default=str(here / "content" / "arkose_facts.csv"))
    ap.add_argument("--voice", default=str(here / "content" / "voice.md"))
    ap.add_argument("--story-url", default="https://webflow.com/customers/arkose-labs")
    ap.add_argument("--out", default="runs/latest")
    ap.add_argument("--writer-model", default="claude-sonnet-5-5")
    ap.add_argument("--checker-model", default="claude-haiku-5-5")
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--mock", action="store_true", help="run offline with a scripted model, no key needed")
    a = ap.parse_args()
    if a.mock:
        client = MockClient()
    else:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            sys.exit("Set ANTHROPIC_API_KEY first. In PowerShell: $env:ANTHROPIC_API_KEY = Read-Host \"Key\"")
        import anthropic
        client = anthropic.Anthropic()
    done = Agent(a, client).run()
    print("\nFinished with a review packet:" if done else "\nStopped early. Read the packet and the log:", Path(a.out) / "review_packet.md")


if __name__ == "__main__":
    main()
