# Demo project

```bash
cd example
../.venv/bin/python manage.py migrate
../.venv/bin/python manage.py createsuperuser
../.venv/bin/python manage.py runserver
```

Open http://127.0.0.1:8000/admin/django_dials/dialvalue/. The dial groups live in `shop/dials.py`.
`DIALS_ENCRYPTION_KEYS` in `demo/settings.py` is a demo key only.
