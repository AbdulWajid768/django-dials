from django import template

from django_dials.store import store

register = template.Library()


@register.simple_tag
def dial(key: str):
    """``{% load dials %}{% dial "site.banner" as banner %}``"""
    return store.get(key)
