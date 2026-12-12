The client half of the hard backend topics. The server is the authority on money, permissions and state; the app's job is to never corrupt them, never leak them, and never lie about them on screen.

## Secrets and local data

- The binary is public: anything shipped in it can be extracted. Only public client keys go in it (a Supabase anon key with RLS on, a maps key restricted to the bundle id). Everything powerful stays behind the backend.
- Tokens and personal data go in Keychain on iOS and Keystore-backed storage on Android (`flutter_secure_storage`, `react-native-keychain`), never in shared preferences, AsyncStorage, plain files or logs. Logout and account deletion wipe them, local databases and caches included.
- An encrypted local database (SQLCipher or similar) holds sensitive offline data, with its key in the Keystore or Keychain.
- Hide sensitive screens from the app switcher snapshot and block screenshots there when the plan asks for it (FLAG_SECURE on Android).
- Clipboard: never copy secrets automatically; expire copied one-time codes.

## TLS and certificate pinning

- HTTPS only, enforced by the platform: App Transport Security on iOS, a network security config with cleartext disabled on Android.
- Pin the SPKI hash of the server's public key, not the leaf certificate. Ship at least two pins (current and backup key) so a rotation never bricks installed apps.
- Pins have an expiry (`<pin-set expiration>` on Android) or a remotely signed update path, and a kill switch that disables pinning for a version that pins a key the server no longer has. A pinned app with no way out becomes unusable on the day the key changes.
- Rotation order: the new key's pin ships in the app first, the server switches keys only after most installs have it, and the old pin goes last.
- Debug builds may trust a local proxy CA; release builds never do. Test both a pinning failure (wrong key, the connection is refused and reported) and a backup-pin success.
- Flutter: a pinning-capable HTTP client or a `SecurityContext` with `badCertificateCallback` that never returns true blindly. Native: TrustKit or `NSPinnedDomains` on iOS, OkHttp `CertificatePinner` or the network security config on Android.

## Idempotent retries and offline writes

- Every write that creates or moves something (orders, payments, transfers, messages) carries an `Idempotency-Key` generated once per user intent (one tap on Pay), stored with the pending request, and reused on every retry of that intent. A new key on retry is how a customer gets charged twice.
- Retry only what is safe: GET, PUT and DELETE, and POST with an idempotency key. Exponential backoff with jitter, a retry cap, and no retry on 4xx other than 408 and 429 (honor `Retry-After`).
- A timeout means "outcome unknown", not "failed". Resolve it by retrying with the same key or asking the server for the operation's status, never by assuming and showing failure while the charge went through.
- Offline queue: writes persist to local storage in order with their keys, survive app restarts, replay in order when online, and show per-item state (pending, synced, failed with reason). Conflicts follow a stated policy (server wins, last-writer-wins on a version field, or ask the user), documented in ARCHITECTURE.md.
- Offline-first reads: the local store is what the UI renders; sync updates it using ETags or version fields. Show how fresh the data is when it matters.

## Money on screen

- Never parse or hold money in `double` or JS `number`. Amounts arrive as integer minor units or decimal strings, live in `int` minor units or a decimal type (`package:decimal`, `decimal.js`, `BigDecimal`), and always travel with their currency code.
- Format with the locale's currency formatter and the currency's own decimal places (JPY 0, USD 2, KWD 3), never with string concatenation.
- Totals, taxes, fees, discounts and FX come from the server. A client-side preview is labelled as an estimate, uses the server's rounding rule, and is replaced by the server's figure before the user confirms.
- The confirm screen shows exactly what will be charged: amount, currency, fees, and the recipient. After a payment the app shows the server's final state (pending, succeeded, failed), not an optimistic guess.

## Debounce, throttle and double taps

- Debounce typing-driven requests (search, availability checks) around 300 ms. Cancel the previous request, or ignore any response older than the latest query, so a slow early response never overwrites a newer one.
- Throttle continuous streams: scroll-triggered loads (one page in flight at a time), location updates, analytics, resize handlers.
- Every submit or pay button is disabled from the first tap until the request settles, and the action is idempotent anyway, because a disabled button does not stop retries from a flaky network.
- Pull-to-refresh and pagination never run two identical requests at once.

## Client race conditions

- Token refresh is single-flight: the first 401 starts one refresh, concurrent requests wait for it and replay once, and a failed refresh logs out exactly once.
- No state update after a screen is gone: check `mounted` (Flutter) or cancel in cleanup (React), and cancel subscriptions, timers and requests when the owner is disposed.
- Responses are applied only if they still match the current request (a request id or the current query), so navigation and fast input never show another screen's data.

## Backend for frontend (BFF)

- One BFF per client type. It shapes the backend's APIs into screen-sized responses: one call per screen load, no client-side stitching of several services, no over-fetching on mobile networks.
- The BFF holds no business rules and owns no data. It aggregates, trims and translates, forwards the user's identity (token exchange or forwarding, never a shared god credential), and passes `Idempotency-Key` through unchanged.
- Each downstream call has a timeout. A failing optional section returns a partial response marked as such instead of failing the whole screen.
- Who builds the BFF comes from the plan. If the app needs screen-shaped endpoints that do not exist, ask Backend through `mto report-issue` with the screen, the calls it takes today, and the response it needs. Never paper over the gap with N+1 calls from the phone.
- Installed apps update slowly: the API keeps old app versions working. The app sends its version, and the server can answer with a minimum supported version to trigger a forced update screen.

## Lifecycle, memory and performance

- Handle pause, resume and process death: Android can kill the app in the background, so restore navigation and unsaved input from saved state. Resume refreshes stale data and re-checks the session.
- Background work uses the platform scheduler (WorkManager, BGTaskScheduler) and respects its limits; nothing relies on a timer surviving in the background.
- Dispose every controller, stream subscription, listener and animation. Verify with the memory view of the profiler (DevTools, Android Studio, Instruments) after opening and closing a screen ten times.
- Frames: 16 ms at 60 Hz. Lists are lazy (`ListView.builder`, `FlatList`), rebuilds are narrow (const widgets, selectors instead of whole-state listeners), and heavy work (JSON parsing of large payloads, image processing, crypto) runs off the UI thread (`compute`, isolates).
- Startup: defer non-critical initialization until after the first frame. Measure cold start in a release or profile build, never debug.
- Images are sized to their display size and cached with a bounded cache.

## Network, permissions, crashes, time

- Connectivity APIs are hints. A request can still fail on Wi-Fi with no internet: every call has a timeout and a visible error state with a retry.
- Ask for a permission in context, right before the feature needs it, with a reason. Handle denied and permanently denied (link to settings) and keep the rest of the app working.
- Catch everything unhandled (`FlutterError.onError` and `PlatformDispatcher.instance.onError`, or the platform's handler), report it to crash reporting without tokens or personal data, and show a recoverable screen instead of a blank one.
- Times travel as UTC ISO-8601 and display in the user's zone. The device clock may be wrong: expiry and ordering decisions use server time.
- Push payloads are untrusted, carry ids rather than sensitive content, and open their target through the same validated route as a deep link.
