#!/usr/bin/env python3
# pair-template: 0.55.0 prod
"""crew-commit : commit atomique pour les sessions satellites.

Pourquoi : l'index git est partagé entre toutes les sessions d'un même dépôt.
Un `git add` puis un `git commit` dans deux appels distincts peuvent embarquer
le travail indexé par une autre session (des milliers de fichiers d'un coup).

Principe : le commit se construit dans un index TEMPORAIRE (GIT_INDEX_FILE),
amorcé sur HEAD, auquel on n'ajoute que les chemins demandés. Avant d'écrire,
la liste indexée doit être EXACTEMENT celle demandée, sinon on abandonne sans
rien écrire. HEAD n'avance que s'il n'a pas bougé entre-temps (compare-and-swap).
L'index partagé n'est touché qu'à ses propres chemins, après le commit.

Usage :
  crew-commit.py -m "message" [-m "trailer"] [--patch fichier.diff]... [--no-ticket] [--allow-untracked-imports] [--dry-run] [--check [--gone SYMBOLE]... [--skip NOM]...] chemin...

  --patch  : diff d'un fichier partagé (un hunk seulement, par exemple). Seul ce
             contenu est commité, appliqué sur la version HEAD. Le chemin doit
             aussi figurer dans la liste.
  Le message doit citer un ticket (`<prefixe>-xxxx[.n]`, préfixe lu dans .pair/config.yaml, clé issue-prefix,
             `pair` par défaut) : sans id, refus, au commit comme au dry-run (pas avec --check).
  --no-ticket : accepte un message sans id de ticket, pour un projet dont les règles interdisent de citer
             le tracker dans les commits. `--require-ticket` (ancien nom du comportement par défaut) est
             encore accepté et ne change rien.
  --allow-untracked-imports : un import relatif (TS, JS, Vue, Python) vers un fichier présent mais non suivi
             et hors du commit est refusé au commit, listé au dry-run ; cette option l'accepte.
  --dry-run: affiche ce qui serait commité, n'écrit rien.
  --check  : contrôle AVANT la demande d'audit (règle 26) : liste les commentaires AJOUTÉS (fichier:ligne)
             dans le diff des seuls chemins listés, hors directives d'outils, et termine par `check: PASS`
             ou `check: FAIL (n)` (code 0 ou 1), à coller dans la demande d'audit. Un refus (chemin inconnu,
             verrou...) sort en code 2, sans ligne `check:`. `-m` facultatif. N'écrit ni HEAD, ni l'index
             partagé, ni les fichiers (des objets git non référencés peuvent rester, ramassés par gc).
             Une ligne ajoutée dans un bloc `/* */` ou `<!-- -->` déjà ouvert avant le hunk est vue : le
             texte de chaque chemin listé est lu dans l'index temporaire et balayé jusqu'au hunk.
             Limites : un commentaire en fin de ligne de code et un docstring Python ne sont pas vus ; un `#`
             ou `//` en tête de ligne d'une chaîne multi-lignes est signalé à tort ; un `/*` ou `<!--` dans une
             chaîne avant le hunk peut faire croire à un bloc ouvert et signaler à tort une ligne de code.
  --gone SYMBOLE : avec --check, répétable (code retiré : chercher partout les restes). Cherche le mot
             entier (git grep -n -w -F, donc `foo` ne touche pas `fooBar`) dans l'arbre de l'index temporaire,
             c'est-à-dire ce que sera HEAD après le commit. Chaque occurrence restante est un constat
             `chemin:ligne : texte` sous une section `[gone:SYMBOLE] FAIL (n)` (`PASS` sinon) ; elle compte
             dans le `check: FAIL (n)` final. Exclusions : clé `gone-exclude` (globs fnmatch sur le chemin, `*`
             traverse `/`) de .pair/crew-checks.json si ce fichier existe, aucune sinon. Sans --gone, la sortie de
             --check ne change pas. Refus en code 2 : --gone sans --check, symbole vide ou contenant un saut de
             ligne, sortie de git grep incomprise (jamais un PASS).
             Les fichiers binaires ou marqués `binary` / `-diff` dans .gitattributes ne sont pas fouillés (-I).
  --skip NOM : avec --check, répétable : saute le contrôle de projet NOM et le montre (`[NOM] SKIP (--skip)`).
             Un nom inconnu est refusé (code 2).

Contrôles de projet (--check) : .pair/crew-checks.json, absent = rien de plus, sortie identique à celle sans
  fichier. Format : {"version": 1, "gone-exclude": [globs], "checks": [{"name", "run", "when", "timeout"}]}.
  `run` : liste d'arguments (jamais une chaîne shell, ni shell ni expansion), lancée depuis la racine du dépôt
  avec CREW_CHECK_PATHS = chemins listés, un par ligne. `when` : globs fnmatch sur les chemins listés (`*`
  traverse `/`), absent = toujours, aucune correspondance = `SKIP (hors chemins)`. `timeout` : secondes
  (600 par défaut). Lecture STRICTE : JSON invalide, clé inconnue, version autre que 1 (absente comprise),
  forme inattendue ou nom en double = refus en code 2 sans ligne `check:`.
  Résultat d'un contrôle : code 0 = PASS ; code non nul = chaque ligne `chemin:ligne : texte` (chemin sans
  espace, séquences ANSI retirées) est un constat, compté s'il vise un chemin listé (comparé sans tenir
  compte de la casse, après normalisation : `./`, `..`, `\`, chemin absolu sous la racine) ou si son texte
  ne commence pas par `warning` (insensible à la casse). Seul un avertissement hors chemins listés est
  affiché `(hors chemins)` (10 au plus) et non compté, même s'il dit `warning: build failed` (PASS par
  conception) ; un processus mort par signal est toujours un FAIL. Une ligne illisible comme constat qui contient un mot
  d'échec (error, fail, fatal, panic, traceback, exception, abort, cannot, could not, killed, denied) compte
  aussi, de même qu'une ligne de plus de 64 Kio. Aucun constat lisible, délai dépassé, sortie de plus de
  64 Mio ou commande introuvable = FAIL (1) : un code non nul n'est jamais un PASS sans qu'au moins un
  avertissement lisible l'explique. La sortie (standard et d'erreur) est lue en flux, mémoire bornée (20
  dernières lignes, 1000 constats gardés). Chaque contrôle tourne dans son groupe de processus, tué en
  entier au délai (sous Windows : taskkill de l'arborescence, au mieux ; un contrôle qui crée sa propre
  session y échappe). Un chemin relatif qui passe par un lien de dossier n'est pas résolu (hors chemins
  listés), contrairement à un chemin absolu. Fichier lu en UTF-8 (BOM accepté) ; clé JSON en double, NaN,
  Infinity, timeout hors de ]0 ; 86400], caractère de contrôle ou substitut isolé dans name, run, when ou
  gone-exclude = refus en code 2. Tout texte imprimé est échappé (aucun caractère de contrôle : une ligne
  ne peut pas imiter la ligne finale `check:`).
  Dès qu'un contrôle est déclaré, la sortie a une section par contrôle, `[commentaires]` comprise ;
  `check: FAIL (n)` additionne commentaires, --gone et contrôles.
  Les contrôles lisent l'arbre de travail entier ; commentaires et --gone lisent l'index temporaire.

Refus (aucune écriture) : liste vide, message vide, chemin inconnu, chemin
ignoré par .gitignore, chemin sous .pair/ .claude/ node_modules/ (casse ignorée),
dossier, lien symbolique (y compris dans un dossier parent), verrou .git/index.lock
présent, patch touchant un chemin absent de la liste, liste indexée différente de la demande.

Hooks git du projet : `pre-commit` puis `commit-msg` sont joués avant d'écrire le commit, depuis le dossier de
  hooks de git (`core.hooksPath` respecté), comme le fait `git commit` : `pre-commit` voit l'index TEMPORAIRE
  (GIT_INDEX_FILE), donc seulement les chemins du commit ; `commit-msg` reçoit le message dans un fichier et
  peut le réécrire. Un hook absent ou non exécutable est ignoré. Un hook qui refuse (code non nul) fait
  échouer la commande sans rien écrire, et sa sortie est rendue : il n'existe aucune option pour le
  contourner. Un `pre-commit` qui ajoute ou retire un chemin de l'index du commit est refusé aussi (la liste
  doit rester celle demandée). Ni --check ni --dry-run ne jouent de hook.

Limites (décisions du lead) :
- Seuls `pre-commit` et `commit-msg` sont joués : pas `prepare-commit-msg`, ni `post-commit`.
- Un hook qui modifie l'arbre de travail (formateur, remisage des changements non indexés) agit sur l'arbre
  partagé par toutes les sessions, comme avec `git commit`.
- Un échec du réalignement de l'index partagé APRÈS écriture laisse le commit écrit :
  le message donne le hash et la commande de réalignement. Le verrou n'est jamais supprimé.
- Les renommages sont listés en ancien ET nouveau chemin (--no-renames) : les deux doivent être dans la liste.
"""
import argparse
import collections
import fnmatch
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import PurePosixPath
import posixpath

# Comparé en minuscules : APFS est insensible à la casse (`.Pair/` = `.pair/`).
FORBIDDEN_ROOTS = ('.pair', '.claude', 'node_modules')


class CrewCommitError(Exception):
    """Refus ou échec : rien n'a été écrit (ni HEAD, ni index partagé)."""


class CommitWrittenError(CrewCommitError):
    """Le commit EST écrit (HEAD avancé) mais le réalignement de l'index partagé a échoué.

    Ne jamais supprimer le verrou : le satellite donne le hash et la commande de réalignement.
    """

    def __init__(self, commit, paths, detail):
        super().__init__(
            f"commit {commit} ÉCRIT, mais réalignement de l'index partagé échoué ({detail}).\n"
            f"Pour réaligner, une fois le verrou libéré : git reset -q -- {' '.join(paths)}"
        )
        self.commit = commit


def git(args, cwd, env=None, input_text=None, check=True, literal=True, errors=None):
    # --literal-pathspecs : `a[1].txt` est un nom, pas un motif glob.
    # `check-ignore` refuse ce drapeau (code 128) : il est désactivé pour lui seul.
    # errors : gestion des octets non décodables (sortie en texte). None = stricte.
    prefix = ['--literal-pathspecs'] if literal else []
    result = subprocess.run(['git', *prefix, *args], cwd=cwd, env=env, input=input_text, capture_output=True, text=True, errors=errors)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise CrewCommitError(f"git {args[0]} a échoué : {detail}")
    return result


def issue_prefix(root):
    """Préfixe des tickets : clé `issue-prefix` de .pair/config.yaml, `pair` par défaut."""
    try:
        with open(os.path.join(root, '.pair', 'config.yaml'), encoding='utf-8') as fh:
            for line in fh:
                key, sep, value = line.strip().partition(':')
                if sep and key.strip() == 'issue-prefix' and value.strip():
                    return value.strip()
    except OSError:
        pass
    return 'pair'


def require_ticket(message, prefix):
    pattern = rf'(?<![A-Za-z0-9-]){re.escape(prefix)}-[a-z0-9]{{4}}(\.\d+)*(?![A-Za-z0-9])'
    if not re.search(pattern, message):
        raise CrewCommitError(
            f"le message ne cite aucun ticket ({prefix}-xxxx ou {prefix}-xxxx.n) : "
            "ajouter l'id complet, ou --no-ticket si les règles du projet interdisent de le citer. Rien n'a été écrit"
        )


HOOK_OUTPUT_LINES = 20


def hooks_dir(root):
    return os.path.join(root, git(['rev-parse', '--git-path', 'hooks'], root).stdout.strip())


def run_hook(root, name, args=(), env=None):
    """Joue le hook `name` du projet s'il existe et s'exécute. Un refus lève CrewCommitError avec sa sortie."""
    path = os.path.join(hooks_dir(root), name)
    if not os.path.isfile(path) or (os.name != 'nt' and not os.access(path, os.X_OK)):
        return False
    command = ['sh', path, *args] if os.name == 'nt' else [path, *args]
    try:
        result = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                errors='replace')
    except OSError as err:
        raise CrewCommitError(f"hook {name} impossible à lancer ({err}). Rien n'a été écrit") from err
    if result.returncode != 0:
        lines = [line for line in (result.stdout + result.stderr).splitlines() if line.strip()][-HOOK_OUTPUT_LINES:]
        detail = '\n'.join(f'  {esc(line)}' for line in lines) or '  (aucune sortie)'
        raise CrewCommitError(
            f"le hook {name} du projet a refusé le commit (code {result.returncode}) : rien n'a été écrit. "
            f"Corriger ce qu'il signale, un hook ne se contourne pas.\n{detail}"
        )
    return True


JS_EXTENSIONS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.vue', '.json')
JS_SOURCES = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.vue')
JS_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)(['"])(\.{1,2}/[^'"\n]*|\.{1,2})\1"""
)
IMPORT_SOURCES = JS_SOURCES + ('.py',)
PY_IMPORT = re.compile(r'^[ \t]*from[ \t]+(\.+)([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#]+)', re.MULTILINE)


def import_candidates(rel, text):
    """Imports relatifs d'un fichier : liste de listes de chemins candidats (un par import)."""
    folder = posixpath.dirname(rel)
    ext = posixpath.splitext(rel)[1].lower()
    found = []
    if ext in JS_SOURCES:
        for match in JS_IMPORT.finditer(text):
            base = posixpath.normpath(posixpath.join(folder, match.group(2)))
            cands = [base]
            stem, own = posixpath.splitext(base)
            if own in ('.js', '.jsx', '.mjs', '.cjs'):
                cands += [stem + e for e in ('.ts', '.tsx')]
            cands += [base + e for e in JS_EXTENSIONS]
            cands += [posixpath.join(base, 'index' + e) for e in JS_EXTENSIONS]
            found.append(cands)
    elif ext == '.py':
        for match in PY_IMPORT.finditer(text):
            up = len(match.group(1)) - 1
            base = posixpath.normpath(posixpath.join(folder, *(['..'] * up))) if up else folder
            module = match.group(2).replace('.', '/')
            if module:
                targets = [posixpath.join(base, module)]
            else:
                names = re.sub(r'[()\\]', ' ', re.sub(r'#[^\n]*', '', match.group(3)))
                targets = [posixpath.join(base, n) for n in re.findall(r'\w+', re.sub(r'\bas\s+\w+', '', names)) if n != 'import']
            for target in targets:
                found.append([posixpath.normpath(target) + '.py', posixpath.join(posixpath.normpath(target), '__init__.py')])
    return found


def untracked_imports(root, names, env):
    """Imports relatifs des fichiers commités vers un fichier présent sur le disque mais ni suivi ni dans ce commit."""
    known = set(n for n in git(['ls-files', '-z'], root, env=env).stdout.split('\0') if n)
    problems = []
    for rel in names:
        if rel not in known or posixpath.splitext(rel)[1].lower() not in IMPORT_SOURCES:
            continue
        # Source non UTF-8 (latin-1, binaire déguisé) : seule la détection d'imports lit ce texte,
        # un octet invalide ne doit pas faire échouer le commit.
        text = git(['cat-file', '-p', f':{rel}'], root, env=env, check=False, errors='replace').stdout
        for cands in import_candidates(rel, text):
            if any(c in known for c in cands):
                continue
            hit = next((c for c in cands if os.path.isfile(os.path.join(root, c))), None)
            if hit:
                problems.append(f'{rel} -> {hit}')
    return sorted(set(problems))


def repo_root(cwd):
    return git(['rev-parse', '--show-toplevel'], cwd).stdout.strip()


def normalize(root, cwd, path):
    """Chemin relatif à la racine du dépôt, en séparateurs `/`."""
    rel = os.path.relpath(os.path.abspath(os.path.join(cwd, path)), root)
    if rel in ('.', '..') or rel.startswith('..' + os.sep):
        raise CrewCommitError(f"{path} : hors du dépôt")
    return PurePosixPath(*rel.split(os.sep)).as_posix()


def patch_targets(text):
    """Chemins touchés par un diff unifié (en-têtes `--- ` suivi de `+++ `)."""
    lines = text.splitlines()
    targets = []
    for i, line in enumerate(lines[:-1]):
        if not (line.startswith('--- ') and lines[i + 1].startswith('+++ ')):
            continue
        for header in (line, lines[i + 1]):
            path = header[4:].split('\t')[0].strip()
            if path == '/dev/null':
                continue
            if path[:2] in ('a/', 'b/'):
                path = path[2:]
            if path not in targets:
                targets.append(path)
    return targets


def is_forbidden(rel):
    return rel.split('/')[0].lower() in FORBIDDEN_ROOTS


def check_path(root, rel):
    first = rel.split('/')[0]
    if is_forbidden(rel):
        raise CrewCommitError(f"{rel} : sous {first}/, jamais committé par un satellite")
    # Tout composant parent doit être un vrai dossier : un lien (`lnk/f` -> `real/f`) fait entrer un chemin parasite.
    parts = rel.split('/')
    for depth in range(1, len(parts)):
        if os.path.islink(os.path.join(root, *parts[:depth])):
            raise CrewCommitError(f"{rel} : passe par le lien symbolique {'/'.join(parts[:depth])}, refusé")
    full = os.path.join(root, rel)
    if os.path.islink(full):
        raise CrewCommitError(f"{rel} : lien symbolique, non géré par crew-commit")
    if os.path.isdir(full):
        raise CrewCommitError(f"{rel} : c'est un dossier, donner les fichiers")
    ignored = git(['check-ignore', '-q', '--', rel], root, check=False, literal=False)
    if ignored.returncode == 0:
        raise CrewCommitError(f"{rel} : ignoré par .gitignore")
    if ignored.returncode != 1:
        raise CrewCommitError(f"{rel} : vérification d'ignore impossible : {ignored.stderr.strip()}")
    in_head = git(['cat-file', '-e', f'HEAD:{rel}'], root, check=False).returncode == 0
    if not os.path.lexists(full) and not in_head:
        raise CrewCommitError(f"{rel} : inconnu (ni dans HEAD, ni sur le disque)")


def worktree_mode(full):
    return '100755' if os.access(full, os.X_OK) else '100644'


def index_blobs(root, names, env):
    """Texte de chaque chemin tel qu'il sera commité (index temporaire) ; un chemin supprimé est absent."""
    blobs = {}
    for rel in names:
        out = git(['cat-file', '-p', f':{rel}'], root, env=env, check=False, errors='replace')
        if out.returncode == 0:
            blobs[rel] = out.stdout
    return blobs


CHECKS_FILE = '.pair/crew-checks.json'
CONFIG_KEYS = {'version', 'gone-exclude', 'checks'}
CHECK_KEYS = {'name', 'run', 'when', 'timeout'}
DEFAULT_TIMEOUT = 600
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')
FINDING = re.compile(r'^([^\s:]\S*?):(\d+) : (.*)$')
OUTSIDE_SHOWN = 10
TAIL_LINES = 20
MAX_TIMEOUT = 86400
MAX_KEPT = 1000
MAX_LINE = 65536
OUTPUT_CAP = 64 * 1024 * 1024
WARNING_START = re.compile(r'^warning', re.I)
FAILURE_WORDS = re.compile(r'\b(?:errors?|fail(?:ed|ure|ures|s)?|fatal|panic(?:ked)?|traceback|exception|abort(?:ed)?|cannot|could not|killed|denied)\b',
                           re.I)


def _is_control(ch):
    return ch < ' ' or '\x7f' <= ch <= '\x9f' or ch in '  ' or '\ud800' <= ch <= '\udfff'


def esc(text):
    """Texte imprimable sur UNE ligne : caractère de contrôle (tabulation exceptée) ou substitut isolé rendu en \\xNN ou \\uNNNN."""
    return ''.join(f'\\x{ord(ch):02x}' if _is_control(ch) and ch != '\t' and ord(ch) < 256
                   else f'\\u{ord(ch):04x}' if _is_control(ch) and ch != '\t' else ch for ch in text)


def _is_clean_text(value):
    return isinstance(value, str) and bool(value) and not any(_is_control(ch) for ch in value)


def _is_text_list(value, allow_empty):
    return isinstance(value, list) and (allow_empty or value) and all(_is_clean_text(v) for v in value)


def _no_duplicate_keys(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f'clé en double : {key}')
        found[key] = value
    return found


def _reject_constant(name):
    raise ValueError(f'valeur non autorisée : {name}')


def finding_key(root, path):
    """Forme comparable d'un chemin de constat (séparateurs, `.`, `..`, absolu sous la racine, casse) ; None = hors du dépôt."""
    path = path.replace('\\', '/')
    if os.path.isabs(path):
        try:
            path = os.path.relpath(os.path.realpath(path), os.path.realpath(root)).replace(os.sep, '/')
        except ValueError:
            return None
    path = posixpath.normpath(path)
    if path in ('.', '..') or path.startswith('../'):
        return None
    return path.casefold()


def load_config(root):
    """Lit .pair/crew-checks.json (strict) : renvoie (globs gone-exclude, contrôles). Fichier absent = ([], []).

    Toute irrégularité (JSON invalide, clé inconnue, version autre que 1, forme inattendue, nom en double)
    est un refus : une faute de frappe ne doit jamais désactiver un contrôle en silence.
    """
    path = os.path.join(root, *CHECKS_FILE.split('/'))
    if not os.path.lexists(path):
        return [], []
    try:
        with open(path, encoding='utf-8-sig') as fh:
            data = json.load(fh, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
    except (OSError, ValueError, RecursionError) as err:
        raise CrewCommitError(f'{CHECKS_FILE} illisible : {err}') from err

    def refuse(detail):
        raise CrewCommitError(f'{CHECKS_FILE} : {detail}')

    if not isinstance(data, dict):
        refuse("l'objet racine est attendu")
    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        refuse(f'clé inconnue : {", ".join(unknown)}')
    if type(data.get('version')) is not int or data['version'] != 1:
        refuse('"version": 1 est attendue')
    excludes = data.get('gone-exclude', [])
    if not _is_text_list(excludes, True):
        refuse('"gone-exclude" doit être une liste de globs (texte non vide)')
    raw_checks = data.get('checks', [])
    if not isinstance(raw_checks, list):
        refuse('"checks" doit être une liste')
    checks = []
    for entry in raw_checks:
        if not isinstance(entry, dict):
            refuse('chaque contrôle doit être un objet')
        unknown = sorted(set(entry) - CHECK_KEYS)
        if unknown:
            refuse(f'clé inconnue dans un contrôle : {", ".join(unknown)}')
        name = entry.get('name')
        if not _is_clean_text(name):
            refuse('chaque contrôle a un "name" (texte non vide, sans caractère de contrôle)')
        if any(name == c['name'] for c in checks):
            refuse(f'nom en double : {name}')
        if not _is_text_list(entry.get('run'), False):
            refuse(f'{name} : "run" doit être une liste non vide d\'arguments (jamais une chaîne shell)')
        when = entry.get('when')
        if when is not None and not _is_text_list(when, False):
            refuse(f'{name} : "when" doit être une liste non vide de globs')
        timeout = entry.get('timeout', DEFAULT_TIMEOUT)
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0 or timeout > MAX_TIMEOUT
                or not math.isfinite(timeout)):
            refuse(f'{name} : "timeout" doit être un nombre fini de secondes, de 0 exclu à {MAX_TIMEOUT}')
        checks.append({'name': name, 'run': entry['run'], 'when': when, 'timeout': timeout})
    return excludes, checks


def kill_tree(proc):
    """Tue le contrôle et ses descendants (groupe de processus sous POSIX, taskkill sous Windows), puis vide ses tubes."""
    if hasattr(os, 'killpg'):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    else:
        try:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


class OutputScan:
    """Lecture en flux de la sortie d'un contrôle, à mémoire bornée (20 dernières lignes, MAX_KEPT constats, OUTPUT_CAP octets).

    Un constat (`chemin:ligne : texte`) compte s'il vise un chemin listé ou si son texte ne commence pas par
    `warning` ; seul un avertissement hors chemins listés est compté à part. Une ligne illisible qui contient un mot
    d'échec (FAILURE_WORDS, mots entiers) compte comme constat, de même qu'une ligne de plus de MAX_LINE octets.
    """

    def __init__(self, root, listed):
        self.root = root
        self.listed = listed
        self.tail = collections.deque(maxlen=TAIL_LINES)
        self.inside, self.n_inside = [], 0
        self.outside, self.n_outside = [], 0
        self.partial = b''
        self.long = False
        self.total = 0
        self.overflow = False

    def feed(self, chunk):
        self.total += len(chunk)
        if self.total > OUTPUT_CAP:
            self.overflow = True
            return
        *pieces, last = (self.partial + chunk).split(b'\n')
        for piece in pieces:
            if self.long:
                self.long = False
                continue
            self.raw_line(piece)
        if self.long:
            last = b''
        elif len(last) > MAX_LINE:
            self.count_inside(f'  (illisible) ligne de plus de {MAX_LINE} octets, non analysée')
            self.long = True
            last = b''
        self.partial = last

    def finish(self):
        if self.partial and not self.long:
            self.raw_line(self.partial)
        self.partial = b''

    def raw_line(self, raw):
        text = ANSI.sub('', raw.decode('utf-8', 'replace'))
        for line in text.splitlines():
            self.line(line.strip())

    def count_inside(self, rendered):
        self.n_inside += 1
        if len(self.inside) < MAX_KEPT:
            self.inside.append(rendered)

    def line(self, text):
        if not text:
            return
        self.tail.append(text)
        found = FINDING.match(text)
        if found:
            path, number, message = found.group(1), found.group(2), found.group(3).strip()
            shown = f'{esc(path)}:{number} : {esc(message[:120])}'
            if finding_key(self.root, path) in self.listed or not WARNING_START.match(message):
                self.count_inside(f'  {shown}')
            else:
                self.n_outside += 1
                if len(self.outside) < OUTSIDE_SHOWN:
                    self.outside.append(f'  (hors chemins) {shown}')
        elif FAILURE_WORDS.search(text):
            self.count_inside(f'  (illisible) {esc(text[:160])}')


def run_check(root, check, names):
    """Lance un contrôle de projet. Renvoie (constats comptés, constats hors chemins, lignes de détail).

    Code 0 = rien à compter. Code non nul : voir OutputScan pour ce qui compte ; aucun constat ni avertissement
    lisible, délai dépassé, sortie de plus de OUTPUT_CAP octets ou commande introuvable = 1 constat (jamais un PASS).
    La sortie (standard et d'erreur réunies) est lue en flux par un thread : le délai reste appliqué si le
    contrôle écrit sans fin. Chaque contrôle tourne dans son propre groupe de processus (POSIX), tué en entier
    au délai ; sous Windows, arrêt de l'arborescence au mieux (taskkill). Un contrôle qui crée sa propre session
    (setsid) échappe à cet arrêt.
    """
    env = {**os.environ, 'CREW_CHECK_PATHS': '\n'.join(names)}
    own_group = {'start_new_session': True} if hasattr(os, 'killpg') else {}
    try:
        proc = subprocess.Popen(check['run'], cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, **own_group)
    except (OSError, ValueError) as err:
        return 1, 0, [f"  commande introuvable ou non exécutable : {esc(check['run'][0])} ({esc(str(getattr(err, 'strerror', None) or err))})"]
    scan = OutputScan(root, {n.casefold() for n in names})

    def read_all():
        try:
            while True:
                chunk = proc.stdout.read1(65536)
                if not chunk:
                    return
                scan.feed(chunk)
                if scan.overflow:
                    return
        except (OSError, ValueError):
            return

    reader = threading.Thread(target=read_all, daemon=True)
    reader.start()
    deadline = time.monotonic() + check['timeout']
    try:
        reader.join(check['timeout'])
        if scan.overflow:
            kill_tree(proc)
            reader.join(5)
            return 1, 0, [f'  sortie trop volumineuse (plus de {OUTPUT_CAP // (1024 * 1024)} Mio), contrôle arrêté']
        if reader.is_alive():
            kill_tree(proc)
            reader.join(5)
            return 1, 0, [f"  délai dépassé ({check['timeout']} s)"]
        try:
            proc.wait(timeout=max(deadline - time.monotonic(), 0.05))
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            return 1, 0, [f"  délai dépassé ({check['timeout']} s)"]
    except BaseException:
        kill_tree(proc)
        raise
    finally:
        if not reader.is_alive():
            proc.stdout.close()
    scan.finish()
    if proc.returncode == 0:
        return 0, 0, []
    if not scan.n_inside and not scan.n_outside:
        return 1, 0, [f'  code {proc.returncode} sans constat lisible, {len(scan.tail)} dernière(s) ligne(s) :'] + [
            f'    {esc(line[:160])}' for line in scan.tail]
    lines = list(scan.inside)
    if scan.n_inside > len(scan.inside):
        lines.append(f'  ... et {scan.n_inside - len(scan.inside)} constat(s) de plus, non affichés')
    if proc.returncode < 0:
        lines.append(f'  terminé par le signal {-proc.returncode}')
    return scan.n_inside or (1 if proc.returncode < 0 else 0), scan.n_outside, lines + scan.outside


def check_section(root, check, names, skip):
    """Section d'un contrôle de projet : renvoie (lignes à imprimer, constats comptés)."""
    if check['name'] in skip:
        return [f"[{check['name']}] SKIP (--skip)"], 0
    if check['when'] is not None and not any(fnmatch.fnmatchcase(n, g) for n in names for g in check['when']):
        return [f"[{check['name']}] SKIP (hors chemins)"], 0
    count, outside, lines = run_check(root, check, names)
    head = f"[{check['name']}] " + (f'FAIL ({count})' if count else 'PASS') + (f' · hors chemins listés : {outside}' if outside else '')
    return [head, *lines], count


def gone_hits(root, symbol, env, excludes):
    """Occurrences restantes de `symbol` (mot entier) dans l'index temporaire : liste de (chemin, ligne, texte)."""
    if not symbol.strip():
        raise CrewCommitError('--gone : symbole vide')
    if '\n' in symbol or '\r' in symbol:
        raise CrewCommitError('--gone : le symbole ne peut pas contenir de saut de ligne')
    neutral = ['-c', 'color.ui=false', '-c', 'color.grep=false', '-c', 'grep.column=false', '-c', 'grep.lineNumber=false',
               '-c', 'grep.patternType=fixed', '-c', 'grep.extendedRegexp=false', '-c', 'grep.fullName=false',
               '-c', 'core.quotepath=false']
    out = git([*neutral, 'grep', '--no-color', '--cached', '-I', '-n', '-w', '-F', '-z', '-e', symbol], root, env=env,
              check=False, errors='replace')
    if out.returncode not in (0, 1):
        raise CrewCommitError(f"git grep a échoué : {(out.stderr or out.stdout).strip()}")
    hits = []
    for line in out.stdout.split('\n'):
        if not line:
            continue
        fields = line.split('\0', 2)
        if len(fields) != 3 or not fields[1].isdigit():
            raise CrewCommitError(f"git grep : ligne de sortie incomprise, contrôle --gone abandonné : {line[:80]!r}")
        path, number, text = fields
        if any(fnmatch.fnmatchcase(path, glob) for glob in excludes):
            continue
        hits.append((path, int(number), text.strip()))
    seen = {h[0] for h in hits}
    listed = git([*neutral, 'grep', '--no-color', '--cached', '--text', '-l', '-w', '-F', '-z', '-e', symbol], root, env=env,
                 check=False, errors='replace')
    if listed.returncode not in (0, 1):
        raise CrewCommitError(f"git grep a échoué : {(listed.stderr or listed.stdout).strip()}")
    word = re.compile(r'(?<![A-Za-z0-9_])' + re.escape(symbol) + r'(?![A-Za-z0-9_])')
    extra = False
    for path in sorted(n for n in listed.stdout.split('\0') if n):
        if path in seen or any(fnmatch.fnmatchcase(path, glob) for glob in excludes):
            continue
        blob = git(['cat-file', '-p', f':{path}'], root, env=env, check=False, errors='replace').stdout
        if '\0' in blob[:8000]:
            continue
        for number, text in enumerate(blob.split('\n'), 1):
            if word.search(text):
                hits.append((path, number, text.strip()))
                extra = True
    if extra:
        hits.sort(key=lambda h: (h[0], h[1]))
    return hits


def commit_paths(root, message, rels, patch_texts=(), dry_run=False, before_update=None, allow_untracked_imports=False, check=False,
                 gone=(), report=None, excludes=()):
    """Construit et écrit le commit des seuls `rels`. Renvoie (hash, noms) ; hash None en dry-run.

    `before_update` est un point d'injection pour les tests (simule un HEAD qui bouge).
    `check` : n'écrit rien, renvoie (None, noms, diff -U0 de l'index temporaire) pour added_comments.
    `report` (avec `check`) : dict rempli avec `blobs` (texte des chemins listés après commit) et `gone`
    (par symbole de `gone`, occurrences restantes dans l'arbre de l'index temporaire).
    """
    if not rels:
        raise CrewCommitError('liste de chemins vide : rien à committer')
    if not message.strip():
        raise CrewCommitError('message de commit vide')
    if len(set(rels)) != len(rels):
        raise CrewCommitError('chemin en double dans la liste')

    head = git(['rev-parse', '--verify', 'HEAD'], root).stdout.strip()

    patched = set()
    for text in patch_texts:
        targets = patch_targets(text)
        if not targets:
            raise CrewCommitError('patch sans chemin reconnaissable (en-têtes --- / +++ absents)')
        for target in targets:
            if target not in rels:
                raise CrewCommitError(f"le patch touche {target}, absent de la liste demandée")
            patched.add(target)

    for rel in rels:
        check_path(root, rel)

    # Verrou de l'index partagé : refus AVANT toute écriture. Un verrou n'est jamais supprimé ici.
    index_file = os.path.join(root, git(['rev-parse', '--git-path', 'index'], root).stdout.strip())
    if os.path.exists(index_file + '.lock'):
        raise CrewCommitError(
            "verrou d'index présent (.git/index.lock : une autre session est peut-être en train d'indexer). "
            "Rien n'a été écrit : relancer dans un instant. Ne pas supprimer le verrou."
        )

    tmpdir = tempfile.mkdtemp(prefix='crew-commit-')
    try:
        env = {**os.environ, 'GIT_INDEX_FILE': os.path.join(tmpdir, 'index')}
        git(['read-tree', head], root, env=env)

        for rel in rels:
            if rel in patched:
                continue
            full = os.path.join(root, rel)
            if os.path.lexists(full):
                sha = git(['hash-object', '-w', '--', rel], root).stdout.strip()
                git(['update-index', '--add', '--cacheinfo', f'{worktree_mode(full)},{sha},{rel}'], root, env=env)
            else:
                git(['update-index', '--force-remove', '--', rel], root, env=env)

        for text in patch_texts:
            git(['apply', '--cached', '--recount', '-'], root, env=env, input_text=text)

        # --no-renames : un renommage liste l'ancien ET le nouveau chemin (défaut 3 de l'audit).
        staged = [n for n in git(['diff', '--cached', '--no-renames', '--name-only', '-z'], root, env=env).stdout.split('\0') if n]
        if set(staged) != set(rels):
            missing = sorted(set(rels) - set(staged))
            extra = sorted(set(staged) - set(rels))
            raise CrewCommitError(
                'la liste indexée ne correspond pas à la demande'
                + (f' ; sans changement : {", ".join(missing)}' if missing else '')
                + (f' ; en trop : {", ".join(extra)}' if extra else '')
                + ' ; rien n\'a été écrit'
            )

        if check:
            diff = git(['-c', 'core.quotepath=false', '-c', 'diff.interHunkContext=0', 'diff', '--cached', '--no-renames', '--text',
                        '-U0', '--no-color', '--no-ext-diff', '--no-textconv', '--src-prefix=a/', '--dst-prefix=b/'], root,
                       env={k: v for k, v in env.items() if k != 'GIT_DIFF_OPTS'}, errors='replace').stdout
            if report is not None:
                report['blobs'] = index_blobs(root, staged, env)
                report['gone'] = [(symbol, gone_hits(root, symbol, env, excludes)) for symbol in gone]
            return None, sorted(staged), diff

        imports = untracked_imports(root, staged, env)
        if imports and not dry_run and not allow_untracked_imports:
            raise CrewCommitError(
                'imports relatifs vers des fichiers non suivis (cassés pour les autres) : '
                + '; '.join(imports)
                + " ; ajouter ces fichiers à la liste, ou --allow-untracked-imports. Rien n'a été écrit"
            )

        if dry_run:
            stat = git(['diff', '--cached', '--no-renames', '--stat'], root, env=env).stdout
            if imports:
                stat += f'imports relatifs vers des fichiers non suivis ({len(imports)}) :\n' + ''.join(f'  {i}\n' for i in imports)
            return None, sorted(staged), stat

        if run_hook(root, 'pre-commit', env=env):
            after = [n for n in git(['diff', '--cached', '--no-renames', '--name-only', '-z'], root, env=env).stdout.split('\0') if n]
            if set(after) != set(rels):
                changed = sorted(set(after) ^ set(rels))
                raise CrewCommitError(
                    f"le hook pre-commit a changé la liste indexée ({', '.join(changed)}) : rien n'a été écrit"
                )
        message_file = os.path.join(tmpdir, 'COMMIT_EDITMSG')
        with open(message_file, 'w', encoding='utf-8', newline='') as fh:
            fh.write(message.rstrip('\n') + '\n')
        if run_hook(root, 'commit-msg', args=(message_file,), env=env):
            with open(message_file, encoding='utf-8', newline='') as fh:
                message = fh.read()
            if not message.strip():
                raise CrewCommitError("le hook commit-msg a vidé le message : rien n'a été écrit")

        tree = git(['write-tree'], root, env=env).stdout.strip()
        new = git(['commit-tree', tree, '-p', head, '-F', '-'], root, input_text=message.rstrip('\n') + '\n').stdout.strip()

        if before_update is not None:
            before_update()
        update = git(['update-ref', '-m', 'crew-commit', 'HEAD', new, head], root, check=False)
        if update.returncode != 0:
            raise CrewCommitError(
                "HEAD a bougé pendant l'opération : aucun commit écrit. Relancer crew-commit.py "
                "(une seule fois) avec la même liste."
            )

        # Réalignement de l'index partagé, limité aux chemins commités (jamais de reset global).
        # Échec ici = commit DÉJÀ écrit : on le dit, on donne le hash et la commande, on ne touche pas au verrou.
        try:
            git(['reset', '-q', '--', *rels], root)
        except CrewCommitError as err:
            raise CommitWrittenError(new, rels, str(err)) from err
        return new, sorted(staged), None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def untracked_notice(root, rels):
    """Fichiers non suivis non listés : ils ne sont PAS commités. Signalés, pas refusés."""
    out = git(['ls-files', '--others', '--exclude-standard', '-z'], root).stdout.split('\0')
    listed = set(rels)
    return [p for p in out if p and p not in listed and not is_forbidden(p)]


C_STYLE = {'.rs', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.mts', '.cts', '.vue', '.svelte', '.css', '.scss', '.less',
           '.go', '.java', '.kt', '.swift', '.c', '.h', '.cc', '.cpp', '.hpp', '.cs', '.php'}
HASH_STYLE = {'.py', '.pyi', '.sh', '.bash', '.zsh', '.rb'}
HASH_NAMES = {'dockerfile', 'makefile'}
HTML_STYLE = {'.vue', '.svelte', '.html'}
DIRECTIVE = re.compile(
    r'^(?://+|/\*+|#|<!--)\s*(?:eslint-(?:disable|enable|env)|@ts-|@vitest|prettier-ignore|biome-ignore|istanbul|c8 ignore|'
    r'SAFETY:|noqa\b|type:|pragma\b|pylint:|fmt:|<reference\b|go:|\+build|-\*-|shellcheck|ruff:|mypy:|pyright:|isort:|'
    r'rubocop:|swiftlint:)', re.I)
HUNK = re.compile(r'^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@')


def _diff_path(header):
    """Chemin d'un en-tête `+++ b/...` ; None pour /dev/null (fichier supprimé)."""
    path = header[4:].split('\t')[0].strip()
    if path == '/dev/null':
        return None
    path = path.strip('"')
    return path[2:] if path.startswith('b/') else path


def open_block(text, upto, ext):
    """Bloc ouvert après les `upto` premières lignes de `text` : 'c' (`/* */`), 'html' (`<!-- -->`) ou None."""
    head = '\n'.join(text.split('\n')[:upto])
    states = []
    for kind, opener, closer, exts in (('c', '/*', '*/', C_STYLE), ('html', '<!--', '-->', HTML_STYLE)):
        if ext not in exts:
            continue
        pos = 0
        inside = False
        while True:
            marker = closer if inside else opener
            hit = head.find(marker, pos)
            if hit < 0:
                break
            inside = not inside
            pos = hit + len(marker)
        if inside:
            states.append(kind)
    return states[0] if states else None


def added_comments(diff_text, blobs=None):
    """Commentaires AJOUTÉS (règle 26) d'un `git diff -U0` : liste de (chemin, ligne, texte).

    Une ligne ajoutée est un commentaire si, espaces retirés, elle commence par le marqueur
    du langage (par extension) ; un bloc `/* ... */` ou `<!-- ... -->` compte jusqu'à sa fin.
    Les directives d'outils (DIRECTIVE) et les lignes de code existantes ne sont pas signalées.
    `blobs` : {chemin: texte du fichier après commit}. Il sert à savoir si un hunk démarre DANS un bloc déjà
    ouvert : le texte est balayé jusqu'à la ligne qui précède le hunk. Sans blob pour un chemin, l'état de départ
    est « hors bloc ».
    Limites : un commentaire en fin de ligne de code et un docstring Python ne sont pas vus ; un `#` ou `//` en
    tête de ligne d'une chaîne multi-lignes est signalé à tort ; un `/*` ou `<!--` dans une chaîne avant le hunk
    peut faire croire à un bloc ouvert (ligne de code signalée à tort).
    """
    blobs = blobs or {}
    found = []
    path = None
    ext = ''
    in_hunk = False
    block = None
    line_no = 0
    for raw in diff_text.split('\n'):
        if raw.startswith('diff --git '):
            path, ext, in_hunk, block = None, '', False, None
            continue
        if not in_hunk and raw.startswith('+++ '):
            path = _diff_path(raw)
            ext = os.path.splitext(path)[1].lower() if path else ''
            if path and os.path.basename(path).lower() in HASH_NAMES:
                ext = '.sh'
            continue
        hunk = HUNK.match(raw)
        if hunk:
            line_no = int(hunk.group(1))
            in_hunk = True
            block = open_block(blobs[path], line_no - 1, ext) if path in blobs else None
            continue
        if not in_hunk or path is None:
            continue
        if raw.startswith('-') or raw.startswith('\\'):
            continue
        if not raw.startswith('+'):
            line_no += 1
            continue
        text = raw[1:]
        s = text.strip()
        flagged = False
        if block == 'c':
            flagged = True
            if '*/' in s:
                block = None
        elif block == 'html':
            flagged = True
            if '-->' in s:
                block = None
        elif ext in C_STYLE and s.startswith('/*'):
            flagged = not DIRECTIVE.match(s)
            if '*/' not in s[2:]:
                block = 'c'
        elif ext in C_STYLE and s.startswith('//'):
            flagged = not DIRECTIVE.match(s)
        elif ext in HTML_STYLE and s.startswith('<!--'):
            flagged = not DIRECTIVE.match(s)
            if '-->' not in s[4:]:
                block = 'html'
        elif ext in HASH_STYLE and s.startswith('#') and not s.startswith('#!'):
            flagged = not DIRECTIVE.match(s)
        if flagged:
            found.append((path, line_no, s))
        line_no += 1
    return found


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description='Commit atomique par index temporaire (satellites).')
    parser.add_argument('-m', dest='messages', action='append', default=[], help='message (répétable : trailers)')
    parser.add_argument('--patch', dest='patches', action='append', default=[], help='diff à appliquer (répétable)')
    parser.add_argument('--require-ticket', action='store_true', help="ancien nom du comportement par défaut, sans effet")
    parser.add_argument('--no-ticket', action='store_true', help="accepte un message sans id de ticket (règles du projet)")
    parser.add_argument('--allow-untracked-imports', action='store_true', help='accepte les imports relatifs vers des fichiers non suivis')
    parser.add_argument('--dry-run', action='store_true', help='affiche sans écrire')
    parser.add_argument('--check', action='store_true', help="contrôle avant audit : commentaires ajoutés (règle 26), n'écrit rien")
    parser.add_argument('--gone', dest='gone', action='append', default=[], metavar='SYMBOLE',
                        help="avec --check : symbole retiré qui ne doit plus apparaître (répétable)")
    parser.add_argument('--skip', dest='skip', action='append', default=[], metavar='NOM',
                        help="avec --check : saute un contrôle de projet (montré dans la sortie, répétable)")
    parser.add_argument('paths', nargs='*', help='chemins à committer, et seulement ceux-là')
    args = parser.parse_args(argv)

    if (args.gone or args.skip) and not args.check:
        print("crew-commit : --gone et --skip ne s'utilisent qu'avec --check", file=sys.stderr)
        return 2

    try:
        if not args.messages and not args.check:
            raise CrewCommitError('message manquant (-m)')
        if not args.paths:
            raise CrewCommitError('liste de chemins vide : rien à committer')
        cwd = os.getcwd()
        root = repo_root(cwd)
        rels = [normalize(root, cwd, p) for p in args.paths]
        patch_texts = []
        for patch in args.patches:
            # newline='' : garder les CRLF du patch tels quels (défaut 8 de l'audit).
            with open(os.path.join(cwd, patch), encoding='utf-8', newline='') as fh:
                patch_texts.append(fh.read())
        message = '\n\n'.join(args.messages) or 'check'
        if not args.no_ticket and not args.check:
            require_ticket(message, issue_prefix(root))

        if args.check:
            excludes, checks = load_config(root)
            unknown_skips = sorted(set(args.skip) - {c['name'] for c in checks})
            if unknown_skips:
                raise CrewCommitError(f'--skip : contrôle inconnu : {", ".join(unknown_skips)}')
            report = {}
            _, names, diff = commit_paths(root, message, rels, patch_texts, check=True, gone=args.gone, report=report,
                                          excludes=excludes)
            comments = added_comments(diff, report['blobs'])
            total = len(comments) + sum(len(hits) for _, hits in report['gone'])
            print(f"crew-commit --check : commentaires ajoutés (règle 26), {len(names)} fichier(s) : {esc(', '.join(names))}")
            sections = bool(checks)
            if sections:
                print('[commentaires] ' + (f'FAIL ({len(comments)})' if comments else 'PASS'))
            for path, line_no, text in comments:
                print(('  ' if sections else '') + f'{esc(path)}:{line_no} : {esc(text[:120])}')
            for symbol, hits in report['gone']:
                print(f'[gone:{esc(symbol)}] ' + (f'FAIL ({len(hits)})' if hits else 'PASS'))
                for path, line_no, text in hits:
                    print(f'  {esc(path)}:{line_no} : {esc(text[:120])}')
            for check in checks:
                lines, count = check_section(root, check, names, args.skip)
                total += count
                print('\n'.join(lines))
            print('check: PASS' if not total else f'check: FAIL ({total})')
            return 1 if total else 0

        new, names, stat = commit_paths(root, message, rels, patch_texts, dry_run=args.dry_run,
                                       allow_untracked_imports=args.allow_untracked_imports)
        others = untracked_notice(root, rels)
        if new is None:
            print('crew-commit (dry-run) : rien n\'est écrit. Serait commité :')
            print('\n'.join(f'  {n}' for n in names))
            print(stat, end='')
            print(f'non suivis non listés, non commités : {len(others)}')
            return 0

        if others:
            print(f"crew-commit : non suivis non listés, non commités ({len(others)}) : {', '.join(others[:5])}"
                  + (' ...' if len(others) > 5 else ''), file=sys.stderr)
        print(git(['show', '--stat', '--no-renames', new], root).stdout, end='')
        # Hash du commit créé (et non HEAD relu) : une autre session peut avoir avancé HEAD entre-temps (défaut 4).
        print(git(['rev-parse', '--short', new], root).stdout.strip())
        return 0
    except CrewCommitError as err:
        print(f'crew-commit : {err}', file=sys.stderr)
        return 2 if args.check else 1


if __name__ == '__main__':
    sys.exit(main())
