import argparse
import getpass
import json
import re
from uuid import UUID, uuid4

from src.agent.tools import index_units
from src.core.database import audit, db, run_migrations
from src.core.security import hasher
from src.models.staff import PropertyWrite
from src.services.inventory_service import save


def migrate():
    run_migrations()


def migrate_tenants():
    """Explicit staged ownership upgrade; rehearse before deployment cutover."""
    run_migrations(tenant_upgrade=True)


def create_sale(username, password):
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    with db(write=True) as c:
        c.execute(
            "INSERT INTO sales(id,username,password_hash) VALUES (%s,%s,%s)",
            (str(uuid4()), username, hasher.hash(password)),
        )


def change_unit(uid, availability, price):
    with db(write=True) as c:
        row = c.execute("SELECT * FROM properties WHERE id=%s", (uid,)).fetchone()
        if not row:
            raise ValueError("Unknown unit")
        data = {k: row[k] for k in PropertyWrite.model_fields}
        data["availability"] = availability
        if price is not None:
            data["price"] = price
        save(c, "properties", PropertyWrite.model_validate(data), "operator")


def bootstrap_admin(username):
    password = getpass.getpass("Admin password (12+ characters): ")
    if len(password) < 12 or len(password) > 200:
        raise ValueError("Password must contain 12 to 200 characters")
    with db(write=True) as c:
        if c.execute("SELECT id FROM sales WHERE username=%s", (username,)).fetchone():
            raise ValueError("Username already exists; choose a new admin username")
        if c.execute("SELECT id FROM sales WHERE role='ADMIN' AND active=true LIMIT 1").fetchone():
            raise ValueError("An active Admin exists; use the dashboard to add another")
        c.execute(
            "INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,'ADMIN')",
            (str(uuid4()), username, hasher.hash(password)),
        )
        audit(c, None, "operator", "ADMIN_BOOTSTRAPPED", {"username": username})


def manage_dev(username, action='create', password=None):
    """Operator-only provisioning; never accepts passwords on the command line."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{2,63}', username):
        raise ValueError('Username must contain 3 to 64 safe characters')
    if action in ('create', 'reset-password'):
        password = password if password is not None else getpass.getpass('Developer password (12+ characters): ')
        if not 12 <= len(password) <= 200:
            raise ValueError('Password must contain 12 to 200 characters')
    with db(write=True) as c:
        row = c.execute('SELECT * FROM sales WHERE username=%s FOR UPDATE', (username,)).fetchone()
        if action == 'create':
            if row:
                raise ValueError('Username already exists; no existing account will be replaced or promoted')
            c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,'DEV')",
                      (str(uuid4()), username, hasher.hash(password)))
        else:
            if not row or row['role'] != 'DEV':
                raise ValueError('Command requires an existing DEV account')
            if action == 'reset-password':
                c.execute('UPDATE sales SET password_hash=%s,version=version+1 WHERE id=%s',
                          (hasher.hash(password), row['id']))
            else:
                c.execute('UPDATE sales SET active=%s,version=version+1 WHERE id=%s',
                          (action == 'enable', row['id']))
            c.execute('DELETE FROM auth_sessions WHERE sale_id=%s', (row['id'],))
        audit(c, None, 'operator', 'DEV_' + action.upper().replace('-', '_'), {'username': username})
    print('Developer account ' + action + ' completed: ' + username)


def issue_owner_claim(username, tenant_id, email):
    from src.core.security import digest
    from src.services import identity_service as identity
    password = getpass.getpass('Operator password: ')
    code = getpass.getpass('Current platform authenticator code: ')
    with db(write=True) as c:
        identity.require_lifecycle(c)
        user = identity.primary_identity(c, username, password)
        if not c.execute("SELECT 1 FROM platform_grants WHERE user_id=%s AND role='OPERATOR' AND enabled", (user['id'],)).fetchone():
            raise ValueError('An enabled operator grant is required')
        if not c.execute('SELECT 1 FROM identity_mfa WHERE user_id=%s AND confirmed', (user['id'],)).fetchone():
            raise ValueError('Enroll platform MFA before using owner-claim provisioning')
        challenge = identity.begin_mfa(c, user)
        _, session, _ = identity.complete_mfa(c, challenge['challenge'], code)
        c.execute('DELETE FROM auth_sessions WHERE token_hash=%s', (digest(session),))
        result = identity.provision_owner_claim(c, user['id'], UUID(tenant_id), email)
    print('Owner claim queued: ' + result['id'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("migrate", "tenant-migrate", "owner-claim", "operator", "internal-agency", "internal-ai", "sale", "admin", "dev", "ai-maintenance", "index", "unit", "purge-mock"))
    parser.add_argument('--attempts', type=int, default=100, help='Maximum internal AI provider attempts (1-100)')
    parser.add_argument('--owner-username', help='Existing legacy Admin for internal-agency')
    parser.add_argument('--reason', help='Administrative reason for internal-agency')
    parser.add_argument('--days', type=int)
    parser.add_argument('--listings', type=int, default=10000)
    parser.add_argument('--members', type=int, default=10)
    parser.add_argument('--keys', type=int, default=5)
    parser.add_argument('--tenant-id')
    parser.add_argument('--email')
    parser.add_argument('--action', choices=('create','reset-password','disable','enable'), default='create', help='DEV account lifecycle')
    parser.add_argument("--apply", action="store_true", help="Permanently delete confirmed archived mocks (purge-mock only)")
    parser.add_argument("--username")
    parser.add_argument("--unit-id")
    parser.add_argument("--availability", choices=("AVAILABLE", "HELD", "SOLD"), default="AVAILABLE")
    parser.add_argument("--price", type=int)
    args = parser.parse_args()
    args.days = args.days if args.days is not None else 30 if args.command == 'internal-ai' else 365
    if args.command == 'internal-ai' and not (args.username and args.reason):
        parser.error('internal-ai requires --username (operator reference) and --reason')
    if args.command == 'internal-agency' and not (args.username and args.owner_username and args.reason):
        parser.error('internal-agency requires --username (operator), --owner-username and --reason')
    if args.command == 'operator' and (not args.username or args.action != 'create'):
        parser.error('operator requires --username and supports first-account creation only')
    if args.command == 'dev' and not args.username:
        parser.error('--username is required for DEV account commands')
    if args.command=='owner-claim' and not (args.username and args.tenant_id and args.email):
        parser.error('--username, --tenant-id and --email are required for owner claims')
    args.username = args.username or 'sale'
    if args.command == "migrate":
        migrate()
    elif args.command == "tenant-migrate":
        migrate_tenants()
    elif args.command == 'owner-claim':
        issue_owner_claim(args.username, args.tenant_id, args.email)
    elif args.command == 'operator':
        from src.services.operator_bootstrap import bootstrap_operator
        try:
            bootstrap_operator(args.username)
        except ValueError as error:
            parser.error(str(error))
    elif args.command == 'internal-ai':
        from src.services.internal_ai_bootstrap import bootstrap_internal_ai
        try:
            print(json.dumps(bootstrap_internal_ai(args.username,reason=args.reason,days=args.days,attempts=args.attempts)))
        except ValueError as error:
            parser.error(str(error))
    elif args.command == 'internal-agency':
        from src.services.internal_agency_bootstrap import bootstrap_internal_agency
        try:
            bootstrap_internal_agency(args.username, args.owner_username, reason=args.reason,
                                     days=args.days, listings=args.listings, members=args.members, keys=args.keys)
        except ValueError as error:
            parser.error(str(error))
    elif args.command == "purge-mock":
        from src.services.mock_cleanup import purge_mock_catalog
        with db(write=True) as c:
            report = purge_mock_catalog(c, apply=args.apply)
        print(json.dumps(report, indent=2))
    elif args.command == "sale":
        create_sale(args.username, getpass.getpass("Sale password: "))
    elif args.command == "admin":
        bootstrap_admin(args.username)
    elif args.command == 'dev':
        manage_dev(args.username, args.action)
    elif args.command == 'ai-maintenance':
        from src.services.ai_diagnostics import maintenance
        print(json.dumps(maintenance(), default=str))
    elif args.command == "unit":
        change_unit(args.unit_id, args.availability, args.price)
    else:
        with db() as c:
            rows = c.execute("SELECT * FROM properties ORDER BY id").fetchall()
        index_units(rows)


if __name__ == "__main__":
    main()
