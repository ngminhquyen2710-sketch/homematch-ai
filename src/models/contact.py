"""Shared contact normalization; no assumption about a national numbering plan."""
import re


def normalize_phone(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'\+?[0-9 ()-]+', value.strip()):
        raise ValueError('Nhập số điện thoại, có thể dùng khoảng trắng hoặc dấu gạch nối.')
    normalized = re.sub(r'[ ()-]', '', value.strip())
    if not re.fullmatch(r'\+?[0-9]{8,15}', normalized):
        raise ValueError('Số điện thoại cần từ 8 đến 15 chữ số.')
    return normalized
