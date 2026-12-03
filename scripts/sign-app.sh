#!/usr/bin/env bash
# Sign the built .app with a signing identity of your own, so macOS knows the
# next build is the same app as the last one.
#
# Why it matters. The keys you save in Settings live in the macOS Keychain, and
# the Keychain decides who may read them by the signature of the program
# asking. Without an identity a build is signed "ad hoc": the signature is
# just a hash of that one build, so every rebuild is a stranger and macOS asks
# for the login password again. Signed with the same identity each time, the
# app is recognised by who signed it and is not asked again.
#
# The identity is read from STUDYPILOT_SIGN_IDENTITY, or from a line
#   STUDYPILOT_SIGN_IDENTITY=<name or SHA-1 of a certificate in your keychain>
# in .env.local, which is not committed. List yours with
#   security find-identity -v -p codesigning
# With none set this does nothing and says so. The identity is never printed:
# its name usually contains an email address.
#
# This is not notarisation. It makes this Mac recognise the app; it does not
# make another Mac's Gatekeeper open it without the right-click.
set -euo pipefail
cd "$(dirname "$0")/.."

APP="apps/desktop/src-tauri/target/release/bundle/macos/StudyPilot.app"
ENGINE="$APP/Contents/MacOS/studypilot-api"
# Part of what macOS recognises the engine by, so it is fixed here and not
# left to be derived from a file name.
ENGINE_ID="co.studypilot.app.engine"

IDENTITY="${STUDYPILOT_SIGN_IDENTITY:-}"
if [[ -z "$IDENTITY" && -f .env.local ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    case "$line" in
      STUDYPILOT_SIGN_IDENTITY=*) IDENTITY="${line#*=}" ;;
    esac
  done < .env.local
fi

if [[ -z "$IDENTITY" ]]; then
  echo "==> No STUDYPILOT_SIGN_IDENTITY: the app stays ad-hoc signed."
  echo "    macOS will ask for the login password once after each rebuild."
  exit 0
fi
if [[ ! -d "$APP" ]]; then
  echo "No .app found at $APP" >&2
  exit 1
fi

echo "==> Signing with the identity from STUDYPILOT_SIGN_IDENTITY"
# Inside first: the bundle's signature seals the engine's.
if ! codesign --force --timestamp=none --sign "$IDENTITY" --identifier "$ENGINE_ID" "$ENGINE" 2>/dev/null \
  || ! codesign --force --timestamp=none --sign "$IDENTITY" "$APP" 2>/dev/null; then
  echo "ERROR: signing failed. Check that the identity is still in your keychain and valid:" >&2
  echo "         security find-identity -v -p codesigning" >&2
  exit 1
fi

echo "==> Verifying"
codesign --verify --strict "$APP"
codesign --verify --strict "$ENGINE"
for target in "$APP" "$ENGINE"; do
  if codesign -dv "$target" 2>&1 | grep -q 'Signature=adhoc'; then
    echo "ERROR: $target is still ad-hoc signed." >&2
    exit 1
  fi
done
echo "    signed: macOS will recognise the next build as the same app"
