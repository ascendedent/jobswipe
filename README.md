# JobSwipe

Tailors a resume's wording to one job posting without touching its design.

1. **Scout** (the only web step): Claude Sonnet reads the posting (links, pasted text, screenshots),
   looks up the company only if the posting doesn't explain it (3 searches at most), and writes a
   dossier: the clean posting text, company context, and a success profile.
2. **Research** (in parallel, medium effort, no tools, no web): Claude Sonnet and Codex each get
   the dossier in their prompt and propose keywords and edits. One model call each.
3. **Agreement**: each one reviews the other's proposal and revises. Keywords both agree on
   become the targets.
4. **Write**: Claude Opus 5.5 settles the disagreements and writes the final wording.
5. **Checks**, done by the app, not the models:
   - Only text changes. Tags and CSS are untouched.
   - Locked text can't change: name, contact details, job titles, dates, links, and whole
     Certifications, Education and Awards sections.
   - An edit can't add a number its bullet didn't already have.
   - The page is re-rendered in Chrome. A block that wraps to more lines than the original goes back
     to Opus to shorten (2 tries), then reverts. The page count can't grow.
6. **Cover letter**: Opus writes a one-page letter from the dossier, the agreed keywords and the
   finished resume (the only source of facts about you), following `skills/cover`. It is rendered
   with the resume's name, contact line and font. Any number in it that isn't on the resume is listed
   in report.md. If the letter fails, the resume is still delivered.
7. **Output**, one folder per job:

   ```
   runs/
     index.md                                   one line per finished job
     Acme Inc/
       Head of Marketing (2026-12-12)/
         Jane Doe Resume - Acme Inc - Head of Marketing.pdf
         Jane Doe Cover Letter - Acme Inc - Head of Marketing.pdf
         report.md                              keywords hit, every change, new words to check, rejected edits,
                                                the cover letter's text and any number in it not on the resume
         work/                                  posting text, screenshots, model answers, HTML, original PDF, log
     _in-progress/                              running jobs, and failed ones (with their log)
   ```

## Desktop app

Downloads are on the repo's **Releases** page (built by GitHub Actions when a `v*` tag is pushed):

| | File | First open |
|---|---|---|
| Mac (Apple Silicon / Intel) | `JobSwipe-<v>-arm64.dmg` / `-x64.dmg` | unsigned: right-click the app → Open. If macOS still refuses: `xattr -dr com.apple.quarantine /Applications/JobSwipe.app` |
| Windows | `JobSwipe-Setup-<v>-x64.exe` (or the Portable exe) | unsigned: SmartScreen → More info → Run anyway |
| Fedora | `jobswipe-<v>.x86_64.rpm` (or the AppImage) | `sudo dnf install ./jobswipe-<v>.x86_64.rpm` |

Every platform also needs: **Python 3.10+** (Mac: Homebrew or python.org; Windows: python.org with
"Add python.exe to PATH"), **Google Chrome** (Edge works on Windows), and the **`claude`** and **`codex`**
CLIs installed and signed in. The app tells you if Python is missing.

Build locally with `npm install`, then `npm run dist:linux`, `dist:win` (works on Linux too),
`dist:mac` (needs a Mac), and `dist:ext` for the extension zip.

The app runs the engine on `127.0.0.1:8731` and shows the same interface in its own window. Closing
the window keeps it in the tray (so the Chrome extension can still reach it); quit from the tray menu.
It starts at login in the tray (toggle in the tray menu) and notifies you when a resume is ready.
`npm start` runs it from source.

Your data lives in `~/Documents/JobSwipe/` (`JOBSWIPE_DATA` overrides): `resumes/` (saved base
resumes), `settings.json` (which one is the default), and optionally `skills/research` and
`skills/writing` and `skills/cover` for your own skill files.

**Models:** the app lists the model CLIs it can drive (`claude`, `codex`, `grok`) and whether each is
installed on this computer; switch each researcher on or off under *Models*. The choice is saved per
computer like the output folder. Claude is always needed (it reads the posting, writes the final
wording and runs Quick); Grok is off by default because it is slow. With one researcher the review
round is skipped.

**Updates:** the desktop app checks for a new release when it starts and every 6 hours. When one is
out, a banner and the tray menu offer **Update now**, which downloads the installer for your kind of
install and runs it: Windows Setup installs and restarts, the AppImage replaces itself and restarts,
the rpm asks for your password and restarts, and on a Mac the new dmg opens for you to drag across.
*Check for updates* is at the bottom of the window and in the tray menu.

**Always-newest download links:** every release also carries the same files under fixed names, so
`https://github.com/ascendedent/jobswipe/releases/latest/download/<name>` always serves the newest:
`JobSwipe-windows-setup.exe`, `JobSwipe-windows-portable.exe`, `JobSwipe-mac-arm64.dmg`,
`JobSwipe-mac-intel.dmg`, `JobSwipe-linux.rpm`, `JobSwipe-linux.AppImage`, `JobSwipe-extension.zip`.

**Output folder:** finished resumes go to `~/Documents/JobSwipe/runs/` until you pick another folder
under *Output folder* in the app (**Choose…**, or type a path and **Save**; **Default** goes back).
The choice is per computer, stored outside Documents (Linux `~/.config/JobSwipe/machine.json`, Mac
`~/Library/Application Support/JobSwipe/`, Windows `%LOCALAPPDATA%\JobSwipe\`), so machines that
sync Documents can still each save somewhere different. It's kept until you change it.

## Chrome extension

Download `JobSwipe-Extension-<v>.zip` from Releases and unzip it somewhere permanent (or use this repo's
`extension/` folder), then `chrome://extensions` → Developer mode → **Load unpacked** → that folder.
On a job listing, click the toolbar icon (pick the resume, which also sets the default, then
**Tailor to this job** or **Quick**), or right-click the page → *Tailor my resume to this job*.
It sends the page's rendered text, so listings behind a login (LinkedIn and the like) work; select the
posting text first to send only that. The extension only talks to the app on 127.0.0.1:8731, and the
app refuses requests from any website other than its own page and the extension.

## Command line

```bash
python3 tailor.py serve                      # http://127.0.0.1:8731 (local only); add as many job cards as you like
python3 tailor.py serve --base ~/resume.html   # use this file instead of the saved default
python3 tailor.py run   --base resume.html --url https://… [--text-file job.txt] [--shot grab.png]
python3 tailor.py batch --base resume.html --jobs jobs.txt [--job-dir postings/aios] [--job-dir …]
python3 tailor.py selftest
```

**Quick mode** (the *Quick (Claude only)* button, or `--quick` on `run` and `batch`): one Claude Opus
call does the research and the rewrite. Same checks and output, a fraction of the time and usage.

## Skills

`skills/research/*.md` go into the scout's prompt; `skills/writing/*.md` go into every researcher's
and the writer's prompt; `skills/cover/*.md` go into the cover letter prompt. Files are read per job, so edits apply to the next run, and any `.md` you
add to any of them is picked up (including under your data folder's `skills/`). The two included skills are adapted from
[varunr89/resume-tailoring-skill](https://github.com/varunr89/resume-tailoring-skill) (MIT) and
ComposioHQ's tailored-resume-generator: success profile, evidence matching, reframing, ATS hygiene.
The cover letter skill is JobSwipe's own.

Bulk jobs all run at the same time. Each job starts its own fresh `claude` and `codex`
processes (no shared sessions or memory) and its own Chrome, so jobs never see each other's posting.
Ten jobs means up to twenty agents working at once, so watch your plans' usage limits. For `batch`,
`jobs.txt` has one posting per line (its links, space separated; `#` starts a comment), and a
`--job-dir` folder can hold `urls.txt`, `job.txt` and screenshots for postings behind a login.

The base resume must be **HTML**: it carries the exact design, so the app can change words without
moving anything. A PDF or Word file can't be rewritten that way. Add it once in the app and it is
saved in the resume library; the default one is used by the extension.

Needs: Python 3.11+, Chrome or Chromium, `pdfinfo` (poppler), and the `claude` and `codex`
CLIs signed in. Grok is supported but off: it thought for 3-7 minutes per call
through the Cursor login whatever the effort setting; uncomment it in `RESEARCHERS` to try again. Models and effort levels are at the top of `tailor.py` (`RESEARCHERS`, `SCOUT`, `WRITER`, `QUICK`).

Always read `report.md` before sending: the guards stop invented numbers and protect facts, but only you
can confirm every new word is true.

## License

JobSwipe is free software under the [GNU General Public License v3.0](LICENSE): you may use, study,
change and share it, and anything you distribute that's based on it must be released under the same
license. Copyright © 2026 Ascended Entertainment. Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
