---
pair-skill: true
pair-version: 0.55.0
pair-template: 0.55.0 prod
---
# Create Issue

Create a new issue in the project issue tracker using the `pair` CLI.

**Output language**: talk to the user in French. Issue titles/descriptions follow the language of the user's input.

> `pair create` / `pair attach` syntax: see `.pair/AGENTS.md` **at the root of the current project** (source of truth, auto-synced with the binary; relative path, varies per project).

## Input

$ARGUMENTS - The issue description/detail

## Tasks

1. **Parse input**
   - Use `$ARGUMENTS` as the description.
   - If no argument: ask the user for the description.

2. **Determine issue type**

   **Golden rule**: if the user explicitly names a type (e.g. "cree une spec", "c'est un bug"), use it directly without re-analyzing. Otherwise, detect via keywords:

   | Type | Keywords (EN) | Keywords (FR) |
   |------|---------------|---------------|
   | spec | spec, specification, document, guide, write up | spec, specification, document, guide, rediger |
   | epic | epic, multiple pages, separate issues, umbrella | epique, plusieurs pages, issues separees, regrouper |
   | bug | fix, bug, broken, error, issue, crash, doesn't work | fix, bug, erreur, probleme, ne fonctionne pas, casse |
   | feature | add, implement, create, feature, improve, new | ajouter, implementer, creer, fonctionnalite, ameliorer, nouveau |
   | campaign | campaign, test plan, validation, rollout | campagne, plan de test, validation, deploiement |
   | task | refactor, update, change, move, rename | refactorer, mettre a jour, changer, deplacer, renommer |

   If the CLI rejects a type (depending on the version), fall back to `task` and inform the user.

3. **Confirm with user before creating**
   Present a summary (detected type, proposed title, list of children if epic). When in doubt (single feature vs epic with children), ask rather than guess. Proceed only after explicit confirmation.

4. **Epic with children**
   If the description implies several distinct work items:
   - **Always** create the parent with `-t epic` first.
   - Create each child with `--parent <epic-id>` (child type: feature/bug/task).
   - **Never the reverse**: do not create the children and then reparent.

5. **Create & attach**
   - Single non-epic: `pair create -t <type>` with description + title (5-10 words).
   - Attachments (images, markdown): `pair attach`. Sanitization, dedup and push notification are handled by the CLI.
   - **Do not modify `external-ref`**: reserved for real external refs (Redmine IDs, GitHub URLs).

6. **Show summary**
   - Issue ID(s), type, parent/child relations, attachments.
   - **Affichage du ticket créé** (selon le mode) :
     - **Solo** (création demandée directement à la session) : `pair open <id>` sur le ticket créé ; pour une épopée, sur le parent seul.
     - **Équipage** (session lead ou satellite) : ne rien ouvrir, le toast de création de l'app porte le bouton « Voir le ticket ».

## Examples

```
# Spec
/pair-create-issue Redige une spec securite sur la gestion des credentials
→ spec "Spec securite - gestion des credentials"

# Bug
/pair-create-issue Fix the login form validation not showing error messages
→ bug "Fix login form validation errors"

# Feature
/pair-create-issue Add dark mode toggle to settings page
→ feature "Add dark mode toggle to settings"

# Epic + 3 children
/pair-create-issue Integrer le listener EdgeBot dans scan, monitoring et services. Creer une epic avec 3 issues separees.
→ epic "EPIC: ..." + 3 feature children via --parent

# Bug + image attachment
/pair-create-issue Le bouton ne fonctionne pas [+ image jointe]
→ bug + pair attach <id> screenshot.png

# Feature + markdown attachment
/pair-create-issue Implementer les specs du document [+ fichier .md joint]
→ feature + pair attach <id> specs.md
```
