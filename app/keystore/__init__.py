"""Where the worker keeps the passwords it makes for employers' sites (roadmap 3.8).

macOS's Keychain, never the repo, the database, a log or a model: `Keychain` implements the
`SecretStore` port by talking to the `security` tool, handing it a password over its standard
input (never on the command line, where `ps` would show it).
"""

from app.keystore.keychain import Keychain, KeychainError

__all__ = ["Keychain", "KeychainError"]
