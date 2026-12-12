from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class DialValue(models.Model):
    """A stored override of a dial's code default, optionally scoped to one environment."""

    key = models.CharField(_('key'), max_length=200)
    environment = models.CharField(_('environment'), max_length=64, blank=True, default='')
    value = models.JSONField(_('value'), null=True)
    revision = models.PositiveIntegerField(_('revision'), default=1)
    created_at = models.DateTimeField(_('created at'), auto_now_add=True)
    updated_at = models.DateTimeField(_('updated at'), auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    # Kept so the audit trail survives a deleted or renamed user.
    updated_by_repr = models.CharField(_('updated by'), max_length=255, blank=True, default='')

    class Meta:
        verbose_name = _('dial')
        verbose_name_plural = _('dials')
        constraints = [models.UniqueConstraint(fields=['key', 'environment'], name='dials_unique_key_environment')]
        permissions = [('export_dialvalue', _('Can export and import dials'))]

    def __str__(self) -> str:
        return f'{self.key}@{self.environment}' if self.environment else self.key


class DialChange(models.Model):
    """Append-only audit trail of every change to a dial."""

    class Action(models.TextChoices):
        SET = 'set', _('Set')
        RESET = 'reset', _('Reset to default')
        ROLLBACK = 'rollback', _('Rollback')
        IMPORT = 'import', _('Import')

    key = models.CharField(_('key'), max_length=200, db_index=True)
    environment = models.CharField(_('environment'), max_length=64, blank=True, default='')
    action = models.CharField(_('action'), max_length=16, choices=Action.choices, default=Action.SET)
    old_value = models.JSONField(_('old value'), null=True)
    new_value = models.JSONField(_('new value'), null=True)
    changed_at = models.DateTimeField(_('changed at'), auto_now_add=True, db_index=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    changed_by_repr = models.CharField(_('changed by'), max_length=255, blank=True, default='')
    source = models.CharField(_('source'), max_length=32, blank=True, default='code')
    reason = models.TextField(_('reason'), blank=True, default='')

    class Meta:
        verbose_name = _('dial change')
        verbose_name_plural = _('dial changes')
        ordering = ['-changed_at', '-pk']
        indexes = [models.Index(fields=['key', '-changed_at'], name='dials_change_key_time')]

    def __str__(self) -> str:
        return f'{self.key} {self.action} @ {self.changed_at:%Y-%m-%d %H:%M}'
