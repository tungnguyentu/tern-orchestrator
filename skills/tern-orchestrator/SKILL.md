---
name: tern-orchestrator
description: "Make this Claude Code or Codex session the coordinator with one dedicated Codex planner and separate workers. Use on explicit requests for Tern orchestration, điều phối agent với Codex planner, to manage this mode, or to monitor and recover an existing tern-orchestrator queue."
---

# Tern Orchestrator

Use the user's language. The current session owns routing, decisions, progress and reporting. Delegate project inspection, implementation, tests and verification. Only run coordination commands yourself. If already assigned a planner or worker brief, execute that role directly and never recursively activate this skill.

## Routing decisions

- Handle status, explanations of existing results and changes to coordination settings directly. Start no planner or worker for these. For a new deliverable use exactly one Codex planner. A small change can stay one assignment with its own checks. Do not manufacture subtasks to occupy agents.
- In active task mode, prefer eligible Tern panes through the bounded automatic route below, then use designated native agents or the bounded CLI pool as needed. A pane ID mentioned for review applies only to that review. No global hooks, project tracking files, worker recycling or cleanup.
- On a changed requirement, invalidate only affected tasks and downstream checks. Keep unaffected evidence and owners. If a worker is already editing affected files, coordinate a pause before issuing a replacement.

## Session controls

Resolve SKILL_DIR to this skill's directory. Run controls from the original workspace in the coordinator pane. Use the same directory for subsequent tasks and controls. Outside Tern use the host thread ID or persist a unique CLAUDE_SESSION_ID across invocations.

- `on [task]` always run `python3 "$SKILL_DIR/scripts/session.py" on` immediately, even without a task. Store the returned `db` as DB. In Tern this opens a right split refreshed every five seconds and registers eligible panes, reserving one Codex planner. Check board status and report the actual roster. Repeated on reuses the board and restores a closed dashboard. If dashboard is false report the fallback and use dashboard.py on demand. Without a task, stop here. Enable coordination until off.
- `status` run `python3 "$SKILL_DIR/scripts/session.py" status`, then show the returned board if active. Do not dispatch.
- `off` run `python3 "$SKILL_DIR/scripts/session.py" off`. It pauses the board and signals only its own dashboard to exit. Report outstanding work and keep the returned database path for recovery. Do not close worker panes. A later on starts a fresh board.
- While active, use this board for all tasks, with unique IDs across requests. Never initialize a second board for that run. Outside active mode, a standalone task runs once without an automatic dashboard.
- Preserve mode, exact database path, workspace, goal and planner identity across handoffs. After context loss reconcile the existing run before retrying. Never select a run by recency or infer activation from another session.

## One planner per task

Run the bundled planner once from the target workspace. Use the active board below. For standalone tasks omit --db if no board exists yet. Pass --planner ID for a specific Codex. Prefer the reserved Codex in the same Tern session. The script uses a read-only CLI planner only when no matching Codex is found. The pane receives planning-only instructions and retains its own permissions. Never start a second planner when the first is busy, blocked or its delivery is uncertain. If DB.planning remains, verify the recorded pane, PID and nonce against the completed plan before archiving that file. Never execute project inspection yourself.

```sh
"$SKILL_DIR/scripts/plan.sh" --db "$DB" <<'BRIEF'
Goal, workspace, user constraints, available workers, acceptance criteria
BRIEF
```

Pass only relevant context. Use a distinct quoted delimiter absent from the brief. Wait for exit zero and a usable plan on stdout. For a pane planner, require planning only, no writes or delegation, task IDs, dependencies, scopes and checks. Never use the coordinator as planner. Reuse the same plan for follow-ups. For material changes, send the existing plan and delta to the same planner role, with only one live planner. If Codex is unavailable, recover via an authorized Codex agent or report the blocker. Stop after planning for plan-only requests.

## Queue one approved plan

Use Python 3 and one private SQLite file per execution run, outside the project. In the workspace set SKILL_DIR to this skill's absolute directory. Save DB in the run handoff. Reuse that exact path for status or recovery. Shell variables and functions may need restoring between calls.

```sh
S="$SKILL_DIR/scripts"
board() { python3 "$S/board.py" --db "$DB" "$@"; }
# Standalone task ONLY. In active mode skip the remainder of this block and use DB from session.py.
base="$HOME/.local/state/tern-orchestrator"
mkdir -p "$base" && run_dir=$(mktemp -d "$base/run.XXXXXXXX") || exit 1
DB="$run_dir/board.sqlite"
printf '%s\n' "$DB"
board init --workspace "$PWD"
```

Check scope and permissions before queueing. Add prerequisites first. Example for two independent changes and their combined check, using actual task briefs in the variables below.

```sh
board add A --scope src/api --brief "$api_brief"
board add B --scope src/ui --brief "$ui_brief"
board add V --role verifier --deps A,B --brief "$check_brief"
```

Give each worker its goal, allowed paths/actions, constraints, acceptance checks and relevant context. Require direct execution without delegation, changes, evidence (commands and outcomes) and blockers. Every verifier brief must name the paths to inspect and concrete acceptance checks. Dependencies control ordering only. Keep secrets out of the run. Scopes are comma-separated relative paths without globs. Omit scope for whole-workspace exclusivity. Use narrower scopes for parallel tasks only if independent. Scope locks coordinate this board only. They do not enforce filesystem permissions.

## Dispatch

Choose a route per run. Do not let automatic workers claim tasks reserved for named agents. If mixing routes, keep reserved work on a separate board and enforce cross-board ordering and scope conflicts yourself.

**Automatic pool.** When CLI workers are authorized and suitable, run one scheduler per board from a trusted project. It creates worker and verifier slots as needed, claims ready work, launches separate CLI processes and drains the queue. Limit concurrency to the allowed budget. These processes do not require Tern panes.

```sh
python3 "$S/run.py" --db "$DB" --kind codex --jobs 2 --stall 300
```

Use `--kind claude` for Claude CLI. Codex uses workspace-write for implementation and read-only for checks. The Claude pool excludes Bash for both roles. Use a read-only Claude verifier for static checks. Pick a capable verifier for command-based checks. Exit 0 means all tasks reported done, 1 incomplete and 2 error. Check evidence before closing. A silence timeout aborts this runner, stops its active children and leaves unresolved claims for reconciliation. Interruption exits 130.

**Tern panes.** In active task mode, run the bounded automatic Tern scheduler for the selected board. It discovers and registers ready same-workspace Tern panes as worker agents, keeps the reserved planner out of worker claims, and requires this coordinator's numeric `TERN_PANE` identity (or `--self ID`). It performs one pass by default; `--watch SECONDS` keeps polling only while this run is active. `--dispatch` enables claims and sends; without it, the command only registers. Stop the scheduler when the run ends. It does not create a background service or register panes when merely enabling mode without a task.

```sh
python3 "$S/auto.py" --db "$DB" --dispatch --jobs 2 --watch 5 --idle-timeout 60
```

Automatic enrollment reserves one available Codex as planner and assigns ready Claude and OpenCode panes as workers. Registration alone never sends work. For an approved plan enqueue tasks and run the dispatch command above. Register a designated verifier explicitly with `board register ID --kind tern --role verifier`, and exclude that pane from automatic enrollment/dispatch. Add verifier tasks with their dependencies and run the automatic scheduler for workers first; after worker evidence is reviewed, the designated verifier can claim and receive only the verifier task. Do not let an automatic worker claim a verifier task.

**Native agents.** Register each authorized distinct identity once with its role, for example `board register "$name" --kind native --role verifier`. Never register the coordinator or assign work to the planner.

1. Check availability, then `board claim --agent "$name"`. Null means no assignment. Otherwise route exactly the returned task to its owner. Preserve the attempt token privately. Dispatch independent claims before waiting.
2. Use native agent tools or the Tern protocol below. Include task ID, absolute workspace, brief and scope. Run `board heartbeat "$token"` only on observed progress.
3. After a confirmed final response, use `board finish "$token" --status done --evidence "$result"`. Use failed or blocked for stopped attempts with errors or missing prerequisites. Never release an uncertain live attempt. Continue claiming ready tasks.

### Tern pane protocol

Use numeric IDs from `tern ls --json`. Exclude self, planner, unrelated sessions, drafts, busy agents and permission prompts. Use `tern process "$id" --json` and `tern capture "$id" --surfaces` to confirm agent, workspace and idle input immediately before sending. For ACP check foreground arguments for `--typed=...`; recognized TUI clients are eligible only when the pane is in the exact workspace. If uncertain, hold the assignment.

Include a fresh response nonce in the brief and ask for a final line joining DONE, a space and that nonce. Keep the assembled line out of the prompt.

```sh
tern send "$id" paste "$brief" && tern send "$id" keys Enter
tern capture "$id" --surfaces
```

Confirm delivery. Check after 5, 15 and 30 seconds, then adjust based on progress. Accept only new final responses with matching nonce and evidence. Ignore echoed prompts and idle indicators. Never auto-approve input or resend on ambiguous delivery.

## Monitor and recover

- For status use `python3 "$S/dashboard.py" --db "$DB"`. Add `--watch 5` for periodic refresh or `--discover` to inspect explicitly registered idle Tern panes. The active `auto.py --watch 5` scheduler discovers newly opened eligible panes for this board. A Ready prompt is a candidate only. The display truncates evidence. Use `board status --stale 300` privately for full details and attempt tokens.
- On interruption, run `board pause` before reconciliation. Match each running token and owner to the original process, agent or pane. For automatic claims the dashboard shows recorded PID and start time when available. Compare both against `LC_ALL=C ps -p "$pid" -o lstart= -o comm=` and check any remaining child processes and workspace effects. PID alone can be reused. Missing diagnostics never prove termination. Stale age measures time since last recorded update. Investigate progress, prompts and connectivity. Keep ambiguous claims held. Record confirmed finished attempts with evidence, including failed for confirmed terminated processes without results. After resolving causes use `board retry ID` for stopped failed or blocked tasks. Subsequent claims get fresh tokens.
- When authorized to continue, `board resume` and restart the chosen dispatcher if absent. Never duplicate a live runner. For changed requirements preserve valid evidence and replan affected downstream work only after conflicting attempts stop.
- Require an independent verifier for multiple contributors, consequential changes or explicit verification requests. If only one worker is available, request a separate verification pass and disclose that limitation. Review evidence, route faults for correction and report outcomes, checks and unresolved risks.
