# Resume Builder

A local app that tailors your resume to a job listing with Claude, asks
clarifying questions where your profile has gaps, and saves a PDF to a
folder you choose. Runs on your PC in your browser; nothing is hosted.

## Setup (once)

1. **Python 3.10+**: install from https://www.python.org/downloads/ and tick
   **"Add python.exe to PATH"**. (The default installer includes tkinter,
   which the folder picker uses.)
2. **API key**: create one at https://console.anthropic.com (Settings ->
   API keys) and add a little credit. This is billed separately from a
   Claude.ai subscription.
3. Unzip this folder somewhere permanent, e.g. `C:\Users\<you>\Apps\resume-builder`.
4. Double-click **start.bat**. The first run creates a private Python
   environment and installs three packages (~1 minute). Your browser then
   opens http://127.0.0.1:8765.
5. In **Settings**, paste the API key, choose the output folder, and save.

To run it later, double-click `start.bat` again. Close the console window to stop it.
A desktop shortcut to `start.bat` works fine.

## Using it

1. **Profile**: your current resume is already loaded as the master profile.
   Grow it into a superset: add bullets and facts you'd use for some jobs but
   not others. Tailoring picks from and rephrases this; it never adds to it.
2. **New resume**: paste the listing (most reliable) or attach a PDF, DOCX,
   or screenshot. Claude rates your fit against each requirement and asks only
   the questions that would change the resume.
3. Answer what you can. Qualification answers become **confirmed facts** in
   your profile (if the box is ticked), so you are not asked again.
4. **Review**: edit any line, set priorities (P4/P5 lines are cut first if you
   go over the page limit), expand "based on" to see which profile lines each
   bullet came from, or ask Claude for changes in plain English. Undo is kept
   per job.
5. **Save PDF** writes to your output folder. Everything about each job is also
   kept under **History** so you can reopen and adjust it later.

## How it keeps the resume honest

- Job titles, companies, dates, degrees and certifications are copied from
  your profile by code. The model only chooses which to include.
- Every generated line must cite profile ids (`E1.3`, `F2`...). Lines with no
  valid citation are flagged in red, and Save asks before including them.
- The prompt forbids new tools, metrics, or inflated scope. Still read the result
  before sending it; you are the final check.

## Appearance

The layout follows your current resume. Fonts, in order of preference:

1. Any font set you drop into a `fonts` folder next to `app.py`, as four
   static files named `<Name>-Regular.ttf`, `-Bold.ttf`, `-Italic.ttf` and
   `-BoldItalic.ttf`. Your current resume appears to use **Merriweather**:
   download it from Google Fonts, open the `static` folder in the zip, and copy
   one size's four files (e.g. `Merriweather_24pt-Regular.ttf` etc.) into `fonts`.
2. **Georgia**, which ships with Windows (the default).

Font size, the smallest size auto-fit may shrink to, page target, and the file
name pattern are in Settings.

## Files

| Path | What |
|---|---|
| `data/profile.json` | Master profile (previous version kept in `profile.backup.json`) |
| `data/settings.json` | Settings, **including your API key in plain text**; don't share this folder |
| `data/history/<id>/` | Each job: listing, analysis, answers, versions, last preview PDF |
| `seed/profile.json` | Your resume as first transcribed; used only if `data/profile.json` is missing |

Prefer not to store the key in a file? Leave it blank in Settings and set a
Windows user environment variable `ANTHROPIC_API_KEY` instead.

## Cost and privacy

Each resume is 2-3 API calls (analysis, tailoring, plus any revisions). Model
choice is in Settings: Opus writes best; Sonnet is faster and cheaper. See
current pricing at https://www.anthropic.com/pricing. Your profile and the
listing are sent to Anthropic's API when you analyze, tailor or revise; nothing
else leaves your PC.

## Troubleshooting

- **"Python 3.10 or newer is required"**: reinstall Python with "Add to PATH" ticked.
- **Claude API error 401**: wrong or revoked key. **404 model**: check the model id in Settings.
- **Port in use**: the app tries 8765-8774 automatically; the console shows the address.
- **Browse button does nothing**: the dialog may open behind the browser; check the taskbar.
