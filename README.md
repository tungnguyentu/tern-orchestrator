# Tern Orchestrator

Coordinate a team from Claude Code or Codex. A dedicated Codex planner breaks the request into tasks. The coordinator assigns independent work in parallel and reviews the evidence before reporting the result.

```mermaid
flowchart LR
    User <--> Coordinator
    Coordinator <--> Planner[Codex planner]
    Coordinator <--> Queue[(SQLite queue)]
    Queue --> Workers[CLI, native or Tern workers]
    Workers --> Queue
    Queue --> Verifier
    Verifier --> Queue
    Queue --> Dashboard
```

## Install

Use a POSIX shell, Python 3 with SQLite and an authenticated Codex CLI for the default planner. Claude CLI is needed for Claude workers. Tern is optional for teams that use existing panes.

On macOS or Linux, run these commands from the directory where you keep projects. The links point to this checkout. Existing installations are left in place.

```sh
git clone https://github.com/tungnguyentu/tern-orchestrator.git
cd tern-orchestrator
for root in "${CODEX_HOME:-$HOME/.codex}" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"; do
  mkdir -p "$root/skills"
  dest="$root/skills/tern-orchestrator"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    echo "Already installed at $dest"
  else
    ln -s "$PWD" "$dest"
  fi
done
```

## Use

Open a new session in the target project. In Codex enter `$tern-orchestrator on`. In Claude Code enter `/tern-orchestrator on`. Then describe the goal, allowed workspace and any worker limits.

> Update the API docs and the UI guide in parallel. Use at most two Codex workers. Have a separate verifier check the links after both edits finish.

Use `status` to inspect progress and `off` to pause new assignments. Active workers can continue. Each run keeps its own private database outside the project. Save its path for recovery.

## Monitor a run

From this checkout, set `DB` to the run's database path and run the dashboard.

```sh
python3 scripts/dashboard.py --db "$DB" --watch 5
```

A stale task retains its claim. Check the worker's identity and workspace changes before retrying. Scope declarations guide scheduling and do not restrict filesystem access. Use trusted projects and review worker permissions. CLI workers can consume API credits or subscription usage.

See [SKILL.md](SKILL.md) for queue commands, worker permissions, Tern routing and recovery.

## Test

```sh
python3 -B -m unittest discover -s tests -v
```
