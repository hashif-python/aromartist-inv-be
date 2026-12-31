"""Invoice-only customer contact input; never creates or alters a master customer."""
import re
import unicodedata


def contact_text(value, label, limit):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError(f'{label} must be text.')
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f'{label} must be at most {limit} characters.')
    if any(unicodedata.category(char) == 'Cc' for char in value):
        raise ValueError(f'{label} must be on a single line.')
    return value


def submitted_contact(data):
    name = contact_text(data.get('customerName'), 'Customer name', 160)
    mobile = contact_text(data.get('customerMobile'), 'Customer phone', 40)
    # The old walk-in placeholder is not a real customer phone.
    if mobile == '0000000000':
        mobile = ''
    selected = bool(data.get('customerId') and data.get('customerId') != 'cust-walkin')
    if mobile and not selected:
        digits = re.sub(r'[^0-9]', '', mobile)
        if not re.fullmatch(r'\+?[0-9 ().-]+', mobile) or not 7 <= len(digits) <= 15:
            raise ValueError('Enter a valid customer phone number.')
    return name, mobile


def invoice_contact(name, mobile, customer=None, selected=False):
    """Use master data for an explicit selection; otherwise capture walk-in input.

    Existing phone-based matching may supply a missing name; the submitted walk-in
    name/phone still remain the invoice snapshot, not an edit of the master.
    """
    saved_name = (getattr(customer, 'name', '') or '').strip()
    saved_mobile = (getattr(customer, 'mobile', '') or '').strip()
    if selected:
        name, mobile = saved_name, saved_mobile
    else:
        name, mobile = name or saved_name, mobile or saved_mobile
    return name or 'Walk-in Customer', '' if mobile == '0000000000' else mobile
