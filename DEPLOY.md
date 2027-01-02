# Deploying Databricks Vision

End-to-end guide for deploying the `databricks-vision` app to a Databricks workspace from a clean checkout. Takes ~45 minutes the first time (most of which is GPU endpoint provisioning); subsequent redeploys are 2-3 minutes.

`databricks.yml` ships with a single placeholder target (`dev`). Fill it in for your workspace, or copy the block and rename it if you deploy to multiple workspaces.

---

## 1. Prerequisites

### Workspace
- **Foundation Model serving** enabled (provides `databricks-gpt-6-1-terra` and the `gpt-image-2.6-*` / `gpt-image-2.5-*` (flare + sunburst) / `gpt-image-2` / `gpt-image-1.5` image models).
- **Databricks Apps** enabled.
- **GPU model serving** quota (`GPU_SMALL` / A10) for the SigLIP 2 embedding endpoint.
- **Lakebase Autoscaling Postgres** project access (you'll provision the project in step 2a if it doesn't exist).
- **Unity Catalog**: a catalog you can write to, plus the ability to create schemas and volumes inside it.

### Local
- macOS or Linux.
- Python 3.12+.
- [`uv`](https://docs.astral.sh/uv/), [`bun`](https://bun.sh/), and [`apx`](https://github.com/databricks/apx) — the build chain. `apx build .` is invoked by the bundle.
- [`databricks` CLI](https://docs.databricks.com/aws/en/dev-tools/cli/install) v0.230+ (`databricks --version`).
- `jq` and `envsubst` (from GNU `gettext`).
  - macOS: `brew install jq gettext`, then either `brew link --force gettext` or `export PATH="$(brew --prefix gettext)/bin:$PATH"` — `gettext` is keg-only and isn't symlinked by default.
- A configured Databricks CLI profile pointing at the target workspace (`databricks auth login --host https://<workspace>.cloud.databricks.com`).

`deploy.sh` resolves Python dependencies via [public PyPI](https://pypi.org) by default. If you're on a network where `pypi.org` is blocked, export `UV_INDEX_URL=<your-mirror>` before running.

---

## 2. One-time workspace bootstrap

Skip any step that's already done.

### 2a. Provision Lakebase Autoscaling Postgres

In the Databricks UI: *Compute → Lakebase → Autoscaling*.

1. Create a project (any name; you'll reference it by resource path).
2. Create a branch (or use the default `production`).
3. A `databricks_postgres` database is created automatically under the branch — you don't need to create one manually.
4. On the branch detail page, capture the **endpoint hostname** (looks like `ep-<slug>.database.<region>.cloud.databricks.com`) from the connection-details panel.
5. Get the database **resource path** via the CLI:
   ```bash
   databricks postgres list-databases projects/<project>/branches/<branch> -p <profile> -o json | jq -r '.[].name'
   ```
   Newer Lakebase uses the human-readable ID (e.g. `databricks-postgres` — with hyphen). Older instances use a generated UID like `db-<8>-<11>`.

You now have everything you need for the four `lakebase_*` variables in step 3.

### 2b. Create the UC catalog, schema, and volumes

```sql
CREATE CATALOG IF NOT EXISTS <catalog>;
CREATE SCHEMA  IF NOT EXISTS <catalog>.<schema>;
CREATE VOLUME  IF NOT EXISTS <catalog>.<schema>.generated_images;
CREATE VOLUME  IF NOT EXISTS <catalog>.<schema>.vision_images;
```

The volume names are fixed; only catalog/schema vary.

### 2c. Edit `notebooks/config.py`

Both bootstrap notebooks read `CATALOG` and `SCHEMA` from `notebooks/config.py`. Open it and replace the placeholders with the catalog/schema you created in step 2b:

```python
CATALOG = "<your-catalog>"
SCHEMA  = "<your-schema>"
```

### 2d. Deploy the SigLIP 2 embedding endpoint

In the workspace UI, open `notebooks/00_SIGLIP_DEPLOY.py`. Only two widgets, both with sensible defaults:

| Widget          | Value                                                                           |
| --------------- | ------------------------------------------------------------------------------- |
| `endpoint_name` | `siglip2-so400m-embeddings` (default; change only on a name collision)          |
| `hf_model_id`   | `google/siglip2-so400m-patch14-384` (default)                                   |

Run all cells. ~30 minutes for the GPU endpoint to provision. Idempotent on re-run.

> **Running on Databricks Serverless?** Attach the notebook to a **serverless GPU** environment (the local smoke-test cell loads the SigLIP model into memory and a CPU-only env will OOM). Add `transformers` to the environment's dependencies — it isn't in the default serverless base image. On classic ML compute, the GPU runtime ships with `transformers` pre-installed, so neither step is needed.

### 2e. Deploy the image-generator pyfunc endpoint

Open `notebooks/01_MODEL_DEPLOY.py` and run all cells. ~10 minutes to register the model and deploy the `image-generator` endpoint. Re-run it whenever `notebooks/image_gen_model.py` changes (e.g. after adding an image model); `deploy.sh` does not redeploy this endpoint.

The notebook includes a **local smoke-test cell** that builds an inline 256×256 PNG and calls `model.predict` once. This burns a single image-generation API call but exercises the full edit-mode code path before the (slower) endpoint deploy. Skip the smoke-test cells if you'd rather not pay for that one call — the signature is defined declaratively and the deploy works without them.

> **Running on Databricks Serverless?** Regular (non-GPU) serverless is fine. Add `mlflow` to the environment's dependencies — it isn't in the default serverless base image. The notebook's own `%pip install` cell handles the rest. On classic ML compute, `mlflow` is pre-installed.

---

## 3. Add a target to `databricks.yml`

Open [`databricks.yml`](databricks.yml). Replace the `<...>` placeholders in the `dev` target block with your workspace's values:

```yaml
  dev:
    mode: development
    workspace:
      host: https://<your-workspace>.cloud.databricks.com
    variables:
      catalog: <your-catalog>
      schema_name: <your-schema>
      lakebase_endpoint: projects/<project>/branches/<branch>/endpoints/<endpoint>
      lakebase_branch:   projects/<project>/branches/<branch>
      lakebase_database: projects/<project>/branches/<branch>/databases/<db-id>
      lakebase_db_host:  ep-<slug>.database.<region>.cloud.databricks.com
```

Rename `dev` to whatever target name you want (used as the first arg to `deploy.sh`). Copy the block if you deploy to multiple workspaces.

Verify with:

```bash
databricks bundle summary -t <your-target> -p <your-profile> | head -10
```

The `Host:` line should match your workspace URL.

---

## 4. First deploy

```bash
./scripts/deploy.sh <your-target> <your-profile>
```

The script chains five steps:

1. **`render-app-yml.sh`** reads bundle variables via `databricks bundle summary` and renders `app/app.yml` from `app/app.yml.template` (the rendered `app.yml` is gitignored).
2. **`databricks bundle deploy -t <target>`** builds the React app (`scripts/build-frontend.sh`, which fails if Tailwind is dropped), uploads it, and creates four app resources: `image-gen-endpoint`, `siglip-embedding-endpoint`, `batch-gen-job`, `db`.
3. **`post-deploy.sh`**:
   - PATCHes the Lakebase `db` resource as a safety net (the YAML declaration is the primary mechanism).
   - Grants the SP schema-level Postgres privileges, bootstraps the schema and grants table-level privileges.
   - Creates the app's UC volumes if missing and grants the SP `USE CATALOG`, `USE SCHEMA` and READ/WRITE on them (step 5 below, automated).
   - Sets up the MLflow eval experiment.
4. **`databricks bundle run databricks-vision-app -t <target>`** starts the app. First start takes ~2 minutes.
5. **`smoke_test.py`** waits for the app to be `RUNNING`, then calls `/api/health` (Lakebase reachable), `/api/settings/image-models` and `/api/eval-criteria` as you. It fails the deploy if any check fails. Set `SKIP_SMOKE_TEST=1` to skip it, or run `uv run --no-project --with databricks-sdk python3 scripts/smoke_test.py --app <name> --generate` to also generate one low-quality image.

The profile argument is optional: `deploy.sh` also reads `DATABRICKS_CONFIG_PROFILE` and any `BUNDLE_VAR_*` values from `deploy/<target>.env` (gitignored; copy `deploy/example.env`). That keeps workspace identifiers out of `databricks.yml` entirely.

---

## 5. Grant the app's service principal access to UC

`post-deploy.sh` now applies these grants for you on every deploy. This section is kept for reference, and for granting access to any *other* catalogs or volumes you want the app to browse. The app's SP is auto-created during the first deploy. Find its client ID:

```bash
databricks apps get databricks-vision -p <your-profile> -o json | jq -r '.service_principal_client_id'
```

Then in a SQL editor:

```sql
GRANT USE_CATALOG ON CATALOG <catalog> TO `<sp-client-id>`;
GRANT USE_SCHEMA  ON SCHEMA  <catalog>.<schema> TO `<sp-client-id>`;
GRANT READ_VOLUME, WRITE_VOLUME ON VOLUME <catalog>.<schema>.generated_images TO `<sp-client-id>`;
GRANT READ_VOLUME, WRITE_VOLUME ON VOLUME <catalog>.<schema>.vision_images   TO `<sp-client-id>`;
```

(Postgres-side schema privileges were already applied by `post-deploy.sh`; no separate Postgres `GRANT` needed.)

UC grants take effect immediately — no redeploy needed. Open the app URL (printed by `bundle run`) and try a single image generation. If the first request still 403s, restart the app from the Apps UI to clear cached error state.

---

## 6. Subsequent redeploys

```bash
./scripts/deploy.sh <your-target> <your-profile>
```

The bundle handles incremental sync; only changed files are uploaded. If you edited `_SCHEMA_SQL` in `image_gen.py`, see *Troubleshooting → stale schema bootstrap*.

---

## 6a. Maintainers: the shared dev app (`vision-dev`)

`databricks.yml` ships an identifier-free `vision-dev` target. It is a second copy of the app (`databricks-vision-dev`) in the same workspace as the live one, so changes can be deployed and smoke-tested before they reach users. It has its own UC schema, Lakebase branch, MLflow experiment and batch job, and shares the live app's `image-generator` and SigLIP serving endpoints, so there is no extra GPU spend. Its bundle state and synced source live in the deploying maintainer's home folder (the default `root_path`), not `/Workspace/Shared`, which every workspace user can write to. One maintainer owns dev deploys; a second deployer would get separate state and collide on the app name.

One-time setup (per workspace):

1. **Lakebase branch.** Fork a `dev` branch from the live branch (it starts as a copy of the live data):
   ```bash
   databricks postgres create-branch projects/<project> dev \
     --json '{"spec": {"source_branch": "projects/<project>/branches/production", "no_expiry": true}}' -p <profile>
   databricks postgres list-endpoints projects/<project>/branches/dev -p <profile> -o json   # endpoint path + host
   databricks postgres list-databases projects/<project>/branches/dev -p <profile> -o json   # database path
   ```
2. **UC schema.** `CREATE SCHEMA IF NOT EXISTS <catalog>.<schema>_dev;` (the volumes are created on first deploy).
3. **Env file.** `cp deploy/example.env deploy/vision-dev.env` and fill in the profile, the dev schema and the dev-branch Lakebase values.
4. **Deploy.** `./scripts/deploy.sh vision-dev`. It ends with the smoke test. Then grant your fellow maintainers **Can Use** on `databricks-vision-dev` (section 7).

After that, `./scripts/deploy.sh vision-dev` is the pre-release check for any change. To refresh the dev data from live, delete the `dev` branch and fork it again, then redeploy. The redeploy re-applies the grants.

Before a change to `databricks.yml` reaches the live app, check it with `databricks bundle plan -t <live-target>`: it should show only in-place updates, never an app or job recreate.

---

## 7. Coworker access

The app runs everything data-plane as the SP, so coworkers only need workspace-level "Can Use" on the app:

1. Create a group in the workspace UI (e.g. `vision-app-users`).
2. *Compute → Apps → databricks-vision → Permissions* → add the group with **Can Use**.

No additional UC, Volume, or serving-endpoint grants needed for users.

---

## 8. Auth model

The app runs service-principal-only. Both file operations (UC Volumes via `ws.files.*`) and model serving calls (`/serving-endpoints/...`) use the app's auto-generated service principal regardless of any `X-Forwarded-Access-Token` header.

Users never need their own Unity Catalog grants, so access to images is enforced by the app rather than by UC (see *Per-user galleries* below). The signed-in user comes from the `X-Forwarded-Email` header that the Apps proxy sets. Without a proxy (local dev) the app falls back to the identity its SDK client authenticates as.

### Per-user galleries and the Shared gallery

- **My gallery.** Every image belongs to the user who made it (`batch_runs.owner_email`) and is private to them, filed in their own folders.
- **Shared.** The owner can publish an image to a Shared folder (`generated_images.shared_folder`), which makes it visible to everyone. Search covers your own images plus Shared.
- **Batch runs** appear in two places:
  - Your own runs are under *My gallery › Batch runs*, and their images are private by default.
  - *Shared › Batch runs* lists legacy runs and any run with published images. Opening someone else's run shows only the images they published.
  - A run's owner can publish images one at a time from the image dialog, or all of them at once with *Publish all to Shared*.
- **Admins** are the comma-separated emails in the `admin_emails` bundle variable (set `BUNDLE_VAR_admin_emails` in your gitignored `deploy/<target>.env`). They can remove anyone's image from Shared, delete Shared folders, and assign an owner to a legacy image. They can't see other users' private images.
- **Legacy images.** Images made before ownership was recorded have no owner. A one-shot migration (`legacy_shared_v1` in `_SCHEMA_SQL`, tracked in `app_migrations`) published them to the Shared folder with their old folder name, so nothing that was visible disappears. Personal galleries start empty.

Files live under one directory per user. Folders and sharing are Lakebase metadata only, so publishing or refiling an image never moves a file:

```
/Volumes/<catalog>/<schema>/vision_images/
  users/<email>/<batch_id>/...             single, edit, compose, adapt, vector and imported images
  users/<email>/batches/<batch_id>/...     batch job outputs (the job's output_volume_path parameter)
  brand-kits/<id>/logo.*                   brand-kit logos
```

Older files stay where they were: `vision_images/<folder>/<batch_id>/` and the `generated_images` volume. Every row stores its absolute path, and both volumes keep their grants. User-supplied Volume paths (the volume browser, Compose slots, batch inputs) can't reach another user's `users/<email>/` directory, except for files that user has published. The batch job's run-as identity needs WRITE on `vision_images`.

To switch to per-user OBO for OpenAI / Responses calls, edit `_get_user_token` in [`app/src/databricks_vision/backend/core/_image_gen_dep.py`](app/src/databricks_vision/backend/core/_image_gen_dep.py).

---

## 9. Troubleshooting

### `envsubst: command not found` during step 0
macOS only. `brew install gettext` installs it but doesn't symlink it. Run `brew link --force gettext` or `export PATH="$(brew --prefix gettext)/bin:$PATH"`.

### `bundle deploy` fails on `siglip-embedding-endpoint` permission grant
The endpoint doesn't exist yet. Finish step 2c first.

### App container starts but every Volume read returns 403
SP doesn't have UC grants yet. Apply step 5.

### App container fails to start with `permission denied for schema public`
`post-deploy.sh` didn't run or failed midway. Re-run `./scripts/deploy.sh`; the script is idempotent.

### Stale schema bootstrap (new columns silently no-op)
`post-deploy.sh` imports `_SCHEMA_SQL` from the app's local `.venv`, which holds a hatch-built **copy** of `image_gen.py`. After local edits to `image_gen.py`, the venv copy can go stale. Fix:

```bash
rm app/.venv/lib/python*/site-packages/image_gen.py
./scripts/deploy.sh <target> <profile>
```

### Lakebase `db` resource missing after deploy
Update `databricks` CLI to v0.230+ (older versions ignore the YAML `postgres:` AppResource). `post-deploy.sh`'s PATCH safety net should also recover it.

### `databricks bundle summary` errors with "variable not set"
You added a target but forgot one of the per-workspace variables. Compare to the placeholder block in `databricks.yml`.

### Where to file platform issues
If you hit a Databricks platform issue (Apps, DABs, Lakebase, Foundation Model serving) while deploying or running the app, open a Databricks support ticket against your workspace.
