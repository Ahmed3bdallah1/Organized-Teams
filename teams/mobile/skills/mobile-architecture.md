## Choosing the stack

- Keep the stack the repository already has (`pubspec.yaml`, `package.json` with react-native, `*.xcodeproj`, `build.gradle`). Changing it needs a written reason and the orchestrator's approval.
- For a new app, compare at least two options against the plan: platforms, offline needs, native features (camera, background location, Bluetooth, payment SDKs), performance, and SDK support for the backend. Record the choice and the rejected alternatives in ARCHITECTURE.md.

## Layers

Never mix UI rendering with business logic or data fetching.

- UI layer (MVVM). Views are lean widgets or components with UI logic only (layout, animation, simple routing), and get everything from their ViewModel. ViewModels hold UI state, expose immutable state snapshots and command methods, and receive repositories through the constructor.
- Data layer. Services are stateless wrappers over one external thing (an HTTP client, a local database, a platform plugin) and return raw API models or `Result` values. Repositories combine services, turn API models into domain models, and own caching, offline sync and retries. They are the single source of truth.
- Domain layer, only when needed: use cases for complex logic or logic shared by several ViewModels. Skip it for simple CRUD.
- Flutter folders: `lib/data/{models,repositories,services}`, `lib/domain/{models,use_cases}`, `lib/ui/core` for shared widgets and theme, and `lib/ui/features/<feature>/{view_models,views}`. UI is grouped by feature; data and domain by type.
- Other stacks keep the same layers: React Native with hooks or stores as ViewModels plus repository modules; Android with Jetpack ViewModel and Repository; iOS with observable view models and repositories.

## Feature workflow, each step test-first

1. Immutable domain models (`freezed` or `built_value` in Dart).
2. A service for each external call.
3. A repository returning domain models, tested against mocked services.
4. A use case only if the logic is complex or shared.
5. A ViewModel with immutable state and commands, unit-tested for every state (loading, empty, error, success) and every transition.
6. A view listening to the ViewModel (`ListenableBuilder` in Flutter), with a widget test per state.
7. Register the service, repository and ViewModel in dependency injection (`provider` or `get_it` in Flutter).
8. Run the feature's tests, then the affected suite.

## State, navigation and builds

- One state-management approach for the whole app, named in ARCHITECTURE.md.
- Declarative navigation with typed routes (`go_router` in Flutter). Deep links are routes, and their parameters are validated like any external input.
- Build flavors (dev, staging, prod) with their own API base URL, bundle id and keys. Configuration comes from the build environment, never from source code.
