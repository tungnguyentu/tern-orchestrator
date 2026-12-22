---
name: tern-orchestrator
description: "Make this Claude Code or Codex session the coordinator with one dedicated Codex planner and separate workers. Use on explicit requests for Tern orchestration, điều phối agent với Codex planner, to manage this mode, or to monitor and recover an existing tern-orchestrator queue."
---

# Tern Orchestrator

Use the user's language. The current session owns routing, decisions, progress and reporting. Delegate project inspection, implementation, tests and verification. Only run coordination commands yourself. If already assigned a planner or worker brief, execute that role directly and never recursively activate this skill.

## Routing decisions

- Handle status, explanations of existing results and changes to coordination settings directly. Start no planner or worker for these. For a new deliverable use exactly one Codex planner. A small change can stay one assignment with its own checks. Do not manufacture subtasks to occupy agents.
- Use designated workers first. For other work, prefer native agents when available or use the bounded CLI pool below. A pane ID mentioned for review applies only to that review. No automatic pane enrollment, global hooks, project tracking files, worker recycling or cleanup.
- On a changed requirement, invalidate only affected tasks and downstream checks. Keep unaffected evidence and owners. If a worker is already editing affected files, coordinate a pause before issuing a replacement.

## Session controls

- `on [task]` enables coordination in this conversation until `off`. With no task, just acknowledge readiness. A task without a mode runs once unless already active.
- `status` reports mode, planner, task IDs, owners, dependencies, evidence and blockers without dispatching.
- `off` stops new assignments. Run `board pause` on the active run. Identify outstanding work and collect pending results. Do not kill panes or imply in-flight work stopped. Continue following any workspace delegation requirements.
- Preserve mode, exact database path, workspace, goal and planner identity across handoffs. After context loss reconcile the existing run before retrying. Never select a run by recency or infer activation from another session.

## One planner per task

Use a user-designated Codex pane if supplied. Otherwise run the bundled script once from the target project directory (resolve SKILL_DIR to the directory containing this file). This works in either host. A separate ephemeral Codex CLI process is the planner.

```sh
"$SKILL_DIR/scripts/plan.sh" <<'BRIEF'
Goal, workspace, user constraints, available workers, acceptance criteria
BRIEF
```

Pass only relevant context. Use a distinct quoted delimiter absent from the brief. Wait for exit zero and a usable plan on stdout. For a pane planner, require planning only, no writes or delegation, task IDs, dependencies, scopes and checks. Never use the coordinator as planner. Reuse the same plan for follow-ups. For material changes, send the existing plan and delta to the same planner role, with only one live planner. If Codex is unavailable, recover via an authorized Codex agent or report the blocker. Stop after planning for plan-only requests.

## Queue one approved plan

Use Python 3 and one private SQLite file per execution run, outside the project. In the workspace set SKILL_DIR to this skill's absolute directory. Save DB in the run handoff. Reuse that exact path for status or recovery. Shell variables and functions may need restoring between calls.

```sh
S="$SKILL_DIR/scripts"
board() { python3 "$S/board.py" --db "$DB" "$@"; }
# New run only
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

**Native or designated Tern agents.** Register each authorized distinct identity once with the right role. For example, use `board register "$id" --kind tern` for a numeric block, or `board register "$name" --kind native --role verifier` for an independent native reviewer. Use idle workers first. Create additional authorized native agents only when needed. Keep planner and coordinator out of the roster.

1. Check availability, then `board claim --agent "$name"`. Null means no assignment. Otherwise route exactly the returned task to its owner. Preserve the attempt token privately. Dispatch independent claims before waiting.
2. Use native agent tools or the Tern protocol below. Include task ID, absolute workspace, brief and scope. Run `board heartbeat "$token"` only on observed progress.
3. After a confirmed final response, use `board finish "$token" --status done --evidence "$result"`. Use failed or blocked for stopped attempts with errors or missing prerequisites. Never release an uncertain live attempt. Continue claiming ready tasks.

### Tern pane protocol

Use numeric IDs from `tern ls --json`. Exclude self, shells, unrelated sessions, drafts, busy agents and permission prompts. Use `tern process "$id" --json` and `tern capture "$id" --surfaces` to confirm agent, workspace and idle input immediately before sending. For ACP check foreground arguments for `--typed=codex` or `--typed=claude`. If uncertain, hold the assignment.

Include a fresh response nonce in the brief and ask for a final line joining DONE, a space and that nonce. Keep the assembled line out of the prompt.

```sh
tern send "$id" paste "$brief" && tern send "$id" keys Enter
tern capture "$id" --surfaces
```

Confirm delivery. Check after 5, 15 and 30 seconds, then adjust based on progress. Accept only new final responses with matching nonce and evidence. Ignore echoed prompts and idle indicators. Never auto-approve input or resend on ambiguous delivery.

## Monitor and recover

- For status use `python3 "$S/dashboard.py" --db "$DB"`. Add `--watch 5` for periodic refresh or `--discover` to inspect explicitly registered idle Tern panes. A Ready prompt is a candidate only. The display truncates evidence. Use `board status --stale 300` privately for full details and attempt tokens.
- On interruption, run `board pause` before reconciliation. Match each running token and owner to the original process, agent or pane. For automatic claims the dashboard shows recorded PID and start time when available. Compare both against `LC_ALL=C ps -p "$pid" -o lstart= -o comm=` and check any remaining child processes and workspace effects. PID alone can be reused. Missing diagnostics never prove termination. Stale age measures time since last recorded update. Investigate progress, prompts and connectivity. Keep ambiguous claims held. Record confirmed finished attempts with evidence, including failed for confirmed terminated processes without results. After resolving causes use `board retry ID` for stopped failed or blocked tasks. Subsequent claims get fresh tokens.
- When authorized to continue, `board resume` and restart the chosen dispatcher if absent. Never duplicate a live runner. For changed requirements preserve valid evidence and replan affected downstream work only after conflicting attempts stop.
- Require an independent verifier for multiple contributors, consequential changes or explicit verification requests. If only one worker is available, request a separate verification pass and disclose that limitation. Review evidence, route faults for correction and report outcomes, checks and unresolved risks.
