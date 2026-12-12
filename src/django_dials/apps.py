from django.apps import AppConfig
from django.core.signals import setting_changed
from django.utils.module_loading import autodiscover_modules
from django.utils.translation import gettext_lazy as _


class DialsConfig(AppConfig):
    name = 'django_dials'
    label = 'django_dials'
    verbose_name = _('Dials')
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self) -> None:
        from . import checks  # noqa: F401 - registers system checks
        from .conf import dials_settings

        autodiscover_modules(dials_settings.AUTODISCOVER_MODULE)
        setting_changed.connect(_on_setting_changed, dispatch_uid='django_dials_setting_changed')


def _on_setting_changed(*, setting: str, **kwargs) -> None:
    if setting.startswith('DIALS_') or setting in ('SECRET_KEY', 'CACHES'):
        from .store import store

        store.clear_local()
