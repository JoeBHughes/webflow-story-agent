# One customer story, five channels

An AI agent that turns one published customer story into five pieces of marketing content, checks every claim against the original and hands the package to a human editor for sign-off.

I built it for an interview with Webflow, using Webflow's public customer story about Arkose Labs: https://webflow.com/customers/arkose-labs. It isn't affiliated with Webflow or Arkose Labs, and neither company reviewed it.

Full write-up, with results and my edits: https://claude.ai/artifact/GER88bFLDEygVv6mEqfCcL

## Two terms used here

- An AI agent is a program that gives an AI model a goal and a set of tools, then lets the model choose its next step until the goal is met.
- MCP (Model Context Protocol) is an open standard that lets AI tools such as Claude connect to other software. Webflow's MCP server lets Claude build and edit a Webflow site.

## What I found first

Before building the agent, I asked Claude 20 questions a marketing buyer might ask about running a website. None named a vendor. A script asked each question twice on two Claude models, Sonnet and Haiku, for 80 answers.

- Claude named Webflow in 44 of 80 answers (55%) and WordPress in 53 of 80 (66%).
- Asked which platforms let AI agents edit a site through MCP, Claude named Webflow in 4 of 4 answers.
- Asked how AI agents can help manage and update a company website, Claude named Webflow in 0 of 4 answers.
- Asked "What is an agentic web marketing platform?", the phrase Webflow uses for itself, Claude named no website platform in any of its 4 answers.

Claude knows Webflow's AI tool. It doesn't connect Webflow to the plain-language questions buyers ask. The Arkose Labs story answers those questions, and the agent's job is to repackage it so AI tools and people can find it.

## How the agent works

1. I pulled 18 facts from the published story into a spreadsheet, each with a label from AR-01 to AR-18.
2. A writing model, Claude Sonnet, drafts five pieces using only those facts and tags each factual sentence with its label.
3. A script checks each draft for house style and the channel's length limits.
4. A second model, Claude Haiku, checks each tagged sentence against the fact it cites.
5. The writing model revises until both checks pass. The agent can't hand off the package until every piece has passed the fact check.
6. The agent writes a review packet for a human editor. It has no way to publish anything.
7. A human editor approves, edits or rejects the package.

In the run saved here, all 47 claims across the five pieces matched an approved fact.

## What's in this repo

| File | What it is |
|---|---|
| `repackage_agent.py` | The agent |
| `test_repackage_agent.py` | Six tests that check the style rules and the review gate without calling Claude |
| `content/arkose_facts.csv` | The 18 approved facts, each with its source link |
| `content/voice.md` | My draft style and channel rules, standing in for Webflow's brand guide |
| `runs/arkose/package.md` | The five pieces the agent wrote, with fact labels removed |
| `runs/arkose/review_packet.md` | The agent's report to the human editor |
| `lede_rewrite.md` | My hand rewrite of the story's headline and opening paragraph |
| `snapshot/snapshot.py` | The script that asks the 20 questions and counts platform names |
| `snapshot/questions.csv` | The 20 questions |
| `snapshot/answers.jsonl` | All 80 answers, collected November 30, 2026 |
| `snapshot/scores.csv` | The counts by question |

## My edits to the agent's work

- Social post 3: the agent split a quote from Arkose Labs' CEO into two quoted sentences to get past my style script, then flagged it in the review packet. I joined it back into one quote.
- AI search answer: the agent answered "How did Arkose Labs move from WordPress to Webflow?" Few buyers would ask that. I rewrote it to answer "How can AI agents help manage and update a company website?", a question where Webflow never came up.

## Run it yourself (Windows PowerShell)

You need Python and an Anthropic API key, which is the password that lets a script use Claude.

```
py -m pip install anthropic pytest
py -m pytest test_repackage_agent.py
py repackage_agent.py --mock --out runs\mock
$k = Read-Host "Key" -AsSecureString
$env:ANTHROPIC_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($k))
py repackage_agent.py --out runs\arkose
```

The `--mock` run uses canned answers and costs nothing. The key prompt hides what you type.

To rerun the questions:

```
cd snapshot
py snapshot.py collect --dry-run
py snapshot.py collect
py snapshot.py score
```

## Limits

- The agent can only repeat and reshape the 18 facts. It can't add new ones.
- The style rules are my draft. Webflow's brand team would swap in its own guide.
- The question test asked Claude directly with web search turned off, so it shows what Claude learned in training. Buyers using a chat app with search may see different answers.
- Two Claude models and 20 questions make a starting baseline. A fuller test would add other AI tools and repeat monthly.
