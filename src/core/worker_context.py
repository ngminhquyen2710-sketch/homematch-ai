"""Short-lived signed authority binding for the private worker boundary."""
import base64
import hashlib
import hmac
import json
import time
from contextvars import ContextVar
from dataclasses import asdict
from uuid import UUID, uuid4

from src.core.tenant_context import TenantContext, current_tenant

worker_operation = ContextVar('homematch_worker_operation', default=None)


def body_digest(body):
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def sign_worker_context(secret, operation, body):
    ctx = current_tenant()
    if ctx is None or ctx.kind not in ('MEMBER','API') or not secret:
        raise PermissionError('Verified worker authority is required')
    if ctx.chatbot_conversation_id and (operation != 'assistant' or body.get('conversation_id') != ctx.chatbot_conversation_id):
        raise PermissionError('Chatbot delegation is restricted to its conversation')
    authority = {key: str(value) if isinstance(value,UUID) else value for key,value in asdict(ctx).items()}
    payload = {'authority':authority,'operation':operation,'digest':body_digest(body),
               'expires':int(time.time())+30,'operation_id':str(uuid4())}
    encoded = base64.urlsafe_b64encode(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).decode().rstrip('=')
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return encoded+'.'+signature


def verify_worker_context(secret, envelope, operation, body):
    try:
        if not secret or not envelope or len(envelope)>6000:
            raise ValueError()
        encoded,signature = envelope.split('.',1)
        expected = hmac.new(secret.encode(),encoded.encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature,expected):
            raise ValueError()
        payload = json.loads(base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4)))
        now = int(time.time())
        if not now < payload['expires'] <= now+30 or payload['operation']!=operation or payload['digest']!=body_digest(body):
            raise ValueError()
        UUID(payload['operation_id'])
        fields = payload['authority']
        for name in ('tenant_id','membership_id','public_route_id','api_credential_id','job_id','maintenance_id'):
            if fields.get(name):
                fields[name]=UUID(fields[name])
        ctx = TenantContext(**fields)
        if ctx.chatbot_conversation_id and (operation != 'assistant' or body.get('conversation_id') != ctx.chatbot_conversation_id):
            raise ValueError()
        if ctx.kind not in ('MEMBER','API') or (ctx.kind=='MEMBER' and not ctx.membership_id) or (ctx.kind=='API' and not ctx.api_credential_id):
            raise ValueError()
        UUID(ctx.actor_id)
        if ctx.kind=='API' and ctx.actor_id!=str(ctx.api_credential_id):
            raise ValueError()
        if not isinstance(ctx.authority_version,int) or not isinstance(ctx.identity_version,int) or min(ctx.authority_version,ctx.identity_version)<1:
            raise ValueError()
        return ctx,payload['operation_id']
    except (ValueError,KeyError,TypeError,UnicodeError):
        raise PermissionError('Invalid worker authority') from None
