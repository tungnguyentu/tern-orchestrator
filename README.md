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

Install the plugin in each host you use. Both hosts load the same skill from `skills/tern-orchestrator`.

### Claude Code plugin

```sh
claude plugin marketplace add tungnguyentu/tern-orchestrator
claude plugin install tern-orchestrator@tern-orchestrator
```

Inside a session, `/plugin marketplace add tungnguyentu/tern-orchestrator` and `/plugin install tern-orchestrator@tern-orchestrator` do the same.

### Codex plugin

```sh
codex plugin marketplace add tungnguyentu/tern-orchestrator
codex plugin add tern-orchestrator@tern-orchestrator
```

To install from a local checkout in either host, pass the path of the checkout to `marketplace add` in place of `tungnguyentu/tern-orchestrator`. Start a new session after you install.

### Standalone skill

Use this when you do not want the plugin. Install either the plugin or the standalone skill in a host, not both. On macOS or Linux, run these commands from the directory where you keep projects. They copy the skill into each host. Existing installations are left in place.

```sh
git clone https://github.com/tungnguyentu/tern-orchestrator.git
cd tern-orchestrator
for root in "${CODEX_HOME:-$HOME/.codex}" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"; do
  mkdir -p "$root/skills"
  dest="$root/skills/tern-orchestrator"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    echo "Already installed at $dest"
  else
    cp -R "$PWD/skills/tern-orchestrator" "$dest"
  fi
done
```

To update a standalone copy, pull the checkout, remove the installed folder and run the loop again. An installation that links to the root of an older checkout stops working after you pull, because the skill moved to `skills/tern-orchestrator`. Remove that link and run the loop again.

## Use

Open a new session in the target project and turn the mode on. The command depends on how you installed.

| Host | Plugin | Standalone skill |
| --- | --- | --- |
| Claude Code | `/tern-orchestrator:tern-orchestrator on` | `/tern-orchestrator on` |
| Codex | `$tern-orchestrator:tern-orchestrator on` | `$tern-orchestrator on` |

In Codex you can also type `$` or run `/skills` and pick the skill from the list. Then describe the goal, allowed workspace and any worker limits.

> Update the API docs and the UI guide in parallel. Use at most two Codex workers. Have a separate verifier check the links after both edits finish.

In Tern, `on` opens a dashboard to the right of the coordinator and refreshes it every five seconds, even before the first task. Repeat `on` in the same pane and directory to restore a closed dashboard. Outside Tern, use the manual dashboard below.

Use `status` to inspect progress and `off` to pause new assignments and close the managed dashboard. Active workers can continue. Each run keeps its own private database outside the project. Save its path for recovery.

### Planner and worker selection

In Tern, `on` reserves one idle Codex pane from the same session and workspace for planning. Ready Claude Code (including `cct`) and OpenCode panes join as workers. The coordinator is excluded. The planner receives instructions to only plan. Its pane retains its existing permissions. If no Codex pane is available and none is reserved, the planner can use a separate read-only Codex CLI process. A busy reserved planner holds the request.

### OpenCode workers

OpenCode panes can join a run when they are running in the same workspace as the board. Start the orchestrator with a task, then run its bounded Tern scheduler with `--dispatch --watch 5` to register ready panes and route work while that task is active. For a read-only view of eligible panes, use the dashboard with `--discover`:

```sh
python3 skills/tern-orchestrator/scripts/auto.py --db "$DB" --dispatch --watch 5
python3 skills/tern-orchestrator/scripts/dashboard.py --db "$DB" --discover
```

The scheduler needs the coordinator's Tern pane identity (`TERN_PANE` or `--self ID`) and should run only for the active task; it is not a background watcher. Discovery requires a recognized OpenCode foreground process, exact workspace match and a visible ready composer. Permission prompts, drafts and other unclear screens are not registered. Registration grants the pane a worker role; review task scope and worker output as usual.

## Monitor a run

From this checkout, set `DB` to the run's database path and run the dashboard.

```sh
python3 skills/tern-orchestrator/scripts/dashboard.py --db "$DB" --watch 5
```

A stale task retains its claim. Check the worker's identity and workspace changes before retrying. Scope declarations guide scheduling and do not restrict filesystem access. Use trusted projects and review worker permissions. CLI workers can consume API credits or subscription usage.

See [SKILL.md](skills/tern-orchestrator/SKILL.md) for queue commands, worker permissions, Tern routing and recovery.

## Test

```sh
python3 -B -m unittest discover -s tests -v
```
