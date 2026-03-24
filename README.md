# 🛡 GitGuard – Intelligent Git Hooks Library & Workflow Enforcer

GitGuard is a full-stack DevOps platform that enforces code quality, security,
and commit standards at every stage of the Git workflow using smart hooks,
a Flask API backend, SQLite analytics, and a real-time dashboard.

---

## Project Structure

```
gitguard-hooks-platform/
├── hooks/
│   ├── pre-commit          # Runs file size + secret scan
│   ├── commit-msg          # Enforces Conventional Commits format
│   └── pre-push            # Runs pytest before every push
├── hook_scripts/
│   ├── file_size_checker.py
│   ├── secret_scanner.py
│   ├── commit_validator.py
│   └── test_runner.py
├── backend/
│   ├── app.py              # Flask app factory
│   ├── routes.py           # API endpoints
│   ├── models.py           # SQLite CRUD layer
│   └── analytics.py        # Stats & chart data engine
├── api_client/
│   └── send_results.py     # Posts hook results to backend
├── dashboard/
│   ├── index.html          # Analytics dashboard UI
│   ├── dashboard.js        # Chart.js + data fetching
│   └── styles.css          # Dark theme styles
├── database/
│   └── results.db          # SQLite database
├── docker/
│   ├── Dockerfile          # Multi-stage production image
│   ├── docker-compose.yml  # Full stack orchestration
│   └── nginx.conf          # Static dashboard serving
├── pipelines/
│   └── github-actions.yml  # CI/CD pipeline
├── tests/
│   └── test_hook_scripts.py
├── install_hooks.sh        # One-command hook installer
├── requirements.txt
└── README.md
```

---

## Quick Start

### 1. Clone & Install

```bash
git clone https://github.com/youruser/gitguard-hooks-platform.git
cd gitguard-hooks-platform
pip install -r requirements.txt
```

### 2. Install Git Hooks

```bash
chmod +x install_hooks.sh
./install_hooks.sh
```

### 3. Start the Backend

```bash
cd backend
python app.py
# API running at http://localhost:5000
```

### 4. Open the Dashboard

```bash
cd dashboard
python -m http.server 8080
# Open http://localhost:8080
```

### 5. Run with Docker

```bash
docker compose -f docker/docker-compose.yml up --build
# API:       http://localhost:5000
# Dashboard: http://localhost:8080
```

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/hook-result` | Store a hook result |
| GET | `/api/results` | All results (paginated) |
| GET | `/api/results/<id>` | Single result by ID |
| GET | `/api/stats` | Summary stats |
| GET | `/api/analytics` | Full chart data |
| GET | `/api/health` | Health check |

---

## Commit Message Format

GitGuard enforces [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<scope>): <subject>
```

**Allowed types:** `feat` `fix` `docs` `style` `refactor` `test` `chore` `perf` `ci` `build` `revert`

**Examples:**
```
feat(auth): add google oauth login support
fix(api): handle null response from payment service
docs: update README with docker setup instructions
refactor(db): simplify connection pool logic
```

---

## Running Tests

```bash
pytest tests/ -v
pytest tests/ -v --cov=hook_scripts --cov-report=term-missing
```

---

## CI/CD

Copy the pipeline to GitHub Actions:

```bash
mkdir -p .github/workflows
cp pipelines/github-actions.yml .github/workflows/ci.yml
git add .github/workflows/ci.yml
git commit -m "ci: add gitguard github actions pipeline"
git push
```

**Pipeline jobs:**
1. 🔍 Lint & format (flake8 + black)
2. 🧪 Tests on Python 3.11 & 3.12
3. 📝 Commit message validation (PRs)
4. 🔐 Secret scanning
5. 🐳 Docker build & health verify (main/develop)
6. 📋 Summary report

---

## Uninstall Hooks

```bash
./install_hooks.sh --uninstall
```
