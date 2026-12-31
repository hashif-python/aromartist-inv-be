from .base import *

# Local Cloudflare tunnel configuration
ALLOWED_HOSTS = list(ALLOWED_HOSTS)
if "group-empire-adoption-belief.trycloudflare.com" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append("group-empire-adoption-belief.trycloudflare.com")

CSRF_TRUSTED_ORIGINS = list(CSRF_TRUSTED_ORIGINS)
if "https://group-empire-adoption-belief.trycloudflare.com" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append("https://group-empire-adoption-belief.trycloudflare.com")

DEBUG = False


# Cloudflare local development tunnel
ALLOWED_HOSTS = list(dict.fromkeys([
    *globals().get("ALLOWED_HOSTS", []),
    "localhost",
    "127.0.0.1",
    "group-empire-adoption-belief.trycloudflare.com",
]))

CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([
    *globals().get("CSRF_TRUSTED_ORIGINS", []),
    "https://group-empire-adoption-belief.trycloudflare.com",
]))


# CLOUDFLARE LOCAL TUNNEL FIX
ALLOWED_HOSTS = list(globals().get("ALLOWED_HOSTS", []))
if "group-empire-adoption-belief.trycloudflare.com" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append("group-empire-adoption-belief.trycloudflare.com")

CSRF_TRUSTED_ORIGINS = list(globals().get("CSRF_TRUSTED_ORIGINS", []))
if "https://group-empire-adoption-belief.trycloudflare.com" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append("https://group-empire-adoption-belief.trycloudflare.com")
