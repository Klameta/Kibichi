# Mobile app

Run the Expo web demo with `npm run web --workspace @kibichi/mobile`, then open
the URL printed by Expo. Native development uses `npx expo start` from
`apps/mobile`. The app supports English and Bulgarian, screen-reader labels and
roles, OS text scaling, and an in-app text-size control.

The report flow includes a demo phone OTP (`123456`) and anonymous entry, an
incident picker, detected and separately reported locations, manually entered
map-pin coordinates, optional text/photo/15-second voice note, text-only mode,
and report status. Reports are encrypted with the shared `@kibichi/crypto-ts`
HPKE implementation. Without `EXPO_PUBLIC_API_URL`, the app runs offline and
keeps the encrypted demo submission in app memory; it does not contact emergency
services. The demo OTP is not authentication.

## Live reporting integration

Set `EXPO_PUBLIC_API_URL`, `EXPO_PUBLIC_PROCESSING_PUBLIC_KEY` (unpadded
base64url X25519 public key), and `EXPO_PUBLIC_PROCESSING_KEY_ID` in the Expo
build environment. A native `KibichiDeviceSecurity` module must be installed
and registered before live reporting is enabled. Its contract is declared in
`src/security.ts`: it provisions a hardware-backed Ed25519 key, signs the
canonical submission, returns platform attestation, and reads Android cell
information. The app deliberately refuses live submission when this bridge or
the processing key is missing.

Expo Go and this repository's current managed app do not include that custom
native module. Standard Secure Enclave APIs do not expose hardware-backed
Ed25519 keys on iOS, so a production iOS implementation must choose a supported
hardware key algorithm or accept a non-hardware-backed Ed25519 key. Play
Integrity/App Attest tokens and Android cell data remain unavailable until the
native bridge is integrated. The browser demo uses an ephemeral software key
only for local demonstration and does not present it as a device attestation.

Phone OTP delivery and verification also need an authentication service; the
current UI is an explicitly marked local demo. Photo and voice-note selections are included in the encrypted offline demo
payload. Live reporting deliberately refuses reports with attachments until an
authenticated encrypted-media upload endpoint is configured; it does not send
device-local file paths to the API. A production deployment should add that
endpoint and a persistent submission queue before relying on attachments
during intermittent connectivity. The API also requires a registered device
public key; device enrollment must be provided by the deployment.
