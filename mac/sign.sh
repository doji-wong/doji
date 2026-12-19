#!/bin/sh
# Signs Doji.app on this Mac with a cryptographic identity so macOS keeps Accessibility, Screen Recording and Microphone
# permissions across updates, and no other program can copy the signature by claiming the same bundle id.
#
# Uses DOJI_SIGN_IDENTITY if set (for example an Apple Developer ID certificate). Otherwise creates a per-Mac
# self-signed Code Signing certificate in the user's login keychain once and reuses it on every rebuild.
set -eu

app="${1:?usage: mac/sign.sh <path/to/Doji.app>}"
[ -d "$app" ] || { echo "Not found: $app" >&2; exit 1; }

name="${DOJI_SIGN_NAME:-Doji Local Code Signing}"
keychain="${DOJI_KEYCHAIN:-$HOME/Library/Keychains/login.keychain-db}"

find_local_sha() {
  # Without -v: self-signed local certificates aren't trusted as a CA, yet codesign signs with their SHA-1 and pins
  # the designated requirement to this Mac's unique leaf certificate hash.
  security find-identity -p codesigning "$keychain" 2>/dev/null \
    | awk -v target="\"$name\"" 'index($0, target) { print $2; exit }'
}

create_local_identity() {
  umask 077
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  cat >"$tmp/ext.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = $name
[ext]
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
basicConstraints = critical,CA:FALSE
EOF
  pass=$(openssl rand -hex 16)
  openssl req -x509 -newkey rsa:2048 -nodes -keyout "$tmp/key.pem" -out "$tmp/cert.pem" \
    -days 3650 -config "$tmp/ext.cnf" -extensions ext >/dev/null 2>&1
  # OpenSSL 3 defaults to AES-256-CBC PKCS#12 which older macOS security versions reject unless -legacy is passed;
  # LibreSSL (macOS's own openssl) does not know -legacy.
  if ! openssl pkcs12 -export -legacy -out "$tmp/id.p12" -inkey "$tmp/key.pem" -in "$tmp/cert.pem" \
       -passout "pass:$pass" >/dev/null 2>&1; then
    openssl pkcs12 -export -out "$tmp/id.p12" -inkey "$tmp/key.pem" -in "$tmp/cert.pem" \
      -passout "pass:$pass" >/dev/null 2>&1
  fi
  if [ -n "${DOJI_KEYCHAIN_PASS:-}" ]; then
    security unlock-keychain -p "$DOJI_KEYCHAIN_PASS" "$keychain"
    security import "$tmp/id.p12" -k "$keychain" -P "$pass" -T /usr/bin/codesign >/dev/null
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$DOJI_KEYCHAIN_PASS" "$keychain" >/dev/null 2>&1 || true
  else
    # No -A / -T allow-all on the user's login keychain: macOS prompts the user to approve codesign using this key,
    # so another program on the Mac cannot silently forge Doji's signature.
    security import "$tmp/id.p12" -k "$keychain" -P "$pass" >/dev/null
  fi
  sha=$(openssl x509 -in "$tmp/cert.pem" -noout -fingerprint -sha1 | sed 's/.*=//;s/://g')
  rm -rf "$tmp"
  trap - EXIT
  printf '%s\n' "$sha"
}

if [ -n "${DOJI_SIGN_IDENTITY:-}" ]; then
  identity="$DOJI_SIGN_IDENTITY"
else
  if [ -n "${DOJI_KEYCHAIN_PASS:-}" ]; then
    security unlock-keychain -p "$DOJI_KEYCHAIN_PASS" "$keychain"
  fi
  identity=$(find_local_sha)
  if [ -z "$identity" ]; then
    echo "==> Creating local code-signing identity ($name)"
    identity=$(create_local_identity)
  fi
fi

kc_args=""
if [ -n "${DOJI_KEYCHAIN:-}" ]; then
  kc_args="--keychain"
fi

sign_out=""
if [ -n "$kc_args" ]; then
  if ! sign_out=$(codesign --force --keychain "$keychain" --sign "$identity" "$app" 2>&1); then
    echo "$sign_out" >&2
    exit 1
  fi
else
  if ! sign_out=$(codesign --force --sign "$identity" "$app" 2>&1); then
    echo "$sign_out" >&2
    case "$sign_out" in
      *"User interaction is not allowed"*|*"errSecInteractionNotAllowed"*)
        echo "Your login keychain is locked (for example over SSH). Run this from Terminal on your Mac, or unlock it first with: security unlock-keychain ~/Library/Keychains/login.keychain-db" >&2
        ;;
    esac
    exit 1
  fi
fi

codesign --verify --deep --strict "$app"
dr=$(codesign -dr - "$app" 2>&1)
case "$dr" in
  *"certificate leaf"*|*"anchor apple"*) ;;
  *)
    echo "Refusing weak signature (no certificate bound to designated requirement): $dr" >&2
    exit 1
    ;;
esac
echo "Signed $app ($identity)"
