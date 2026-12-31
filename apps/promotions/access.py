"""Action-level and branch-scope authorization for promotion administration."""
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied
from apps.accounts.permissions import has
from apps.accounts.access import scope,location_ids
from apps.accounts.scope_context import permission_context
from apps.erp.models import Location

def offer_scope(user,action):
    code='sales.offer.'+action
    if not user.organization_id or not has(user,code):
        raise PermissionDenied('Offers & Promotions '+action+' permission required.')
    token=permission_context.set(code)
    try:
        if scope(user)=='organization':
            return None
        # Offers have branch rather than employee ownership. Non-organization
        # scopes may manage only offers explicitly targeted to assigned physical branches.
        return set(Location.objects.filter(organization=user.organization,kind='Branch',isVirtual=False,pk__in=location_ids(user)).values_list('pk',flat=True))
    finally:
        permission_context.reset(token)

def visible_offers(qs,allowed):
    if allowed is None:return qs
    if not allowed:return qs.none()
    return qs.filter(Q(branches__isnull=True)|Q(branches__pk__in=allowed)).distinct()

def management_scopes(user):
    scopes={}
    for action in ('edit','delete'):
        try:scopes[action]=offer_scope(user,action)
        except PermissionDenied:scopes[action]=set()
    return scopes

def can_manage_offer(allowed,branch_ids):
    if allowed is None:return True
    selected=set(branch_ids)
    return bool(selected) and selected.issubset(allowed)

def require_manage_scope(user,action,branch_ids):
    allowed=offer_scope(user,action)
    if allowed is not None and (not branch_ids or not set(branch_ids).issubset(allowed)):
        raise PermissionDenied('Select only your assigned physical branches. All-branch promotions require organization scope.')
