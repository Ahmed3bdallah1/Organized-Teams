Only for an app that binds a native C library.

- Never hand-write FFI bindings when headers exist: no manual `DynamicLibrary.lookup`, `@Native` externals or struct classes. Generate them with `package:ffigen`'s `FfiGenerator`.
- `dart pub add dev:ffigen`, and put the generator script at `tool/ffigen.dart`, resolving paths from `Platform.script` so it runs from any folder.
- Third-party headers live in `third_party/`. Generated bindings for them go in `lib/src/third_party/`, and the main bindings file ends in `.g.dart`.
- Include only the functions and types the app uses, with positive include filters.
- The `Output` preamble carries the native library's license and the header file's copyright notice.
- When native assets compile through build hooks, set `recordUse: (_) => true` on functions and a record-use mapping `.g.dart` file under `lib/src/third_party/`, so unused symbols are tree-shaken.
- Run `dart run tool/ffigen.dart`, then `dart analyze` with zero errors and warnings. Lint warnings in generated code go into the preamble's `ignore_for_file` list. Never hand-edit a compile error in generated code: report it to your leader as a blocker.
- Re-run the generator before finishing, so no stale bindings are left behind.
