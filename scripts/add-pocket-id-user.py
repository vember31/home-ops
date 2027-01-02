#!/usr/bin/env python3
"""Add a new Pocket ID user to the GitOps manifests.

Prompts for the user's details, creates the PocketIDUser + ExternalSecret
manifests, updates the users kustomization and selected PocketIDUserGroup
resources, and pushes the minified JSON to the project's GitLab CI/CD
variables via the GitLab REST API (using the same PAT as external-secrets).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
POCKET_ID_DIR = (
    REPO_ROOT / "kubernetes" / "apps" / "security" / "pocket-id-operator"
)
USERS_DIR = POCKET_ID_DIR / "users"
GROUPS_DIR = POCKET_ID_DIR / "groups"
GITLAB_STORE_PATH = (
    REPO_ROOT
    / "kubernetes"
    / "apps"
    / "kube-system"
    / "external-secrets"
    / "stores"
    / "gitlab-cluster-secret-store.yaml"
)
GITLAB_PROJECT_ID_RE = re.compile(
    r'^\s*projectID:\s*"?(\d+)"?\s*$', re.MULTILINE
)

SCHEMA_USER = (
    "https://raw.githubusercontent.com/aclerici38/pocket-id-operator/"
    "v1.3.0/dist/schemas/pocketiduser_v1alpha1.json"
)
SCHEMA_EXTERNALSECRET = (
    "https://k8s-schemas.home-operations.com/"
    "external-secrets.io/externalsecret_v1.json"
)
SCHEMA_KUSTOMIZATION = "https://json.schemastore.org/kustomization"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INITIALS_RE = re.compile(r"^[a-z][a-z0-9]*$")
GITLAB_URL = os.environ.get("GITLAB_URL", "https://gitlab.com").rstrip("/")


@dataclass
class Group:
    name: str
    friendly_name: str
    path: Path
    members: list[str]


class GitlabError(Exception):
    """Raised when the GitLab API cannot be used for a variable change."""


def ask(label: str) -> str:
    try:
        return input(label)
    except (EOFError, KeyboardInterrupt):
        print("\nAborted.")
        raise SystemExit(130)


def prompt(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        value = ask(f"{label}{suffix}: ").strip()
        if value == "" and default is not None:
            value = default
        if value:
            return value
        print("  This value is required.")


def prompt_bool(label: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        value = ask(f"{label} [{hint}]: ").strip().lower()
        if value == "":
            return default
        if value in ("y", "yes", "true", "1"):
            return True
        if value in ("n", "no", "false", "0"):
            return False
        print("  Please answer y or n.")


def extract_user_refs(text: str) -> list[str]:
    members: list[str] = []
    in_refs = False
    ref_indent = 0
    for line in text.splitlines():
        if not in_refs:
            m = re.match(r"^(\s*)userRefs:\s*(?:#.*)?$", line)
            if m:
                in_refs = True
                ref_indent = len(m.group(1))
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = re.match(r"^(\s*)-\s+name:\s*([^\s#]+)\s*$", line)
        if m and len(m.group(1)) >= ref_indent:
            members.append(m.group(2))
            continue
        break
    return members


def load_groups() -> list[Group]:
    if not GROUPS_DIR.is_dir():
        raise SystemExit(f"Groups directory not found: {GROUPS_DIR}")

    groups: list[Group] = []
    for path in sorted(GROUPS_DIR.glob("*.yaml")):
        if path.name == "kustomization.yaml":
            continue
        text = path.read_text(encoding="utf-8")
        name_match = re.search(r"^  name:\s*(\S+)\s*$", text, re.MULTILINE)
        friendly_match = re.search(
            r"^  friendlyName:\s*(.+?)\s*$", text, re.MULTILINE
        )
        if not name_match or not friendly_match:
            raise SystemExit(f"Could not parse group metadata in {path}")
        groups.append(
            Group(
                name=name_match.group(1),
                friendly_name=friendly_match.group(1).strip("\"'"),
                path=path,
                members=extract_user_refs(text),
            )
        )
    return groups


def prompt_initials() -> str:
    while True:
        initials = prompt("Initials (lowercase, used for folder/resource name)").lower()
        if not INITIALS_RE.fullmatch(initials):
            print("  Use lowercase letters/digits, starting with a letter (e.g. jd).")
            continue
        if initials == "template":
            print("  'template' is reserved.")
            continue
        if (USERS_DIR / initials).exists():
            print(f"  User '{initials}' already exists at {USERS_DIR / initials}.")
            continue
        return initials


def prompt_groups(groups: list[Group], is_admin: bool) -> list[str]:
    print("\nAvailable groups:")
    for index, group in enumerate(groups, start=1):
        members = ", ".join(group.members) if group.members else "none"
        print(
            f"  {index:>2}) {group.name:<18} {group.friendly_name} (members: {members})"
        )

    default_groups = (
        ["admins"] if is_admin and any(g.name == "admins" for g in groups) else []
    )
    default_hint = ",".join(default_groups) if default_groups else "none"

    lookup: dict[str, str] = {}
    for index, group in enumerate(groups, start=1):
        lookup[str(index)] = group.name
        lookup[group.name.lower()] = group.name
        lookup[group.friendly_name.lower()] = group.name
        if group.name.endswith("-users"):
            short = group.name[: -len("-users")]
            lookup.setdefault(short.lower(), group.name)

    while True:
        raw = ask(
            "Groups (comma-separated names/numbers, 'none', "
            f"Enter for {default_hint}): "
        ).strip()
        if raw == "":
            selected = set(default_groups)
        elif raw.lower() in ("none", "-", "0"):
            selected = set()
        else:
            bad: list[str] = []
            selected = set()
            for token in re.split(r"[,\s]+", raw):
                if not token:
                    continue
                key = token.lower()
                if key in lookup:
                    selected.add(lookup[key])
                else:
                    bad.append(token)
            if bad:
                print(f"  Unknown group(s): {', '.join(bad)}")
                continue

        order = {group.name: index for index, group in enumerate(groups)}
        return sorted(selected, key=lambda name: order.get(name, len(order)))


def add_member_to_group(text: str, username: str) -> str:
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        m = re.match(r"^(\s*)userRefs:\s*(.*?)\s*$", line.rstrip("\r\n"))
        if not m:
            continue

        base_indent = len(m.group(1))
        rest = m.group(2).split("#", 1)[0].strip()
        if rest == "[]":
            indent = " " * (base_indent + 2)
            newline = "\r\n" if line.endswith("\r\n") else "\n"
            lines[index] = f"{m.group(1)}userRefs:{newline}{indent}- name: {username}{newline}"
            return "".join(lines)
        if rest:
            raise ValueError(f"Unsupported inline userRefs value: {rest!r}")

        items: list[tuple[str, int, int]] = []
        cursor = index + 1
        while cursor < len(lines):
            candidate = lines[cursor]
            stripped = candidate.strip()
            if not stripped or stripped.startswith("#"):
                cursor += 1
                continue
            item_match = re.match(
                r"^(\s*)-\s+name:\s*([^\s#]+)\s*$", candidate.rstrip("\r\n")
            )
            if item_match and len(item_match.group(1)) > base_indent:
                items.append(
                    (
                        item_match.group(2),
                        cursor,
                        len(item_match.group(1)),
                    )
                )
                cursor += 1
                continue
            break

        names = [name for name, _, _ in items]
        if username in names:
            return text

        item_indent = items[0][2] if items else base_indent + 2
        newline = "\r\n" if line.endswith("\r\n") else "\n"
        new_line = f"{' ' * item_indent}- name: {username}{newline}"

        insert_at = None
        for name, line_index, _ in items:
            if name > username:
                insert_at = line_index
                break
        if insert_at is None:
            insert_at = items[-1][1] + 1 if items else index + 1

        lines.insert(insert_at, new_line)
        return "".join(lines)

    raise ValueError("no userRefs block found")


def add_user_to_users_kustomization(text: str, username: str) -> str:
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if not re.match(r"^resources:\s*$", line.rstrip("\r\n")):
            continue

        items: list[tuple[str, int]] = []
        cursor = index + 1
        while cursor < len(lines):
            candidate = lines[cursor]
            stripped = candidate.strip()
            if not stripped or stripped.startswith("#"):
                cursor += 1
                continue
            item_match = re.match(
                r"^  -\s+\./([^\s#]+)\s*$", candidate.rstrip("\r\n")
            )
            if item_match:
                items.append((item_match.group(1), cursor))
                cursor += 1
                continue
            break

        if any(name == username for name, _ in items):
            return text

        newline = "\r\n" if line.endswith("\r\n") else "\n"
        new_line = f"  - ./{username}{newline}"
        insert_at = None
        for name, line_index in items:
            if name > username:
                insert_at = line_index
                break
        if insert_at is None:
            insert_at = items[-1][1] + 1 if items else index + 1
        lines.insert(insert_at, new_line)
        return "".join(lines)

    raise ValueError("no resources list found")


def render_user_yaml(initials: str, admin: bool, locale: str) -> str:
    admin_value = "true" if admin else "false"
    return f"""---
# yaml-language-server: $schema={SCHEMA_USER}
apiVersion: pocketid.internal/v1alpha1
kind: PocketIDUser
metadata:
  name: {initials}
  namespace: security
spec:
  userInfoSecretRef:
    name: pocket-id-{initials}-user-info
  admin: {admin_value}
  locale: {locale}
  # Leave emailVerified unset so Pocket ID manages email verification.
  loginCodeOnCreate: false
"""


def render_externalsecret_yaml(initials: str) -> str:
    return f"""---
# yaml-language-server: $schema={SCHEMA_EXTERNALSECRET}
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: pocket-id-{initials}-user-info
  namespace: security
spec:
  secretStoreRef:
    name: gitlab-secret-store
    kind: ClusterSecretStore
  refreshInterval: 1h
  target:
    name: pocket-id-{initials}-user-info
    creationPolicy: Owner
    template:
      data:
        username: "{{{{ .USERNAME }}}}"
        firstName: "{{{{ .FIRST_NAME }}}}"
        lastName: "{{{{ .LAST_NAME }}}}"
        email: "{{{{ .EMAIL }}}}"
        displayName: "{{{{ .DISPLAY_NAME }}}}"
  dataFrom:
    - extract:
        key: pocket_id_users_{initials}
"""


def render_kustomization_yaml() -> str:
    return f"""---
# yaml-language-server: $schema={SCHEMA_KUSTOMIZATION}
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ./externalsecret.yaml
  - ./user.yaml
"""


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create Pocket ID user manifests, update group memberships, "
            "and emit the GitLab CI/CD variable JSON."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be written without changing files.",
    )
    parser.add_argument(
        "--json-out",
        metavar="PATH",
        help=(
            "Where to write the GitLab variable JSON "
            "(default: <tmpdir>/pocket-id-users-<initials>.json)."
        ),
    )
    parser.add_argument(
        "--stage",
        action="store_true",
        help="Run git add on the created and updated manifest files.",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="Skip the post-run prompt to commit, push, and reconcile.",
    )
    parser.add_argument(
        "--skip-gitlab",
        action="store_true",
        help=(
            "Do not push the variable to GitLab via the API "
            "(print manual instructions instead)."
        ),
    )
    return parser.parse_args(argv)


def git_commit_and_push(paths: list[Path], initials: str) -> bool:
    relative_paths = [str(path.relative_to(REPO_ROOT)) for path in paths]
    try:
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "add", "--", *relative_paths],
            check=True,
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(REPO_ROOT),
                "commit",
                "-m",
                f"feat(pocket-id): add {initials} user",
                "--",
                *relative_paths,
            ],
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Warning: git commit failed: {exc}", file=sys.stderr)
        return False

    try:
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "push"],
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Warning: git push failed: {exc}", file=sys.stderr)
        return False

    print("Committed and pushed manifest changes.")
    return True


def reconcile_pocket_id() -> bool:
    for name in ("pocket-id-users", "pocket-id-groups"):
        command = [
            "flux",
            "reconcile",
            "kustomization",
            name,
            "-n",
            "flux-system",
        ]
        if name == "pocket-id-users":
            command.append("--with-source")
        print(f"Reconciling {name}...")
        try:
            subprocess.run(command, check=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"Warning: reconcile of {name} failed: {exc}", file=sys.stderr)
            return False
    return True


def resolve_gitlab_project_id() -> str:
    override = os.environ.get("GITLAB_PROJECT_ID")
    if override:
        return override.strip()
    if not GITLAB_STORE_PATH.is_file():
        raise GitlabError(
            f"ClusterSecretStore manifest not found: {GITLAB_STORE_PATH}"
        )
    match = GITLAB_PROJECT_ID_RE.search(
        GITLAB_STORE_PATH.read_text(encoding="utf-8")
    )
    if not match:
        raise GitlabError(f"Could not find projectID in {GITLAB_STORE_PATH}")
    return match.group(1)


def resolve_gitlab_token() -> str:
    override = os.environ.get("GITLAB_TOKEN")
    if override:
        return override.strip()
    try:
        result = subprocess.run(
            [
                "kubectl",
                "get",
                "secret",
                "gitlab-secret",
                "-n",
                "kube-system",
                "-o",
                "jsonpath={.data.token}",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    except FileNotFoundError as exc:
        raise GitlabError(
            "kubectl not found and GITLAB_TOKEN is not set"
        ) from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() or f"exit code {exc.returncode}"
        raise GitlabError(
            f"could not read secret kube-system/gitlab-secret: {detail}"
        ) from exc
    encoded = result.stdout.strip()
    if not encoded:
        raise GitlabError("secret kube-system/gitlab-secret has no token key")
    try:
        token = base64.b64decode(encoded).decode("utf-8").strip()
    except (ValueError, UnicodeDecodeError) as exc:
        raise GitlabError(
            "token in kube-system/gitlab-secret is not valid base64"
        ) from exc
    if not token:
        raise GitlabError("token in kube-system/gitlab-secret is empty")
    return token


def gitlab_api_request(
    method: str,
    path: str,
    token: str,
    payload: dict | None = None,
) -> tuple[int, dict | list | None]:
    url = f"{GITLAB_URL}/api/v4{path}"
    headers = {
        "PRIVATE-TOKEN": token,
        "Accept": "application/json",
    }
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        parsed: dict | list | None = None
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None
        return exc.code, parsed
    except (urllib.error.URLError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        raise GitlabError(f"GitLab request failed: {reason}") from exc


def gitlab_error_message(status: int, parsed: dict | list | None) -> str:
    detail = ""
    if isinstance(parsed, dict):
        message = parsed.get("message") or parsed.get("error")
        if isinstance(message, dict):
            detail = "; ".join(
                f"{key}: {', '.join(map(str, value))}"
                if isinstance(value, list)
                else f"{key}: {value}"
                for key, value in message.items()
            )
        elif message:
            detail = str(message)
    return f"HTTP {status}" + (f" ({detail})" if detail else "")


def upsert_gitlab_variable(
    key: str,
    value: str,
    description: str,
    token: str,
    project_id: str,
) -> str:
    """Create/update a project CI/CD variable; returns created/updated/unchanged."""
    encoded_key = urllib.parse.quote(key, safe="")
    base_path = f"/projects/{project_id}/variables"

    status, existing = gitlab_api_request(
        "GET", f"{base_path}/{encoded_key}", token
    )
    if status == 200:
        if isinstance(existing, dict) and existing.get("value") == value:
            return "unchanged"
        method = "PUT"
        path = f"{base_path}/{encoded_key}"
    elif status == 404:
        method = "POST"
        path = base_path
    else:
        raise GitlabError(
            f"could not look up variable {key}: "
            f"{gitlab_error_message(status, existing)}"
        )

    payload = {
        "value": value,
        "variable_type": "env_var",
        "protected": False,
        "masked": False,
        "raw": True,
        "environment_scope": "*",
        "description": description,
    }
    if method == "POST":
        payload["key"] = key

    status, result = gitlab_api_request(method, path, token, payload)
    if status not in (200, 201):
        raise GitlabError(
            f"could not save variable {key}: "
            f"{gitlab_error_message(status, result)}"
        )
    return "created" if method == "POST" else "updated"


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if not USERS_DIR.is_dir():
        raise SystemExit(f"Users directory not found: {USERS_DIR}")

    print("Add a new Pocket ID user")
    print("========================\n")

    initials = prompt_initials()
    username = prompt("Username", default=initials)
    while True:
        if not re.search(r"\s", username):
            break
        print("  Username must not contain whitespace.")
        username = prompt("Username", default=initials)
    first_name = prompt("First name")
    last_name = prompt("Last name")
    while True:
        email = prompt("Email")
        if EMAIL_RE.fullmatch(email):
            break
        print("  Enter a valid email address.")
    display_name = prompt("Display name", default=f"{first_name} {last_name}")
    is_admin = prompt_bool("Pocket ID admin?", default=False)
    while True:
        locale = prompt("Locale", default="en")
        if re.fullmatch(r"[A-Za-z0-9_-]+", locale):
            break
        print("  Locale must not contain spaces.")

    groups = load_groups()
    selected_group_names = prompt_groups(groups, is_admin)
    selected_groups = [g for g in groups if g.name in selected_group_names]

    new_user_dir = USERS_DIR / initials
    writes: dict[Path, str] = {
        new_user_dir / "user.yaml": render_user_yaml(initials, is_admin, locale),
        new_user_dir / "externalsecret.yaml": render_externalsecret_yaml(initials),
        new_user_dir / "kustomization.yaml": render_kustomization_yaml(),
    }
    updated_files: list[Path] = []

    users_kustomization = USERS_DIR / "kustomization.yaml"
    old_kustomization = users_kustomization.read_text(encoding="utf-8")
    new_kustomization = add_user_to_users_kustomization(
        old_kustomization, initials
    )
    if new_kustomization != old_kustomization:
        writes[users_kustomization] = new_kustomization
        updated_files.append(users_kustomization)

    for group in selected_groups:
        old_text = group.path.read_text(encoding="utf-8")
        new_text = add_member_to_group(old_text, initials)
        if new_text != old_text:
            writes[group.path] = new_text
            updated_files.append(group.path)

    payload = {
        "USERNAME": username,
        "FIRST_NAME": first_name,
        "LAST_NAME": last_name,
        "EMAIL": email,
        "DISPLAY_NAME": display_name,
    }
    json_value = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    variable_key = f"pocket_id_users_{initials}"
    if args.json_out:
        json_path = Path(args.json_out).expanduser()
    else:
        json_path = (
            Path(tempfile.gettempdir()) / f"pocket-id-users-{initials}.json"
        )

    if not args.dry_run:
        new_user_dir.mkdir(parents=True, exist_ok=False)
        for path, content in writes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json_value + "\n", encoding="utf-8")
        os.chmod(json_path, 0o600)

    created_files = [
        new_user_dir / "user.yaml",
        new_user_dir / "externalsecret.yaml",
        new_user_dir / "kustomization.yaml",
    ]

    print("\n" + "=" * 72)
    print(f"Pocket ID user: {initials} ({display_name})")
    print("=" * 72)

    prefix = "Would create" if args.dry_run else "Created"
    print(f"\n{prefix}:")
    for path in created_files:
        print(f"  {path.relative_to(REPO_ROOT)}")

    if updated_files:
        label = "Would update" if args.dry_run else "Updated"
        print(f"\n{label}:")
        for path in updated_files:
            print(f"  {path.relative_to(REPO_ROOT)}")

    if selected_group_names:
        print(f"\nGroups: {', '.join(selected_group_names)}")
    else:
        print("\nGroups: none")

    print("\nGitLab CI/CD variable")
    print("  Settings > CI/CD > Variables (project)")
    print(f"  Key:     {variable_key}")
    print(f"  Value:   {json_value}")
    print("  Type:    Variable")
    print("  Scope:   All environments")
    print('  Expand:  off (disable "Expand variable reference")')
    print("  Masking: optional (leave off if GitLab rejects JSON punctuation)")

    if args.dry_run:
        print(f"\nDry run: would write JSON to {json_path}")
        if not args.skip_gitlab:
            print(
                f"Dry run: would push GitLab CI/CD variable {variable_key}."
            )
        print("No files were changed.")
    else:
        print(f"\nJSON saved to: {json_path}")
        print("(Contains personal data; kept outside the repo — do not commit it.)")

        if args.stage:
            relative_paths = [
                str(path.relative_to(REPO_ROOT)) for path in writes
            ]
            try:
                subprocess.run(
                    ["git", "-C", str(REPO_ROOT), "add", "--", *relative_paths],
                    check=True,
                )
            except (OSError, subprocess.CalledProcessError) as exc:
                print(f"Warning: git add failed: {exc}", file=sys.stderr)
            else:
                print("Staged manifest changes with git add.")

        gitlab_pushed = False
        if not args.skip_gitlab:
            try:
                project_id = resolve_gitlab_project_id()
            except GitlabError as exc:
                print(
                    f"Warning: GitLab project lookup failed: {exc}",
                    file=sys.stderr,
                )
                project_id = None
            if project_id and prompt_bool(
                f"\nPush CI/CD variable '{variable_key}' to GitLab "
                f"project {project_id}?",
                default=True,
            ):
                try:
                    token = resolve_gitlab_token()
                    action = upsert_gitlab_variable(
                        key=variable_key,
                        value=json_value,
                        description=(
                            f"Pocket ID user {initials} ({display_name}) — "
                            "managed by add-pocket-id-user.py"
                        ),
                        token=token,
                        project_id=project_id,
                    )
                except GitlabError as exc:
                    print(
                        f"Warning: GitLab variable push failed: {exc}",
                        file=sys.stderr,
                    )
                    print(
                        "Add the variable manually using the details above.",
                        file=sys.stderr,
                    )
                else:
                    gitlab_pushed = True
                    if action == "unchanged":
                        print(
                            f"GitLab CI/CD variable {variable_key} already "
                            f"matches (project {project_id})."
                        )
                    else:
                        verb = "Created" if action == "created" else "Updated"
                        print(
                            f"{verb} GitLab CI/CD variable {variable_key} "
                            f"(project {project_id}, All environments, "
                            "raw/unmasked)."
                        )

        pushed = False
        reconciled = False
        if not args.no_push:
            if gitlab_pushed:
                push_question = "\nCommit, push, and reconcile?"
            else:
                push_question = (
                    "\nHave you added the GitLab CI/CD variable? "
                    "Commit, push, and reconcile?"
                )
            if prompt_bool(push_question, default=False):
                manifest_paths = [*created_files, *updated_files]
                pushed = git_commit_and_push(manifest_paths, initials)
                if pushed:
                    reconciled = reconcile_pocket_id()

        login_code_help = f"""     New users start with an unverified email and no login code. To issue a
     login code on demand:
       kubectl -n security annotate pocketiduser {initials} \\
         pocketid.internal/generate-login-code=true --overwrite
     Then read the login URL (valid for 60 minutes):
       kubectl -n security get secret {initials}-login-code \\
         -o jsonpath='{{.data.url}}' | base64 -d; echo
     Use the .data.code key instead if you only need the code. The Secret is
     deleted automatically when the code expires."""

        if pushed and reconciled:
            next_steps = f"""Next steps:
  Pocket ID users/groups reconciled.
{login_code_help}
"""
        else:
            if not pushed:
                if gitlab_pushed:
                    reason = (
                        "  1. Commit and push the manifests.\n"
                        "  2. Once Flux reconciles (pocket-id-users, then"
                        " pocket-id-groups):\n"
                    )
                else:
                    reason = (
                        "  1. Add the GitLab CI/CD variable above, then commit"
                        " and push the manifests.\n"
                        "  2. Once Flux reconciles (pocket-id-users, then"
                        " pocket-id-groups):\n"
                    )
            else:
                reason = (
                    "  1. Reconcile the Flux kustomizations (pocket-id-users,"
                    " then pocket-id-groups):\n"
                )
            next_steps = f"""Next steps:
{reason}{login_code_help}
"""
        print("\n" + next_steps)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
