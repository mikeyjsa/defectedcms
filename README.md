# Defected Studio management

Private event calendar, budgets, income, expenses, files, and reports for Venue Defected Studio.

## Run locally

From the repo root, with Python 3.12 or later:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/flask --app app create-owner
.venv/bin/flask --app app run --host 0.0.0.0 --port 3000
```

Choose the owner email and password when prompted. The first command that opens the application creates its local database. Owner creation is needed once. Use **Team settings** to create a private invitation link for a Manager or Viewer. Managers can edit events and finances. Viewers have read-only access. The owner can disable either role immediately.

The calendar and dates use Cape Town local time. All amounts are in rand. Enter actual receipts and payments under **Income** and **Expenses**, and expectations separately under **Budget**. For Yoco, record the gross sale as income and the fee as an expense. Do not count the bank payout as another sale. Completed events can be financially closed and reopened.

## Shared hosting

The Flask development server is for local development and Cloud testing. For shared use, run `app:app` with a production WSGI server behind HTTPS, set `SECURE_COOKIES=1`, and provide a stable `SECRET_KEY` through the host. If the app is behind a proxy, configure the proxy to pass through the public host and use HTTPS links when sharing invitations.

Keep `instance/` on a private persistent volume. It contains the SQLite database, including attachments and account records, and the generated session key if no environment override is set. Back up the database with SQLite's backup operation or during a clean shutdown. Do not check in the instance files. The application is intended for a small team on a single host with persistent storage.

The reports track recorded receipts and payments. Supplier balances, VAT returns, and automatic bank or Yoco reconciliation are outside this release.

### Railway

Deploy this directory to a Railway service using the included Dockerfile and
`railway.toml`. Attach a persistent volume to the service at `/data` before
starting it. The app uses Railway's volume mount path for SQLite and uploads,
and enables secure cookies automatically. Keep the deployment at one replica.

Generate a public domain under the service's **Networking** settings.
Railway's public domain is used to generate HTTPS invitation links. Set
`PUBLIC_BASE_URL` to the actual HTTPS origin if you use a custom domain.

For a new database, open a shell on the running service using Railway SSH
and run `flask --app app create-owner`. The shell prompts for the owner
credentials. The local Cloud owner's account is in a separate database.
If you need to carry over accounts or event records, migrate a consistent
SQLite backup to the volume before creating the production owner.

#### Protect production data during updates

Keep the same Railway volume attached to the same service at `/data`. Git
pushes and normal redeploys replace application code. The app stores accounts,
event records, uploaded files, and its session key on the volume. Never delete
or replace the volume to redeploy code. The application refuses to start on
Railway without the volume binding.

Before a deployment, you can run `flask --app app backup-db` in Railway SSH.
It creates and checks a consistent SQLite snapshot without stopping the app.
The snapshot includes uploads because they are stored in SQLite. A snapshot
on the same volume survives a normal redeploy. Keep a copy outside Railway or
enable Railway volume backups as well to protect against volume deletion.

See [the technical spec](TECH_SPEC.md) for workflows, permissions, and storage.
