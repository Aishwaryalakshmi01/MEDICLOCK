from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
import base64

# Generate EC private key for P-256 curve
private_key = ec.generate_private_key(ec.SECP256R1())
private_bytes = private_key.private_numbers().private_value.to_bytes(32, 'big')
private_key_b64 = base64.urlsafe_b64encode(private_bytes).decode('utf-8').rstrip('=')

# Get public key in uncompressed form
public_numbers = private_key.public_key().public_numbers()
x = public_numbers.x.to_bytes(32, 'big')
y = public_numbers.y.to_bytes(32, 'big')
public_key_bytes = b'\x04' + x + y
public_key_b64 = base64.urlsafe_b64encode(public_key_bytes).decode('utf-8').rstrip('=')

print("VAPID Public Key:", public_key_b64)
print("VAPID Private Key:", private_key_b64)
