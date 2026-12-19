"""Generate an RSA key pair for Snowflake key-pair authentication.

Writes rsa_key.p8 (private key, keep secret) and rsa_key.pub (public key)
into the folder this script is run from.
"""
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

private = key.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
)
public = key.public_key().public_bytes(
    serialization.Encoding.PEM,
    serialization.PublicFormat.SubjectPublicKeyInfo,
)

with open("rsa_key.p8", "wb") as f:
    f.write(private)
with open("rsa_key.pub", "wb") as f:
    f.write(public)

# Print the public key without the header and footer lines, ready for Snowflake.
body = "".join(line for line in public.decode().splitlines() if not line.startswith("-----"))
print("Public key for ALTER USER ... SET RSA_PUBLIC_KEY:")
print(body)
print("Done: rsa_key.p8 and rsa_key.pub written.")
