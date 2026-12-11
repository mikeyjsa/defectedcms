import calendar
import csv
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import string
from hashlib import sha256
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
volume = os.getenv('RAILWAY_VOLUME_MOUNT_PATH')
if os.getenv('RAILWAY_ENVIRONMENT_ID') and not volume:
    raise RuntimeError('Attach a Railway volume before starting the studio service.')
root = Path(volume or os.getenv('STUDIO_DATA_DIR') or app.instance_path)
root.mkdir(exist_ok=True)
key = root / 'session.key'
try:
    with key.open('x') as handle:
        handle.write(secrets.token_hex(32))
    key.chmod(0o600)
except FileExistsError:
    pass
app.secret_key = os.getenv('SECRET_KEY') or key.read_text()
@app.after_request
def privacy_headers(response):
    if request.endpoint != 'static':
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    )
    if app.config['SESSION_COOKIE_SECURE']:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000'
    return response

app.config.update(MAX_CONTENT_LENGTH=11 * 1024 * 1024, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=os.getenv('SECURE_COOKIES') == '1' or bool(os.getenv('RAILWAY_ENVIRONMENT_ID')))
types = ['Public', 'Music', 'Corporate', 'Private', 'Collaboration']
organizers = ['Venue Defected Studio', 'WET Productions', 'We Techno Productions PTY']
legacy_organizer = 'WET Productions / We Techno Productions PTY'
statuses = ['Draft', 'Enquiry', 'Pending deposit', 'Confirmed', 'Completed', 'Cancelled']
methods = ['EFT', 'Cash', 'Yoco']
expense_methods = ['Cash', 'EFT']
staff_rate_types = ['Hourly', 'Once-off']
roles = ['Admin', 'Manager', 'Viewer']
category_actions = ('category','rename_category','delete_category','restore_category')

def db():
    if 'db' not in g:
        g.db = sqlite3.connect(root / 'studio.sqlite')
        g.db.row_factory = sqlite3.Row
        g.db.executescript("""
        CREATE TABLE IF NOT EXISTS login_attempts(source TEXT, at INTEGER);
        CREATE INDEX IF NOT EXISTS login_attempts_source ON login_attempts(source, at);
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, password TEXT, role TEXT, active INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS invites(token TEXT PRIMARY KEY, email TEXT, role TEXT, expires TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, event INTEGER, name TEXT, data BLOB);
        CREATE TABLE IF NOT EXISTS staff(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, position TEXT NOT NULL,
            rate_type TEXT NOT NULL, rate INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS staff_codes(
            staff_id INTEGER PRIMARY KEY REFERENCES staff(id), digest TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS staff_shifts(
            id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            starts TEXT NOT NULL, ends TEXT NOT NULL, instructions TEXT NOT NULL,
            UNIQUE (event_id,staff_id,starts,ends)
        );
        CREATE INDEX IF NOT EXISTS staff_shifts_person ON staff_shifts(staff_id,ends);
        CREATE TABLE IF NOT EXISTS general_expenses(
            id INTEGER PRIMARY KEY, paid_on TEXT NOT NULL, title TEXT NOT NULL,
            category TEXT NOT NULL, amount INTEGER NOT NULL, method TEXT NOT NULL,
            payee TEXT NOT NULL, notes TEXT NOT NULL, file_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS general_expenses_date ON general_expenses(paid_on);
        CREATE TABLE IF NOT EXISTS categories(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS archived_categories(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS studio_settings(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS inbox(
            id INTEGER PRIMARY KEY, sender INTEGER NOT NULL, recipient INTEGER NOT NULL,
            kind TEXT NOT NULL, body TEXT NOT NULL, due TEXT, created TEXT NOT NULL, done INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS inbox_recipient ON inbox(recipient,done);
        CREATE INDEX IF NOT EXISTS inbox_participants ON inbox(sender,recipient,kind,id);
        CREATE TABLE IF NOT EXISTS audit(event INTEGER, actor TEXT, action TEXT, at TEXT);
        """)
        if not g.db.execute("SELECT 1 FROM studio_settings WHERE name='categories_seeded'").fetchone():
            g.db.executescript('''
                BEGIN IMMEDIATE;
                WITH defaults(name) AS (VALUES ('Staff'),('Stock'),('Talent'),('Production'),
                    ('Marketing'),('Security'),('Venue'),('Other'),('Maintenance'),('Setup'))
                INSERT OR IGNORE INTO categories SELECT name FROM defaults
                WHERE NOT EXISTS (SELECT 1 FROM studio_settings WHERE name='categories_seeded');
                INSERT OR IGNORE INTO studio_settings VALUES ('categories_seeded');
                COMMIT;
            ''')
    return g.db

@app.teardown_appcontext
def close(_):
    connection = g.pop('db', None)
    if connection is not None:
        connection.close()

def studio_now():
    return datetime.now(ZoneInfo('Africa/Johannesburg'))


def today():
    return studio_now().date()

@app.before_request
def guard():
    if request.endpoint in ('static', 'health'):
        return
    session.setdefault('csrf', secrets.token_urlsafe(24))
    if request.method == 'POST':
        if not secrets.compare_digest(request.form.get('csrf', ''), session['csrf']):
            abort(400, 'Invalid form token. Reload the page and try again.')
    g.user = None
    if request.endpoint in ('staff_login','staff_schedule','staff_logout'):
        return
    g.user = db().execute('SELECT * FROM users WHERE id=? AND active=1', (session.get('uid'),)).fetchone()
    if not g.user and request.endpoint not in ('login', 'join'):
        return redirect(url_for('login'))

@app.errorhandler(400)
@app.errorhandler(409)
@app.errorhandler(413)
def finance_form_error(error):
    tab = request.args.get('tab')
    standalone = request.endpoint in ('general_expenses','staff')
    if request.method != 'POST' or (not standalone and
       (request.endpoint != 'event_page' or tab not in ('expense','income','budget','details'))):
        return error
    message = error.description
    if error.code == 413:
        message = 'Choose an attachment under 10 MB and try again.'
    elif message.startswith('Invalid form token'):
        message = 'The form expired. Re-enter your changes and save again.'
    flash(message, 'error')
    if standalone:
        return redirect(url_for(request.endpoint), code=303)
    return redirect(url_for('event_page', eid=request.view_args['eid'], tab=tab), code=303)

def category_names(include_archived=False):
    sql = 'SELECT name FROM categories'
    if include_archived:
        sql += ' UNION SELECT name FROM archived_categories'
    return [r[0] for r in db().execute(sql+' ORDER BY name')]


def expense_category(existing=''):
    options = category_names()
    if existing and existing not in options:
        options.append(existing)
    return choice('category', options)


@app.context_processor
def context():
    return dict(inbox_count=inbox_count() if g.user else 0,
                alert_count=len(outstanding_events()) if g.user else 0, types=types, organizers=organizers, statuses=statuses, methods=methods, expense_methods=expense_methods,
                legacy_organizer=legacy_organizer, categories=category_names(), report_categories=category_names(include_archived=True),
                editable=bool(g.user and g.user['role'] != 'Viewer'), today=today().isoformat())

@app.template_filter('money')
def money(cents):
    return '—' if cents is None else f'R {Decimal(cents)/100:,.2f}'

@app.template_filter('day')
def day(value):
    return date.fromisoformat(value[:10]).strftime('%d %b %Y')

@app.template_filter('chat_time')
def chat_time(value):
    if len(value) == 10:
        return day(value)
    return datetime.fromisoformat(value).strftime('%d %b %Y, %H:%M')


def field(name, required=False):
    value = request.form.get(name, '').strip()
    if (required and not value) or len(value) > 3000:
        abort(400, f'Check the {name} field.')
    return value

def choice(name, options):
    value = field(name, True)
    if value not in options:
        abort(400, f'Invalid {name}.')
    return value

def amount(name='amount'):
    try:
        value = Decimal(field(name, True))
        if not value.is_finite() or not 0 <= value <= 999999999 or value != value.quantize(Decimal('.01')):
            raise InvalidOperation
        return int(value * 100)
    except InvalidOperation:
        abort(400, 'Enter a positive amount with at most two decimal places.')

def rand_amount():
    raw = re.sub(r'^R(?:AND)?\s*', '', field('amount').upper())
    if re.fullmatch(r'[0-9]{1,3}(?:[ ,\u00a0\u202f][0-9]{3})+(?:[.,][0-9]{1,2})?', raw):
        if ',' in raw and '.' not in raw and len(raw.rsplit(',', 1)[-1]) <= 2:
            raw = raw.rsplit(',', 1)[0].replace(',', '') + '.' + raw.rsplit(',', 1)[1]
        raw = re.sub(r'[, \u00a0\u202f]', '', raw)
    elif re.fullmatch(r'[0-9]+,[0-9]{1,2}', raw):
        raw = raw.replace(',', '.')
    if not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,2})?', raw):
        abort(400, 'Enter the amount in rand, for example 1250.50 or 1 250,50.')
    return int(Decimal(raw) * 100)


def expense_payment_details(existing):
    method = field('method') if 'method' in request.form else existing.get('method', '')
    if method and method not in expense_methods:
        abort(400, 'Choose Cash or EFT for the expense payment.')
    notes = field('payment_notes') if 'payment_notes' in request.form else existing.get('payment_notes','')
    return dict(method=method, payment_notes=notes)


def expense_details(kind):
    details = {'description': field('description')}
    if field('quantity') or field('unit_cost'):
        try:
            quantity = Decimal(field('quantity', True))
            if not quantity.is_finite() or not 0 < quantity <= 1000000 or quantity != quantity.quantize(Decimal('.001')):
                raise InvalidOperation
        except InvalidOperation:
            abort(400, 'Enter a positive quantity with up to three decimal places.')
        unit_cost = amount('unit_cost')
        details.update(quantity=format(quantity.normalize(), 'f'), unit_cost=unit_cost)
        if kind == 'forecast_expense':
            total = int((quantity * unit_cost).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            if total > 99999999900:
                abort(400, 'The calculated total is too large.')
            return dict(details, amount=total)
    return dict(details, amount=amount())

def iso(name, time=False):
    value = field(name, True)
    try:
        return (datetime.fromisoformat(value).isoformat(timespec='minutes') if time else date.fromisoformat(value).isoformat())
    except ValueError:
        abort(400, f'Invalid {name}.')

@app.get('/health')
def health():
    db().execute('SELECT 1').fetchone()
    return 'OK', 200

@app.route('/login', methods=['GET','POST'])
def login():
    if g.user:
        return redirect('/')
    error = ''
    if request.method == 'POST':
        con = db()
        email = field('email').lower()
        cutoff = int(datetime.now().timestamp()) - 900
        sources = ('ip:' + (request.remote_addr or 'unknown'), 'email:' + email)
        with con:
            con.execute('BEGIN IMMEDIATE')
            con.execute('DELETE FROM login_attempts WHERE at <= ?', (cutoff,))
            for source, limit in zip(sources, (30, 8)):
                if con.execute('SELECT count(*) FROM login_attempts WHERE source=? AND at>?', (source, cutoff)).fetchone()[0] >= limit:
                    return render_template('auth.html', title='Sign in',
                                           error='Too many sign-in attempts. Try again in 15 minutes.'), 429
            con.executemany('INSERT INTO login_attempts VALUES (?,?)',
                            [(source, int(datetime.now().timestamp())) for source in sources])
        user = con.execute('SELECT * FROM users WHERE email=? AND active=1', (email,)).fetchone()
        if user and check_password_hash(user['password'], field('password')):
            with con:
                con.execute('DELETE FROM login_attempts WHERE source=?', (sources[1],))
            session.clear()
            session['uid'] = user['id']
            return redirect('/')
        error = 'Email or password is incorrect.'
    return render_template('auth.html', title='Sign in', error=error)

@app.post('/logout')
def logout():
    session.clear()
    return redirect('/login')

@app.cli.command('create-owner')
def create_owner():
    import click
    email = click.prompt('Owner email').strip().lower()
    password = click.prompt('Password (at least 12 characters)', hide_input=True, confirmation_prompt=True)
    if len(password) < 12 or '@' not in email:
        raise click.ClickException('Enter a valid email and a password of at least 12 characters.')
    with db() as con:
        con.execute('BEGIN IMMEDIATE')
        if con.execute('SELECT 1 FROM users WHERE role=?', ('Admin',)).fetchone():
            raise click.ClickException('An owner already exists.')
        con.execute('INSERT INTO users(email,password,role) VALUES (?,?,?)', (email, generate_password_hash(password), 'Admin'))
    click.echo('Owner created.')

@app.cli.command('backup-db')
def backup_db():
    import click
    from tempfile import mkstemp

    directory = root / 'backups'
    directory.mkdir(mode=0o700, exist_ok=True)
    fd, filename = mkstemp(prefix='studio-', suffix='.sqlite', dir=directory)
    os.close(fd)
    try:
        destination = sqlite3.connect(filename)
        try:
            db().backup(destination)
            if destination.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise click.ClickException('Backup integrity check failed.')
        finally:
            destination.close()
    except BaseException:
        Path(filename).unlink(missing_ok=True)
        raise
    click.echo(filename)

@app.route('/join/<token>', methods=['GET','POST'])
def join(token):
    digest = sha256(token.encode()).hexdigest()
    con = db()
    with con:
        if request.method == 'POST':
            con.execute('BEGIN IMMEDIATE')
        invite = con.execute('SELECT * FROM invites WHERE token=? AND expires>?', (digest, datetime.now().isoformat())).fetchone()
        if not invite:
            abort(404, 'This invitation has expired or has already been used.')
        if request.method == 'POST':
            password = field('password', True)
            if len(password) < 12:
                return render_template('auth.html', title='Accept invitation', invite=invite, error='Use at least 12 characters.')
            cursor = con.execute('INSERT INTO users(email,password,role) VALUES (?,?,?)',
                                 (invite['email'], generate_password_hash(password), invite['role']))
            con.execute('DELETE FROM invites WHERE email=?', (invite['email'],))
            session.clear()
            session['uid'] = cursor.lastrowid
            return redirect('/')
    return render_template('auth.html', title='Accept invitation', invite=invite)

@app.route('/settings', methods=['GET','POST'])
def settings():
    ensure_editor()
    con = db()
    if request.method == 'POST':
        if request.form.get('action') not in category_actions:
            abort(403)
        return update_category(con)
    return render_template('main.html', page='settings',
                           archived_categories=[r[0] for r in con.execute('SELECT name FROM archived_categories ORDER BY name')])


@app.route('/team', methods=['GET','POST'])
def team():
    if g.user['role'] != 'Admin':
        abort(403)
    con = db()
    owner = con.execute("SELECT MIN(id) FROM users WHERE role='Admin'").fetchone()[0]
    link = None
    if request.method == 'POST' and request.form.get('action') in category_actions:
        return update_category(con)
    if request.method == 'POST':
        with con:
            con.execute('BEGIN IMMEDIATE')
            action = field('action')
            if action == 'invite':
                email = field('email', True).lower()
                if '@' not in email or con.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone():
                    abort(400, 'Enter an email that does not already have an account.')
                role = choice('role', roles)
                token = secrets.token_urlsafe(32)
                con.execute('DELETE FROM invites WHERE email=?', (email,))
                con.execute('INSERT INTO invites VALUES (?,?,?,?)', (sha256(token.encode()).hexdigest(),
                            email, role, (datetime.now()+timedelta(days=3)).isoformat()))
                public_url = os.getenv('PUBLIC_BASE_URL')
                if not public_url and os.getenv('RAILWAY_PUBLIC_DOMAIN'):
                    public_url = 'https://' + os.environ['RAILWAY_PUBLIC_DOMAIN']
                link = (public_url.rstrip('/') + url_for('join', token=token)
                        if public_url else url_for('join', token=token, _external=True))
            elif action == 'update':
                target = con.execute('SELECT id,email,role FROM users WHERE id=?', (field('id',True),)).fetchone()
                if target is None:
                    abort(404)
                if target['id'] in (owner, g.user['id']):
                    abort(403, 'The owner and your own admin access are protected.')
                email = field('email',True).lower() if 'email' in request.form else target['email']
                role = choice('role',roles)
                active = choice('active',['0','1'])
                if '@' not in email or con.execute('SELECT 1 FROM users WHERE email=? AND id!=?',
                                                    (email,target['id'])).fetchone():
                    flash('Enter a valid email that is not already in use.', 'error')
                else:
                    con.execute('UPDATE users SET email=?,role=?,active=? WHERE id=?',
                                (email,role,active,target['id']))
                    con.execute('DELETE FROM invites WHERE email=?', (email,))
                    flash('User updated.', 'success')
                return redirect(url_for('team', _anchor='team-access'), code=303)
            elif action == 'revoke_invite':
                con.execute('DELETE FROM invites WHERE email=?', (field('email',True),))
                flash('Invitation revoked.', 'success')
                return redirect(url_for('team', _anchor='pending-invites'), code=303)
            else:
                abort(400)
    return render_team(con, owner, link)


def render_team(con, owner, link=None):
    return render_template('main.html', page='team',
                           users=con.execute('SELECT id,email,role,active FROM users ORDER BY id').fetchall(),
                           invites=con.execute('SELECT email,role,expires FROM invites WHERE expires>? ORDER BY email',
                                               (datetime.now().isoformat(),)).fetchall(),
                           roles=roles, owner=owner, link=link,
                           archived_categories=[r[0] for r in con.execute('SELECT name FROM archived_categories ORDER BY name')])


def update_category(con):
    action = field('action')
    old = field('old')
    name = field('name')
    destination = url_for(request.endpoint, _anchor='expense-categories')
    with con:
        con.execute('BEGIN IMMEDIATE')
        active = category_names()
        all_names = category_names(include_archived=True)
        if action in ('rename_category','delete_category') and old not in active:
            flash('This category is no longer active. Refresh and try again.', 'error')
        elif action == 'restore_category':
            if old in all_names and old not in active:
                con.execute('DELETE FROM archived_categories WHERE name=?', (old,))
                con.execute('INSERT INTO categories VALUES (?)', (old,))
                flash('Category restored.', 'success')
        elif action == 'delete_category':
            con.execute('DELETE FROM categories WHERE name=?', (old,))
            con.execute('INSERT INTO archived_categories VALUES (?)', (old,))
            flash('Category deleted from new expense forms. Existing expenses kept their category.', 'success')
        elif not name or len(name) > 80:
            flash('Enter a category name of 1–80 characters.', 'error')
        elif any(value.casefold()==name.casefold() and (action!='rename_category' or value!=old)
                 for value in all_names):
            flash('That category already exists. Restore it below if it was deleted.', 'error')
        elif action == 'category':
            con.execute('INSERT INTO categories VALUES (?)', (name,))
            flash('Category added.', 'success')
        elif name != old:
            con.execute('UPDATE categories SET name=? WHERE name=?', (name,old))
            con.execute('UPDATE general_expenses SET category=? WHERE category=?', (name,old))
            for event in load_events():
                changed = [row for row in event['entries'] if row.get('category')==old]
                if changed:
                    for row in changed:
                        row['category'] = name
                    store_event(event)
            flash('Category renamed on existing expenses.', 'success')
    return redirect(destination, code=303)

def load_events():
    return [dict(json.loads(r['data']), id=r['id']) for r in db().execute('SELECT * FROM events')]

def event_by_id(event_id):
    row = db().execute('SELECT data FROM events WHERE id=?', (event_id,)).fetchone()
    if not row:
        abort(404)
    return dict(json.loads(row[0]), id=event_id)

@app.route('/staff', methods=['GET','POST'])
def staff():
    con = db()
    issued = None
    if request.method == 'POST':
        ensure_editor()
        action = choice('action', ['save','deactivate','restore','issue_code','revoke_code'])
        staff_id = field('staff_id')
        with con:
            con.execute('BEGIN IMMEDIATE')
            if staff_id and not con.execute('SELECT 1 FROM staff WHERE id=?',(staff_id,)).fetchone():
                abort(404)
            if action == 'save':
                name = field('name',True)
                position = field('position',True)
                if max(len(name),len(position)) > 120:
                    abort(400, 'Keep the name and position to 120 characters each.')
                values = (name, position, choice('rate_type',staff_rate_types), rand_amount())
                if staff_id:
                    con.execute('UPDATE staff SET name=?,position=?,rate_type=?,rate=? WHERE id=?',(*values,staff_id))
                else:
                    con.execute('INSERT INTO staff(name,position,rate_type,rate) VALUES (?,?,?,?)',values)
                flash('Staff member saved.', 'success')
            elif action == 'issue_code' and staff_id:
                member = con.execute('SELECT id,name FROM staff WHERE id=? AND active=1',(staff_id,)).fetchone()
                if not member:
                    abort(400, 'Restore this staff member before generating a code.')
                code = new_staff_code(con, member['id'])
                issued = (member['name'],code)
            elif action == 'revoke_code' and staff_id:
                con.execute('DELETE FROM staff_codes WHERE staff_id=?',(staff_id,))
                flash('Staff login revoked.', 'success')
            elif staff_id:
                if action == 'deactivate':
                    con.execute('DELETE FROM staff_codes WHERE staff_id=?',(staff_id,))
                con.execute('UPDATE staff SET active=? WHERE id=?',(int(action=='restore'),staff_id))
                flash('Staff member restored.' if action=='restore' else 'Staff member archived.', 'success')
            else:
                abort(400, 'Select a staff member first.')
        if issued is None:
            return redirect(url_for('staff'), code=303)
    members = con.execute('''SELECT staff.*, staff_codes.staff_id IS NOT NULL AS has_code
                             FROM staff LEFT JOIN staff_codes ON staff.id=staff_codes.staff_id
                             ORDER BY active DESC, name COLLATE NOCASE, id''').fetchall()
    return render_template('main.html', page='staff', members=members, rate_types=staff_rate_types, issued=issued)


def staff_code_digest(code):
    key = app.secret_key
    return hmac.new(key.encode() if isinstance(key,str) else key, b'staff-login:'+code.encode(), 'sha256').hexdigest()


def new_staff_code(con, staff_id):
    for _ in range(32):
        code = ''.join(secrets.choice(string.ascii_uppercase) for _ in range(4))
        digest = staff_code_digest(code)
        if not con.execute('SELECT 1 FROM staff_codes WHERE digest=?',(digest,)).fetchone():
            con.execute('INSERT OR REPLACE INTO staff_codes(staff_id,digest) VALUES (?,?)',(staff_id,digest))
            return code
    abort(409, 'Could not find an unused code. Please retry.')


@app.route('/staff-login', methods=['GET','POST'])
def staff_login():
    if request.method == 'GET':
        return render_template('staff_portal.html')
    code = request.form.get('code','').strip().upper()
    con = db()
    stamp = int(studio_now().timestamp())
    cutoff = stamp - 900
    keys = ('staff:ip:'+(request.remote_addr or 'unknown'), 'staff:global')
    with con:
        con.execute('BEGIN IMMEDIATE')
        con.execute('DELETE FROM login_attempts WHERE at<=?',(cutoff,))
        for key, limit in zip(keys,(12,40)):
            attempts = con.execute('SELECT COUNT(*) FROM login_attempts WHERE source=? AND at>?',
                                   (key,cutoff)).fetchone()[0]
            if attempts >= limit:
                return render_template('staff_portal.html', error='Too many attempts. Try again in 15 minutes.'), 429
        digest = staff_code_digest(code) if re.fullmatch(r'[A-Z]{4}',code) else ''
        member = con.execute('''SELECT staff.id FROM staff_codes JOIN staff ON staff.id=staff_codes.staff_id
                                WHERE digest=? AND active=1''',(digest,)).fetchone()
        if not member:
            con.executemany('INSERT INTO login_attempts(source,at) VALUES (?,?)',[(key,stamp) for key in keys])
            return render_template('staff_portal.html', error='That code was not recognised.'), 401
    session.clear()
    session['staff_access'] = [member['id'],digest,stamp+43200]
    return redirect(url_for('staff_schedule'), code=303)


@app.get('/my-shifts')
def staff_schedule():
    access = session.get('staff_access')
    member = None
    if access and access[2]>int(studio_now().timestamp()):
        member = db().execute('''SELECT staff.id,name,position,active FROM staff JOIN staff_codes ON staff.id=staff_codes.staff_id
                                 WHERE staff.id=? AND digest=? AND active=1''',access[:2]).fetchone()
    if not member:
        session.pop('staff_access',None)
        return redirect(url_for('staff_login'))
    manual = {}
    for row in db().execute('SELECT * FROM staff_shifts WHERE staff_id=?',(member['id'],)):
        manual.setdefault(row['event_id'], []).append(dict(row))
    people = {member['id']: member}
    now = studio_now().replace(tzinfo=None).isoformat(timespec='minutes')
    upcoming = [
        dict(shift, name=event['name'])
        for event in load_events() if event['status'] not in ('Cancelled','Completed')
        for shift in event_shifts(event, manual.get(event['id'],[]), people) if shift['ends'] > now
    ]
    upcoming.sort(key=lambda shift: shift['starts'])
    return render_template('staff_portal.html', member=member, upcoming=upcoming)


@app.post('/staff-logout')
def staff_logout():
    session.pop('staff_access',None)
    return redirect(url_for('staff_login'), code=303)


def staff_snapshot(existing):
    if 'staff_id' not in request.form:
        return existing
    staff_id = field('staff_id')
    if not staff_id:
        return None
    if existing and staff_id == str(existing['id']):
        return existing
    row = db().execute('SELECT id,name,position,rate_type,rate FROM staff WHERE id=? AND active=1',(staff_id,)).fetchone()
    if row is None:
        abort(400, 'Choose an active staff member.')
    return dict(row)


def overview_lines(entries, predictions):
    grouped = {key: [] for key in predictions}
    standalone = []
    for entry in entries:
        if entry['kind'].startswith('forecast_'):
            continue
        key = entry.get('forecast_id')
        if key in predictions and predictions[key]['kind'] == 'forecast_' + entry['kind']:
            grouped[key].append(entry)
        else:
            standalone.append((None, [entry]))
    return [(prediction, grouped[key]) for key, prediction in predictions.items()] + standalone


def totals(event):
    result = {k: 0 for k in ('income', 'expense', 'forecast_income', 'forecast_expense')}
    present = set()
    for row in event['entries']:
        result[row['kind']] += row['amount']
        present.add(row['kind'])
    result['profit'] = result['income'] - result['expense']
    result['projected'] = result['forecast_income'] - result['forecast_expense']
    result['has_income_forecast'] = 'forecast_income' in present
    result['has_expense_forecast'] = 'forecast_expense' in present
    result['planned'] = result['has_income_forecast'] and result['has_expense_forecast']
    result['margin'] = result['profit'] / result['income'] * 100 if result['income'] else None
    return result

def filtered(events, by_date=True):
    args = request.args
    return sorted([e for e in events if
                   (not args.get('organizer') or e['organizer'] == args['organizer']) and
                   (not args.get('type') or e['type'] == args['type']) and
                   (not args.get('status') or e['status'] == args['status']) and
                   (not by_date or args.get('from','') <= e['start'][:10] <= (args.get('to') or '9999'))],
                  key=lambda e: e['start'])

@app.get('/')
def dashboard():
    current = today()
    month = current.strftime('%Y-%m')
    events = filtered(load_events(), by_date=False)
    selected_month = request.args.get('month') or month
    try:
        month_start = date.fromisoformat(selected_month+'-01')
    except ValueError:
        month_start = current.replace(day=1)
    selected_month = month_start.strftime('%Y-%m')
    month_end = month_start.replace(day=calendar.monthrange(month_start.year,month_start.month)[1])
    period = [e for e in events if e['start'].startswith(selected_month)]
    windows = {'30':'Next 30 days', '60':'Next 60 days', '90':'Next 90 days', 'all':'All upcoming'}
    window = request.args.get('window','30')
    if window not in windows:
        window = '30'
    cutoff = (current + timedelta(days=int(window)-1)).isoformat() if window != 'all' else '9999'
    future = [e for e in events if e['end'][:10] >= current.isoformat() and e['status'] not in ('Cancelled','Completed')]
    upcoming = [e for e in future if e['start'][:10] <= cutoff]
    actual = [e for e in period if e['end'][:10] < current.isoformat() or e['status'] in ('Completed','Cancelled')]
    upcoming_totals = [(event, totals(event)) for event in upcoming]

    def forecast_sum(key, flag):
        amounts = [summary[key] for _, summary in upcoming_totals if summary[flag]]
        return sum(amounts) if amounts else None

    summary = {
        'forecast_income': forecast_sum('forecast_income', 'has_income_forecast'),
        'forecast_expense': forecast_sum('forecast_expense', 'has_expense_forecast'),
        'projected': forecast_sum('projected', 'planned'),
    }
    summary.update({key: sum(totals(event)[key] for event in actual) for key in ('income','expense','profit')})
    chart_groups = [('All events in forecast period', summary['forecast_income'], summary['forecast_expense'],
                     sum(t['income'] for _, t in upcoming_totals), sum(t['expense'] for _, t in upcoming_totals))]
    chart_groups.extend((event['name'],
                         t['forecast_income'] if t['has_income_forecast'] else None,
                         t['forecast_expense'] if t['has_expense_forecast'] else None,
                         t['income'], t['expense']) for event, t in upcoming_totals)
    selected_ids = {event['id'] for event in events}
    alerts = [(event, reason) for event, reason in outstanding_events() if event['id'] in selected_ids]
    overhead = db().execute('SELECT COALESCE(SUM(amount),0) FROM general_expenses WHERE substr(paid_on,1,7)=?',
                            (selected_month,)).fetchone()[0]
    return render_template('main.html', page='dashboard', summary=summary, upcoming=upcoming_totals, actual=actual,
                           month=selected_month, overhead=overhead, overhead_dates={'from':month_start.isoformat(),'to':month_end.isoformat()},
                           windows=windows, window=window, alerts=alerts, chart_groups=chart_groups,
                           planned_count=sum(summary['planned'] for _, summary in upcoming_totals), totals=totals)

@app.get('/calendar')
def schedule():
    try:
        month = date.fromisoformat((request.args.get('month') or today().strftime('%Y-%m')) + '-01')
        following = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        previous = month - timedelta(days=1)
    except (ValueError, OverflowError):
        abort(400)
    events = [e for e in filtered(load_events(), False) if e['start'][:10] < following.isoformat() and e['end'][:10] >= month.isoformat()]
    return render_template('main.html', page='calendar', month=month, previous=previous, following=following,
                           weeks=calendar.Calendar().monthdatescalendar(month.year, month.month), events=events, totals=totals)

def ensure_editor():
    if g.user['role'] == 'Viewer':
        abort(403)

def event_fields(existing=None):
    choices = organizers + ([legacy_organizer] if existing == legacy_organizer else [])
    start, end = iso('start', True), iso('end', True)
    if end < start:
        abort(400, 'End must be after start.')
    crowd = {}
    for key in ('expected', 'attendance'):
        value = field(key)
        if value and (not value.isascii() or not value.isdigit() or len(value) > 8):
            abort(400, 'Attendance must be a whole number.')
        crowd[key] = value
    return dict(name=field('name', True), start=start, end=end, type=choice('type',types),
                organizer=choice('organizer',choices), client=field('client'), status=choice('status',statuses),
                music=field('music'), social=field('social'), notes=field('notes'), **crowd)

def audit(eid, action):
    db().execute('INSERT INTO audit VALUES (?,?,?,?)', (eid,g.user['email'],action,datetime.now().isoformat(timespec='seconds')))

def create_event(event):
    event.pop('id', None)
    eid = db().execute('INSERT INTO events(data) VALUES (?)', (json.dumps(event),)).lastrowid
    audit(eid, 'Event created')
    return eid

@app.route('/events/new', methods=['GET','POST'])
def new_event():
    ensure_editor()
    if request.method == 'POST':
        with db():
            eid = create_event(dict(event_fields(), entries=[], closed=False))
            event = event_by_id(eid)
            update_event_image(event)
            store_event(event)
            return redirect(url_for('event_page', eid=eid))
    start = request.args.get('date', today().isoformat())
    return render_template('main.html', page='new', e=dict(start=start+'T18:00', end=start+'T23:00'))

def image_type(data):
    for prefix, mime in ((b'\xff\xd8\xff','image/jpeg'), (b'\x89PNG\r\n\x1a\n','image/png'),
                         (b'GIF87a','image/gif'), (b'GIF89a','image/gif')):
        if data.startswith(prefix):
            return mime
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None

def upload(eid, required=False, images_only=False):
    file = request.files.get('event_image' if images_only else 'attachment')
    if not file or not file.filename:
        if required:
            abort(400, 'Select a file.')
        return None
    name = Path(file.filename.replace('\\','/')).name[:180]
    data = file.read(10*1024*1024+1)
    if len(data) > 10*1024*1024 or not (image_type(data) or (not images_only and data.startswith(b'%PDF-'))):
        formats = 'PNG, JPEG, GIF, or WebP' if images_only else 'PNG, JPEG, GIF, WebP, or PDF'
        abort(400, f'Use a {formats} file up to 10 MB.')
    return db().execute('INSERT INTO files(event,name,data) VALUES (?,?,?)',(eid,name,data)).lastrowid

def store_event(event):
    db().execute('UPDATE events SET data=? WHERE id=?', (json.dumps(event), event['id']))

def update_event_image(event):
    image = upload(event['id'], images_only=True)
    if image or request.form.get('remove_image'):
        if event.get('image'):
            db().execute('DELETE FROM files WHERE id=? AND event=?', (event['image'], event['id']))
        event['image'] = image

@app.get('/events/<int:eid>/image')
def event_image(eid):
    event = event_by_id(eid)
    row = db().execute('SELECT * FROM files WHERE id=? AND event=?', (event.get('image'), eid)).fetchone()
    if not row or not image_type(row['data']):
        abort(404)
    return send_file(io.BytesIO(row['data']), mimetype=image_type(row['data']))

@app.get('/files/<int:fid>')
def attachment(fid):
    r = db().execute('SELECT * FROM files WHERE id=?', (fid,)).fetchone()
    if not r:
        abort(404)
    response = send_file(io.BytesIO(r['data']), mimetype='application/octet-stream', as_attachment=True, download_name=r['name'])
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = 'private, no-store'
    return response

def event_shifts(event, manual, people):
    shifts = list(manual)
    assigned = {shift['staff_id'] for shift in shifts}
    for entry in event['entries']:
        person = entry.get('staff')
        if entry['kind'] != 'forecast_expense' or not person:
            continue
        staff_id = person['id']
        if staff_id in assigned or staff_id not in people:
            continue
        current = people[staff_id]
        shifts.append(dict(staff_id=staff_id, name=current['name'], position=current['position'],
                           active=current['active'], starts=event['start'], ends=event['end'],
                           instructions='', uses_event_hours=True))
        assigned.add(staff_id)
    return sorted(shifts, key=lambda shift: shift['starts'])


def update_shift(con, eid, action):
    shift_id = field('shift_id')
    previous = None
    if shift_id:
        previous = con.execute('SELECT * FROM staff_shifts WHERE id=? AND event_id=?',(shift_id,eid)).fetchone()
        if not previous:
            abort(404)
    if action == 'remove_shift':
        if not previous:
            abort(404)
        con.execute('DELETE FROM staff_shifts WHERE id=?',(shift_id,))
        return
    staff_id = field('staff_id',True)
    person = con.execute('SELECT active FROM staff WHERE id=?',(staff_id,)).fetchone()
    if not person or (not person['active'] and not (previous and str(previous['staff_id'])==staff_id)):
        abort(400, 'Choose an active staff member.')
    starts, ends = iso('shift_start',True), iso('shift_end',True)
    if any(datetime.fromisoformat(value).tzinfo for value in (starts,ends)) or starts >= ends:
        abort(400, 'Enter Cape Town shift times with an end after the start.')
    values = (staff_id, starts, ends, field('instructions'))
    try:
        if previous:
            con.execute('UPDATE staff_shifts SET staff_id=?,starts=?,ends=?,instructions=? WHERE id=?',(*values,shift_id))
        else:
            con.execute('INSERT INTO staff_shifts(staff_id,starts,ends,instructions,event_id) VALUES (?,?,?,?,?)',
                        (*values,eid))
    except sqlite3.IntegrityError:
        abort(409, 'This staff member already has that exact shift on this event.')


@app.route('/events/<int:eid>', methods=['GET','POST'])
def event_page(eid):
    con = db()
    tab = request.args.get('tab','overview')
    if request.method == 'POST':
        ensure_editor()
        with con:
            con.execute('BEGIN IMMEDIATE')
            e = event_by_id(eid)
            action = field('action')
            if action == 'clone':
                target = date.fromisoformat(iso('date'))
                delta = target - date.fromisoformat(e['start'][:10])
                copy = dict(e, name=e['name']+' (copy)', status='Draft', closed=False, attendance='',
                            start=(datetime.fromisoformat(e['start'])+delta).isoformat(timespec='minutes'),
                            end=(datetime.fromisoformat(e['end'])+delta).isoformat(timespec='minutes'),
                            entries=[dict(r, file=None) for r in e['entries'] if r['kind'].startswith('forecast_')] if request.form.get('budget') else [],
                            documents=[], image=None, discussion_notes=[])
                return redirect(url_for('event_page', eid=create_event(copy)))
            if action == 'close':
                if e['status'] != 'Completed':
                    abort(400, 'Complete the event before closing its finances.')
                e['closed'] = not e['closed']
            elif action == 'details':
                details = event_fields(e['organizer'])
                if e['closed'] and details['status'] != 'Completed':
                    abort(400, 'Reopen finances before changing status.')
                e.update(details)
                update_event_image(e)
            elif action == 'append_note':
                e.setdefault('discussion_notes',[]).append(dict(body=field('discussion',True),
                    author=g.user['email'], created=studio_now().isoformat(timespec='seconds')))
            elif action in ('save_shift','remove_shift'):
                update_shift(con,eid,action)
            elif action == 'expense_paid':
                if e['closed']:
                    abort(409, 'Reopen finances before editing entries.')
                forecast_id = field('forecast_id', True)
                prediction = next((r for r in e['entries'] if r['id'] == forecast_id
                                   and r['kind'] == 'forecast_expense'), None)
                if prediction is None:
                    abort(404)
                payments = [r for r in e['entries'] if r['kind'] == 'expense'
                            and r.get('forecast_id') == prediction['id']]
                if len(payments) > 1:
                    abort(409, 'This expense has multiple existing payments. Edit them individually.')
                paid = rand_amount()
                if payments:
                    payment = payments[0]
                    payment['amount'] = paid
                else:
                    payment = dict(prediction, id=secrets.token_hex(8), kind='expense', amount=paid,
                                   forecast_id=prediction['id'], date=today().isoformat(), file=None)
                    e['entries'].append(payment)
                payment.update(expense_payment_details(payment))
                attachment_id = upload(eid)
                if attachment_id:
                    if payment.get('file'):
                        con.execute('DELETE FROM files WHERE id=? AND event=?', (payment['file'], eid))
                    payment['file'] = attachment_id
                action = 'Final expense amount updated' if payments else 'Final expense amount recorded'
                flash('Final amount paid saved.', 'success')
            elif action in ('inventory','remove'):
                if e['closed']:
                    abort(409, 'Reopen finances before editing entries.')
                old = next((r for r in e['entries'] if r['id']==field('id')),None)
                if action == 'remove':
                    if not old:
                        abort(404)
                    e['entries'].remove(old)
                    for entry in e['entries']:
                        if entry.get('forecast_id') == old['id']:
                            entry.pop('forecast_id')
                else:
                    kind = choice('kind',['income','expense','forecast_income','forecast_expense'])
                    if old and kind != old['kind']:
                        abort(400, 'An entry cannot change between predicted and actual.')
                    forecast_id = field('forecast_id')
                    if forecast_id and not any(r['id'] == forecast_id and r['kind'] == 'forecast_' + kind
                                               for r in e['entries']):
                        abort(400, 'Select a prediction for this type of entry.')
                    row = dict(forecast_id=forecast_id, id=old['id'] if old else secrets.token_hex(8), kind=kind,
                               name=field('name', True), category='', method='', reference='', date='', file=None)
                    if kind.endswith('expense'):
                        row.update(expense_details(kind))
                        if kind == 'forecast_expense' or (old and old.get('staff')):
                            row['staff'] = staff_snapshot((old or {}).get('staff'))
                        row['category'] = expense_category(old.get('category','') if old else '')
                        row['payee'] = field('payee')
                    else:
                        row['amount'] = rand_amount()
                    if not kind.startswith('forecast'):
                        row['date'] = iso('date')
                    row['file'] = upload(eid) or (old and old.get('file'))
                    if kind=='expense':
                        row.update(expense_payment_details(old or {}))
                    if kind=='income':
                        row['method'] = choice('method',methods)
                        row['reference'] = field('reference')
                        if row['method'] != 'Cash' and not row['reference']:
                            abort(400, f"Enter the payment reference for {row['method']}.")
                    if old:
                        e['entries'][e['entries'].index(old)] = row
                    else:
                        e['entries'].append(row)
                if old and old.get('file') and (action=='remove' or old['file'] != row['file']):
                    con.execute('DELETE FROM files WHERE id=? AND event=?',(old['file'],eid))
                action = f'{kind.replace("_"," ").title()} {"updated" if old else "added"}' if action=='inventory' else f'{old["kind"].replace("_"," ").title()} removed'
            elif action == 'file':
                e.setdefault('documents',[]).append(upload(eid, True))
            elif action == 'remove_file':
                fid = next((v for v in e.get('documents',[]) if str(v)==field('id')),None)
                if not fid:
                    abort(404)
                e['documents'].remove(fid)
                con.execute('DELETE FROM files WHERE id=? AND event=?',(fid,eid))
            else:
                abort(400)
            store_event(e)
            audit(eid, action)
        if action == 'append_note':
            flash('Event note added.','success')
            return redirect(url_for('event_page',eid=eid,tab='details',_anchor='discussion-notes'), code=303)
        if action in ('save_shift','remove_shift'):
            flash('Shift saved.' if action=='save_shift' else 'Shift removed.','success')
            return redirect(url_for('event_page',eid=eid,tab='details',_anchor='staff-shifts'), code=303)
        if tab == 'income':
            flash('Income entry saved.' if not action.endswith('removed') else 'Income entry removed.', 'success')
        return redirect(url_for('event_page', eid=eid, tab=tab))
    e = event_by_id(eid)
    files = {r['id']:r['name'] for r in con.execute('SELECT id,name FROM files WHERE event=?',(eid,))}
    history = con.execute('SELECT * FROM audit WHERE event=? ORDER BY rowid DESC',(eid,)).fetchall()
    predictions = {r['id']: r for r in e['entries'] if r['kind'].startswith('forecast_')}
    people = {row['id']:row for row in con.execute('SELECT * FROM staff ORDER BY name COLLATE NOCASE')}
    shifts = []
    if tab in ('details','overview'):
        manual = con.execute('''SELECT staff_shifts.*,name,position,active FROM staff_shifts JOIN staff ON staff.id=staff_id
                                WHERE event_id=? ORDER BY starts,staff_shifts.id''',(eid,)).fetchall()
        shifts = event_shifts(e, manual, people)
    return render_template('main.html', page='event', shifts=shifts, e=e, tab=tab, t=totals(e), files=files, history=history,
                           predictions=predictions, paired_lines=overview_lines(e['entries'], predictions),
                           staff_options=[row for row in people.values() if row['active']])

@app.get('/documents/<int:fid>/view')
def view_document(fid):
    row = db().execute('SELECT name,data FROM files WHERE id=? AND event=0', (fid,)).fetchone()
    if not row:
        abort(404)
    mime = image_type(row['data']) or 'application/pdf'
    return send_file(io.BytesIO(row['data']), mimetype=mime, download_name=row['name'])


@app.route('/documents', methods=['GET','POST'])
def documents():
    if request.method == 'POST':
        ensure_editor()
        with db():
            upload(0, required=True)
        return redirect(url_for('documents'))
    records = db().execute('SELECT id,name FROM files WHERE event=0 ORDER BY id DESC').fetchall()
    return render_template('main.html', page='documents', documents=records)


def outstanding_events():
    day = today().isoformat()
    alerts = []
    for event in load_events():
        if event['status'] == 'Cancelled' or event['closed']:
            continue
        summary = totals(event)
        if event['status'] == 'Completed' or event['end'][:10] < day:
            alerts.append((event, 'Financial review due'))
        elif not summary['planned']:
            alerts.append((event, 'Missing forecast'))
        elif summary['projected'] < 0:
            alerts.append((event, 'Projected loss'))
    return sorted(alerts, key=lambda row: row[0]['start'])


def inbox_count():
    return db().execute('SELECT count(*) FROM inbox WHERE recipient=? AND done=0',
                        (g.user['id'],)).fetchone()[0]


@app.route('/inbox', methods=['GET','POST'])
def inbox():
    con = db()
    user_id = g.user['id']
    if request.method == 'POST':
        action = choice('action', ['send', 'complete', 'reopen', 'read_thread'])
        with con:
            if action == 'send':
                kind = choice('kind', ['Message','To-do','Reminder'])
                due = iso('due') if field('due') else None
                recipient = con.execute('SELECT id FROM users WHERE id=? AND active=1',
                                        (field('recipient', True),)).fetchone()
                if not recipient or (kind == 'Reminder' and not due):
                    abort(400, 'Choose an active recipient and a date for reminders.')
                con.execute('INSERT INTO inbox(sender,recipient,kind,body,due,created) VALUES (?,?,?,?,?,?)',
                            (user_id,recipient['id'],kind,field('body',True),due,
                             datetime.now(ZoneInfo('Africa/Johannesburg')).isoformat(timespec='seconds')))
            elif action == 'read_thread':
                con.execute("UPDATE inbox SET done=1 WHERE recipient=? AND sender=? AND kind='Message' AND id<=? AND done=0",
                            (user_id, field('peer', True), field('through', True)))
            else:
                con.execute('UPDATE inbox SET done=? WHERE id=? AND recipient=?',
                            (int(action == 'complete'), field('id', True), user_id))
        if request.form.get('panel') == '1':
            return {'count': inbox_count()+len(outstanding_events())}
        return redirect(url_for('inbox'))
    people = con.execute('SELECT id,email FROM users WHERE active=1 ORDER BY email').fetchall()
    received = con.execute('SELECT inbox.*, users.email FROM inbox JOIN users ON users.id=inbox.sender '
                           'WHERE recipient=? ORDER BY done, id DESC', (user_id,)).fetchall()
    sent = con.execute('SELECT inbox.*, users.email FROM inbox JOIN users ON users.id=inbox.recipient '
                       'WHERE sender=? AND recipient!=? ORDER BY id DESC', (user_id,user_id)).fetchall()
    return render_template('main.html', page='inbox', people=people, received=received, sent=sent,
                           alerts=outstanding_events())


@app.get('/inbox/panel')
def inbox_panel():
    con = db()
    uid = g.user['id']
    view = request.args.get('view', 'chat')
    if view not in ('chat','tasks','alerts'):
        abort(400)
    peers = con.execute('''
        WITH conversations AS (
            SELECT CASE WHEN sender = :uid THEN recipient ELSE sender END AS peer,
                   MAX(id) AS latest,
                   SUM(CASE WHEN recipient = :uid AND done = 0 THEN 1 ELSE 0 END) AS unread
            FROM inbox WHERE kind='Message' AND (sender=:uid OR recipient=:uid)
            GROUP BY peer
        )
        SELECT users.id, email, active, latest, COALESCE(unread,0) AS unread
        FROM users LEFT JOIN conversations ON users.id=conversations.peer
        WHERE users.active=1 OR conversations.latest IS NOT NULL
        ORDER BY unread DESC, latest DESC, email
    ''', {'uid': uid}).fetchall()
    peer_id = request.args.get('peer', type=int)
    peer = next((person for person in peers if person['id']==peer_id), None)
    if peer is None:
        peer = next((person for person in peers if person['id']!=uid), g.user)
    if view == 'chat':
        messages = con.execute('''
            SELECT * FROM inbox WHERE kind='Message' AND
            ((sender=? AND recipient=?) OR (sender=? AND recipient=?)) ORDER BY id
        ''', (uid,peer['id'],peer['id'],uid)).fetchall()
        unread_through = max((msg['id'] for msg in messages if msg['recipient']==uid and not msg['done']), default=0)
    else:
        messages = con.execute('''
            SELECT inbox.*, s.email AS sender_email, r.email AS recipient_email
            FROM inbox JOIN users s ON s.id=inbox.sender JOIN users r ON r.id=inbox.recipient
            WHERE kind!='Message' AND (sender=? OR recipient=?) ORDER BY done, due IS NULL, due, id DESC
        ''', (uid,uid)).fetchall() if view=='tasks' else []
        unread_through = 0
    return render_template('inbox_panel.html', view=view, peers=peers, peer=peer,
                           messages=messages, unread_through=unread_through, alerts=outstanding_events())


@app.get('/events/<int:eid>/report.pdf')
def event_report(eid):
    from report_pdf import generate_report

    event = event_by_id(eid)
    totals_of_event = totals(event)
    kinds = {'forecast_income':'Predicted income','forecast_expense':'Predicted expense',
             'income':'Actual income','expense':'Actual expense'}
    files = {row['id']: row['name'] for row in db().execute('SELECT id,name FROM files WHERE event=?', (eid,))}
    headers = ['Type','Description','Category or source','Payment method','Reference','Date','Supporting file','Amount (ZAR)']

    def line_details(row):
        parts = [row['name']]
        if row.get('staff'):
            person = row['staff']
            parts.append(f"{person['name']} ({person['position']}, {person['rate_type'].lower()})")
        if row.get('description'):
            parts.append(row['description'])
        if row.get('quantity'):
            parts.append(f"{row['quantity']} × {money(row['unit_cost'])}")
        if row.get('payment_notes'):
            parts.append('Payment notes: ' + row['payment_notes'])
        return ' · '.join(parts)

    rows = [[kinds[row['kind']],line_details(row),row['category'] or row.get('payee',''),row['method'],
             row['reference'],row['date'],files.get(row.get('file'),''),str(Decimal(row['amount'])/100)]
            for row in sorted(event['entries'], key=lambda row: (list(kinds).index(row['kind']),row['date']))]
    stat_keys = [('Predicted income','forecast_income'),('Predicted expenses','forecast_expense'),
                 ('Projected profit','projected'),('Actual income','income'),
                 ('Actual expenses','expense'),('Actual profit','profit')]
    present = {row['kind'] for row in event['entries']}
    stats = []
    for label, key in stat_keys:
        missing = (key.startswith('forecast_') and key not in present) or (key == 'projected' and not totals_of_event['planned'])
        stats.append((label, '—' if missing else money(totals_of_event[key])))
    metadata = [event['name'], f"{event['start'].replace('T', ' ')} to {event['end'].replace('T', ' ')}",
                event['type'], event['status'], event['organizer']]
    for label, key in [('Client','client'),('Expected crowd','expected'),('Actual attendance','attendance'),
                       ('Music style','music'),('Social media','social'),('Notes','notes')]:
        if event.get(key):
            metadata.append(f"{label}: {event[key]}")
    supporting = [files[fid] for fid in event.get('documents',[]) if fid in files]
    if supporting:
        metadata.append('Event documents: '+', '.join(supporting))
    pdf = generate_report('Event financial report', headers, rows, '  |  '.join(metadata),
                          today().strftime('%d %b %Y'), stats=stats)
    return send_file(pdf, mimetype='application/pdf', as_attachment=True,
                     download_name=f'defected-studio-event-{eid}.pdf')


def filtered_general_expenses(start='', end='', category='', method=''):
    return db().execute('''
        SELECT general_expenses.*, files.name AS filename
        FROM general_expenses LEFT JOIN files ON files.id=general_expenses.file_id
        WHERE paid_on BETWEEN ? AND ? AND (?='' OR category=?) AND (?='' OR method=?)
        ORDER BY paid_on DESC, general_expenses.id DESC
    ''', (start or '', end or '9999', category, category, method, method)).fetchall()


@app.route('/general-expenses', methods=['GET','POST'])
def general_expenses():
    con = db()
    if request.method == 'POST':
        ensure_editor()
        with con:
            con.execute('BEGIN IMMEDIATE')
            item_id = field('id')
            old = con.execute('SELECT * FROM general_expenses WHERE id=?',(item_id,)).fetchone() if item_id else None
            if item_id and not old:
                abort(404)
            category = expense_category(old['category'] if old else '')
            method = field('method')
            if method and method not in expense_methods:
                abort(400, 'Choose Cash or EFT for the payment.')
            values = (iso('paid_on'), field('title',True), category, rand_amount(), method, field('payee'), field('notes'))
            attachment_id = upload(None)
            if old:
                con.execute('''UPDATE general_expenses SET paid_on=?, title=?, category=?, amount=?,
                               method=?, payee=?, notes=?, file_id=? WHERE id=?''',
                            (*values, attachment_id or old['file_id'], old['id']))
                if attachment_id and old['file_id']:
                    con.execute('DELETE FROM files WHERE id=? AND event IS NULL', (old['file_id'],))
            else:
                con.execute('''INSERT INTO general_expenses(paid_on,title,category,amount,method,payee,notes,file_id)
                               VALUES (?,?,?,?,?,?,?,?)''', (*values, attachment_id))
        flash('General expense saved.', 'success')
        return redirect(url_for('general_expenses'), code=303)
    day = today()
    first = day.replace(day=1)
    last = day.replace(day=calendar.monthrange(day.year,day.month)[1])
    start = request.args.get('from',first.isoformat())
    end = request.args.get('to',last.isoformat())
    category = request.args.get('category','')
    method = request.args.get('method','')
    expenses = filtered_general_expenses(start,end,category,method)
    return render_template('main.html', page='general_expenses', expenses=expenses,
                           expense_total=sum(row['amount'] for row in expenses),
                           expense_filters={'from':start,'to':end,'category':category,'method':method})


@app.get('/reports')
def reports():
    transaction = request.args.get('view') == 'transactions'
    events = filtered(load_events(), not transaction)
    view = request.args.get('view','events')
    def lines(e):
        return [r for r in e['entries'] if
                (not request.args.get('category') or r['category']==request.args['category']) and
                (not request.args.get('method') or r['method']==request.args['method']) and
                (not transaction or (r['date'] and request.args.get('from','') <= r['date'] <= (request.args.get('to') or '9999')))]
    pdf_stats = None
    if view=='general':
        args = request.args
        general = filtered_general_expenses(args.get('from',''),args.get('to',''),args.get('category',''),args.get('method',''))
        headers = ['Date','Title','Category','Supplier','Payment method','Notes','Supporting file','Amount (ZAR)']
        rows = [[r['paid_on'],r['title'],r['category'],r['payee'],r['method'],r['notes'],r['filename'] or '',
                 str(Decimal(r['amount'])/100)] for r in general]
        pdf_stats = [('General expenses paid',money(sum(r['amount'] for r in general)))]
    elif not transaction:
        if view=='upcoming':
            events = [e for e in events if e['end'] >= today().isoformat() and e['status'] not in ('Completed','Cancelled')]
        if view=='past':
            events = [e for e in events if e['end'] < today().isoformat() or e['status'] in ('Completed','Cancelled')]
        if request.args.get('category') or request.args.get('method'):
            events = [dict(e, entries=lines(e)) for e in events if lines(e)]
        headers = ['Event','Date','Organizer','Client','Status','Expected crowd','Forecast income','Budgeted expenses','Projected profit','Turnover','Expenses','Profit','Margin %','Profit variance']
        rows = []
        for e in events:
            t = totals(e)
            rows.append([e['name'],e['start'][:10],e['organizer'],e.get('client',''),e['status'],e['expected'],
                        *[str(Decimal(t[k])/100) if t['planned'] or k in ('income','expense','profit') else '' for k in
                          ('forecast_income','forecast_expense','projected','income','expense','profit')],
                        f'{t["margin"]:.1f}' if t['margin'] is not None else '',
                        str(Decimal(t['profit']-t['projected'])/100) if t['planned'] else ''])
    else:
        headers = ['Event','Date','Type','Description','Category','Payment method','Reference','Amount (ZAR)']
        rows = sorted([[e['name'],r['date'],r['kind'].title(),r['name'],r['category'],r['method'],r['reference'],
                        str(Decimal(r['amount'])/100)] for e in events for r in lines(e)], key=lambda r:r[1], reverse=True)
    if request.args.get('export') == 'pdf':
        from report_pdf import generate_report

        title = {'events': 'Event performance', 'past': 'Past events',
                 'upcoming': 'Upcoming events', 'transactions': 'Transactions', 'general':'General expenses'}.get(view, 'Event performance')
        args = request.args
        period = f"Period: {args.get('from') or 'Any start date'} to {args.get('to') or 'Any end date'}"
        selection = [f"{label}: {args[key]}" for key, label in (
            ('organizer','Organizer'), ('type','Event type'), ('status','Status'),
            ('category','Category'), ('method','Payment method'))
            if args.get(key) and (view!='general' or key in ('category','method'))]
        document = generate_report(title, headers, rows, '  |  '.join([period, *selection]),
                                   today().strftime('%d %b %Y'), stats=pdf_stats)
        return send_file(document, mimetype='application/pdf', as_attachment=True,
                         download_name=f'defected-studio-{title.lower().replace(" ", "-")}.pdf')
    if request.args.get('export') == 'csv':
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) and not v.replace('.', '', 1).lstrip('-').isdigit() else v for v in row])
        return send_file(io.BytesIO(out.getvalue().encode('utf-8-sig')), mimetype='text/csv', as_attachment=True, download_name='defected-studio-report.csv')
    params = request.args.to_dict()
    params.pop('export', None)
    return render_template('main.html', page='reports', headers=headers, rows=rows, params=params, view=view)
