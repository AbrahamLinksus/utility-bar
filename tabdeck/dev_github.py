"""GitHub data for the Dev tab.

Uses the GitHub CLI (`gh`) that is already signed in on this PC, so TabDeck
never stores a token. Data is refreshed in the background about once a minute.
"""
import json
import re
import subprocess
import threading
import time
from pathlib import Path

NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: don't flash a console for each gh call
REFRESH_SECONDS = 60
NAME_RE = re.compile(r"^[\w.-]+/[\w.-]+$")

_cache = {"data": None, "updated_at": None, "error": None, "loading": False}
_lock = threading.Lock()
_login = None
_clones = {"key": None, "paths": {}}
_get_cfg = lambda: {}


def _gh(args, timeout=25):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8",
                       timeout=timeout, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "gh failed").strip().splitlines()[-1])
    return r.stdout


def _graphql(query, **variables):
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        args += ["-f", f"{k}={v}"]
    out = json.loads(_gh(args))
    if out.get("errors") and not out.get("data"):
        raise RuntimeError(out["errors"][0].get("message", "GitHub error"))
    return out["data"]


PR_FIELDS = """number title url isDraft createdAt updatedAt mergeable reviewDecision
  repository { nameWithOwner }
  author { login }
  commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }"""

REPO_FIELDS = """fragment RepoF on Repository {
  nameWithOwner url isPrivate pushedAt
  pullRequests(states: OPEN) { totalCount }
  issues(states: OPEN) { totalCount }
  defaultBranchRef { name target { ... on Commit { messageHeadline committedDate } } }
}"""


def _pr(n):
    if not n:
        return None
    nodes = ((n.get("commits") or {}).get("nodes")) or []
    rollup = nodes[0]["commit"].get("statusCheckRollup") if nodes else None
    state = (rollup or {}).get("state")
    ci = {"SUCCESS": "passing", "FAILURE": "failing", "ERROR": "failing",
          "PENDING": "running", "EXPECTED": "running"}.get(state, "none")
    return {"number": n["number"], "title": n["title"], "url": n["url"],
            "repo": n["repository"]["nameWithOwner"], "author": (n.get("author") or {}).get("login"),
            "draft": n["isDraft"], "updated_at": n["updatedAt"], "created_at": n["createdAt"],
            "ci": ci, "review": n.get("reviewDecision"), "conflict": n.get("mergeable") == "CONFLICTING"}


def _repo(r):
    target = ((r.get("defaultBranchRef") or {}).get("target")) or {}
    name = r["nameWithOwner"]
    return {"name": name, "url": r["url"], "private": r["isPrivate"],
            "open_prs": r["pullRequests"]["totalCount"], "open_issues": r["issues"]["totalCount"],
            "last_commit": target.get("messageHeadline"), "last_commit_at": target.get("committedDate"),
            "local": bool(local_path(name))}


# ------------------------------------------------------------ local clones

def _clone_dirs():
    """Folders under the home folder (2 levels deep) that hold a git repo."""
    home = Path.home()
    skip = {"appdata", "anaconda3", "miniconda3", "node_modules", "onedrive", "music", "videos", "pictures"}
    found = []

    def kids(p):
        try:
            return [c for c in p.iterdir() if c.is_dir() and not c.name.startswith(".") and c.name.lower() not in skip]
        except OSError:
            return []

    for d in kids(home):
        if (d / ".git").is_dir():
            found.append(d)
            continue
        for d2 in kids(d)[:200]:
            if (d2 / ".git").is_dir():
                found.append(d2)
    return found


def _scan_clones():
    remote_re = re.compile(r"github\.com[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?\s*$", re.M | re.I)
    paths = {}
    for d in _clone_dirs():
        try:
            text = (d / ".git" / "config").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in remote_re.finditer(text):
            paths.setdefault(m.group(1).lower(), str(d))
    return paths


def local_path(repo):
    """Where this repo is cloned on the PC: config override first, then a scan of the home folder."""
    overrides = {k.lower(): v for k, v in (_get_cfg().get("repo_paths") or {}).items()}
    if repo.lower() in overrides:
        return overrides[repo.lower()]
    if _clones["key"] is None or time.time() - _clones["key"] > 600:
        _clones["paths"] = _scan_clones()
        _clones["key"] = time.time()
    return _clones["paths"].get(repo.lower())


# ------------------------------------------------------------ refresh

def refresh():
    global _login
    with _lock:
        if _cache["loading"]:
            return
        _cache["loading"] = True
    try:
        if not _login:
            _login = _gh(["api", "user", "--jq", ".login"]).strip()
        pinned = [r for r in (_get_cfg().get("repos") or []) if NAME_RE.match(r)]
        if pinned:
            repo_q = "\n".join(
                f'r{i}: repository(owner: "{r.split("/")[0]}", name: "{r.split("/")[1]}") {{ ...RepoF }}'
                for i, r in enumerate(pinned[:6]))
        else:
            repo_q = ("recent: viewer { repositories(first: 4, orderBy: {field: PUSHED_AT, direction: DESC}, "
                      "ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]) { nodes { ...RepoF } } }")
        query = f"""query($reviewQ: String!) {{
          viewer {{ pullRequests(first: 25, states: OPEN, orderBy: {{field: UPDATED_AT, direction: DESC}}) {{
            totalCount nodes {{ {PR_FIELDS} }} }} }}
          reviews: search(query: $reviewQ, type: ISSUE, first: 25) {{
            issueCount nodes {{ ... on PullRequest {{ {PR_FIELDS} }} }} }}
          {repo_q}
        }}
        {REPO_FIELDS}"""
        d = _graphql(query, reviewQ=f"is:pr is:open archived:false review-requested:{_login}")
        if pinned:
            repos = [d[f"r{i}"] for i in range(len(pinned[:6])) if d.get(f"r{i}")]
        else:
            repos = d["recent"]["repositories"]["nodes"]
        data = {
            "login": _login,
            "prs": [p for p in map(_pr, d["viewer"]["pullRequests"]["nodes"]) if p],
            "pr_total": d["viewer"]["pullRequests"]["totalCount"],
            "reviews": [p for p in map(_pr, d["reviews"]["nodes"]) if p],
            "review_total": d["reviews"]["issueCount"],
            "repos": [_repo(r) for r in repos],
        }
        with _lock:
            _cache.update(data=data, updated_at=time.time(), error=None)
    except FileNotFoundError:
        with _lock:
            _cache["error"] = "GitHub CLI (gh) isn't installed on this PC."
    except Exception as e:
        with _lock:
            _cache["error"] = f"Couldn't load GitHub data: {e}"
    finally:
        with _lock:
            _cache["loading"] = False


def snapshot():
    with _lock:
        return {"data": _cache["data"], "error": _cache["error"], "loading": _cache["loading"],
                "updated_at": int(_cache["updated_at"] * 1000) if _cache["updated_at"] else None}


def start(get_cfg):
    """Begin background refreshes. get_cfg returns the "dev" section of config.json."""
    global _get_cfg
    _get_cfg = get_cfg

    def loop():
        while True:
            refresh()
            time.sleep(REFRESH_SECONDS)

    threading.Thread(target=loop, daemon=True, name="github-refresh").start()


def refresh_soon():
    threading.Thread(target=refresh, daemon=True).start()
