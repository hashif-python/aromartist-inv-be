"""JWTs are transported exclusively by HttpOnly cookies; no bearer fallback."""
from datetime import datetime, time, timedelta
from django.conf import settings
from django.utils import timezone
from django.contrib.auth import get_user_model
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.utils import get_md5_hash_password
from rest_framework_simplejwt.settings import api_settings

ACCESS='perfumosol_access'
REFRESH='perfumosol_refresh'
HEADER='X-Perfumosol-Client'

def check_origin(request):
    """Custom-header CSRF defense: cross-site forms cannot supply this header,
    and untrusted browser origins cannot pass the CORS preflight."""
    client=request.headers.get(HEADER)
    origin=request.headers.get('Origin')
    if client not in ('web','mobile'):
        raise PermissionDenied('Missing application request header.')
    if origin is not None and origin not in settings.CORS_ALLOWED_ORIGINS:
        # A same-origin browser request is safe; never trust a different host.
        if origin != f'{request.scheme}://{request.get_host()}':
            raise PermissionDenied('Untrusted application origin.')
    if not origin and request.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
        raise PermissionDenied('Browser origin is required for cross-origin writes.')

def mobile_deadline():
    tomorrow=timezone.localdate()+timedelta(days=1)
    return datetime.combine(tomorrow,time.min,tzinfo=timezone.get_current_timezone())

def daily_valid(token):
    if token.get('client')=='mobile':
        if token.get('business_date')!=timezone.localdate().isoformat():
            raise AuthenticationFailed('A new business day has started. Please sign in again.')

def revoke_cookie(request):
    raw=request.COOKIES.get(REFRESH)
    if raw:
        try: RefreshToken(raw).blacklist()
        except TokenError: pass # expired or already revoked

def issue_refresh(user,mobile=False):
    token=RefreshToken.for_user(user)
    token['client']='mobile' if mobile else 'web'
    if mobile:
        token['business_date']=timezone.localdate().isoformat()
        now=timezone.now()
        token.set_exp(from_time=now,lifetime=mobile_deadline()-now)
    return token

def read_refresh(request):
    if request.data.get('refresh'):
        raise AuthenticationFailed('Refresh tokens must be supplied by HttpOnly cookie.')
    try:
        raw=request.COOKIES.get(REFRESH)
        if not raw:raise AuthenticationFailed('Session cookie missing. Sign in again.')
        token=RefreshToken(raw)
        daily_valid(token)
        if token.get('client') not in ('mobile','web') or token.get('client')!=request.headers.get(HEADER):
            raise AuthenticationFailed('Sign in again to upgrade your session.')
        user=get_user_model().objects.get(pk=token[api_settings.USER_ID_CLAIM],is_active=True)
        if not user.organization_id or token.get(api_settings.REVOKE_TOKEN_CLAIM)!=get_md5_hash_password(user.password):
            raise AuthenticationFailed('Account changed. Sign in again.')
        return token,user
    except (TokenError,get_user_model().DoesNotExist,KeyError,TypeError):
        raise AuthenticationFailed('Invalid or expired session. Sign in again.')

def set_session_cookies(response,refresh,set_refresh=False):
    access=refresh.access_token
    access['session_jti']=str(refresh[api_settings.JTI_CLAIM])
    access['exp']=min(access['exp'],refresh['exp'])
    now=int(timezone.now().timestamp())
    options=dict(httponly=True,secure=settings.JWT_COOKIE_SECURE,samesite=settings.JWT_COOKIE_SAMESITE,path='/api/')
    response.set_cookie(ACCESS,str(access),max_age=max(0,access['exp']-now),**options)
    if set_refresh:
        response.set_cookie(REFRESH,str(refresh),max_age=max(0,refresh['exp']-now),**options)
    response['Cache-Control']='no-store'
    return response

def session_metadata(token):
    return {'sessionExpiresAt':datetime.fromtimestamp(token['exp'],tz=timezone.get_current_timezone()).isoformat(),'businessDate':timezone.localdate().isoformat()}

def clear_session_cookies(response):
    for name in (ACCESS,REFRESH):
        response.delete_cookie(name,path='/api/',samesite=settings.JWT_COOKIE_SAMESITE)
    response['Cache-Control']='no-store'
    return response

class CookieJWTAuthentication(JWTAuthentication):
    def authenticate(self,request):
        raw=request.COOKIES.get(ACCESS)
        if not raw:return None
        if request.method not in ('GET','HEAD','OPTIONS'):
            check_origin(request)
        token=self.get_validated_token(raw)
        daily_valid(token)
        session_jti=token.get('session_jti')
        if not session_jti or token.get('client') not in ('mobile','web'):
            raise AuthenticationFailed('Sign in again to upgrade your session.')
        if BlacklistedToken.objects.filter(token__jti=session_jti).exists():
            raise AuthenticationFailed('Session revoked. Sign in again.')
        return self.get_user(token),token
    def authenticate_header(self,request):
        return 'Cookie'
