#!/usr/bin/env python3
"""Signs the update feed with the release signing key.

The app ships the public half of one RSA-2048 key (package/update.ps1) and refuses a
feed whose signature does not verify. This script is the only thing that holds the
private half, and it runs only inside the build, where the key arrives as the
CONTINUUM_UPDATE_SIGNING_KEY secret written to a file that is deleted at the end of the
job. Nothing about the private key is committed, printed or uploaded.

  python installer/sign-manifest.py --key key.pem --manifest out/latest.json --out out/latest.json.sig

The signature is RSA PKCS#1 v1.5 over SHA-256 of the manifest's exact bytes, written as
base64 in one line. The verifier in package/update.ps1 recomputes the same thing with
Windows' own RSACryptoServiceProvider, so the two ends never depend on a shared library.

--print-public prints the modulus and exponent the app must carry, so a rotation is a
copy of two strings and nothing else.
"""
import argparse
import base64
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


def load_key(path):
    with open(path, "rb") as f:
        key = serialization.load_pem_private_key(f.read(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise SystemExit("the signing key is not an RSA private key")
    if key.key_size != 2048:
        raise SystemExit(f"the signing key is {key.key_size} bits; the app's verifier expects 2048")
    return key


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True, help="PKCS#8 or PKCS#1 PEM private key")
    ap.add_argument("--manifest", help="the exact file that will be published as latest.json")
    ap.add_argument("--out", help="where to write the base64 signature")
    ap.add_argument("--print-public", action="store_true", help="print the public modulus and exponent in hex")
    args = ap.parse_args()

    key = load_key(args.key)
    numbers = key.public_key().public_numbers()

    if args.print_public:
        print("modulus  " + format(numbers.n, "X"))
        print("exponent " + format(numbers.e, "X"))

    if args.manifest and args.out:
        with open(args.manifest, "rb") as f:
            data = f.read()
        if not data:
            raise SystemExit("the manifest is empty")
        signature = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        with open(args.out, "w", encoding="ascii") as f:
            f.write(base64.b64encode(signature).decode("ascii") + "\n")
        print(f"signed {len(data)} bytes -> {args.out} ({len(signature)} byte signature)")
        return 0

    if not args.print_public:
        raise SystemExit("nothing to do: pass --manifest and --out, or --print-public")
    return 0


if __name__ == "__main__":
    sys.exit(main())
