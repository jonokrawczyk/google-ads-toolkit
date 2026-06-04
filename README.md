# google-ads-toolkit

**Google Ads, operated by your AI agent.**

This is a toolkit that lets an AI agent like [Claude Code](https://claude.com/claude-code) pull your Google Ads data, find what is wasting money, generate reports, and make safe changes that you approve before anything goes live. You do not have to learn any commands. You open the project in your AI agent and ask for what you want in plain English. The agent figures out what to run, runs it, reads the results, and explains them back to you.

Under the hood it is a set of commands (a "CLI", short for command-line interface, which is just a way of running a program by typing instructions) called `gads`. The agent types those commands so you do not have to. If you are technical and want to run them yourself, they are documented further down.

The important part for a media buyer: the toolkit is the careful, predictable hands. The agent is the brain. The numbers come from real Google Ads data pulled into a database on your own computer, not from an agent guessing. And nothing in your live account changes until you look at a preview and say yes.

---

## What you can do with it

Everything below is something you ask your AI agent for in plain English. The "what runs underneath" note is the actual command the agent runs for you. You never have to type it.

### Pull your account data onto your computer

Get a local copy of your campaigns, keywords, search terms, spend, and Google's own recommendations, so everything afterward works off real numbers.

- You ask: *"Pull the last 90 days from my Google Ads account."*
- What runs underneath: `gads pull backfill --days 90`
- You ask: *"Grab today's latest numbers."*
- What runs underneath: `gads pull daily-snapshot`

The data lands in a small local database (SQLite, a single database file that lives on your machine). It never leaves your computer.

### Diagnose what is wrong

Run a set of rule-based checks that flag common problems. These are deterministic checks, meaning they look at your actual data and apply fixed rules, so the same data always gives the same answer. The toolkit ships 16 detectors, including:

- **Spend collapse**: a campaign's spend dropped sharply week over week
- **Wasted spend / search-term negatives**: search queries you are paying for that you should block as negative keywords
- **Disapproved ads**: ads Google has blocked, so they are not running
- **Conversion-tracking gaps**: clicks coming in but no conversions recorded, often a tracking break
- **Display-network leak**: a search campaign accidentally also running on the display network, a common money-waster
- **Negative keyword cannibalization**: a broad keyword in one campaign stealing traffic from a more specific keyword in another
- **Bidding health**: bid strategy misconfigurations

Plus checks around budget-limited campaigns, Quality Score, and CPC drift, all read from the data you pulled.

- You ask: *"Pull the last 7 days and tell me what's wrong with the account."*
- What runs underneath: `gads pull daily-snapshot` then `gads diagnose all`

Each problem the toolkit finds is recorded as a "finding" with a severity and the exact campaign, ad group, or keyword it affects.

### Generate reports

Turn the data into something you can read or send.

- **Weekly readout**: an HTML performance summary (HTML is just a file you open in any web browser).
- **Negative-keyword audit**: an XLSX spreadsheet (an Excel file) listing wasted-spend search terms to review.

- You ask: *"Make me a weekly performance readout for the last two weeks."*
- What runs underneath: `gads report weekly --weeks 2 --out <file>.html`

### Make changes safely

The toolkit can launch campaigns, add negative keywords, pause keywords or campaigns, update budgets, upload Customer Match audiences, and report offline conversions. Every one of these is a "write" (a change to your account), and every write is safe by design:

- It runs as a **dry run by default**. A dry run means it builds and checks the change but does not touch your live account. It shows you exactly what it would do.
- Nothing happens for real until a human approves an explicit go-ahead (the `--apply` step).
- Every change is checked against Google's own API first, so an invalid change is caught before it can do anything.
- New campaigns are created **paused** unless you specifically say to launch them live.

- You ask: *"Draft negative keywords for the wasted spend you found, and show me before applying anything."*
- What runs underneath: `gads write negatives --spec <file>.yaml` (a dry run; the agent shows you the preview, and only adds `--apply` after you approve)

---

## Why pair it with an AI agent

A toolkit like this normally requires you to know exactly what to type. That is the wall that stops most paid-search managers from using command-line tools at all. An AI agent removes that wall: you describe the outcome you want, and the agent picks and runs the right commands.

That pairing is a good idea specifically because of how this toolkit is built:

- **The outputs are deterministic and auditable.** Reports and diagnoses come from real Google Ads data pulled into a database on your machine, run through fixed rules. The agent is reading and explaining real numbers, not inventing them. If the agent tells you a campaign's spend dropped 40 percent, that came from a query against your data, not a hunch.
- **Changes are safe by design.** Because every change is a dry run first, is validated against Google before it can execute, and never goes live without an explicit human approval, letting an agent operate the toolkit is low-risk. The worst an agent can do on its own is show you a preview.
- **The agent solves the "what do I type" problem.** You stay in plain English. The agent handles translation, execution, and explanation.

You get the speed and explanation of an AI assistant with the safety and precision of a tool that refuses to change your account behind your back.

---

## Setup, step by step

This walkthrough assumes you have never used GitHub, a terminal, or Python. Follow it in order. Take your time on the credentials step; the rest is quick.

A "terminal" is the app where you type commands. On macOS it is called **Terminal**. On Windows it is **Command Prompt** (or PowerShell). You will open it a couple of times below. Everything you type into it is shown in a gray code block.

### a. Before you start

You will need:

- A **Google Ads account** you have access to.
- About **30 minutes**. Most of that is one fiddly step: getting API credentials from Google. That part is a Google process, not something this tool controls, and it is the slowest piece. The rest is fast.

If you would rather not do the technical bits by hand, you can hand most of this walkthrough to Claude Code and have it do the work for you. That option is called out at the relevant steps.

### b. Install Claude Code (your AI agent)

Claude Code is the AI agent that will operate the toolkit. Install it from the official page at [claude.com/claude-code](https://claude.com/claude-code), or if you already have Node.js, by running:

```bash
npm install -g @anthropic-ai/claude-code
```

Other AI coding agents such as Cursor also work with this toolkit. The instructions below use Claude Code as the example.

### c. Install Python

The toolkit is written in Python, so your computer needs Python installed. This toolkit needs **Python 3.11 or newer**.

**macOS:** Download the installer from [python.org/downloads](https://www.python.org/downloads/) and run it. (If you use Homebrew, `brew install python` also works.)

**Windows:** Download the installer from [python.org/downloads](https://www.python.org/downloads/) and run it. On the first screen of the installer, **check the box that says "Add Python to PATH"** before clicking Install. This matters; without it the commands below will not be found.

To confirm it worked, open your terminal and type:

```bash
python3 --version
```

You should see something like `Python 3.11.x` or higher. (On Windows, if `python3` is not recognized, try `python --version`.)

### d. Get the code from GitHub

GitHub is where the toolkit's code is published. You have two ways to download it.

**The easy way (no tools needed):**

1. Open the project page in your browser: [github.com/jonokrawczyk/google-ads-toolkit](https://github.com/jonokrawczyk/google-ads-toolkit)
2. Click the green **Code** button.
3. Click **Download ZIP**.
4. Find the downloaded ZIP file and unzip it (double-click on macOS; right-click then "Extract All" on Windows).

**The command-line way (if you have Git installed):**

```bash
git clone https://github.com/jonokrawczyk/google-ads-toolkit.git
```

Either way, put the resulting `google-ads-toolkit` folder somewhere you can find it, for example your Documents or Desktop folder.

Now open a terminal **inside that folder**:

- **macOS:** Right-click the `google-ads-toolkit` folder and choose **New Terminal at Folder**. (If you do not see that option, open Terminal and type `cd ` followed by a space, then drag the folder onto the Terminal window and press Enter.)
- **Windows:** Open the `google-ads-toolkit` folder in File Explorer, click in the address bar at the top, type `cmd`, and press Enter. A Command Prompt opens already pointed at that folder.

### e. Install the toolkit

The cleanest way to install Python tools is inside a "virtual environment", which is just a private, self-contained space for this project's software so it does not interfere with anything else on your computer. In the terminal you opened in the project folder, run these commands one at a time.

**macOS:**

```bash
# Create the virtual environment
python3 -m venv .venv

# Turn it on
source .venv/bin/activate

# Install the toolkit
pip install -e .
```

**Windows:**

```bat
:: Create the virtual environment
python -m venv .venv

:: Turn it on
.venv\Scripts\activate

:: Install the toolkit
pip install -e .
```

When the install finishes, the `gads` command is available (inside this virtual environment).

**Or skip all of step d and e:** open the project folder in Claude Code and tell it:

> "Install this project and its dependencies for me."

It will download or locate the code, create the virtual environment, and install everything for you. This is the easiest path and the whole point of pairing the toolkit with an agent.

### f. Get your Google Ads API credentials

This is the hardest step, and it is honestly the part that takes the most patience. It is a Google process. The toolkit cannot shortcut it, because Google controls who is allowed to access an account through its API ("API" just means the programmatic door into Google Ads).

You need to end up with these five values, plus one optional sixth. These are the exact names the toolkit looks for:

| Value | What it is |
|---|---|
| `GOOGLE_ADS_DEVELOPER_TOKEN` | Your access token from Google, tied to an Ads manager account |
| `GOOGLE_ADS_CLIENT_ID` | The ID of an OAuth app you create in Google Cloud |
| `GOOGLE_ADS_CLIENT_SECRET` | The matching secret for that OAuth app |
| `GOOGLE_ADS_REFRESH_TOKEN` | A token that lets the toolkit sign in as you (generated once, see below) |
| `GOOGLE_ADS_CUSTOMER_ID` | The 10-digit ID of the Google Ads account you want to manage |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | *Optional.* Only if you log in through a manager (MCC) account |

Google's official walkthrough for getting these is here:

- **First API call overview (developer token + setup):** https://developers.google.com/google-ads/api/docs/first-call/overview

Once you have your **client ID** and **client secret**, this toolkit includes a helper that generates the refresh token for you. From the project folder, with your virtual environment turned on, run:

```bash
python scripts/refresh_oauth.py --env-file /path/to/your/account/.env
```

It opens a browser window, you sign in to Google and approve access, and it writes the refresh token into your file automatically. (You will create that file in the next step; you can run this helper after.)

You do not have to do this alone. You can ask Claude Code to walk you through this step interactively. Tell it:

> "Help me get my Google Ads API credentials. Walk me through it one step at a time."

### g. Create your `.env` file

A `.env` file is a plain text file that holds your credentials. The toolkit reads your credentials from it. You keep it private and never share it.

The toolkit organizes everything around a folder called **CLIENT_DIR**. In plain terms, `CLIENT_DIR` is a folder for one Google Ads account. It holds that account's `.env` file, and it is also where the local database and the reports get saved. You point the toolkit at this folder so it knows which account you mean. (The toolkit deliberately refuses to guess which account to use, which is what prevents it from ever touching the wrong account.)

1. Pick or create a folder for your account, for example `my-google-ads-account` somewhere you can find it.
2. Copy the file `.env.example` from the project into that folder and rename the copy to `.env` (just `.env`, nothing before the dot).
3. Open the new `.env` in any text editor and fill in the values from step f. It looks like this:

```bash
GOOGLE_ADS_DEVELOPER_TOKEN=your-developer-token
GOOGLE_ADS_CLIENT_ID=your-client-id
GOOGLE_ADS_CLIENT_SECRET=your-client-secret
GOOGLE_ADS_REFRESH_TOKEN=your-refresh-token
GOOGLE_ADS_CUSTOMER_ID=1234567890

# Only if you log in through a manager account:
GOOGLE_ADS_LOGIN_CUSTOMER_ID=0987654321
```

Keep this file private. Never email it, never post it, never commit it to GitHub. It is the keys to your account.

Then point the toolkit at that folder. In your terminal:

**macOS:**

```bash
export CLIENT_DIR=/path/to/my-google-ads-account/
```

**Windows:**

```bat
set CLIENT_DIR=C:\path\to\my-google-ads-account\
```

(If you are using Claude Code, you can just tell it where your account folder is and it will handle pointing the toolkit at it.)

### h. You are set. Now just talk to your agent

Open the project folder in Claude Code and ask for what you want. Examples:

> "Pull the last 7 days from my Google Ads account and tell me what's wrong."

The agent pulls fresh data, runs the diagnostics, and explains the findings in plain language.

> "Show me the search terms that are wasting money, and draft them as negative keywords. Don't apply anything yet."

The agent finds the wasted-spend terms and builds the change as a dry run. It shows you the preview.

> "Build me a weekly performance readout I can send to my client."

The agent generates the HTML report and tells you where to find it.

> "Okay, the negatives look good. Apply them."

Only now, after you approved, does the agent run the change for real.

The reassurance worth repeating: the toolkit will never change your live account without first showing you a dry-run preview and waiting for you to approve. An agent operating it cannot skip that step, because the step is built into the tool, not into the agent's good behavior.

---

## For power users / under the hood

This is exactly what the agent runs for you. If you want to drive it yourself, here are the four command groups.

Every command is scoped to one account through `CLIENT_DIR`, the folder holding that account's `.env`:

```bash
export CLIENT_DIR=/path/to/account/

# Set up the local database (run once)
gads db migrate

# PULL: copy account data into local SQLite
gads pull backfill --days 90          # historical backfill
gads pull daily-snapshot              # latest incremental pull

# DIAGNOSE: run rule-based detectors, write findings
gads diagnose all                     # run all 16 detectors
gads diagnose all --scope "Brand Search" --out diagnostics/brand.json

# REPORT: generate readouts from the database
gads report weekly --weeks 2 --out readouts/week-4.html
gads report negative-audit --out audits/negatives.xlsx

# WRITE: build, validate, and (only with --apply) execute changes
gads write campaign launch --spec specs/campaign-launch.yaml          # dry run
gads write campaign launch --spec specs/campaign-launch.yaml --apply  # live, after review
gads write negatives --spec specs/negatives.yaml                      # dry run
gads write keyword pause --spec specs/pause.yaml --apply              # live, after review
```

Writers cover campaigns, ad groups, keywords, responsive search ads, extensions, negative keywords, shared negative lists, Customer Match audiences, and offline conversions. Change specs are written as YAML files (a simple text format) and passed with `--spec`; the file names are arbitrary.

Run `gads --help`, or `gads <group> --help` for any group, to see the full list of commands and options. For the design rationale and database schema, see `ARCHITECTURE.md`.

---

## Safety model

- **Dry run by default.** Every change command previews and validates without touching your account.
- **`--apply` is the only gate to a live change.** No `--apply`, no real mutation. Ever.
- **Validate before execute.** Every change is checked against Google's live API in validate-only mode first. If Google rejects it, the run stops before doing anything.
- **Secret and PII redaction.** Developer tokens, client secrets, refresh tokens, OAuth tokens, and Customer Match email data are scrubbed before anything is printed, logged, or saved.
- **Audit log.** Every dry run and every applied change writes a row to a `mutation_plans` table, recording what was planned, its status, and what it touched.
- **New campaigns default to paused.** A campaign goes live only if the spec explicitly says so.
- **No RSA pinning.** The toolkit never pins headlines or descriptions on responsive search ads, because pinning degrades Quality Score.

---

## Is this safe to run?

Short answers to the questions a careful person asks first:

- **Where does it run?** On your own machine. The toolkit is software you install locally. There is no third-party server in the middle.
- **Where do my credentials live?** In a local `.env` file in your own account folder, which you control and never share. Secrets are redacted out of any output, logs, or database the toolkit writes.
- **Can it mess up my account by reading data?** No. Pulling data and running diagnostics and reports are read-only. They cannot change anything in your account.
- **Can the AI agent change my account on its own?** Not without your explicit approval. Every change is a dry run first and requires the `--apply` step, which is a deliberate human go-ahead. The agent shows you the preview; you decide.

---

## Contributing

Developers, see [CONTRIBUTING.md](CONTRIBUTING.md) for dev setup, the test suite, and the mutation safety contract.

## License

MIT. See `LICENSE`. Portions are derived from Google's Apache-2.0 example scripts under `reference/`; see `reference/LICENSE` and `reference/NOTICE`.
