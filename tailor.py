#!/usr/bin/env python3
"""JobSwipe engine: tailor a resume's wording to one job posting, keeping its design exactly.

A Claude scout reads the posting, then Claude and Codex each research it (medium effort), then review each other's
proposals and settle on keywords and edits. Claude Opus writes the final wording. The app
only swaps text inside the HTML; tags and CSS are never touched, and every edit is checked
by rendering: a block that wraps to more lines than the original is shortened or reverted.

  python3 tailor.py serve [--base resume.html]     local web app on http://127.0.0.1:8731
  python3 tailor.py run --base resume.html --url URL [--text-file job.txt] [--shot grab.png]
  python3 tailor.py selftest
"""
import argparse
import concurrent.futures as cf
import datetime
import email
import email.policy
import html
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def data_dir():
    """Where resumes and results live: $JOBSWIPE_DATA, else ~/Documents/JobSwipe."""
    if os.environ.get("JOBSWIPE_DATA"):
        return Path(os.environ["JOBSWIPE_DATA"])
    try:
        docs = subprocess.run(["xdg-user-dir", "DOCUMENTS"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        docs = ""
    return Path(docs or Path.home() / "Documents") / "JobSwipe"


DATA = data_dir()
RESUMES = DATA / "resumes"    # saved base resumes; settings.json names the default
SETTINGS = DATA / "settings.json"
INDEX_LOCK = threading.Lock()
PORT = 8731                   # the desktop app and the Chrome extension both expect this


def machine_config():
    """This computer's own settings file. Not in DATA, which may be a folder synced between machines."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "JobSwipe" / "machine.json"


def machine_settings():
    try:
        return json.loads(machine_config().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def runs_dir():
    """Finished jobs go to <output>/<Company>/<Role> (<date>)/; the output folder is chosen per machine."""
    out = machine_settings().get("output_dir")
    return Path(out) if out else DATA / "runs"


def work_dir():
    return runs_dir() / "_in-progress"  # jobs still running, or failed


def set_output_dir(path):
    """Save this machine's output folder; an empty path goes back to the default. Kept until changed."""
    path = (path or "").strip()
    if path:
        p = Path(path).expanduser()
        if not p.is_absolute():
            raise ValueError("Give the full path of the output folder.")
        try:
            p.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=p):
                pass
        except OSError as e:
            raise ValueError(f"Can't write to {p}: {e.strerror or e}.")
        path = str(p)
    save_machine(output_dir=path)
    return runs_dir()


def save_machine(**changes):
    cfg = machine_config()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({**machine_settings(), **changes}, indent=1), encoding="utf-8")


def models():
    """Each model CLI on this computer: installed, and switched on for research (saved per machine)."""
    chosen = machine_settings().get("models", {})
    return [{"id": m, **info, "installed": bool(shutil.which(m)),
             "enabled": bool(shutil.which(m)) and chosen.get(m, info["default"])} for m, info in MODEL_INFO.items()]


def set_model(model_id, on):
    if model_id not in MODEL_INFO:
        raise ValueError(f"Unknown model {model_id!r}.")
    if on and not shutil.which(model_id):
        raise ValueError(f"The {model_id} command isn't installed on this computer.")
    save_machine(models={**machine_settings().get("models", {}), model_id: bool(on)})
    return models()


def active_researchers():
    return [m["id"] for m in models() if m["enabled"]]

# Research: efficient models at medium effort. model None = the CLI's own default.
RESEARCHERS = {
    "claude": {"model": "sonnet", "effort": "medium"},
    "codex": {"model": None, "effort": "medium"},
    # Off by default: through a Cursor login Grok thought 17-19K tokens per call whatever the effort
    # setting (3-7 minutes) where Claude and Codex take under a minute. Turn it on per machine in the app.
    "grok": {"model": "grok-4.7", "effort": "low", "max_turns": 2, "timeout": 300},
}
MODEL_INFO = {  # shown in the app's Models setting
    "claude": {"label": "Claude", "detail": "Sonnet researches. Claude still reads the posting, writes the final wording and runs Quick when this is off", "default": True},
    "codex": {"label": "Codex", "detail": "OpenAI Codex researches", "default": True},
    "grok": {"label": "Grok", "detail": "Grok researches; slow, often 3 to 7 minutes per call", "default": False},
}
SCOUT = {"model": "sonnet", "effort": "medium"}  # the only web step in full mode: the posting and its company
SKILLS = (HERE / "skills", DATA / "skills")  # research/*.md and writing/*.md go into the prompts; add your own under DATA
WRITER = {"model": "claude-opus-5-5", "effort": "high"}
QUICK = {"model": "claude-opus-5-5", "effort": "medium"}  # quick mode: Claude alone researches and writes
AGENT_TIMEOUT = 900  # seconds per agent call unless the agent sets its own
FIT_ROUNDS = 2       # times Opus may shorten lines that no longer fit before they are reverted

# ---------------------------------------------------------------- resume text segments

TOKEN = re.compile(r"(<!--.*?-->|<![^>]*>|<[^>]*>)", re.S)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
BLOCKS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "div", "td", "th", "dd", "dt", "blockquote",
          "section", "article", "header", "footer", "aside", "main"}
SKIP = {"style", "script", "head", "title", "svg", "noscript"}
LOCK_TAGS = {"h1", "h2", "h3", "a"}  # name, section headings, job titles, links
LOCK_TEXT = re.compile(r"(?:19|20)\d\d|@|\d{3}[-.\s]\d{3}[-.\s]\d{4}|linkedin|\.(?:com|ai|io|app|org|net)\b", re.I)
NUM = re.compile(r"\d[\d,.]*")
LOCK_SECTIONS = re.compile(r"certif|licen|education|award|patent|publication", re.I)  # facts, not wording


def parse(src):
    """Split HTML into parts (odd = tags) and index the visible text nodes as segments."""
    parts = TOKEN.split(src)
    stack, segs, blocks, nblk = [], {}, {}, 0
    for i, p in enumerate(parts):
        if i % 2:
            m = re.match(r"<\s*(/)?\s*([a-zA-Z][\w-]*)", p)
            if not m:
                continue
            name = m.group(2).lower()
            if m.group(1):
                for j in range(len(stack) - 1, -1, -1):
                    if stack[j][0] == name:
                        del stack[j:]
                        break
            elif name not in VOID and not p.rstrip().endswith("/>"):
                blk = None
                if name in BLOCKS:
                    nblk += 1
                    blk = nblk
                    blocks[blk] = {"tag": name, "part": i, "segs": []}
                stack.append([name, blk, ""])  # [tag, block id, section heading seen inside it]
            continue
        names = {e[0] for e in stack}
        if "body" not in names or SKIP & names:
            continue
        text = " ".join(html.unescape(p).split())
        if not text:
            continue
        blk = next((e[1] for e in reversed(stack) if e[1]), 0)
        sid = f"s{len(segs) + 1}"
        heads = [k for k, e in enumerate(stack) if e[0] in ("h1", "h2")]
        if heads and heads[-1] > 0:  # a heading names the section of the element that contains it
            stack[heads[-1] - 1][2] = text
        section = next((e[2] for e in reversed(stack) if e[2]), "")
        locked = (bool(LOCK_TAGS & names) or bool(LOCK_TEXT.search(text)) or not re.search(r"[A-Za-z]{2}", text)
                  or bool(LOCK_SECTIONS.search(section)))
        segs[sid] = {"part": i, "text": text, "block": blk, "locked": locked, "h1": "h1" in names}
        if blk:
            blocks[blk]["segs"].append(sid)
    return parts, segs, blocks


def apply(parts, segs, edits):
    """Return a copy of parts with edited segments' text replaced; whitespace around them kept."""
    out = list(parts)
    for sid, new in edits.items():
        raw = parts[segs[sid]["part"]]
        lead, trail = re.match(r"\s*", raw).group(), re.search(r"\s*$", raw).group()
        out[segs[sid]["part"]] = lead + html.escape(new, quote=False).encode("ascii", "xmlcharrefreplace").decode() + trail
    return out


def block_text(segs, blocks, sid):
    b = segs[sid]["block"]
    return " ".join(segs[x]["text"] for x in blocks[b]["segs"]) if b else segs[sid]["text"]


def nums(text):
    return Counter(n.rstrip(".,") for n in NUM.findall(text))


def guard(segs, blocks, edits):
    """Keep only edits that touch editable segments and add no number the block didn't already have."""
    ok, dropped = {}, []
    for e in edits:
        sid, new = str(e.get("id", "")), " ".join(str(e.get("text", "")).split())
        s = segs.get(sid)
        if not s:
            dropped.append((sid, "unknown segment id"))
        elif s["locked"]:
            dropped.append((sid, "segment is locked"))
        elif not new:
            dropped.append((sid, "empty text"))
        elif new != s["text"]:
            extra = nums(new) - nums(block_text(segs, blocks, sid))
            if extra:
                dropped.append((sid, f"adds numbers not in the original: {', '.join(extra)}"))
            else:
                ok[sid] = new
    return ok, dropped


def view(segs, blocks, lines, current=None):
    """The resume as the models see it: blocks in order, each segment with its id and budget."""
    current = current or {}
    out, seen = [], set()
    for sid, s in segs.items():
        b = s["block"]
        if b in seen and b:
            continue
        seen.add(b)
        ids = blocks[b]["segs"] if b else [sid]
        head = f"[b{b} {blocks[b]['tag']}, {lines.get(b, '?')} lines]" if b else "[loose]"
        out.append(head)
        for x in ids:
            t = current.get(x, segs[x]["text"])
            tag = "LOCKED" if segs[x]["locked"] else f"EDIT ({len(segs[x]['text'])} chars)"
            out.append(f"  {x} {tag}: {json.dumps(t, ensure_ascii=False)}")
    return "\n".join(out)

# ---------------------------------------------------------------- rendering and fit checks

MEASURE_JS = """<script>addEventListener('load',()=>setTimeout(()=>{const r={};
document.querySelectorAll('[data-blk]').forEach(el=>{const g=document.createRange();g.selectNodeContents(el);
const t=[...g.getClientRects()].filter(q=>q.width>0&&q.height>0).map(q=>q.top).sort((a,b)=>a-b);
let n=0,last=-1e9;for(const y of t){if(y-last>6){n++;last=y}}r[el.dataset.blk]=n});
document.body.setAttribute('data-measure',JSON.stringify(r))},300))</script>"""


CHROMES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge", "brave-browser",
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
for _root in filter(None, (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA"))):
    CHROMES += [rf"{_root}\Google\Chrome\Application\chrome.exe", rf"{_root}\Microsoft\Edge\Application\msedge.exe"]


def chrome():
    """Chrome (or Chromium, Edge, Brave) renders and measures the resume; Edge is always there on Windows."""
    for c in CHROMES:
        found = shutil.which(c) or (c if os.path.isfile(c) else None)
        if found:
            return found
    raise RuntimeError("Google Chrome (or Chromium or Edge) is needed to render the resume. Install it and try again.")


def with_base(src, base_dir):
    """Let relative assets (fonts, images) resolve from the original resume's folder."""
    tag = f'<base href="{base_dir.as_uri()}/">'
    return re.sub(r"(<head[^>]*>)", r"\1" + tag, src, count=1, flags=re.I) if "<base " not in src else src


def measure(parts, segs, blocks, base_dir, tmp):
    """Line count of every block holding an editable segment, as Chrome lays the page out."""
    out = list(parts)
    for b, info in blocks.items():
        if any(not segs[s]["locked"] for s in info["segs"]):
            out[info["part"]] = re.sub(r"^<(\w+)", rf'<\1 data-blk="{b}"', out[info["part"]], count=1)
    src = re.sub(r"</body>", MEASURE_JS + "</body>", with_base("".join(out), base_dir), count=1, flags=re.I)
    tmp.write_text(src, encoding="utf-8")
    with tempfile.TemporaryDirectory() as prof:  # own profile: concurrent jobs never share a Chrome
        dom = subprocess.run([chrome(), "--headless=new", f"--user-data-dir={prof}", "--virtual-time-budget=5000",
                              "--dump-dom", tmp.as_uri()], capture_output=True, text=True, timeout=180).stdout
    m = re.search(r'data-measure="([^"]*)"', dom)
    if not m:
        raise RuntimeError("Chrome did not return line measurements")
    return {int(k): v for k, v in json.loads(html.unescape(m.group(1))).items()}


def render_pdf(src, base_dir, html_path, pdf_path):
    html_path.write_text(with_base(src, base_dir), encoding="utf-8")
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([chrome(), "--headless=new", f"--user-data-dir={prof}", "--no-pdf-header-footer",
                        f"--print-to-pdf={pdf_path}", html_path.as_uri()], capture_output=True, timeout=180, check=True)
    info = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True) if shutil.which("pdfinfo") else None
    m = re.search(r"Pages:\s+(\d+)", info.stdout) if info else None
    return int(m.group(1)) if m else len(re.findall(rb"/Type\s*/Page[^s]", pdf_path.read_bytes()))

# ---------------------------------------------------------------- the three CLIs

def schema_obj(props, req=None):
    return {"type": "object", "properties": props, "required": req or list(props), "additionalProperties": False}


S = {"type": "string"}
EDIT = schema_obj({"id": S, "text": S, "why": S})
R1_SCHEMA = schema_obj({
    "company": S,
    "target_title": S,
    "keywords": {"type": "array", "items": schema_obj({"term": S, "importance": {"type": "string", "enum": ["must", "nice"]}, "evidence": S})},
    "edits": {"type": "array", "items": EDIT},
    "notes": S,
})
R2_SCHEMA = schema_obj({"keywords": {"type": "array", "items": S}, "edits": {"type": "array", "items": EDIT}, "disagreements": S})
WRITE_SCHEMA = schema_obj({"edits": {"type": "array", "items": schema_obj({"id": S, "text": S})}, "summary": S})
QUICK_SCHEMA = schema_obj({"company": S, "target_title": S, "keywords": {"type": "array", "items": S},
                           "edits": WRITE_SCHEMA["properties"]["edits"], "summary": S})
COVER_SCHEMA = schema_obj({"greeting": S, "paragraphs": {"type": "array", "items": S}, "sign_off": S})


def first_json(text):
    i = text.find("{")
    if i < 0:
        raise ValueError("no JSON object in reply")
    return json.JSONDecoder().raw_decode(text[i:])[0]


def agent(who, prompt, schema, cwd, images=(), model=None, effort="medium", tools=(),
          web=False, max_turns=None, timeout=AGENT_TIMEOUT):
    """Run one headless CLI call and return its JSON reply as a dict."""
    try:
        return _agent(who, prompt, schema, cwd, images, model, effort, tools, web, max_turns, timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{who}: no answer within {timeout}s, continuing without it")


def _agent(who, prompt, schema, cwd, images, model, effort, tools, web, max_turns, timeout):
    tools = tuple(t for t in tools if web or not t.startswith("Web"))
    exe = shutil.which(who)  # full path, so Windows .cmd launchers (npm installs) run too
    if not exe:
        raise RuntimeError(f"{who}: the {who} command isn't installed or isn't on PATH. Install it and sign in.")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        if who == "claude":
            cmd = [exe, "-p", "--setting-sources", "project", "--strict-mcp-config", "--disable-slash-commands",
                   "--no-session-persistence", "--model", model, "--effort", effort, "--output-format", "json",
                   "--json-schema", json.dumps(schema), "--tools", ",".join(tools)] + (["--allowedTools", *tools] if tools else [])
            r = subprocess.run(cmd, input=prompt, cwd=cwd, capture_output=True, text=True, timeout=timeout)
            d = json.loads(r.stdout or "{}")
            if d.get("is_error") or r.returncode:
                raise RuntimeError(f"claude: {d.get('result') or r.stderr[-400:]}")
            out = d.get("structured_output") or first_json(d.get("result", ""))
        elif who == "codex":
            (td / "schema.json").write_text(json.dumps(schema))
            cmd = [exe] + (["--search"] if web else []) + ["exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", str(cwd),
                   "-c", f"model_reasoning_effort={effort}", "--output-schema", str(td / "schema.json"),
                   "-o", str(td / "out.json")] + (["-m", model] if model else [])
            for img in images:
                cmd += ["-i", str(img)]
            r = subprocess.run(cmd + ["-"], input=prompt, capture_output=True, text=True, timeout=timeout)
            if r.returncode or not (td / "out.json").exists():
                raise RuntimeError(f"codex: {r.stderr[-400:]}")
            out = first_json((td / "out.json").read_text())
        else:  # grok: its Cursor login can't enforce a schema, so the schema goes in the prompt
            (td / "prompt.txt").write_text(prompt + "\n\nReply with only one JSON object matching this JSON Schema:\n" + json.dumps(schema))
            cmd = [exe, "--prompt-file", str(td / "prompt.txt"), "--reasoning-effort", effort, "--output-format", "json",
                   "--permission-mode", "dontAsk", "--no-memory", "--cwd", str(cwd)] + (["-m", model] if model else [])
            cmd += ["--tools", ",".join(tools) or "none", *(["--allow", ",".join(tools)] if tools else [])]
            cmd += (["--max-turns", str(max_turns)] if max_turns else []) + ([] if web else ["--disable-web-search"])
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            d = first_json(r.stdout)
            if d.get("is_error") or d.get("type") == "error":
                raise RuntimeError(f"grok: {d.get('message') or d.get('result') or r.stderr[-400:]}")
            out = first_json(d.get("result") or d.get("text") or "")
    missing = [k for k in schema["required"] if k not in out]
    if missing:
        raise RuntimeError(f"{who}: reply is missing {missing}")
    return out

# ---------------------------------------------------------------- prompts

RULES = """Rules (strict):
1. Only rewrite segments marked EDIT. Never change LOCKED segments. Never add, remove, merge or reorder segments, bullets or sections.
2. Truth: never invent employers, titles, dates, tools, certifications, projects, numbers or results. Rephrase what the resume already says, and use the posting's exact terms only for things the candidate already did.
3. Numbers: a segment may only use numbers that already appear in its own block.
4. Fit: the layout is fixed. Each block shows its current line count; every block must stay at or under it. Treat each segment's current length as its budget.
5. Use the posting's exact keyword phrases (titles, skills, tools) where they are true, so applicant tracking systems and AI screeners match them, while staying natural for a human recruiter.
6. No first-person pronouns. Keep each segment's tense, punctuation and capitalization style.
7. Segments in the same block are read in order as one text: an edited segment must still join cleanly with its neighbours."""


def skills(kind):
    """Local skill files, read on every call so edits apply to the next job."""
    return "\n\n".join(p.read_text(encoding="utf-8") for d in SKILLS for p in sorted((d / kind).glob("*.md")))


def job_brief(urls, shots):
    lines = ["Job materials are in the current folder: job.txt (pasted text and fetched pages)"]
    if shots:
        lines.append("Screenshots of the posting (read them): " + ", ".join(p.name for p in shots))
    if urls:
        lines.append("Posting URLs (fetch one only if job.txt does not contain the posting): " + " ".join(urls))
    return "\n".join(lines)


SCOUT_SCHEMA = schema_obj({"company": S, "target_title": S, "posting_text": S, "company_context": S, "success_profile": S})


def scout_prompt(brief, job_text, resume):
    return f"""You prepare the job dossier for a resume-tailoring team. You are the only one with web access, so everything the team learns about the job comes from you.
1. posting_text: the posting itself, copied word for word from job.txt and the screenshots (title, about, responsibilities, requirements, nice-to-haves, benefits). Drop site navigation, cookie text and other listings.
2. company (the hiring company; the recruiter or agency if the company is hidden) and target_title (the posting's job title).
3. company_context: three to five sentences on what the company does, for whom, and its stage. Use the web only as the skill below allows.
4. success_profile: the success profile the skill describes, in compact markdown, with the terminology map based on the resume below.

{brief}

JOB.TXT:
{job_text[:40000]}

{skills("research")}

RESUME SEGMENTS (for the terminology map only):
{resume}"""


def dossier_text(d, job_text):
    if not d:  # scout failed: the raw text is all the team gets
        return "JOB POSTING (raw text):\n" + job_text[:30000]
    return (f"COMPANY: {d['company']}\nJOB TITLE: {d['target_title']}\n\nCOMPANY CONTEXT:\n{d['company_context']}\n\n"
            f"SUCCESS PROFILE:\n{d['success_profile']}\n\nJOB POSTING:\n{d['posting_text']}")


NO_TOOLS = "Everything you need is in this prompt: do not use tools or the web."


def team(names):
    return f"{len(names)} researcher{'s' if len(names) > 1 else ''} ({', '.join(MODEL_INFO[n]['label'] for n in names)})"


def research_prompt(dossier, resume, names):
    return f"""You are one of {team(names)} tailoring a resume to one job posting. {NO_TOOLS}
Work at medium depth: study the dossier, map the posting's requirements to the resume's evidence as the skill describes, then propose edits.

Return: company (the hiring company; the recruiter or agency if the company is hidden); target_title (the posting's job title); keywords (terms an applicant tracking system or AI screener for this posting will look for, most important first, with where they appear in the posting); edits (segment id, the segment's full new text, why); notes (risks, and requirements the resume cannot truthfully cover).

{dossier}

{skills("writing")}

{RULES}

RESUME SEGMENTS:
{resume}"""


def agree_prompt(dossier, resume, proposals):
    return f"""{team(list(proposals))} independently proposed keywords and edits for the same resume and job posting. {NO_TOOLS}
Review all of them against the posting, the skill and the rules, then give your revised position: the keywords you agree should be targeted, and your best edit set (adopt others' edits where they are better). Note real disagreements briefly.

{dossier}

{skills("writing")}

{RULES}

PROPOSALS:
{json.dumps(proposals, indent=1, ensure_ascii=False)}

RESUME SEGMENTS:
{resume}"""


def write_prompt(dossier, resume, agreed, revised):
    return f"""You are the final writer. {team(list(revised))} studied this job posting{", then reviewed each other's work" if len(revised) > 1 else ""}. {NO_TOOLS}
Keywords at least two of them agreed on: {json.dumps(agreed, ensure_ascii=False)}
Use their revised proposals below as input, settle any disagreements, and write the final wording following the skill. Prioritise the agreed keywords and the posting's must-haves. Return the full new text for each segment you change, and a short summary of the strategy.

{dossier}

{skills("writing")}

{RULES}

REVISED PROPOSALS:
{json.dumps(revised, indent=1, ensure_ascii=False)}

RESUME SEGMENTS:
{resume}"""


def quick_prompt(brief, job_text, resume):
    return f"""Tailor this resume to one job posting, alone and quickly. Read the posting (and its screenshots if any), research only as the research skill allows, map requirements to evidence and write the final wording as the writing skill describes.
Return: company (the hiring company; the recruiter if the company is hidden); target_title; keywords (most important first); edits (segment id and its full new text, only for segments you change); summary (the strategy in two or three sentences).

{brief}

JOB.TXT:
{job_text[:30000]}

{skills("research")}

{skills("writing")}

{RULES}

RESUME SEGMENTS:
{resume}"""


def fix_prompt(resume, grown, pages_grew):
    lines = [f"  b{b}: was {was} lines, now {now}" for b, (was, now) in grown.items()]
    extra = "\nThe resume also gained a page." if pages_grew else ""
    return f"""The edited resume no longer fits its fixed layout. These blocks now wrap to more lines than the original:
{chr(10).join(lines) or '  (no single block grew)'}{extra}
Shorten the EDIT segments in those blocks (keep the most important keywords) so each fits its original line count. Return edits only for segments you change.

{RULES}

RESUME SEGMENTS (current text, line counts are the original budgets):
{resume}"""

def resume_text(segs, edits):
    """The finished resume as plain text, one block per line."""
    lines, last = [], None
    for sid, s in segs.items():
        t = edits.get(sid, s["text"])
        if s["block"] and s["block"] == last:
            lines[-1] += " " + t
        else:
            lines.append(t)
        last = s["block"]
    return "\n".join(lines)


def cover_prompt(job, resume, agreed, strategy, note=NO_TOOLS):
    return f"""Write the cover letter that goes with this tailored resume, following the skill. {note}
Keywords the research team agreed on (use the ones the resume supports): {json.dumps(agreed[:25], ensure_ascii=False)}
How the resume was tailored: {strategy or "(not recorded)"}
Return: greeting; paragraphs (the letter body, 3 to 5 paragraphs of plain text, without the greeting or sign-off); sign_off.

{job}

{skills("cover")}

TAILORED RESUME (the only source of facts about the candidate):
{resume}"""


CONTACT = re.compile(r"@|\d{3}[-.\s]\d{3}[-.\s]\d{4}|linkedin|https?://|\.(?:com|ai|io|app|me|dev|org|net)\b", re.I)


def letter_html(src, letter, segs, day):
    """A one-page letter in the resume's own font and page size, under its name and contact line."""
    person = next((s["text"] for s in segs.values() if s["h1"]), "")
    # shortcut: the contact line is header text that looks like an email, phone or link; a plain city line is left out
    contact = [s["text"] for s in list(segs.values())[:15] if CONTACT.search(s["text"])]
    fonts = "".join(re.findall(r"<link\b[^>]*\bfont[^>]*>", src, re.I))
    faces = "".join(re.findall(r"@import[^;]*font[^;]*;|@font-face\s*\{[^}]*\}", src, re.I))
    family = re.search(r"(?:body|html)[^{}]*\{[^}]*?font-family:\s*([^;}]+)", src, re.I)
    size = re.search(r"@page[^{]*\{[^}]*?size:\s*([^;}]+)", src, re.I)
    e = lambda t: html.escape(" ".join(str(t).split()), quote=False)
    body = [p for para in letter["paragraphs"] for p in re.split(r"\n\s*\n", str(para)) if p.strip()]
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>Cover letter</title>{fonts}<style>{faces}'
            f"@page{{margin:0.9in;{'size:' + size.group(1).strip() if size else ''}}}"
            f"body{{margin:0;font-family:{family.group(1).strip() if family else 'Georgia, serif'};font-size:10.5pt;line-height:1.5;color:#222}}"
            "h1{font-size:20pt;margin:0 0 2pt}.contact{font-size:9pt;color:#555;margin:0 0 22pt}p{margin:0 0 10pt}"
            f'</style></head><body><h1>{e(person)}</h1><p class="contact">{" · ".join(map(e, contact))}</p>'
            f"<p>{day:%B} {day.day}, {day.year}</p><p>{e(letter['greeting'])}</p>"
            + "".join(f"<p>{e(p)}</p>" for p in body)
            + f"<p>{e(letter['sign_off'])}<br>{e(person)}</p></body></html>")

# ---------------------------------------------------------------- pipeline

def fetch(url):
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ValueError("only http and https links are fetched")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) jobswipe"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def parallel(fn, names, log):
    results = {}
    with cf.ThreadPoolExecutor(len(names)) as ex:
        futs = {ex.submit(fn, n): n for n in names}
        for f in cf.as_completed(futs):
            n = futs[f]
            try:
                results[n] = f.result()
                log(f"  {n}: done")
            except Exception as e:  # one researcher failing should not sink the run
                log(f"  {n}: FAILED ({str(e)[:300]})")
    return results


def run(base, urls, job_text, shots, out, log=print, quick=False):
    base = Path(base).resolve()
    if base.suffix.lower() not in (".html", ".htm"):
        raise ValueError("The base resume must be HTML. A PDF or Word file can't be rewritten without breaking its design; export or keep an HTML version.")
    out.mkdir(parents=True, exist_ok=True)
    jobdir = out / "job"
    jobdir.mkdir(exist_ok=True)
    src = base.read_text(encoding="utf-8")
    parts, segs, blocks = parse(src)
    if not any(not s["locked"] for s in segs.values()):
        raise ValueError("No editable text found in the resume.")

    texts = [f"PASTED POSTING TEXT:\n{job_text.strip()}"] if job_text.strip() else []
    for u in urls:
        try:
            texts.append(f"FETCHED {u}:\n{fetch(u)[:40000]}")
            log(f"Fetched {u}")
        except Exception as e:
            texts.append(f"COULD NOT FETCH {u}: {e}")
            log(f"Could not fetch {u} ({e}); the agents will try it themselves")
    local_shots = []
    for s in shots:
        dst = jobdir / re.sub(r"[^\w.-]", "_", Path(s).name)
        shutil.copy(s, dst)
        local_shots.append(dst)
    if not texts and not local_shots and not urls:
        raise ValueError("Give the job posting as a link, pasted text or a screenshot.")
    job_txt = "\n\n".join(texts) or "(no text; see the screenshots and URLs)"
    (jobdir / "job.txt").write_text(job_txt, encoding="utf-8")
    brief = job_brief(urls, local_shots)

    log("Measuring the original layout")
    base_lines = measure(parts, segs, blocks, base.parent, out / ".measure.html")
    base_pages = render_pdf(src, base.parent, out / ".original.html", out / "original.pdf")
    resume = view(segs, blocks, base_lines)
    log(f"Original: {base_pages} page(s), {sum(not s['locked'] for s in segs.values())} editable text segments")

    def save(name, data):
        (out / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    if quick:
        log("Quick mode: Claude researches and writes alone")
        final = agent("claude", quick_prompt(brief, job_txt, resume), QUICK_SCHEMA, jobdir,
                      tools=("Read", "WebFetch", "WebSearch"), web=True, **QUICK)
        r1 = {"claude": {"company": final["company"], "target_title": final["target_title"], "notes": ""}}
        agreed = list(dict.fromkeys(k.strip().lower() for k in final["keywords"] if k.strip()))
    else:
        log("Scout: reads the posting and looks up the company (the only web step)")
        try:
            scout = agent("claude", scout_prompt(brief, job_txt, resume), SCOUT_SCHEMA, jobdir,
                          tools=("Read", "WebFetch", "WebSearch"), web=True, **SCOUT)
            save("dossier.json", scout)
        except Exception as e:
            scout = None
            log(f"  scout: FAILED ({str(e)[:300]}); researchers get the raw posting text")
        dossier = dossier_text(scout, job_txt)

        names = active_researchers()
        if not names:
            raise RuntimeError("No research models are switched on for this computer. Turn one on under Models, or use Quick.")
        who = " and ".join(MODEL_INFO[n]["label"] for n in names)
        log(f"Round 1: {who} research the dossier (no tools, no web)")
        p1 = research_prompt(dossier, resume, names)
        r1 = parallel(lambda n: agent(n, p1, R1_SCHEMA, jobdir, **RESEARCHERS[n]), names, log)
        if not r1:
            raise RuntimeError("Every researcher failed; see the log.")
        save("round1.json", r1)

        as_r2 = {n: {"keywords": [k["term"] for k in v["keywords"]], "edits": v["edits"], "disagreements": ""} for n, v in r1.items()}
        if len(r1) > 1:
            log("Round 2: each reviews all proposals and revises")
            p2 = agree_prompt(dossier, resume, r1)
            r2 = parallel(lambda n: agent(n, p2, R2_SCHEMA, jobdir, **RESEARCHERS[n]), list(r1), log) or as_r2
        else:
            log("Round 2 skipped: only one researcher")
            r2 = as_r2
        save("round2.json", r2)
        votes = Counter(k for v in r2.values() for k in {k.strip().lower() for k in v["keywords"]})
        agreed = [k for k, c in votes.most_common() if c >= min(2, len(r2))]
        log(f"Agreed keywords ({len(agreed)}): {', '.join(agreed[:15])}{' …' if len(agreed) > 15 else ''}")

        log("Opus writes the final wording")
        final = agent("claude", write_prompt(dossier, resume, agreed, r2), WRITE_SCHEMA, jobdir, **WRITER)
        if scout:  # the scout read the posting itself, so its company and title name the folder
            r1 = {"scout": scout, **r1}
    save("final.json", final)
    edits, dropped = guard(segs, blocks, final["edits"])
    log(f"{len(edits)} edits accepted, {len(dropped)} rejected by the guards")

    for rnd in range(FIT_ROUNDS + 1):
        cur = apply(parts, segs, edits)
        lines = measure(cur, segs, blocks, base.parent, out / ".measure.html")
        pages = render_pdf("".join(cur), base.parent, out / "resume.html", out / "resume.pdf")
        grown = {b: (base_lines[b], n) for b, n in lines.items() if n > base_lines.get(b, n)}
        if not grown and pages <= base_pages:
            log("Layout check passed: same pages, no block wraps longer")
            break
        if rnd < FIT_ROUNDS:
            log(f"Layout check: {len(grown)} block(s) too long{', extra page' if pages > base_pages else ''}; Opus shortens them")
            fix = agent("claude", fix_prompt(view(segs, blocks, base_lines, edits), grown, pages > base_pages),
                        WRITE_SCHEMA, jobdir, **(QUICK if quick else WRITER))
            more, bad = guard(segs, blocks, fix["edits"])
            edits.update(more)
            dropped += bad
            continue
        for b in grown:  # still too long: put those blocks back as they were
            for sid in blocks[b]["segs"]:
                if edits.pop(sid, None):
                    dropped.append((sid, "reverted: block still too long after shortening"))
        cur = apply(parts, segs, edits)
        pages = render_pdf("".join(cur), base.parent, out / "resume.html", out / "resume.pdf")
        if pages > base_pages:
            dropped += [(sid, "reverted: page count grew") for sid in edits]
            edits = {}
            pages = render_pdf(src, base.parent, out / "resume.html", out / "resume.pdf")
        log(f"Layout fixed by reverting what would not fit ({pages} page(s))")

    log(("Claude" if quick else "Opus") + " writes the cover letter from the tailored resume")
    cover = None
    try:
        job = (dossier_text(None, job_txt) + f"\n\nCOMPANY: {final['company']}\nJOB TITLE: {final['target_title']}") if quick else dossier
        cover = agent("claude", cover_prompt(job, resume_text(segs, edits), agreed, final.get("summary", ""), brief if quick else NO_TOOLS),
                      COVER_SCHEMA, jobdir, tools=("Read",) if quick else (), **(QUICK if quick else WRITER))
        save("cover.json", cover)
        cpages = render_pdf(letter_html(src, cover, segs, datetime.date.today()), base.parent, out / "cover_letter.html", out / "cover_letter.pdf")
        if cpages > 1:
            log(f"  the cover letter runs to {cpages} pages")
    except Exception as e:
        cover = None
        log(f"Cover letter: FAILED ({str(e)[:300]}); the resume is still done")

    report(out, segs, edits, dropped, agreed, r1, final, base_pages, cover)
    for f in (".measure.html", ".original.html"):
        (out / f).unlink(missing_ok=True)
    dest = finalize(out, r1, segs)
    if isinstance(log, Log):
        log.path = dest / "work" / "log.txt"
    log(f"Done: {dest}")
    return dest


def clean(text, n=60):
    return re.sub(r'[\\/:*?"<>|\s]+', " ", text).strip()[:n].strip() or "Unknown"


def finalize(work, r1, segs):
    """Move a finished job to runs/<Company>/<Role> (<date>)/ with a named PDF on top and the rest in work/."""
    pick = lambda k: next((r1[n][k] for n in ("scout", "claude", "codex", "grok") if r1.get(n, {}).get(k, "").strip()), "")
    company, role, day = clean(pick("company")), clean(pick("target_title")), datetime.date.today()
    runs = runs_dir()
    (runs / company).mkdir(parents=True, exist_ok=True)
    for i in range(1, 1000):
        dest = runs / company / (f"{role} ({day})" + (f" {i}" if i > 1 else ""))
        try:
            dest.mkdir()  # atomic claim: two jobs for the same role never share a folder
            break
        except FileExistsError:
            continue
    person = next((s["text"] for s in segs.values() if s["h1"]), "")
    pdf = f"{person + ' ' if person else ''}Resume - {company} - {role}.pdf"
    shutil.move(work / "resume.pdf", dest / pdf)
    if (work / "cover_letter.pdf").exists():
        shutil.move(work / "cover_letter.pdf", dest / f"{person + ' ' if person else ''}Cover Letter - {company} - {role}.pdf")
    shutil.move(work / "report.md", dest / "report.md")
    shutil.move(str(work), dest / "work")
    with INDEX_LOCK, open(runs / "index.md", "a", encoding="utf-8") as f:
        f.write(f"- {day} | {company} | {role} | {dest.relative_to(runs) / pdf}\n")
    return dest


def words(text):
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z+#.-]{2,}", text)}


def report(out, segs, edits, dropped, agreed, r1, final, pages, cover=None):
    orig = " ".join(s["text"] for s in segs.values())
    new = " ".join(edits.get(sid, s["text"]) for sid, s in segs.items())
    titles = sorted({v.get("target_title", "") for v in r1.values()} - {""})
    lines = [f"# Tailored resume", "", f"Target role: {' / '.join(titles) or 'unknown'}", f"Pages: {pages}", "",
             "## Strategy", "", final.get("summary", ""), "", "## Agreed keywords", ""]
    lines += [f"- {'✅' if k in new.lower() else '❌'} {k}" for k in agreed] or ["(none)"]
    lines += ["", "## Changes", ""]
    for sid, t in edits.items():
        lines += [f"- **{sid}**", f"  - before: {segs[sid]['text']}", f"  - after: {t}"]
    introduced = sorted(words(new) - words(orig))
    lines += ["", "## New words to check are true", "", ", ".join(introduced) or "(none)"]
    lines += ["", "## Rejected or reverted edits", ""] + ([f"- {sid}: {why}" for sid, why in dropped] or ["(none)"])
    lines += ["", "## Researcher notes", ""] + [f"- **{n}**: {v['notes']}" for n, v in r1.items() if v.get("notes")]
    if cover:
        letter = "\n\n".join([cover["greeting"], *cover["paragraphs"], cover["sign_off"]])
        extra = sorted(set(nums(letter)) - set(nums(orig + " " + new)))
        lines += ["", "## Cover letter", "", "Numbers not found in the resume (check them): " + (", ".join(extra) or "(none)"), "", letter]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")

# ---------------------------------------------------------------- queue, logging, local web app

class Log:
    """Timestamped lines kept in memory and appended to a file whose path moves with the job."""
    def __init__(self, path=None, echo=False, prefix=""):
        self.path, self.echo, self.prefix, self.lines = path, echo, prefix, []

    def __call__(self, msg):
        line = f"{datetime.datetime.now():%H:%M:%S} {msg}"
        self.lines.append(line)
        if self.echo:
            print(self.prefix + line, flush=True)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")


JOBS = {}  # run id -> {"label", "log": Log, "done", "error", "dir"}; every job runs at once in its own thread


def new_work_dir(urls):
    host = urllib.parse.urlparse(urls[0]).hostname if urls else None
    slug = re.sub(r"[^a-z0-9]+", "-", (host or "job").lower()).strip("-")[:30]
    d = work_dir() / f"{datetime.datetime.now():%Y%m%d-%H%M%S-%f}-{slug}"
    (d / "inputs").mkdir(parents=True)
    return d


def launch(base, urls, text, shots, work, quick=False, source="app"):
    """Start a job now, in its own thread; its agents are fresh CLI processes of its own."""
    rid = work.name
    label = urls[0] if urls else (text.strip().splitlines() or [f"{len(shots)} screenshot(s)"])[0][:80]
    label = ("Quick: " if quick else "") + label
    st = JOBS[rid] = {"label": label, "log": Log(work / "log.txt"), "done": False, "error": None, "dir": None, "source": source}

    def go():
        try:
            st["dir"] = str(run(base, urls, text, shots, work, log=st["log"], quick=quick))
        except Exception as e:
            st["error"] = str(e)
            st["log"](f"ERROR {e}")
            with open(work / "log.txt", "a") as f:
                f.write(traceback.format_exc())
        finally:
            st["done"] = True

    threading.Thread(target=go, daemon=True).start()
    return rid


def finished_files(st):
    d = Path(st["dir"]) if st["dir"] else None
    order = lambda n: (not n.endswith(".pdf"), "Cover Letter" in n, n)  # resume, cover letter, then the report
    return sorted((f.name for f in d.iterdir() if f.is_file()), key=order) if d else []


def resume_list():
    return sorted(p.name for p in RESUMES.glob("*.htm*")) if RESUMES.exists() else []


def settings():
    try:
        return json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        return {}


def set_default(name):
    if name not in resume_list():
        raise ValueError(f"No saved resume called {name!r}.")
    SETTINGS.write_text(json.dumps({**settings(), "default": name}))


def default_resume():
    names, d = resume_list(), settings().get("default")
    return d if d in names else (names[0] if names else None)


def add_resume(filename, data):
    """Save an uploaded resume to the library (same name replaces it); the first one becomes the default."""
    name = re.sub(r"[^\w .()-]", "_", Path(filename).name).strip(" .") or "resume.html"
    if not name.lower().endswith((".html", ".htm")):
        raise ValueError("The base resume must be an HTML file (it carries the exact design). PDF and Word can't be edited without breaking the layout.")
    RESUMES.mkdir(parents=True, exist_ok=True)
    (RESUMES / name).write_bytes(data)
    if settings().get("default") not in resume_list():
        set_default(name)
    return name


def open_folder(path):
    if sys.platform == "win32":
        return os.startfile(path)
    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Handler(http.server.BaseHTTPRequestHandler):
    def send(self, code, body, ctype="application/json"):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def trusted(self, write):
        """Local only. Host stops DNS rebinding; Origin stops other websites from starting jobs or reading results.
        Allowed: this app's own page, the desktop app, the Chrome extension, and tools without an Origin (curl)."""
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")
        if origin in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}") or origin.startswith("chrome-extension://"):
            return True
        return not write and origin == "null"  # shortcut: only a sandboxed page sends "null", and it can't read the reply

    def own_page(self):
        """Settings that change where files are written: only the app's own window (or curl), not extensions."""
        port = self.server.server_address[1]
        return self.trusted(True) and self.headers.get("Origin") in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def body(self, limit):
        n = int(self.headers.get("Content-Length", 0))
        if n > limit:
            raise ValueError("upload too large")
        return self.rfile.read(n)

    def form(self):
        """Multipart form -> (fields, [(field, safe filename, bytes)])."""
        raw = self.body(200_000_000)
        msg = email.message_from_bytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw,
                                       policy=email.policy.HTTP)
        fields, files = {}, []
        for part in msg.iter_parts():
            name, fn = part.get_param("name", header="content-disposition"), part.get_filename()
            if fn:
                data = part.get_payload(decode=True)
                if data:
                    files.append((name, re.sub(r"[^\w .()-]", "_", Path(fn).name) or "file", data))
            else:
                fields[name] = part.get_content()
        return fields, files

    def resumes_json(self):
        return json.dumps({"resumes": resume_list(), "default": default_resume()})

    def do_GET(self):
        if not self.trusted(write=False):
            return self.send(403, '{"error":"forbidden"}')
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/":
            return self.send(200, (HERE / "ui.html").read_bytes(), "text/html; charset=utf-8")
        if u.path == "/info":
            return self.send(200, json.dumps({"app": "jobswipe", "runs": str(runs_dir()), "data": str(DATA),
                                              "output_is_default": not machine_settings().get("output_dir"),
                                              "models": models(), "version": os.environ.get("JOBSWIPE_VERSION", ""),
                                              "resumes": resume_list(), "default": default_resume()}))
        if u.path == "/status":  # ?ids=a,b for those jobs, otherwise every job since the app started, newest first
            out = []
            ids = q["ids"][0].split(",") if q.get("ids") else sorted(JOBS, reverse=True)
            for rid in ids:
                st = JOBS.get(rid)
                if st:
                    out.append({"id": rid, "label": st["label"], "log": st["log"].lines[-200:], "done": st["done"],
                                "error": st["error"], "dir": st["dir"], "files": finished_files(st), "source": st.get("source", "app")})
            return self.send(200, json.dumps(out))
        if u.path == "/file":
            st, name = JOBS.get(q.get("id", [""])[0]), q.get("name", [""])[0]
            if st and name in finished_files(st):  # only top-level files of that job's folder
                ctype = {"pdf": "application/pdf", "md": "text/plain; charset=utf-8"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
                return self.send(200, (Path(st["dir"]) / name).read_bytes(), ctype)
        self.send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self.trusted(write=True):
            return self.send(403, '{"error":"forbidden"}')
        try:
            if self.path == "/resumes":  # multipart: resume=<file>, optional make_default=1
                fields, files = self.form()
                f = next((f for f in files if f[0] == "resume"), None)
                if not f:
                    raise ValueError("Choose an HTML resume to add.")
                name = add_resume(f[1], f[2])
                if fields.get("make_default") == "1":
                    set_default(name)
                return self.send(200, self.resumes_json())
            if self.path == "/resumes/default":  # JSON {"name": ...}
                set_default(json.loads(self.body(10_000) or b"{}").get("name", ""))
                return self.send(200, self.resumes_json())
            if self.path == "/settings/output":  # JSON {"path": "/full/path"} or {"path": ""} for the default
                if not self.own_page():
                    return self.send(403, '{"error":"Change the output folder in the JobSwipe app."}')
                out = set_output_dir(json.loads(self.body(10_000) or b"{}").get("path", ""))
                return self.send(200, json.dumps({"runs": str(out), "output_is_default": not machine_settings().get("output_dir")}))
            if self.path == "/settings/models":  # JSON {"id": "codex", "enabled": false}
                if not self.own_page():
                    return self.send(403, '{"error":"Change models in the JobSwipe app."}')
                req = json.loads(self.body(10_000) or b"{}")
                return self.send(200, json.dumps({"models": set_model(req.get("id", ""), req.get("enabled"))}))
            if self.path == "/open":  # JSON {"id": job id}: show a finished job's folder
                st = JOBS.get(json.loads(self.body(10_000) or b"{}").get("id", ""))
                if not st or not st["dir"]:
                    raise ValueError("That job has no folder yet.")
                open_folder(st["dir"])
                return self.send(200, '{"ok":true}')
            if self.path == "/run":
                return self.start_jobs(*self.form())
        except ValueError as e:
            return self.send(400, json.dumps({"error": str(e)}))
        self.send(404, '{"error":"not found"}')

    def start_jobs(self, fields, files):
        """Fields: jobs=N, urls_i, text_i, files shots_i; resume=<new file> or resume_name=<saved>; mode=quick; source."""
        upload = next((f for f in files if f[0] == "resume"), None)
        name = add_resume(upload[1], upload[2]) if upload else (fields.get("resume_name") or default_resume())
        if self.server.base and not upload and not fields.get("resume_name"):
            base = self.server.base  # serve --base overrides the library
        elif name in resume_list():
            base = RESUMES / name
        else:
            raise ValueError("Add a base resume (HTML) in the JobSwipe app first." if not name else f"No saved resume called {name!r}.")
        jobs = []
        for i in range(int(fields.get("jobs", "1"))):
            urls = [u for u in re.split(r"\s+", fields.get(f"urls_{i}", "")) if u]
            text = fields.get(f"text_{i}", "")
            shots = [f for f in files if f[0] == f"shots_{i}"]
            if urls or text.strip() or shots:
                jobs.append((urls, text, shots))
        if not jobs:
            raise ValueError("Add at least one job: a link, pasted text or a screenshot.")
        ids = []
        for urls, text, shots in jobs:
            work = new_work_dir(urls)
            paths = []
            for _, safe, data in shots:
                (work / "inputs" / safe).write_bytes(data)
                paths.append(work / "inputs" / safe)
            ids.append(launch(base, urls, text, paths, work, fields.get("mode") == "quick", fields.get("source", "app")))
        self.send(200, json.dumps({"ids": ids, "resume": base.name}))


def serve(base, port):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)  # local only
    srv.base = Path(base).resolve() if base else None
    print(f"jobswipe on http://127.0.0.1:{port}  (resume: {srv.base or default_resume() or 'add one'}, output: {runs_dir()})", flush=True)
    srv.serve_forever()


def read_job_dir(d):
    """A job folder: optional urls.txt, optional job.txt, and any screenshots."""
    d = Path(d)
    urls = (d / "urls.txt").read_text().split() if (d / "urls.txt").exists() else []
    text = (d / "job.txt").read_text() if (d / "job.txt").exists() else ""
    shots = sorted(p for p in d.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
    return urls, text, shots


def batch(base, jobs_file, job_dirs, quick=False):
    jobs = []
    if jobs_file:
        jobs += [(line.split(), "", []) for line in Path(jobs_file).read_text().splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
    jobs += [read_job_dir(d) for d in job_dirs]
    if not jobs:
        sys.exit("No jobs: give --jobs FILE (one posting per line) and/or --job-dir DIR.")
    def one(k, urls, text, shots):
        work = new_work_dir(urls)
        tag = (urllib.parse.urlparse(urls[0]).hostname or "") if urls else ""
        log = Log(work / "log.txt", echo=True, prefix=f"[{k} {tag}] ".replace(" ]", "]"))  # tag interleaved lines
        try:
            return "done", run(base, urls, text, shots, work, log, quick)
        except Exception as e:  # one bad posting should not stop the others
            log(f"FAILED: {e}")
            return "FAILED", work

    print(f"Starting {len(jobs)} job(s) at once", flush=True)
    with cf.ThreadPoolExecutor(len(jobs)) as ex:
        results = list(ex.map(lambda a: one(*a), [(k, *j) for k, j in enumerate(jobs, 1)]))
    print("\nSummary:")
    for status, d in results:
        print(f"  {status:6} {d}")

# ---------------------------------------------------------------- self-check

def selftest():
    fix = ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>T</title><style>.a>b{x:1}</style></head><body>\n'
           '<h1>Jane Doe</h1><p>Acme &middot; Jan 2020 to Present</p>\n<ul><li>Built a <a href="https://x.ai">x.ai</a> '
           'tool that cut costs 50%.</li><li>Led   creative &amp; ops.</li><li>Ran 15-30 tests a week.</li></ul></body></html>')
    parts, segs, blocks = parse(fix)
    by = {s["text"]: sid for sid, s in segs.items()}
    assert "".join(parts) == fix
    assert "T" not in by and ".a>b{x:1}" not in by, "head text must be ignored"
    assert segs[by["Jane Doe"]]["locked"] and segs[by["x.ai"]]["locked"] and segs[by["Acme · Jan 2020 to Present"]]["locked"]
    assert not segs[by["Built a"]]["locked"] and segs[by["Built a"]]["block"] == segs[by["tool that cut costs 50%."]]["block"]
    ok, dropped = guard(segs, blocks, [
        {"id": by["tool that cut costs 50%."], "text": "system that cut costs 60%."},   # new number: rejected
        {"id": by["Led creative & ops."], "text": "Led creative & operations."},       # accepted
        {"id": by["Jane Doe"], "text": "John"},                                       # locked: rejected
        {"id": by["Ran 15-30 tests a week."], "text": "Ran 15-30 A/B tests weekly."},  # same numbers: accepted
    ])
    assert set(ok) == {by["Led creative & ops."], by["Ran 15-30 tests a week."]} and len(dropped) == 2, (ok, dropped)
    out = "".join(apply(parts, segs, ok))
    assert "<li>Led creative &amp; operations.</li>" in out and "<style>.a>b{x:1}</style>" in out and out.count("Jane Doe") == 1
    assert "".join(apply(parts, segs, {})) == fix
    p2, s2, _ = parse('<html><body><h2>Certifications</h2><p>Google</p><h2>Skills</h2><p>SQL</p></body></html>')
    assert [s["locked"] for s in s2.values()] == [True, True, True, False]
    _, s3, _ = parse('<html><body><aside><div><h2>Certifications</h2><p>Google</p></div></aside><main><p>Led ops.</p></main></body></html>')
    assert [s["locked"] for s in s3.values()] == [True, True, False], "a sidebar heading must not lock the main column"
    assert clean('Acme Inc / Head of Design: "Remote"') == "Acme Inc Head of Design Remote" and clean("  ") == "Unknown"
    assert first_json('noise {"a": {"b": 1}} trailing') == {"a": {"b": 1}}
    assert "success profile" in skills("research") and "Reframing" in skills("writing"), "skills folder missing"
    d = dossier_text({"company": "Acme", "target_title": "Head of X", "posting_text": "P", "company_context": "C", "success_profile": "S"}, "raw")
    assert "Acme" in d and "raw" not in d and "raw" in dossier_text(None, "raw")
    assert "Reframing" in research_prompt(d, "r", ["claude", "codex"]) and NO_TOOLS in write_prompt(d, "r", [], {"claude": {}})
    assert "2 researchers (Claude, Codex)" in research_prompt(d, "r", ["claude", "codex"])
    assert resume_text(segs, ok) == "Jane Doe\nAcme · Jan 2020 to Present\nBuilt a x.ai tool that cut costs 50%.\nLed creative & operations.\nRan 15-30 A/B tests weekly."
    assert "Banned:" in cover_prompt(d, "r", ["sql"], "s") and NO_TOOLS in cover_prompt(d, "r", [], "")
    lt = letter_html(fix.replace("<style>", "<style>body{font-family:Inter, sans-serif}@page{size:A4}"),
                     {"greeting": "Dear Acme <team>,", "paragraphs": ["One.\n\nTwo.", "Three."], "sign_off": "Sincerely,"}, segs, datetime.date(2026, 3, 5))
    assert "font-family:Inter, sans-serif" in lt and "size:A4" in lt and "<h1>Jane Doe</h1>" in lt and "x.ai" in lt
    assert "March 5, 2026" in lt and "Dear Acme &lt;team&gt;," in lt and lt.count("<p>") == 6 and "Sincerely,<br>Jane Doe" in lt
    class H:  # the local API's origin rules
        server = type("S", (), {"server_address": ("127.0.0.1", 8731)})()
        def __init__(self, host, origin):
            self.headers = {"Host": host, **({"Origin": origin} if origin else {})}
    ok = lambda host, origin, write=True: Handler.trusted(H(host, origin), write)
    assert ok("127.0.0.1:8731", None) and ok("127.0.0.1:8731", "http://127.0.0.1:8731") and ok("localhost:8731", "chrome-extension://abc")
    assert not ok("127.0.0.1:8731", "https://evil.example") and not ok("evil.example:8731", None) and not ok("127.0.0.1:8731", "null")
    global RESUMES, SETTINGS
    keep = RESUMES, SETTINGS
    with tempfile.TemporaryDirectory() as td:  # resume library
        RESUMES, SETTINGS = Path(td) / "resumes", Path(td) / "settings.json"
        assert default_resume() is None
        assert add_resume("../My CV.html", b"<p>x</p>") == "My CV.html" and default_resume() == "My CV.html"
        add_resume("Other.htm", b"<p>y</p>")
        assert default_resume() == "My CV.html"
        set_default("Other.htm")
        assert default_resume() == "Other.htm" and resume_list() == ["My CV.html", "Other.htm"]
        for bad in (lambda: add_resume("cv.pdf", b"%PDF"), lambda: set_default("../../etc/passwd")):
            try:
                bad()
                raise AssertionError("should have refused")
            except ValueError:
                pass
    RESUMES, SETTINGS = keep
    global machine_config
    keep_cfg = machine_config
    with tempfile.TemporaryDirectory() as td:  # per-machine output folder
        machine_config = lambda: Path(td) / "cfg" / "machine.json"
        assert runs_dir() == DATA / "runs"
        out = Path(td) / "My Results"
        assert set_output_dir(str(out)) == out and out.is_dir() and runs_dir() == out and work_dir() == out / "_in-progress"
        assert runs_dir() == out, "kept until changed"
        try:
            set_output_dir("relative/folder")
            raise AssertionError("should have refused a relative path")
        except ValueError:
            pass
        assert runs_dir() == out and set_output_dir("") == DATA / "runs"
        on = {m["id"]: m["enabled"] for m in models()}  # model switches: defaults, saved choice, not-installed stays off
        assert on["grok"] is False or not shutil.which("grok")
        if shutil.which("codex"):
            assert on["codex"]
            set_model("codex", False)
            assert "codex" not in active_researchers() and runs_dir() == DATA / "runs", "other settings kept"
            set_model("codex", True)
            assert "codex" in active_researchers()
        for bad in (lambda: set_model("nope", True), lambda: set_model("definitely-not-a-cli", True)):
            try:
                bad()
                raise AssertionError("should have refused")
            except ValueError:
                pass
    machine_config = keep_cfg
    import ast  # the desktop app accepts Python 3.10+, so the engine must parse there
    ast.parse(Path(__file__).read_text(encoding="utf-8"), feature_version=(3, 10))
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="local web app")
    s.add_argument("--base", help="base resume HTML (otherwise the default saved resume)")
    s.add_argument("--port", type=int, default=PORT)
    r = sub.add_parser("run", help="one job posting")
    r.add_argument("--base", required=True)
    r.add_argument("--url", action="append", default=[])
    r.add_argument("--text-file")
    r.add_argument("--shot", action="append", default=[])
    r.add_argument("--quick", action="store_true", help="Claude alone researches and writes")
    b = sub.add_parser("batch", help="many job postings, all at once")
    b.add_argument("--base", required=True)
    b.add_argument("--jobs", help="text file, one posting per line (its URLs, space separated); # comments")
    b.add_argument("--job-dir", action="append", default=[], help="folder with urls.txt, job.txt and/or screenshots")
    b.add_argument("--quick", action="store_true", help="Claude alone researches and writes")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "serve":
        return serve(a.base, a.port)
    if a.cmd == "batch":
        return batch(a.base, a.jobs, a.job_dir, a.quick)
    work = new_work_dir(a.url)
    text = Path(a.text_file).read_text() if a.text_file else ""
    run(a.base, a.url, text, [Path(p) for p in a.shot], work, Log(work / "log.txt", echo=True), a.quick)


if __name__ == "__main__":
    main()
