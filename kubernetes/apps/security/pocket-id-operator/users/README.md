# Pocket ID Users

Each real user lives in their own initials-based folder:

```text
users/
  inits/
    externalsecret.yaml
    kustomization.yaml
    user.yaml
```

The parent `kustomization.yaml` applies only the real user folders. The `template/`
folder is intentionally not referenced by the cluster.

## Add a User

The helper script prompts for the user's details, creates the user folder, adds the
user to `users/kustomization.yaml` and any selected groups, and outputs the minified
JSON for the GitLab CI/CD variable:

```bash
./scripts/add-pocket-id-user.py
```

Use `--dry-run` to preview the changes without writing files.

To do it manually:

1. Copy `template/` to a new lowercase initials folder.
2. Replace `replace-me` with the user's initials in the copied YAML files.
3. Replace `pocket_id_users_replace_me` with an external secret variable key for the user.
4. Add the new folder to this directory's `kustomization.yaml`.
5. Add an external secret key with a JSON value matching the template below.

External secret keys must use letters, numbers, or underscores. Use this convention:

```text
pocket_id_users_<initials>
```

## JSON Template

Use type `Variable`, disable variable expansion, and use minified JSON if masking is
strict about spaces or special characters.

```json
{"USERNAME":"<initials>","FIRST_NAME":"<first-name>","LAST_NAME":"<last-name>","EMAIL":"<email-address>","DISPLAY_NAME":"<display-name>"}
```

## Login Codes

The user template and helper script set `loginCodeOnCreate: false`, so creating a
`PocketIDUser` does not generate a login code. The operator only creates a code when
asked.

To generate (or replace) a login code for an existing user, set the annotation with
`kubectl`:

```bash
kubectl -n security annotate pocketiduser <initials> \
  pocketid.internal/generate-login-code=true --overwrite
```

Do not put this annotation in a manifest: the operator removes it after generating
the code, and a GitOps controller would re-add it on every reconcile and generate a
new code each time.

Read the code or login URL from the `<initials>-login-code` Secret:

```bash
kubectl -n security get secret <initials>-login-code \
  -o jsonpath='{.data.url}' | base64 -d; echo
```

The Secret has two keys: `code` (the login code) and `url` (a link that signs the
user in with it; omitted when the instance has no `spec.appUrl`). The code is valid
for 60 minutes. When it expires, the operator deletes the Secret and clears
`status.loginCode`; `status.loginCode.secretName` and `expiresAt` show the pending
code. If a code cannot be generated, the user reports `Ready=False` with reason
`LoginCodeError`.

`loginCodeOnCreate: true` only applies when the operator creates the user in
Pocket ID; adopted users do not get a code on creation. Use the annotation for
either case.

The Pocket ID admin UI can also generate login codes directly. GUI-generated codes
are created by Pocket ID and do not appear in the `PocketIDUser` status or Secret.

## Email Verification

New users start with an unverified email. `emailVerified` is intentionally left
unset on the user resources so Pocket ID manages verification; the instance sets
`userManagement.emailsVerified: false`. Users verify their email through Pocket
ID's normal email verification flow. Only set `spec.emailVerified` on a
`PocketIDUser` when you intentionally want the operator to force that value.
