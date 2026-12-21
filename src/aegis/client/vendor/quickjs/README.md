# QuickJS browser distribution

The wheel ships the synchronous release QuickJS WASM variant and an ES module
loader. Both QuickJS packages are pinned to 0.32.0 in the npm lockfile, including
registry integrity hashes. The license for the WASM package includes QuickJS
upstream notices. Aegis loads the module and its sibling WASM on the first
interactive Canvas document that supplies JavaScript.

From this directory, install the locked dependencies with `npm ci` and rebuild
with Node 22 and these commands. The resulting runtime has no npm dependency
at installation or execution time.

```bash
# Rebuild the local QuickJS loader and check both asset digests
node_modules/.bin/esbuild --sourcefile=quickjs-entry.js --bundle --platform=browser --format=esm --outfile=quickjs.mjs <<'JS'
import { newQuickJSWASMModuleFromVariant } from "quickjs-emscripten-core";
import release from "@jitl/quickjs-wasmfile-release-sync";
export const loadQuickJS = () => newQuickJSWASMModuleFromVariant(release);
JS
cp node_modules/@jitl/quickjs-wasmfile-release-sync/dist/emscripten-module.wasm . &&
sha256sum --check SHA256SUMS
```
