from .base import *

# Local Cloudflare tunnel configuration
ALLOWED_HOSTS = list(ALLOWED_HOSTS)
if "tenant-glad-schemes-commitment.trycloudflare.com" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append("tenant-glad-schemes-commitment.trycloudflare.com")

CSRF_TRUSTED_ORIGINS = list(CSRF_TRUSTED_ORIGINS)
if "https://tenant-glad-schemes-commitment.trycloudflare.com" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append("https://tenant-glad-schemes-commitment.trycloudflare.com")

DEBUG = False
