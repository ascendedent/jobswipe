# JobSwipe: Chrome Web Store listing

Everything to paste into the Developer Dashboard, in the order the dashboard asks for it.
Images are in this folder. Upload whatever package version is newest when you submit. The detailed description field renders
plain text, so it uses `•` bullets and blank lines, not Markdown.

## 0. Package

Upload `JobSwipe-extension.zip` from the latest GitHub release
(https://github.com/ascendedent/jobswipe/releases/latest/download/JobSwipe-extension.zip), or build it from the repo root:

    npm run dist:ext        # writes dist/JobSwipe-Extension-<version>.zip, manifest.json at the zip root

## 1. Store listing tab

**Name** (from manifest): JobSwipe

**Summary** (from manifest, 105 of 132 characters):
Send the job listing you're looking at to the JobSwipe desktop app, tailored against your default resume.

**Category:** Productivity (Workflow & Planning)

**Language:** English

**Description:**

    Tailor your resume to the job you're looking at, without touching its design.

    JobSwipe is a companion to the free JobSwipe desktop app (Mac, Windows, Linux). On a job listing, click the toolbar button or right-click the page, and the app rewrites your resume's wording for that job. Only the words change: the layout, fonts, sections, titles, dates and page count stay exactly as they are, and you get a PDF, with a matching cover letter.

    Get the desktop app: https://ascendedent.com/jobswipe/
    JobSwipe is open source (GPL-3.0). Read the code before you install: https://github.com/ascendedent/jobswipe

    ONE CLICK FROM THE LISTING
    • Reads the job page you're on, including listings behind a login such as LinkedIn.
    • Job boards that show the posting in a frame (Greenhouse, Lever, Ashby) work too.
    • Select the posting text first to send only that.
    • Pick which saved resume to use. Your choice becomes the default, also for the right-click menu.
    • Tailor to this job (about 4 to 5 minutes) or Quick (faster, Claude only).
    • Recent jobs from Chrome are listed in the popup, with Open PDF and Show folder when they're done.

    HOW THE APP TAILORS
    • A scout reads the posting and looks up the company.
    • Claude and Codex each propose keywords and edits, then review each other. Claude Opus writes the final wording. Quick mode uses Claude alone.
    • Uses the posting's exact phrases where they're true, places them where screeners and recruiters look first, and backs each one with evidence already in your resume. Built for ATS and AI screeners.

    A COVER LETTER WITH EVERY RESUME
    • Claude writes a matching cover letter from the posting and your tailored resume, using only experience that's on your resume.
    • It uses your resume's name, contact details and font, and is saved as a PDF beside the resume.
    • Any number in it that isn't on your resume is listed in the report for you to check.

    TRUTH AND LAYOUT GUARDS
    • Numbers can't be invented.
    • Your name, contact details, job titles, dates, links and your Certifications, Education and Awards sections are locked.
    • Every edit is re-rendered. A line that would wrap longer is shortened or put back, and the page count can't grow.
    • Every change and every new word is listed in a report for you to check.

    MANY JOBS AT ONCE
    • Each job gets its own fresh agents and lands in a Company / Role (date) folder with a named PDF, in the output folder you choose.

    WHAT YOU NEED
    • The JobSwipe desktop app, running (it lives in your tray).
    • Claude Code and Codex installed and signed in. JobSwipe uses your own plans: no API keys, no JobSwipe account.
    • Python 3.10 or later, and your resume as an HTML file.

    PRIVATE BY DESIGN
    • The extension talks only to the JobSwipe app on your own computer (127.0.0.1). It has no access to any other site.
    • It reads a page only when you click it. No analytics, no tracking, nothing stored, nothing sent to us.
    • The app sends the posting and your resume to Anthropic and OpenAI through your own signed-in Claude Code and Codex, to do the rewriting. Grok is optional and off by default: if you turn it on in the app, they also go to xAI through your own Grok login, or through Cursor if that is how you signed in to Grok.

    Source code: https://github.com/ascendedent/jobswipe
    Privacy policy: https://ascendedent.com/jobswipe/privacy
    Questions or problems: info@ascendedent.com

**Store icon (128x128):** `icon-128.png`

**Screenshots (1280x800, upload in this order):**
1. `screenshot-1-app-and-extension.png`: the app window with the extension popup over it
2. `screenshot-2-popup.png`: the popup, resume picker, Tailor to this job / Quick, recent jobs
3. `screenshot-3-runs-and-report.png`: a job card and the Runs list (one working, one done with PDF and report)

All three are the real app and popup UI with a sample "Jane Doe" resume and sample jobs.

**Small promo tile (440x280):** `promo-440x280.png`

**Marquee promo tile (1400x560, optional):** `marquee-1400x560.png`

**Global promo video:** leave empty

**Official URL:** leave as None (needs Search Console verification of ascendedent.com, optional)

**Homepage URL:** https://ascendedent.com/jobswipe/

**Support URL:** https://ascendedent.com/contact

**Mature content:** No

## 2. Privacy practices tab

**Single purpose:**

    JobSwipe sends the job listing the user is viewing to the JobSwipe desktop app on the user's own computer, so the app can tailor the user's resume to that job.

**activeTab justification:**

    When the user clicks the toolbar button and presses "Tailor to this job" or "Quick", or chooses a JobSwipe item from the right-click menu, JobSwipe needs temporary access to that one tab to read the job listing's text, address and title. activeTab limits this to the tab the user invoked the extension on, so no access to other sites is requested.

**scripting justification:**

    On that same user action, JobSwipe uses chrome.scripting.executeScript to run one read-only function in the active tab and its frames. It returns the page's visible text (up to 120,000 characters), its address and title, and any text the user selected. Frames are included because job boards such as Greenhouse, Lever and Ashby show the posting inside a frame. Nothing on the page is changed.

**contextMenus justification:**

    Adds two items to the page right-click menu, "Tailor my resume to this job" and "Quick tailor (Claude only)", so the user can send a listing without opening the popup.

**notifications justification:**

    After a right-click, shows one system notification saying the job started ("Tailoring started") or why it could not ("Couldn't start", for example when the desktop app is not running), because the right-click menu has no other way to report back.

**Host permission justification** (`http://127.0.0.1:8731/*`):

    The only host JobSwipe can reach is the JobSwipe desktop app running on the user's own computer, at 127.0.0.1 port 8731. The extension sends it the job listing to tailor against, asks it for the names of the user's saved resumes and the status of recent jobs, and sets the default resume. This address never leaves the user's machine. The extension contacts no remote server.

**Are you using remote code?** No, I am not using remote code.

**Data usage, "What user data do you plan to collect":**
Recommended, to match what a reviewer sees in the code (the same choice made for VidSwipe):
- **Website content**: check. The listing text is read from the page.
- **Web history**: check. The listing's address is sent with it.
- Everything else: leave unchecked. The extension never reads the resume itself, only its file name.

Reason: the extension sends both only to the local app, but the app then passes the posting to Anthropic and OpenAI through the user's own Claude Code and Codex to do the rewriting, and also to xAI (or through Cursor, if that is how the user signed in to Grok) if the user turns on Grok in the app (off by default). Declaring it is the honest reading and avoids a mismatch with the privacy policy.

**Certifications:** check all three.
- I do not sell or transfer user data to third parties, outside of the approved use cases
- I do not use or transfer user data for purposes that are unrelated to my item's single purpose
- I do not use or transfer user data to determine creditworthiness or for lending purposes

**Privacy policy URL:** https://ascendedent.com/jobswipe/privacy
(must be live before you submit: run `deploy/push-jobswipe.sh` in the Ascended site folder)

## 3. Distribution tab

- Payments: Free of charge
- Visibility: Public
- Regions: All regions

## 4. Test instructions tab

The extension needs the desktop app, and the app needs Claude Code and Codex sign-ins, so give the
reviewer a clear path:

    JobSwipe is a companion to the JobSwipe desktop app, which it reaches at http://127.0.0.1:8731 on the same computer. The app is a free download at https://ascendedent.com/jobswipe/ (Mac, Windows, Linux).

    Without the app running, the popup shows "App not running: open JobSwipe" and the right-click items show a "Couldn't start" notification. That is the expected behaviour.

    With the app running and a resume added (any HTML resume), open a job listing such as a Greenhouse or Lever posting, click the JobSwipe toolbar icon and press "Tailor to this job" or "Quick". The popup shows the job under "Recent from Chrome", and the app shows it under Runs. Producing the tailored PDF needs the reviewer's own Claude Code (and, for the full mode, Codex) sign-in, because the app runs those tools on the user's own subscription.

## 5. Live

https://chromewebstore.google.com/detail/jobswipe/aikjpcenmoljgaekkgnbnhofekagjhgo
