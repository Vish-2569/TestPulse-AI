"""Create the argon2id hash for ADMIN_PASSWORD_HASH: python -m scripts.hash_password

Reads the password twice without echo and prints only the hash. The password itself is never
printed or logged.
"""

import sys
from getpass import getpass

from argon2 import PasswordHasher

MIN_LENGTH = 12


def main() -> int:
    password = getpass("Admin password: ")
    if len(password) < MIN_LENGTH:
        print(f"Use at least {MIN_LENGTH} characters.", file=sys.stderr)
        return 1
    if getpass("Repeat it: ") != password:
        print("The passwords do not match.", file=sys.stderr)
        return 1
    print(PasswordHasher().hash(password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
