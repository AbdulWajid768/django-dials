from django_dials.accessor import dials


def dials_context(request):
    """Expose ``dials`` in templates: ``{{ dials.site.banner }}``. Values load lazily on first use."""
    return {'dials': dials}
