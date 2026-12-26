"""First-login eligibility belongs to the account, visibility to its first session."""


def claim_first_login(c, sale_id):
    return bool(c.execute(
        'UPDATE sales SET first_login_at=now() WHERE id=%s AND first_login_at IS NULL RETURNING id',
        (sale_id,),
    ).fetchone())


def session_guide(c, token_hash):
    row = c.execute('SELECT show_first_login_guide FROM auth_sessions WHERE token_hash=%s',
                    (token_hash,)).fetchone()
    return bool(row and row['show_first_login_guide'])
