from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from src.api.deps import authenticated_staff
from src.core.config import settings
from src.core.database import db
from src.core.security import DUMMY_HASH, client_ip, digest, limit, new_token, verify_password
from src.models.schemas import Login
from src.services import identity_service as identity
from src.services.first_login_guide import claim_first_login, session_guide

router = APIRouter(prefix="/auth", tags=["auth"])


def demo_accounts():
    accounts = tuple(name.strip() for name in settings.demo_login_accounts.split(',') if name.strip())
    return accounts if settings.tenant_enforcement and len(accounts) == 3 and len(set(accounts)) == 3 else ()


@router.get('/demo')
def demo_options():
    labels = ('Quản trị viên', 'Chuyên viên Hoàng', 'Chuyên viên Quyên')
    return {'accounts': [{'key': str(i), 'label': labels[i]} for i in range(len(demo_accounts()))]}


class DemoLogin(BaseModel):
    account: Literal['0', '1', '2']


@router.post('/demo')
def demo_login(body: DemoLogin, request: Request, response: Response):
    accounts = demo_accounts()
    if not accounts:
        raise HTTPException(404, 'Đăng nhập demo chưa được bật.')
    limit('demo-login-ip:' + client_ip(request), 20)
    with db(write=True) as c:
        identity.require_lifecycle(c)
        user = c.execute("SELECT u.*,s.username,s.role FROM users u JOIN sales s ON s.id=u.legacy_sale_id "
                         "WHERE s.username=%s AND s.active AND u.state='ACTIVE' AND s.role IN ('ADMIN','SALE')",
                         (accounts[int(body.account)],)).fetchone()
        if not user or identity.platform_granted(c, user['id']):
            raise HTTPException(403, 'Tài khoản demo không khả dụng.')
        c.execute("SELECT set_config('app.user_id',%s,true)", (str(user['id']),))
        try:
            memberships = c.execute("SELECT m.id,m.version,t.slug,t.state FROM memberships m JOIN tenants t ON t.id=m.tenant_id "
                                    "WHERE m.user_id=%s AND m.state='ACTIVE'", (user['id'],)).fetchall()
        finally:
            c.execute("SELECT set_config('app.user_id','',true)")
        # A shared public account must not grant access to another agency.
        if len(memberships) != 1 or memberships[0]['slug'] != 'legacy-homematch' or memberships[0]['state'] != 'ACTIVE':
            raise HTTPException(403, 'Tài khoản demo không khả dụng.')
        selected = memberships[0]
        token = new_token()
        c.execute('DELETE FROM auth_sessions WHERE token_hash=%s', (digest(request.cookies.get('hm_sale', '')),))
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,selected_membership_id,membership_version,show_first_login_guide) "
                  "VALUES (%s,%s,now()+interval '8 hours',%s,%s,%s,true)",
                  (digest(token), user['legacy_sale_id'], user['session_version'], selected['id'], selected['version']))
        profile = identity.identity_profile(c, user, selected_membership_id=selected['id'])
    set_session_cookie(response, token)
    return {**profile, 'show_first_login_guide': True}


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    limit('login-ip:' + client_ip(request), 20)
    limit('login-account:' + digest(body.username.strip().lower()), 10, 900)
    with db(write=True) as c:
        if settings.tenant_enforcement and c.execute("SELECT to_regclass('identity_tokens') AS name").fetchone()['name']:
            user = identity.primary_identity(c, body.username, body.password)
            c.execute('DELETE FROM auth_sessions WHERE token_hash=%s OR expires_at<=now()',
                      (digest(request.cookies.get('hm_sale','')),))
            if identity.platform_granted(c, user['id']):
                response.delete_cookie('hm_sale', path='/api/hm')
                return identity.begin_mfa(c, user)
            token = identity.new_session(c, user)
            set_session_cookie(response, token)
            return {**identity.identity_profile(c, user), 'show_first_login_guide': session_guide(c, digest(token))}
        user = c.execute("SELECT * FROM sales WHERE username=%s AND active=true", (body.username,)).fetchone()
        if not verify_password(user["password_hash"] if user else DUMMY_HASH, body.password) or not user:
            raise HTTPException(401, "Tên đăng nhập hoặc mật khẩu không đúng.")
        token = new_token()
        c.execute(
            "DELETE FROM auth_sessions WHERE token_hash=%s OR expires_at<=now()",
            (digest(request.cookies.get("hm_sale", "")),),
        )
        first_login = claim_first_login(c, user['id'])
        show_guide = first_login and user['role'] in ('ADMIN', 'SALE')
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,show_first_login_guide) VALUES (%s,%s,now()+interval '8 hours',%s)", (digest(token), user["id"], show_guide))
        if settings.tenant_enforcement:
            identity_row = c.execute("SELECT id,session_version FROM users WHERE legacy_sale_id=%s AND state='ACTIVE'", (user['id'],)).fetchone()
            if not identity_row:
                raise HTTPException(401, 'Identity is unavailable')
            c.execute("SELECT set_config('app.user_id',%s,true)", (str(identity_row['id']),))
            try:
                memberships = c.execute("SELECT id,version FROM memberships WHERE user_id=%s AND state='ACTIVE'", (identity_row['id'],)).fetchall()
            finally:
                c.execute("SELECT set_config('app.user_id','',true)")
            selected = memberships[0] if len(memberships) == 1 else None
            c.execute("UPDATE auth_sessions SET user_version=%s,selected_membership_id=%s,membership_version=%s WHERE token_hash=%s",
                      (identity_row['session_version'], selected['id'] if selected else None,
                       selected['version'] if selected else None, digest(token)))
    set_session_cookie(response, token)
    return {"id": user["id"], "username": user["username"], "role": user["role"], 'show_first_login_guide': show_guide}


def set_session_cookie(response, token):
    response.set_cookie(
        "hm_sale", token, httponly=True, secure=settings.secure, samesite="strict", max_age=28800, path="/api/hm"
    )


@router.post("/logout")
def logout(request: Request, response: Response):
    with db(write=True) as c:
        c.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (digest(request.cookies.get("hm_sale", "")),))
    response.delete_cookie("hm_sale", path="/api/hm")
    return {"ok": True}


@router.get("/me")
def me(request: Request, actor=Depends(authenticated_staff)):
    if settings.tenant_enforcement:
        with db() as c:
            if c.execute("SELECT to_regclass('identity_tokens') AS name").fetchone()['name']:
                return identity.session_profile(c, request)
    return actor


@router.post('/guide/dismiss')
def dismiss_guide(request: Request, actor=Depends(authenticated_staff)):
    with db(write=True) as c:
        c.execute('UPDATE auth_sessions SET show_first_login_guide=false WHERE token_hash=%s AND sale_id=%s',
                  (digest(request.cookies.get('hm_sale', '')), actor['id']))
    return {'ok': True}


class ResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class WorkspaceSelection(BaseModel):
    membership_id: UUID


@router.post('/workspace')
def select_workspace(body: WorkspaceSelection, request: Request):
    with db(write=True) as c:
        identity.require_lifecycle(c)
        return identity.select_workspace(c, request, body.membership_id)


class AcceptRequest(BaseModel):
    token: str = Field(min_length=20, max_length=128)
    password: str = Field(min_length=12, max_length=200)


class MFAChallenge(BaseModel):
    challenge: str = Field(min_length=20, max_length=128)


class PasswordResetRequest(AcceptRequest):
    code: str = Field(default='', max_length=100)
    recovery: bool = False


class MFAVerify(MFAChallenge):
    code: str = Field(min_length=6, max_length=100)
    recovery: bool = False


class MFARotate(BaseModel):
    password: str = Field(min_length=1, max_length=200)


@router.post('/invitation/accept')
def accept(body: AcceptRequest, request: Request):
    limit('identity-accept-ip:' + client_ip(request), 10)
    with db(write=True) as c:
        return identity.accept_invitation(c, body.token, body.password)


@router.post('/owner-claim/accept')
def claim_owner(body: AcceptRequest, request: Request):
    limit('identity-accept-ip:' + client_ip(request), 10)
    with db(write=True) as c:
        return identity.accept_invitation(c, body.token, body.password, owner=True)


@router.post('/recovery', status_code=202)
def recovery(body: ResetRequest, request: Request):
    limit('identity-recovery-ip:' + client_ip(request), 10)
    limit('identity-recovery-email:' + digest(body.email.strip().lower()), 3, 3600)
    with db(write=True) as c:
        return identity.request_reset(c, body.email)


@router.post('/reset')
def reset(body: PasswordResetRequest, request: Request):
    limit('identity-reset-ip:' + client_ip(request), 10)
    limit('identity-reset-token:' + digest(body.token), 5, 300)
    with db(write=True) as c:
        return identity.reset_password(c, body.token, body.password, code=body.code, recovery=body.recovery)


@router.post('/mfa/setup')
def mfa_setup(body: MFAChallenge, request: Request):
    limit('mfa-ip:' + client_ip(request), 10)
    with db(write=True) as c:
        identity.require_lifecycle(c)
        return identity.setup_mfa(c, body.challenge)


@router.post('/mfa/verify')
def mfa_verify(body: MFAVerify, request: Request, response: Response):
    limit('mfa-ip:' + client_ip(request), 10)
    limit('mfa-challenge:' + digest(body.challenge), 5, 300)
    with db(write=True) as c:
        identity.require_lifecycle(c)
        user, token, codes = identity.complete_mfa(c, body.challenge, body.code, recovery=body.recovery)
        profile = {**identity.identity_profile(c, user), 'show_first_login_guide': session_guide(c, digest(token))}
    set_session_cookie(response, token)
    return {**profile, 'recovery_codes': codes}


@router.post('/mfa/rotate')
def mfa_rotate(body: MFARotate, request: Request, response: Response):
    limit('mfa-ip:' + client_ip(request), 10)
    with db(write=True) as c:
        result = identity.rotate_mfa(c, request, body.password)
    response.delete_cookie('hm_sale', path='/api/hm')
    return result
