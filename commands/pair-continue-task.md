---
pair-skill: true
pair-version: 0.55.0
pair-template: 0.55.0 prod
---
# Pair Continue Task

Generate a continuation prompt to resume work in a fresh session and save it to a file.

> **This skill can be triggered manually or automatically by a `PreCompact` hook when context is getting full.**
> When triggered by the hook, act immediately without asking: context preservation is urgent.

## Tasks

1. **Check for active issues**
   - Run `pair list -s in_progress` to find issues currently in progress
   - **If no issues**: Continue without issue context
   - **If one issue**: Use that issue ID automatically
   - **If multiple issues**: Ask the user which issue they are working on with `pair ask` (one option per issue)

2. **Analyze current context**
   - Review the conversation to understand the current task
   - Check modified files with `git status` and `git diff --name-only`
   - Identify what has been accomplished
   - Determine the crew role (`pair cable list`, contract in the conversation): lead or satellite, lead name, satellites
   - If an issue is selected, include its ID and title in the context
   - **Note any errors, blockers, or failed approaches** encountered during the session: these are critical to avoid repeating mistakes

3. **Secure uncommitted work**
   - If `git status` shows modified/staged files, inform the user
   - Ask if they want to `git stash` before clearing (to prevent accidental loss)
   - If triggered automatically by PreCompact hook, suggest stashing but don't force it

4. **Generate continuation prompt**
   Create the following markdown content:

```markdown
## Continue: [Task Name] {Issue ID if applicable}

### Crew role
[Only if a crew is running (`pair cable list` shows cabled sessions or the session received/sent a crew contract). First line, unambiguous:
 `ROLE: LEAD` + satellites list (session names), or `ROLE: SATELLITE of <lead session name>`.
 If LEAD, write verbatim right under the ROLE line this block (the skill writes it, the lead's memory is not relied on):
 **Trois réflexes du lead**
 1. Toute question à l'utilisateur par `pair ask`, jamais en texte libre.
 2. Au démarrage, lire l'état de chaque satellite (`tmux capture-pane`) avant d'attendre un message.
 3. Lire son % de contexte à chaque transition, relais à 42 %.
 Not for a SATELLITE.
 If LEAD, the Done and Todo sections below are replaced by three sections (a change of titles, nothing heavier): `### État constaté` (facts checked and seen: `pair crew show`, journal, each satellite's screen), `### Décisions de l'utilisateur` (his answers, with the `pair ask` number), `### Actions qui attendent une validation` (closing a ticket, ending the crew, any irreversible gesture: written as a question to put to the user, NEVER as a checkbox or a plain todo).
 No crew: remove this section.]

### Issue
[If working on a PaiR issue: ID and title]
[If no issue: Remove this section]

### Context
[What we were doing - 1-2 sentences]

### Files Changed
[List modified files and what was done to each]

### Done
[Completed steps as checkboxes]

### Errors & Blockers
[Failed approaches, errors encountered, dead ends, so we don't retry them]
[If none: Remove this section]

### Todo
[Remaining steps as checkboxes]

### Next Step
[Immediate action to take when resuming]

### Resume Instructions
To resume, run in a new session:
1. `cat .temp/continue-task-<id>.md` (or paste this prompt)
2. If a Crew role is set:
   - LEAD: load `/pair-crew`, read `.pair/crew-contract.md` (rule 1 and "the lead never codes"), re-read the real state (`pair crew show`, `pair cable list`, `pair journal --tag crew`, each satellite's screen) and make no irreversible gesture before cross-checking it. Anything under "Actions qui attendent une validation" goes to the user through `pair ask`, it is never run from the file.
   - SATELLITE: re-read the contract received from the lead and the lead's name.
3. `/pair-run-issue <id>` if working on an issue
4. A satellite asks its lead, never the user (the lead's `pair ask` rule is in the "Trois réflexes" block).
```

5. **Save to file (MANDATORY)**
   - First, create the `.temp` directory if needed: `mkdir -p .temp`
   - Then use the **Write tool** to save the generated markdown content:
     - **If issue selected**: Write to `.temp/continue-task-<issue-id>.md` (e.g., `.temp/continue-task-pair-1a2b.md`)
     - **If no issue**: Write to `.temp/continue-task.md`
   - **This step is required** - always save the file before displaying output

6. **Leave a trace in PaiR (MANDATORY)**
   - Goal: resume later by querying the journal, without remembering the path.
   - Journal entry (local note, no `--push`/`--to`):
     `pair journal "continue-task: <absolute path to file> · resume: cat <path>[ then /pair-run-issue <id>]" --tags continue-task`
   - Retrieve later with `pair journal --tag continue-task --last 5`
   - **If issue selected**, also: `pair comments add <id> "continue-task: <absolute path to file>"`
   - Simple form only (no `cd`, pipe or redirection), as for any `pair` command.

7. **Inform the user**
   - Display the generated prompt for immediate copy
   - Tell user the filename where it has been saved as backup
   - Remind: "Run `/clear` then paste or `cat` the file to resume in a fresh context"
