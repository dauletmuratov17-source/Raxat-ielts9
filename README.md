# IELTS Writing website

This is your own website for IELTS Writing homework. It has two sides:

- **Teacher (you):** you create groups, post the 12 homework tasks (question, chart image, article, target words), see every submission, change any AI band, and follow progress for each student and each group.
- **Students:** they sign up with your group code, see their homework, submit their writing, get feedback within about a minute, and follow their own progress chart.

The AI (Claude) marks each piece with the same template as your old markbook. It gives a band and a comment for the four criteria, grammar and vocabulary corrections tagged by error type, word upgrades, an article-use score out of 10, a CEFR level, and next steps. Rewrites are marked again, and the register shows how much the band changed.

It is built with **Python + Django**. On your computer it uses a simple file database (SQLite). On the internet it uses PostgreSQL.

---

## Part 1: Run it on your computer (about 15 minutes, once)

### 1. Install the tools

1. **Python 3.12 or newer**: download it from https://www.python.org/downloads/. On Windows, tick **"Add python.exe to PATH"** on the first installer screen.
2. **VS Code**: https://code.visualstudio.com/. When it opens, go to the Extensions panel (the four-squares icon on the left), search for **Python** and install the one by Microsoft.

### 2. Open the project

1. Copy the `ielts-site` folder somewhere easy, for example `Documents/ielts-site`.
2. In VS Code: **File → Open Folder…** and choose `ielts-site`.
3. Open a terminal inside VS Code: **Terminal → New Terminal**. All the commands below are typed there, one at a time, pressing Enter after each one.

### 3. Set up Python for this project (only the first time)

Windows:
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Mac:
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

You will see `(.venv)` at the start of the terminal line. That means it's working. Every time you open a new terminal later, run only the second line again (`activate`).

### 4. Add your AI key

1. Make a copy of the file `.env.example` and name the copy `.env`.
2. Get an API key: sign in at https://platform.claude.com, add a little credit under Billing, then go to **Settings → API keys → Create key**.
3. Paste it into `.env` after `ANTHROPIC_API_KEY=` and save.

Without a key the site still works, but essays wait for you to mark them by hand.

### 5. Create the database and your teacher account

```
python manage.py migrate
python manage.py make_teacher rakhat
python manage.py create_12_tasks
```

`make_teacher` asks you for a password (the letters don't appear while you type, which is normal). `create_12_tasks` makes the 12 empty homework slots (T1·1 to T1·6 and T2·1 to T2·6), hidden until you fill them in.

### 6. Start the website

```
python manage.py runserver
```

Open http://127.0.0.1:8000 in your browser and log in. Press `Ctrl + C` in the terminal to stop it.

### 7. Try it out

1. **Overview → Create a group** (for example "Evening B2"). You get a 6-letter join code and a sign-up link.
2. **Homework →** open a task, fill in the question, article and target words, add a chart image for Task 1, tick the group, tick **Is published**, and save.
3. Open the sign-up link in a private/incognito window, create a test student, and submit an essay. The feedback appears within about a minute.
4. Back in your teacher window, open the submission. Under **Your marks** you can change any band and add a comment. The student sees your bands instead of the AI's.

The **Admin** link (http://127.0.0.1:8000/admin/) is a back office where you can edit or delete anything directly, such as resetting a student's password.

### Run the tests (optional)

```
python manage.py test
```

---

## Part 2: Put it on the internet

I recommend **Render** (https://render.com). It runs the site and the database, and gives you a free HTTPS address like `ielts-writing.onrender.com`. The project already contains the Render setup (`render.yaml` and `build.sh`).

**Cost, checked in December 2026:** web server $7/month + database $6/month + 1 GB for uploaded chart images $0.25/month, so about **$13/month**. On top of that you pay Anthropic a few cents per marked essay, plus about $10 to $15 a year for your domain.

### 1. Put the code on GitHub

Render takes the code from GitHub.

1. Create a free account at https://github.com.
2. In VS Code, click the **Source Control** icon on the left (it looks like a branch), then **Publish to GitHub**, and choose a **private** repository.
   (The `.gitignore` file already makes sure your `.env` file with the secret key is **not** uploaded.)

### 2. Create the site on Render

1. Sign up at https://render.com with your GitHub account.
2. Click **New → Blueprint**, pick your repository, and click **Apply**. Render reads `render.yaml` and creates both the website and the database.
3. It asks for **ANTHROPIC_API_KEY**: paste your key.
4. Wait for the first deploy to finish (5 to 10 minutes). Your site is now live at the `.onrender.com` address shown at the top.

### 3. Create your teacher account on the live site

In Render, open the **ielts-writing** service → **Shell** tab, and run:
```
python manage.py make_teacher rakhat
python manage.py create_12_tasks
```

### 4. Connect your own domain

1. Buy a domain from Namecheap, Cloudflare, GoDaddy or Porkbun, for example `rakhat-ielts.com`.
2. In Render: **ielts-writing → Settings → Custom Domains → Add**, and type your domain (add both `rakhat-ielts.com` and `www.rakhat-ielts.com`).
3. Render shows you one or two DNS records (usually a `CNAME` for `www` and an `A` record or `ALIAS` for the main domain). In your domain seller's website, open **DNS settings** and add exactly those records.
4. In Render: **Environment** → edit `ALLOWED_HOSTS` and set it to
   `rakhat-ielts.com,www.rakhat-ielts.com`
   then save (the site restarts by itself).
5. Wait from 10 minutes to a few hours. Render adds the HTTPS certificate automatically.

Then send your students the sign-up link from your group page. It uses your domain automatically.

### Updating the site later

Change the code in VS Code, then **Source Control → Commit → Sync**. Render deploys the new version automatically within a few minutes. Your data stays in the database.

### Alternative: Railway

Railway (https://railway.app) also works and can be a bit cheaper for a small class. Create a project from your GitHub repo, add a **PostgreSQL** database, and set the variables `DEBUG=False`, `SECRET_KEY` (any long random text), `ALLOWED_HOSTS` (your Railway address and your domain), `DATABASE_URL` (Railway fills it in from the database), and `ANTHROPIC_API_KEY`. The `Procfile` in this folder tells Railway how to start the site. If you add chart images there, attach a volume and set `MEDIA_ROOT` to its path.

---

## Listening and reading homework

Open a lesson and choose **+ Add listening** or **+ Add reading** (or change the type of an empty slot). Add an MP3 or M4A recording (listening only) and write the questions, answers and script in the box; the form shows an example. The site marks the answers at once. Students see the script after they send their answers, and the first try counts for progress. A listening task shows "Coming soon" until it has both questions and a recording.

Recordings are kept in `private_media` (or the folder in `PRIVATE_MEDIA_ROOT`), which updates never touch. Only signed-in students who have the homework can play them.

## Settings you can change

These are environment variables, in `.env` on your computer or under **Environment** on Render.

| Setting | What it does | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | Your Claude key, for instant marking | (empty, so no AI marking) |
| `CLAUDE_MODEL` | Which Claude model marks essays | `claude-opus-5-5` |
| `CLAUDE_EFFORT` | `low`, `medium` or `high`. Higher is more careful but slower and a little dearer | `medium` |
| `TIME_ZONE` | Time zone used for dates on the site | `Asia/Almaty` |
| `ALLOWED_HOSTS` | Your domain names, separated by commas | `localhost,127.0.0.1` |
| `DEBUG` | Must be `False` on the live site | `True` |

To change **how** essays are marked, edit the `RUBRIC` text in `core/ai.py`. It's plain English.

## Where things are in the code

| File | What's inside |
|---|---|
| `core/models.py` | The data: users (teacher/student), groups, tasks, submissions and bands |
| `core/ai.py` | The marking instructions and the call to Claude |
| `core/views.py` | What each page does |
| `core/templates/core/` | The page layouts (HTML): `teacher/` and `student/` |
| `core/static/core/site.css` | The look (same colours and fonts as your old markbook) |
| `ieltssite/settings.py` | Site settings |

## Good to know

- **Students and passwords:** if a student forgets their password, open **Admin → Users**, pick the student, and use the "this form" link under Password to set a new one.
- **If the AI fails** (no key, no credit, or a network problem), the essay is kept and marked **Needs you** on your Overview. Open it to mark it yourself or press **Ask the AI to mark again**.
- **Privacy:** essays are sent to Anthropic only to be marked. Tell your students that their writing is checked by an AI and then by you.
