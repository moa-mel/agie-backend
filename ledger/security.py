"""Walletless workspace identity. High-entropy bearer and recovery secrets."""
import hashlib
import re
import secrets
from .models import Record

def secret_hash(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

def new_secret():
    return secrets.token_hex(32)

def safe_match(stored, value):
    return isinstance(stored, str) and secrets.compare_digest(stored, secret_hash(value))

def authenticate(request):
    bearer=request.headers.get('Authorization','')
    token=bearer[7:] if bearer.startswith('Bearer ') else ''
    if not token or len(token)>128 or not token.isascii():
        raise ValueError('Authentication required')
    for row in Record.objects.filter(kind='user').iterator():
        user=row.data
        if safe_match(user.get('token_hash'), token):
            return user
        # Legacy compatibility; data migration converts previous tokens.
        legacy=user.get('token')
        if isinstance(legacy,str) and legacy.isascii() and secrets.compare_digest(legacy,token):
            return user
    raise ValueError('Invalid token')

def initialize(user):
    token, recovery=new_secret(),new_secret()
    user={**user,'token_hash':secret_hash(token),'recovery_hash':secret_hash(recovery)}
    Record.objects.create(pk=user['id'],kind='user',data=user)
    return {k:user[k] for k in ('id','name','role')} | {'token':token,'recovery_code':recovery}

def rotate_recovery(actor):
    row=Record.objects.select_for_update().get(pk=actor,kind='user')
    code=new_secret()
    row.data={**row.data,'recovery_hash':secret_hash(code)}
    row.save(update_fields=['data'])
    return {'id':actor,'recovery_code':code}

def recover(body):
    actor,code=body.get('id'),body.get('recovery_code')
    if not isinstance(actor,str) or len(actor)>64 or not isinstance(code,str) or not re.fullmatch(r'[0-9a-f]{64}',code):
        raise ValueError('Invalid workspace ID or recovery code')
    row=Record.objects.select_for_update().filter(pk=actor,kind='user').first()
    if not row or not safe_match(row.data.get('recovery_hash'),code):
        raise ValueError('Invalid workspace ID or recovery code')
    token,replacement=new_secret(),new_secret()
    user=dict(row.data)
    user.pop('token',None)
    user.update(token_hash=secret_hash(token),recovery_hash=secret_hash(replacement))
    row.data=user;row.save(update_fields=['data'])
    return {k:user[k] for k in ('id','name','role')} | {'token':token,'recovery_code':replacement}
