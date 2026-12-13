# Encryption

`SecretDial()` and any dial declared with `encrypted=True` are stored as Fernet tokens, in the audit log too. They are
decrypted on read and masked in the admin, history, CLI output and exports.

## Keys

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```python
DIALS_ENCRYPTION_KEYS = [os.environ['DIALS_KEY']]
```

Keep the key out of the repository and the database: an environment variable or a secrets manager. Without
`DIALS_ENCRYPTION_KEYS`, a key is derived from `SECRET_KEY`, and the system check `dials.W001` warns, because anyone
with the settings can then decrypt the values and because rotating `SECRET_KEY` changes the key. Entries of
`SECRET_KEY_FALLBACKS` are also tried, so a routine `SECRET_KEY` rotation does not lock you out.

## Rotation

1. Generate a new key and put it **first** in `DIALS_ENCRYPTION_KEYS`, keeping the old one after it.
2. Deploy, then run `manage.py dials rotate-keys`. It re-encrypts every live value in one transaction and the
   history in batches.
3. Remove the old key and deploy again.

Values are always encrypted with the first key and decrypted with any key in the list.

## What happens when a key is missing

A value that cannot be decrypted does not break reads: the default is used, an error is logged, and the admin shows
the dial as **Unreadable** with a reset box. Writing a new value replaces the unreadable one.

## What encryption does not protect against

- Anyone who can read the Django settings and the database together can decrypt the values.
- Staff with the change permission can replace a secret, and with the view permission can see that one is set, but
  never its value.
- An export with `--include-secrets` contains plaintext. Treat the file as the secret itself.

A token can only be read through the dial it was stored for: pasting a stored token into another dial is refused on
write and reported as unreadable if planted directly in the database.
